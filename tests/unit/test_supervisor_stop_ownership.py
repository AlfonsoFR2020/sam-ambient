"""Controlled stop phases; no OS signal, audio, browser or provider."""

import asyncio
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from sam_ambient.core.cleanup import CleanupState, ShutdownOutcome
from sam_ambient.supervisor import cli
from sam_ambient.supervisor.process import SubprocessManagedProcess
from tests.unit.test_supervisor import Supervisor, SupervisorStore, spec


class Process:
    pid = 123  # Never used for an OS operation in this module.
    stdout = stderr = None

    def __init__(self, *, drain=True, pipe=True, exits=True, fail=False):
        self.returncode = None
        self.entered = asyncio.Event()
        self.drain_gate, self.exit_gate = asyncio.Event(), asyncio.Event()
        self.closed = asyncio.get_running_loop().create_future()
        self.stdin = self
        self.exits, self.fail = exits, fail
        self.writes = self.closes = self.kills = 0
        if drain:
            self.drain_gate.set()
        if pipe:
            self.closed.set_result(None)

    def write(self, _data):
        self.writes += 1
        if self.fail:
            raise BrokenPipeError()

    async def drain(self):
        await self.drain_gate.wait()

    def close(self):
        self.closes += 1

    async def wait_closed(self):
        await self.closed

    async def wait(self):
        self.entered.set()
        if self.fail:
            raise RuntimeError("native wait failed")
        await self.exit_gate.wait()
        return self.returncode

    def finish(self):
        self.returncode = 0
        self.exit_gate.set()

    def release(self):
        self.drain_gate.set()
        if not self.closed.done():
            self.closed.set_result(None)
        self.finish()


def managed_for(monkeypatch, process):
    managed = SubprocessManagedProcess(process, instance_id="owned-instance")

    def kill(_signal):
        process.kills += 1
        if process.exits:
            process.finish()

    monkeypatch.setattr(managed, "_signal", kill)
    return managed


@pytest.mark.parametrize("phase", ["stdin", "pipe", "native", "failure"])
def test_quarantine_and_late_completion_preserve_single_owner(monkeypatch, phase):
    async def run():
        process = Process(
            drain=phase != "stdin",
            pipe=phase != "pipe",
            exits=phase != "native",
            fail=phase == "failure",
        )
        managed = managed_for(monkeypatch, process)
        try:
            first = await managed.stop(0.04)
            owner = managed._stop_operation.owner
            second = await managed.stop(10)  # Never creates ten more seconds.
            assert first.operation_id == second.operation_id
            assert first.deadline == second.deadline
            assert not second.resources_released
            assert second.state == (
                CleanupState.FAILED if phase == "failure" else CleanupState.PENDING_QUARANTINED
            )
            assert process.writes == 1 and process.closes == 1
            assert process.kills <= 1
            assert not process.closed.cancelled()
            assert managed._stop_operation.owner is owner
        finally:
            process.release()
            await asyncio.wait_for(managed._stop_operation.owner, 1)
        if phase == "failure":
            assert managed.stop_status.state == CleanupState.FAILED
            assert not managed.stop_status.resources_released
        else:
            assert managed.stop_status.resources_released

    asyncio.run(run())


def test_cancel_one_of_two_waiters_does_not_cancel_transport(monkeypatch):
    async def run():
        process = Process(pipe=False)
        managed = managed_for(monkeypatch, process)
        first = asyncio.create_task(managed.stop(0.5))
        await process.entered.wait()
        second = asyncio.create_task(managed.stop(0.5))
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        process.finish()
        process.closed.set_result(None)
        outcome = await second
        assert outcome.resources_released
        assert not process.closed.cancelled()
        assert process.writes == process.closes == 1
        assert managed._stop_operation.owner.done()

    asyncio.run(run())


def test_already_exited_process_is_observed_without_termination(monkeypatch):
    async def run():
        process = Process()
        process.finish()
        managed = managed_for(monkeypatch, process)
        outcome = await managed.stop(0.2)
        assert outcome.resources_released and outcome.native_exited
        assert outcome.instance_id == "owned-instance"
        assert process.kills == process.writes == 0
        assert (await managed.stop(0.2)).operation_id == outcome.operation_id

    asyncio.run(run())


