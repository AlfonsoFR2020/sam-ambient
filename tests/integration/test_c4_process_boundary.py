"""Owned synthetic Python children only; no Sam startup, speech or devices."""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from sam_ambient.core.cleanup import CleanupState
from sam_ambient.supervisor.process import SubprocessManagedProcess

CHILD = r"""
import asyncio, json, sys, threading
from types import SimpleNamespace
from sam_ambient import cli
from sam_ambient.core.cleanup import CleanupState, ShutdownOutcome
mode, instance = sys.argv[1:]
ready={'health':'HEALTHY','instance_id':instance,'detail':'synthetic'}
print('SAM_READY '+json.dumps(ready),flush=True)
if mode == 'blocked_stdin':
    threading.Event().wait()
assert sys.stdin.readline() == 'SAM_STOP quit\n'
if mode == 'noncooperative':
    threading.Event().wait()
if mode == 'delayed':
    ready=threading.Event()
    timer=threading.Timer(0.1,ready.set)
    timer.start(); ready.wait(); timer.join()
if mode in ('cooperative','delayed','malformed','unrelated'):
    report={'instance_id':instance,'state':'completed','pending':0,'failures':0}
    if mode=='malformed': report['pending']=True
    if mode=='unrelated': report['instance_id']='other-owner'
    print('SAM_CLEANUP '+json.dumps(report),flush=True)
    sys.exit(0)
async def dispatch(args):
    if mode == 'normal': return 0
    if mode == 'broken': sys.stdout.close()
    raise cli._RuntimeCleanupUnresolved(SimpleNamespace(cleanup_status=ShutdownOutcome(
        'synthetic-owner',CleanupState.PENDING_QUARANTINED,('tts',))))
cli._dispatch=dispatch
sys.exit(asyncio.run(cli._dispatch_with_cleanup_boundary(SimpleNamespace(runtime_instance_id=instance))))
"""


@pytest.mark.parametrize(
    "mode",
    [
        "normal",
        "cooperative",
        "delayed",
        "pending",
        "broken",
        "malformed",
        "unrelated",
        "noncooperative",
        "blocked_stdin",
    ],
)
def test_real_windows_process_boundary(tmp_path, mode):
    async def run():
        loop = asyncio.get_running_loop()
        errors = []
        previous_handler = loop.get_exception_handler()
        loop.set_exception_handler(
            lambda _loop, context: errors.append(type(context.get("exception")).__name__)
        )
        instance = "c4-owned-" + mode
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-u",
            "-c",
            CHILD,
            mode,
            instance,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
            start_new_session=os.name != "nt",
        )
        managed = SubprocessManagedProcess(process, instance_id=instance)
        try:
            ready = await managed.wait_ready(5)
            assert ready.instance_id == instance
            if mode == "blocked_stdin":
                process.stdin.write(bytes(131072))  # Bounded, owned pipe backpressure.
            began = time.perf_counter()
            forced = await asyncio.wait_for(managed.stop(0.25), 3)
            elapsed = time.perf_counter() - began
            assert process.returncode is not None
            assert bool(forced) == (mode in {"noncooperative", "blocked_stdin"})
            assert forced.resources_released
            if mode == "pending":
                assert process.returncode == 3
                assert managed.cleanup_report["state"] == "pending_quarantined"
            elif mode in {"cooperative", "delayed"}:
                assert process.returncode == 0
                assert managed.cleanup_report["state"] == "completed"
            else:
                assert managed.cleanup_report is None  # Unknown is not confirmed cleanup.
            if mode == "broken":
                assert process.returncode == 3
            assert elapsed < 3  # Test watchdog, not a new production stop budget.
            stderr = await asyncio.wait_for(process.stderr.read(4096), 1)
            assert not stderr
            record = dict(
                mode=mode,
                pid=process.pid,
                returncode=process.returncode,
                forced=bool(forced),
                requested_budget_ms=250,
                cleanup_state=forced.state.value,
                native_exited=forced.native_exited,
                pipes_closed=forced.pipes_closed,
                resources_released=forced.resources_released,
                stdin_interrupted=forced.stdin_interrupted,
                loop_errors=errors,
                remaining_owned_pids=[] if process.returncode is not None else [process.pid],
                stop_ms=round(elapsed * 1000, 3),
                report=managed.cleanup_report,
                reaped=True,
                stderr_bytes=len(stderr),
            )
            folder = Path(os.environ.get("SAM_C4_EVIDENCE", str(tmp_path)))
            await asyncio.to_thread(save_record, folder, mode, record)
        finally:
            if process.returncode is None:
                process.kill()  # Only the exact child this test created.
            await asyncio.wait_for(process.wait(), 3)
            await managed._finish_drain()
            if managed._stop_operation is not None:
                done, _ = await asyncio.wait((managed._stop_operation.owner,), timeout=1)
                assert managed._stop_operation.owner in done
            loop.set_exception_handler(previous_handler)
            assert not errors

    asyncio.run(run())


