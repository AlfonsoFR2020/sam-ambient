"""One retained stop operation for one supervisor-owned subprocess."""

import asyncio
import os
import signal
from dataclasses import dataclass
from uuid import uuid4

from sam_ambient.core.cleanup import CleanupState


@dataclass(frozen=True, slots=True)
class ProcessStopOutcome:
    operation_id: str
    instance_id: str
    pid: int | None
    deadline: float
    state: CleanupState
    forced: bool
    native_exited: bool
    pipes_closed: bool
    resources_released: bool
    errors: tuple[str, ...] = ()
    child_cleanup_state: str | None = None
    stdin_interrupted: bool = False

    def __bool__(self) -> bool:
        """Legacy truthiness means forced escalation, never successful cleanup."""
        return self.forced


class ProcessStop:
    def __init__(self, managed, budget_s: float, intent: str):
        self.managed = managed
        self.operation_id = str(uuid4())
        self.deadline = asyncio.get_running_loop().time() + budget_s
        self.escalate_at = self.deadline - min(1.0, budget_s * 0.2)
        self.intent = intent
        self.forced = False
        self.errors: list[str] = []
        self.tasks: list[asyncio.Task] = []
        self.native = None
        self.pipe = None
        self.stdin_closed = False
        self.stdin_interrupted = False
        self.pipe_tasks: list[asyncio.Task] = []
        self.owner = asyncio.create_task(self._own())
        self.owner.add_done_callback(self._observe)
        self.owner.add_done_callback(self._finished)

    def _observe(self, task):
        if task.cancelled():
            self.errors.append("UnexpectedStopCancellation")
        elif (error := task.exception()) is not None:
            self.errors.append(type(error).__name__)

    def track(self, coroutine):
        task = asyncio.create_task(coroutine)
        task.add_done_callback(self._observe)
        self.tasks.append(task)
        return task

    async def _send(self):
        writer = self.managed._process.stdin
        if writer is not None:
            try:
                writer.write(f"SAM_STOP {self.intent}\n".encode("ascii"))
                await writer.drain()
            except (OSError, ConnectionError):
                self.stdin_interrupted = True
            self.close_stdin()

    def close_stdin(self):
        writer = self.managed._process.stdin
        if writer is not None and not self.stdin_closed:
            self.stdin_closed = True
            writer.close()
            self.pipe = self.track(self._wait_input_closed(writer))
            self.pipe_tasks.append(self.pipe)

    async def _wait_input_closed(self, writer):
        try:
            await writer.wait_closed()
        except (BrokenPipeError, ConnectionResetError):
            # connection_lost completed the waiter with an interrupted buffered
            # write. This proves closure, not delivery of the graceful request.
            self.stdin_interrupted = True

    def _finished(self, _task):
        if self.snapshot().resources_released:
            self.managed._drain_task = None

    async def _own(self):
        process = self.managed._process
        self.native = self.track(process.wait())
        if process.returncode is None:
            if process.stdin is None:
                self.managed._signal(signal.SIGTERM)
            else:
                self.track(self._send())
            await asyncio.wait(
                (self.native,), timeout=max(0, self.escalate_at - asyncio.get_running_loop().time())
            )
            if process.returncode is None:
                self.forced = True
                self.managed._signal(signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
        self.close_stdin()
        ready = self.managed._ready_reader
        if ready is not None:
            # Readiness owns stdout until it returns or is cancelled by its
            # manager. Never install a competing StreamReader consumer.
            await asyncio.shield(ready)
        if self.managed._drain_task is None and getattr(process, "stdout", None) is not None:
            self.managed._drain_task = asyncio.create_task(self.managed._drain_stdout())
        if self.managed._drain_task is not None:
            self.tasks.append(self.managed._drain_task)
            self.pipe_tasks.append(self.managed._drain_task)
            self.managed._drain_task.add_done_callback(self._observe)
        if process.stderr is not None:
            self.pipe_tasks.append(self.track(_discard(process.stderr)))
        # No cancellation/timeout of transport observers. At the common deadline
        # callers receive pending evidence; this sole owner keeps observing.
        await asyncio.gather(*self.tasks, return_exceptions=True)

    def snapshot(self):
        process = self.managed._process
        native = bool(
            self.native
            and self.native.done()
            and not self.native.cancelled()
            and self.native.exception() is None
            and process.returncode is not None
        )
        pipes = all(
            t.done() and not t.cancelled() and t.exception() is None for t in self.pipe_tasks
        )
        for reader in (getattr(process, "stdout", None), process.stderr):
            if reader is not None and not reader.at_eof():
                pipes = False
        tasks_done = all(t.done() for t in self.tasks)
        released = self.owner.done() and native and pipes and tasks_done and not self.errors
        report = self.managed.cleanup_report
        child = report["state"] if report else None
        failed = (
            bool(self.errors)
            or child in {"pending_quarantined", "failed"}
            or (process.returncode == 3 and child != "completed")
        )
        state = (
            CleanupState.FAILED
            if failed
            else (CleanupState.COMPLETED if released else CleanupState.PENDING_QUARANTINED)
        )
        return ProcessStopOutcome(
            self.operation_id,
            self.managed._instance_id,
            getattr(process, "pid", None),
            self.deadline,
            state,
            self.forced,
            native,
            pipes,
            released,
            tuple(self.errors[:8]),
            child,
            self.stdin_interrupted,
        )


async def _discard(reader):
    remaining = 65536
    while chunk := await reader.read(min(4096, remaining + 1)):
        remaining -= len(chunk)
        if remaining < 0:
            raise RuntimeError("supervised stderr cleanup exceeded bound")