def test_shutdown_attempts_other_components_and_retains_quarantine(tmp_path, monkeypatch):
    async def run():
        slow, fast = Process(exits=False), Process()
        a, b = managed_for(monkeypatch, slow), managed_for(monkeypatch, fast)
        first_spec = spec(tmp_path)
        second_spec = spec(tmp_path, critical=False)
        supervisor = Supervisor((first_spec, second_spec), None, SupervisorStore(tmp_path / "s.db"))
        supervisor._processes = {first_spec.component_id: a, second_spec.component_id: b}
        try:
            result = await supervisor.shutdown()
            assert result.requires_live_loop
            assert slow.writes == fast.writes == 1
            assert supervisor._processes[first_spec.component_id] is a
            with pytest.raises(RuntimeError, match="shutting down"):
                await supervisor.restart_component(first_spec.component_id)
            assert slow.writes == 1
            assert supervisor.cleanup_status.operation_id == result.operation_id
        finally:
            slow.release()
            fast.release()
            await asyncio.gather(a._stop_operation.owner, b._stop_operation.owner)
            await supervisor._shutdown_task
        # A helper's stale snapshot is refreshed from the retained process owner.
        assert not supervisor.cleanup_status.requires_live_loop

    asyncio.run(run())


def test_supervisor_exit_boundary_never_destroys_pending_owner(monkeypatch):
    async def run(_args):
        raise cli.SupervisorCleanupUnresolved(
            SimpleNamespace(
                application_instance_id="owned-supervisor",
                cleanup_status=ShutdownOutcome("stop", CleanupState.PENDING_QUARANTINED, ("core",)),
            )
        )

    class Exit(BaseException):
        pass

    def exit_process(code):
        assert code == 3
        raise Exit()

    monkeypatch.setattr(cli, "run", run)
    monkeypatch.setattr(cli.os, "_exit", exit_process)
    with pytest.raises(Exit):
        asyncio.run(cli._run_with_stop_boundary(SimpleNamespace()))


def test_reported_child_quarantine_blocks_restart_after_core_is_reaped(tmp_path, monkeypatch):
    async def run():
        process = Process()
        process.finish()
        managed = managed_for(monkeypatch, process)
        managed.cleanup_report = dict(
            instance_id="owned-instance", state="pending_quarantined", pending=1, failures=0
        )
        component = spec(tmp_path)
        supervisor = Supervisor((component,), None, SupervisorStore(tmp_path / "s.db"))
        supervisor._processes[component.component_id] = managed
        with pytest.raises(RuntimeError, match="quarantined"):
            await supervisor.restart_component(component.component_id)
        assert managed.stop_status.resources_released
        result = await supervisor.shutdown()
        assert result.state == CleanupState.FAILED
        assert not result.requires_live_loop  # Own process gone, descendant evidence unresolved.
        assert component.component_id in supervisor._processes
        assert process.kills == 0

    asyncio.run(run())


def test_broken_stdin_is_observed_closed_not_falsely_delivered(monkeypatch):
    async def run():
        process = Process(pipe=False)
        process.closed.set_exception(BrokenPipeError())

        def broken(_data):
            raise BrokenPipeError()

        monkeypatch.setattr(process, "write", broken)
        managed = managed_for(monkeypatch, process)
        result = await managed.stop(0.08)
        assert result.stdin_interrupted and result.pipes_closed
        await asyncio.wait_for(managed._stop_operation.owner, 1)
        result = managed.stop_status
        assert result.resources_released and result.pipes_closed
        assert result.stdin_interrupted and result.forced
        assert not process.closed.cancelled()

    asyncio.run(run())


@pytest.mark.parametrize("closed_channel", [False, True])
def test_actual_supervisor_loop_exit_reports_unresolved_without_hanging(closed_channel):
    code = """
import asyncio, sys
from types import SimpleNamespace
from sam_ambient.supervisor import cli
from sam_ambient.core.cleanup import CleanupState, ShutdownOutcome
async def run(args):
    async def pending():
        while True:
            try: await asyncio.Future()
            except asyncio.CancelledError: pass
    owner=asyncio.create_task(pending())
    await asyncio.sleep(0)
    if sys.argv[1]=='closed': sys.stderr.close()
    supervisor=SimpleNamespace(application_instance_id='test-supervisor',owner=owner,
        cleanup_status=ShutdownOutcome('owned',CleanupState.PENDING_QUARANTINED,('core',)))
    raise cli.SupervisorCleanupUnresolved(supervisor)
cli.run=run
asyncio.run(cli._run_with_stop_boundary(SimpleNamespace()))
"""
    result = subprocess.run(
        (sys.executable, "-u", "-c", code, "closed" if closed_channel else "open"),
        capture_output=True,
        timeout=5,
        check=False,
        env=dict(os.environ),
        creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
    )
    assert result.returncode == 3
    assert not result.stdout
    if closed_channel:
        assert not result.stderr
    else:
        assert b"SAM_SUPERVISOR_CLEANUP " in result.stderr
        assert b'"instance_id":"test-supervisor"' in result.stderr
        assert b'"pending":1' in result.stderr