@pytest.mark.parametrize(
    ("state", "pending", "failures"),
    [
        ("completed", 1, 0),
        ("completed", 0, 1),
        ("pending_quarantined", 0, 0),
        ("pending_quarantined", 1, 1),
        ("failed", 1, 0),
    ],
)
def test_contradictory_report_cannot_claim_completed_cleanup(state, pending, failures):
    managed = SubprocessManagedProcess(SimpleNamespace(), instance_id="owned")
    report = dict(instance_id="owned", state=state, pending=pending, failures=failures)
    assert not managed._accept_cleanup_report(b"SAM_CLEANUP " + json.dumps(report).encode())


def test_stop_budget_gap_is_reproduced_without_abandoning_process():
    """Normative C5 acceptance: deadline return retains stalled drain ownership."""

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        class Input:
            def write(self, _data):
                pass

            async def drain(self):
                entered.set()
                await release.wait()

            def close(self):
                pass

            async def wait_closed(self):
                pass

        class Process:
            returncode = None
            stdin = Input()
            stderr = None

            async def wait(self):
                self.returncode = 0
                return 0

        managed = SubprocessManagedProcess(Process())
        task = asyncio.create_task(managed.stop(0.005))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            done, _ = await asyncio.wait((task,), timeout=0.03)
            assert task in done
            result = task.result()
            assert result.state == CleanupState.PENDING_QUARANTINED
            assert not result.resources_released
        finally:
            release.set()
            await asyncio.wait_for(task, 1)
            await asyncio.wait_for(managed._stop_operation.owner, 1)
            assert managed.stop_status.resources_released

    asyncio.run(run())


def test_forced_reap_budget_gap_is_reproduced_with_owned_fake(monkeypatch):
    """Normative C5 acceptance: kill is not reap, and reap cannot block the caller."""

    async def run():
        killed, release = asyncio.Event(), asyncio.Event()

        class Input:
            def write(self, _data):
                pass

            async def drain(self):
                pass

            def close(self):
                pass

            async def wait_closed(self):
                pass

        class Process:
            returncode = None
            stdin = Input()
            stderr = None

            async def wait(self):
                await release.wait()
                self.returncode = 1
                return 1

        managed = SubprocessManagedProcess(Process())
        monkeypatch.setattr(managed, "_signal", lambda _signal: killed.set())
        task = asyncio.create_task(managed.stop(0.005))
        try:
            await asyncio.wait_for(killed.wait(), 1)
            done, _ = await asyncio.wait((task,), timeout=0.03)
            assert task in done
            result = task.result()
            assert result.state == CleanupState.PENDING_QUARANTINED
            assert managed.stop_status.forced and not result.native_exited
            assert not result.resources_released
        finally:
            release.set()
            await asyncio.wait_for(task, 1)
            await asyncio.wait_for(managed._stop_operation.owner, 1)
            assert managed.stop_status.resources_released

    asyncio.run(run())


def save_record(folder, mode, record):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (mode + ".json")).write_text(json.dumps(record, indent=2) + "\n")
