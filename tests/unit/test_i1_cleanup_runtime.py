"""Fake-only runtime shutdown and explicit process-boundary ownership tests."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from sam_ambient import cli
from sam_ambient.core.cleanup import CleanupOutcome, CleanupState, ShutdownOutcome
from sam_ambient.core.turns import CancellationToken
from sam_ambient.supervisor.process import SubprocessManagedProcess
from tests.integration.test_incremental_delivery import Tts, runtime_for
from tests.unit.test_i1_bounded_shutdown import FakeProcess, adapter_for, settle, started


def test_tts_failure_does_not_skip_independent_closes(tmp_path, monkeypatch):
    async def run():
        runtime, tts, _, _ = runtime_for(tmp_path)
        observed = []

        async def failure():
            observed.append("tts")
            raise RuntimeError("fake cleanup failure")

        monkeypatch.setattr(tts, "aclose", failure)
        for name, component, method in (
            ("bridge", runtime.bridge, "close"),
            ("provider", runtime.provider, "aclose"),
            ("events", runtime.events, "close"),
            ("browser", runtime.owned_browser, "close"),
        ):
            original = getattr(component, method)

            async def close(original=original, name=name):
                observed.append(name)
                await original()

            monkeypatch.setattr(component, method, close)
        result = await runtime.close()
        assert result.state == CleanupState.FAILED
        assert result.failed_components == ("tts",)
        assert not result.requires_live_loop
        assert set(observed) == {"tts", "bridge", "provider", "events", "browser"}
        assert (await runtime.close()).operation_id == result.operation_id
        assert len(observed) == 5  # No retries or competing finalizers.

    asyncio.run(run())


def test_cancelled_close_waiter_cannot_cancel_runtime_owner(tmp_path):
    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        class SlowTts(Tts):
            close_calls = 0

            async def aclose(self):
                self.close_calls += 1
                entered.set()
                await release.wait()

        tts = SlowTts()
        runtime, _, _, _ = runtime_for(tmp_path, tts=tts)
        first = asyncio.create_task(runtime.close())
        try:
            await asyncio.wait_for(entered.wait(), 1)
            first.cancel()
            assert isinstance((await settle(first))[0], asyncio.CancelledError)
            pending = await runtime.close(wait_budget_s=0.005)
            assert pending.state == CleanupState.PENDING_QUARANTINED
            assert "tts" in pending.pending_components
            assert not runtime._shutdown_task.cancelled()
            release.set()
            completed = await runtime.close()
            assert completed.state == CleanupState.COMPLETED
            assert completed.operation_id == pending.operation_id
            assert tts.close_calls == 1
        finally:
            release.set()
            await runtime.close()

    asyncio.run(run())


def test_owner_action_cancellation_is_not_delayed_by_response_grace(tmp_path, monkeypatch):
    async def run():
        from tests.unit.test_i1_bounded_shutdown import checkpoint

        runtime, _, _, _ = runtime_for(tmp_path)
        entered, cancelled, release, owner_closed = (asyncio.Event() for _ in range(4))

        async def stubborn_response():
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancelled.set()
                await release.wait()

        async def close_actions():
            owner_closed.set()

        monkeypatch.setattr(runtime.owner_actions, "close", close_actions)
        response = asyncio.create_task(stubborn_response())
        runtime._tasks.add(response)
        await entered.wait()
        closing = asyncio.create_task(runtime.close())
        try:
            await asyncio.wait_for(cancelled.wait(), 1)
            await checkpoint()
            assert owner_closed.is_set(), "manual action cancellation must precede response grace"
        finally:
            release.set()
            await settle(response, closing)
            await runtime.close()

    asyncio.run(run())


def test_runtime_retains_real_adapter_fake_pipe_after_native_exit(tmp_path, monkeypatch):
    async def run():
        process = FakeProcess()
        tts, _ = adapter_for(monkeypatch, [process])
        runtime, _, _, _ = runtime_for(tmp_path, tts=tts)
        synthesis = await started(tts, process, CancellationToken("runtime-pipe"))
        try:
            result = await runtime.close()
            assert result.state == CleanupState.PENDING_QUARANTINED
            assert result.pending_components == ("tts",)
            assert result.tts.native_exited and not result.tts.pipe_closed
            assert tts._operation is not None
            assert not process.pipe_closed.cancelled()
            process.finish_pipe()
            await tts.aclose(wait_budget_s=0.5)
            result = await runtime.close()
            assert result.state == CleanupState.COMPLETED
            assert result.tts.tasks_completed and result.tts.resources_released
        finally:
            process.release()
            await tts.aclose(wait_budget_s=0.5)
            await settle(synthesis)
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("pending", [False, True])
def test_cli_boundary_reports_before_loop_destruction(monkeypatch, capsys, pending):
    async def run():
        outcome = ShutdownOutcome(
            "stable-operation",
            CleanupState.PENDING_QUARANTINED if pending else CleanupState.FAILED,
            ("tts",) if pending else (),
            () if pending else ("tts",),
        )
        runtime = SimpleNamespace(cleanup_status=outcome)

        async def dispatch(_args):
            raise cli._RuntimeCleanupUnresolved(runtime)

        class CoreExit(BaseException):
            pass

        def exit_process(code):
            assert code == 3
            assert outcome.requires_live_loop
            # Assert the record is already flushed before the abnormal boundary.
            assert "SAM_CLEANUP " in capsys.readouterr().out
            raise CoreExit()

        monkeypatch.setattr(cli, "_dispatch", dispatch)
        monkeypatch.setattr(cli.os, "_exit", exit_process)
        args = SimpleNamespace(runtime_instance_id="core-instance")
        if pending:
            with pytest.raises(CoreExit):
                await cli._dispatch_with_cleanup_boundary(args)
        else:
            assert await cli._dispatch_with_cleanup_boundary(args) == 3
            assert '"state":"failed"' in capsys.readouterr().out

    asyncio.run(run())


def test_cli_rechecks_late_success_after_external_cleanup(monkeypatch):
    async def dispatch(_args):
        raise cli._RuntimeCleanupUnresolved(
            SimpleNamespace(
                cleanup_status=ShutdownOutcome("stable-operation", CleanupState.COMPLETED)
            )
        )

    def forbidden_exit(_code):
        pytest.fail("late successful cleanup must use ordinary loop exit")

    monkeypatch.setattr(cli, "_dispatch", dispatch)
    monkeypatch.setattr(cli.os, "_exit", forbidden_exit)
    assert (
        asyncio.run(
            cli._dispatch_with_cleanup_boundary(
                SimpleNamespace(runtime_instance_id="core-instance")
            )
        )
        == 0
    )


@pytest.mark.parametrize("invalid", ["instance", "bool", "extra", "oversized", "state"])
def test_supervisor_accepts_only_bounded_correlated_cleanup_records(invalid):
    process = SubprocessManagedProcess(SimpleNamespace(), instance_id="core-instance")
    report = {
        "instance_id": "core-instance",
        "state": "pending_quarantined",
        "pending": 1,
        "failures": 0,
    }
    valid = b"SAM_CLEANUP " + json.dumps(report).encode()
    assert process._accept_cleanup_report(valid)
    assert process.cleanup_report == report
    bad = dict(report)
    if invalid == "instance":
        bad["instance_id"] = "old-instance"
    elif invalid == "bool":
        bad["pending"] = True
    elif invalid == "extra":
        bad["untrusted"] = "data"
    elif invalid == "state":
        bad["state"] = []
    else:
        bad["pending"] = 17
    assert not process._accept_cleanup_report(b"SAM_CLEANUP " + json.dumps(bad).encode())
    assert process.cleanup_report == report


@pytest.mark.parametrize("error_type", [BrokenPipeError, ValueError])
def test_broken_report_channel_cannot_trigger_unsafe_runner_teardown(monkeypatch, error_type):
    async def dispatch(_args):
        raise cli._RuntimeCleanupUnresolved(
            SimpleNamespace(
                cleanup_status=ShutdownOutcome("owned", CleanupState.PENDING_QUARANTINED, ("tts",))
            )
        )

    def broken(*_args, **_kwargs):
        raise error_type("fake closed supervisor channel")

    class BoundaryExit(BaseException):
        pass

    def exit_process(code):
        assert code == 3
        raise BoundaryExit()

    monkeypatch.setattr(cli, "_dispatch", dispatch)
    monkeypatch.setattr(cli, "print", broken, raising=False)
    monkeypatch.setattr(cli, "diagnostic", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stderr=SimpleNamespace(flush=broken)))
    monkeypatch.setattr(cli.os, "_exit", exit_process)
    with pytest.raises(BoundaryExit):
        asyncio.run(
            cli._dispatch_with_cleanup_boundary(SimpleNamespace(runtime_instance_id="core"))
        )


def test_supervisor_drains_final_cleanup_record_before_discarding_stdout():
    async def run():
        stdout = asyncio.StreamReader()
        stdout.feed_data(
            b'SAM_CLEANUP {"instance_id":"core","state":"pending_quarantined",'
            b'"pending":1,"failures":0}\n'
        )
        stdout.feed_eof()

        async def exited():
            return 3

        managed = SubprocessManagedProcess(
            SimpleNamespace(stdout=stdout, stderr=None, stdin=None, returncode=3, wait=exited),
            instance_id="core",
        )
        managed._drain_task = asyncio.create_task(managed._drain_stdout())
        assert not await managed.stop(0.1)  # Process exited, not proof of resource cleanup.
        assert managed.cleanup_report["state"] == "pending_quarantined"
        assert managed.cleanup_report["pending"] == 1
        assert managed._drain_task is None

    asyncio.run(run())


def test_core_boundary_does_not_enter_unbounded_runner_cleanup():
    # A tiny fake-only Python child, not Sam startup or a native speech helper.
    # If normal runner cancellation were used, this stubborn owner would prevent
    # exit and the parent's short watchdog would fail the test.
    code = """