def test_cancelled_supervisor_waiter_does_not_replace_shutdown_owner(tmp_path, monkeypatch):
    async def run():
        process = Process(exits=False)
        managed = managed_for(monkeypatch, process)
        component = spec(tmp_path)
        supervisor = Supervisor((component,), None, SupervisorStore(tmp_path / "s.db"))
        supervisor._processes[component.component_id] = managed
        first = asyncio.create_task(supervisor.shutdown())
        await process.entered.wait()
        owner = supervisor._shutdown_task
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        process.release()
        await supervisor.shutdown()
        await asyncio.wait_for(owner, 1)
        assert supervisor.cleanup_status.state == CleanupState.COMPLETED
        assert supervisor._shutdown_task is owner
        assert process.writes == process.closes == 1

    asyncio.run(run())


@pytest.mark.parametrize("late", [False, True])
def test_exit_on_either_side_of_original_deadline_keeps_observed_truth(monkeypatch, late):
    async def run():
        process = Process(exits=False)
        managed = managed_for(monkeypatch, process)
        caller = asyncio.create_task(managed.stop(0.25))
        await process.entered.wait()
        operation = managed._stop_operation
        original_deadline = operation.deadline
        handle = asyncio.get_running_loop().call_at(
            original_deadline + (0.02 if late else -0.08), process.release
        )
        try:
            result = await asyncio.wait_for(caller, 1)
            assert result.deadline == original_deadline
            if late:
                assert not result.resources_released
                assert result.state == CleanupState.PENDING_QUARANTINED
            else:
                assert result.resources_released and result.native_exited
            await asyncio.wait_for(operation.owner, 1)
            assert managed.stop_status.resources_released
            assert (await managed.stop(10)).deadline == original_deadline
        finally:
            handle.cancel()
            process.release()
            await asyncio.wait_for(operation.owner, 1)

    asyncio.run(run())


def test_shutdown_revocation_rejects_late_restart_before_admission(tmp_path, monkeypatch):
    async def run():
        process = Process()
        process.finish()
        managed = managed_for(monkeypatch, process)
        component = spec(tmp_path)
        supervisor = Supervisor((component,), None, SupervisorStore(tmp_path / "s.db"))
        supervisor._processes[component.component_id] = managed
        supervisor._shutdown.set()
        with pytest.raises(RuntimeError, match="shutting down"):
            await supervisor.restart_component(component.component_id)
        assert managed._stop_operation is None

    asyncio.run(run())


def test_exited_before_readiness_drains_owned_stdout(monkeypatch):
    async def run():
        process = Process()
        process.stdout = asyncio.StreamReader()
        process.stdout.feed_data(
            b'SAM_CLEANUP {"instance_id":"owned-instance",'
            b'"state":"completed","pending":0,"failures":0}\n'
        )
        process.stdout.feed_eof()
        process.finish()
        managed = managed_for(monkeypatch, process)
        result = await managed.stop(0.2)
        assert result.resources_released and result.pipes_closed
        assert managed.cleanup_report["state"] == "completed"
        assert process.kills == 0

    asyncio.run(run())


def test_stop_during_readiness_never_competes_for_stdout(monkeypatch):
    async def run():
        process = Process()
        process.stdout = asyncio.StreamReader()
        managed = managed_for(monkeypatch, process)

        def kill(_signal):
            process.kills += 1
            process.release()
            process.stdout.feed_eof()

        monkeypatch.setattr(managed, "_signal", kill)
        release_caller = asyncio.Event()
        readiness_done = asyncio.Event()

        async def readiness_caller():
            with pytest.raises(RuntimeError, match="before readiness"):
                await managed.wait_ready(1)
            readiness_done.set()
            await release_caller.wait()  # Not part of stdout ownership.

        reader = asyncio.create_task(readiness_caller())
        barrier = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_soon(barrier.set_result, None)
        await barrier
        assert managed._ready_reader is not None and not managed._ready_reader.done()
        try:
            result = await managed.stop(0.2)
            assert readiness_done.is_set() and not reader.done()
            assert result.resources_released and result.pipes_closed
            assert process.kills == 1
        finally:
            release_caller.set()
            await reader

    asyncio.run(run())
