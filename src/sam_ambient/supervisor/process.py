"""Portable trusted subprocess adapter for supervised components."""

from __future__ import annotations

import asyncio
import json
import math
import os
import signal
from collections.abc import Callable
from typing import Protocol

from sam_ambient.core.owner import OwnerSession
from sam_ambient.diagnostic_log import PREFIX, diagnostic, forward_diagnostic
from sam_ambient.supervisor.models import (
    ComponentSpec,
    HealthReport,
    HealthState,
    LaunchContext,
)
from sam_ambient.supervisor.stop import ProcessStop, ProcessStopOutcome

_READY_PREFIX = b"SAM_READY "
_MAX_READY_LINE = 8 * 1024


class ManagedProcess(Protocol):
    @property
    def pid(self) -> int: ...

    async def wait_ready(self, timeout_s: float) -> HealthReport: ...

    async def wait(self) -> int: ...

    async def stop(self, timeout_s: float, *, intent: str = "quit") -> ProcessStopOutcome | bool:
        """Return observed cleanup; legacy bool results mean forced escalation only."""


class ProcessLauncher(Protocol):
    async def launch(self, spec: ComponentSpec, context: LaunchContext) -> ManagedProcess: ...


class SubprocessLauncher:
    """Launch only trusted argv specifications, never shell strings."""

    def __init__(
        self,
        *,
        request_shutdown: Callable[[], None] | None = None,
        request_restart: Callable[[], None] | None = None,
        owner_session: OwnerSession | None = None,
    ) -> None:
        self.request_shutdown = request_shutdown
        self.request_restart = request_restart
        self.owner_session = owner_session

    async def launch(self, spec: ComponentSpec, context: LaunchContext) -> ManagedProcess:
        command = list(spec.command)
        if spec.component_id == "sam-core":
            if self.owner_session is not None:
                command.append("--owner-bootstrap-stdin")
            command.extend(
                (
                    "--runtime-instance-id",
                    context.instance_id,
                    "--application-instance-id",
                    context.application_instance_id,
                    "--capability-epoch",
                    str(context.capability_epoch),
                    "--state-db",
                    str(context.state_db),
                )
            )
            if context.capabilities_revoked:
                command.append("--capabilities-revoked")
            if context.safe_mode:
                command.append("--safe-mode")
        elif spec.component_id == "sam-ui":
            command.extend(("--runtime-instance-id", context.instance_id))
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=spec.cwd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=None,
            limit=_MAX_READY_LINE,
            start_new_session=os.name != "nt",
        )
        if spec.component_id == "sam-core" and self.owner_session is not None:
            assert process.stdin is not None
            try:
                process.stdin.write(self.owner_session.bootstrap_line())
                await process.stdin.drain()
            except BaseException:
                if process.returncode is None:
                    process.kill()
                await process.wait()
                raise
        return SubprocessManagedProcess(
            process,
            instance_id=context.instance_id,
            request_shutdown=self.request_shutdown if spec.component_id == "sam-core" else None,
            request_restart=self.request_restart if spec.component_id == "sam-core" else None,
        )