import asyncio
from types import SimpleNamespace
from sam_ambient import cli
from sam_ambient.core.cleanup import CleanupState, ShutdownOutcome
async def dispatch(args):
    async def stubborn():
        while True:
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                pass
    owner = asyncio.create_task(stubborn())
    await asyncio.sleep(0)
    runtime = SimpleNamespace(cleanup_status=ShutdownOutcome(
        "owned", CleanupState.PENDING_QUARANTINED, ("tts",)))
    runtime.owner = owner
    raise cli._RuntimeCleanupUnresolved(runtime)
cli._dispatch = dispatch
asyncio.run(cli._dispatch_with_cleanup_boundary(SimpleNamespace(runtime_instance_id="core")))
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    result = subprocess.run(
        (sys.executable, "-c", code),
        env=env,
        capture_output=True,
        timeout=5,
        check=False,
        creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
    )
    assert result.returncode == 3
    assert len(result.stdout) < 1024 and not result.stderr
    report = json.loads(result.stdout.removeprefix(b"SAM_CLEANUP "))
    assert report["pending"] == 1 and report["state"] == "pending_quarantined"


def test_fake_doctor_cannot_discard_quarantined_speech_owner(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from sam_ambient.configuration import SamSettings

    outcome = CleanupOutcome(
        "diagnostic-tts", CleanupState.PENDING_QUARANTINED, True, False, False, False
    )
    tts = SimpleNamespace(
        probe=AsyncMock(side_effect=RuntimeError("fake synthesis failure")),
        aclose=AsyncMock(return_value=outcome),
        cleanup_status=outcome,
    )
    provider = SimpleNamespace(
        id="fake",
        health=AsyncMock(return_value=SimpleNamespace(available=True, version="fake")),
        list_models=AsyncMock(return_value=[]),
        aclose=AsyncMock(),
    )
    monkeypatch.setattr(cli, "discover_provider", AsyncMock(return_value=(provider, None, None)))
    monkeypatch.setattr(cli, "SystemTextToSpeech", lambda: tts)
    monkeypatch.setattr(cli, "query_audio_devices", lambda: ([], []))
    # A cold Windows platform cache may shell out; this diagnostic fixture is fake-only.
    for field, value in {
        "system": "Windows",
        "release": "synthetic",
        "machine": "AMD64",
        "python_version": "3.12.11",
    }.items():
        monkeypatch.setattr(cli.platform, field, lambda value=value: value)
    monkeypatch.setattr(cli.platform, "_uname_cache", None)

    class OfflineGuard(BaseException):
        pass

    async def no_network(*_args, **_kwargs):
        raise OfflineGuard("unresolved cleanup must propagate before further diagnostic work")

    monkeypatch.setattr(asyncio, "open_connection", no_network)
    args = cli.build_parser().parse_args(["doctor", "--root", str(tmp_path)])
    args._sam_settings = SamSettings()
    with pytest.raises(cli._RuntimeCleanupUnresolved) as stopped:
        asyncio.run(cli.run_doctor(args))
    assert stopped.value.outcome.pending_components == ("tts",)
    assert stopped.value.outcome.tts.operation_id == "diagnostic-tts"
    provider.aclose.assert_awaited_once()