class SubprocessManagedProcess:
    def __init__(
        self,
        process: asyncio.subprocess.Process,
        *,
        instance_id: str = "",
        request_shutdown: Callable[[], None] | None = None,
        request_restart: Callable[[], None] | None = None,
    ) -> None:
        self._process = process
        self._instance_id = instance_id
        self._request_shutdown = request_shutdown
        self._request_restart = request_restart
        self._drain_task: asyncio.Task[None] | None = None
        self._ready_reader: asyncio.Future | None = None
        self.cleanup_report: dict | None = None
        self._stop_operation: ProcessStop | None = None

    @property
    def pid(self) -> int:
        return self._process.pid

    async def wait_ready(self, timeout_s: float) -> HealthReport:
        if self._process.stdout is None:  # pragma: no cover - launcher always pipes stdout
            raise RuntimeError("supervised process has no readiness channel")
        finished = asyncio.get_running_loop().create_future()
        self._ready_reader = finished
        try:
            async with asyncio.timeout(timeout_s):
                while True:
                    line = await self._process.stdout.readline()
                    if not line:
                        raise RuntimeError("component exited before readiness")
                    if not line.startswith(_READY_PREFIX):
                        self._accept_cleanup_report(line)
                        forward_diagnostic(line)
                        continue
                    if len(line) > _MAX_READY_LINE:
                        raise RuntimeError("component readiness record is too large")
                    payload = json.loads(line[len(_READY_PREFIX) :])
                    report = HealthReport(
                        HealthState(payload["health"]),
                        payload["instance_id"],
                        str(payload.get("detail", ""))[:500],
                    )
                    self._drain_task = asyncio.create_task(self._drain_stdout())
                    diagnostic(
                        "component.ready", instance_id=self._instance_id, state=report.state.value
                    )
                    return report
        except TimeoutError:
            raise TimeoutError("component startup timed out") from None
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            raise RuntimeError("component emitted invalid readiness data") from error
        finally:
            if not finished.done():
                finished.set_result(None)
            self._ready_reader = None

    async def _drain_stdout(self) -> None:
        if self._process.stdout is None:
            return
        try:
            while line := await self._process.stdout.readline():
                if self._accept_cleanup_report(line):
                    continue
                if line.startswith(PREFIX):
                    forward_diagnostic(line)
                elif self._request_shutdown is not None and line.startswith(b"SAM_SHUTDOWN "):
                    try:
                        payload = json.loads(line[len(b"SAM_SHUTDOWN ") :])
                    except (ValueError, UnicodeError):
                        continue
                    if isinstance(payload, dict) and payload == {"instance_id": self._instance_id}:
                        self._request_shutdown()
                elif self._request_restart is not None and line.startswith(b"SAM_RESTART "):
                    try:
                        payload = json.loads(line[len(b"SAM_RESTART ") :])
                    except (ValueError, UnicodeError):
                        continue
                    if isinstance(payload, dict) and payload == {"instance_id": self._instance_id}:
                        self._request_restart()
        except (ValueError, asyncio.CancelledError):
            pass

    def _accept_cleanup_report(self, line: bytes) -> bool:
        if not line.startswith(b"SAM_CLEANUP ") or len(line) > 1024:
            return False
        try:
            report = json.loads(line[len(b"SAM_CLEANUP ") :])
        except (ValueError, UnicodeError):
            return False
        if (
            not isinstance(report, dict)
            or set(report) != {"instance_id", "state", "pending", "failures"}
            or report["instance_id"] != self._instance_id
            or not isinstance(report["state"], str)
            or report["state"] not in {"completed", "pending_quarantined", "failed"}
            or any(
                type(report[k]) is not int or not 0 <= report[k] <= 16
                for k in ("pending", "failures")
            )
        ):
            return False
        if (
            (report["state"] == "completed" and (report["pending"] or report["failures"]))
            or (
                report["state"] == "pending_quarantined"
                and (not report["pending"] or report["failures"])
            )
            or (report["state"] == "failed" and not report["failures"])
        ):
            return False
        self.cleanup_report = report
        diagnostic("component.cleanup", **report)
        return True

    async def wait(self) -> int:
        return await self._process.wait()

    @property
    def stop_status(self) -> ProcessStopOutcome | None:
        return self._stop_operation.snapshot() if self._stop_operation else None

    async def stop(
        self, timeout_s: float, *, intent: str = "quit", wait_budget_s: float | None = None
    ) -> ProcessStopOutcome:
        if intent not in {"quit", "restart"}:
            raise ValueError("managed process stop intent must be quit or restart")
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("managed stop budget must be positive and finite")
        budget = timeout_s if wait_budget_s is None else wait_budget_s
        if not math.isfinite(budget) or budget < 0:
            raise ValueError("caller wait budget must be finite and nonnegative")
        if self._stop_operation is None:
            self._stop_operation = ProcessStop(self, timeout_s, intent)
        operation = self._stop_operation
        await asyncio.wait(
            (operation.owner,),
            timeout=min(budget, max(0, operation.deadline - asyncio.get_running_loop().time())),
        )
        result = operation.snapshot()
        diagnostic(
            "component.stop",
            instance_id=self._instance_id,
            state=result.state.value,
            forced=result.forced,
            pending=int(not result.resources_released),
        )
        return result

    def _signal(self, requested: signal.Signals) -> None:
        if os.name != "nt":
            try:
                os.killpg(self._process.pid, requested)
                return
            except ProcessLookupError:
                return
        if requested is signal.SIGTERM:
            try:
                self._process.terminate()
            except ProcessLookupError:
                pass
        else:
            try:
                self._process.kill()
            except ProcessLookupError:
                pass

    async def _finish_drain(self) -> None:
        if self._stop_operation is not None:
            await asyncio.wait(
                (self._stop_operation.owner,),
                timeout=max(0, self._stop_operation.deadline - asyncio.get_running_loop().time()),
            )
            return
        if self._drain_task is None:
            return
        # Give already-buffered final records one loop turn before cancellation;
        # no new wall-clock grace is added to the supervised stop budget.
        await asyncio.wait((self._drain_task,), timeout=0)
        self._drain_task.cancel()
        await asyncio.gather(self._drain_task, return_exceptions=True)
        self._drain_task = None
