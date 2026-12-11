"""Ordering, late spawn and bounded-drain cases without native speech."""

import asyncio
import io

import pytest

from sam_ambient.adapters.tts import system
from sam_ambient.adapters.tts._operation import _discard
from sam_ambient.adapters.tts.system import SystemTextToSpeech, TextToSpeechError
from sam_ambient.core.cleanup import CleanupState
from sam_ambient.core.turns import CancellationToken, OperationCancelled
from tests.unit.test_i1_bounded_shutdown import (
    SELECTION,
    FakeProcess,
    adapter_for,
    checkpoint,
    pcm_wave,
    settle,
    started,
)


def test_normal_adapter_completion_preserves_pcm_and_resource_evidence(monkeypatch):
    async def run():
        process = FakeProcess()
        adapter, _ = adapter_for(monkeypatch, [process])
        task = await started(adapter, process, CancellationToken("successful"))
        process.finish_pipe()
        process.stdout.feed_data(pcm_wave())
        process.stdout.feed_eof()
        process.stderr.feed_eof()
        process.returncode = 0
        process.reaped.set()
        assert await asyncio.wait_for(task, 1) == pcm_wave()
        result = await adapter.aclose()
        assert result.state == CleanupState.COMPLETED
        assert result.native_exited and result.pipe_closed
        assert result.tasks_completed and result.resources_released
        assert process.kills == 0

    asyncio.run(run())


def test_late_spawn_is_owned_and_retired_after_caller_revocation(monkeypatch):
    async def run():
        entered, permit_spawn = asyncio.Event(), asyncio.Event()
        process = FakeProcess()
        process.pid = 1234  # Synthetic identity; no OS lookup or kill.

        async def spawn(*_args, **_kwargs):
            entered.set()
            await permit_spawn.wait()
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
        adapter = SystemTextToSpeech(("fake",), cleanup_wait_s=0.005)
        task = asyncio.create_task(
            adapter._synthesize_wave("text", CancellationToken("late-spawn"), selection=SELECTION)
        )
        try:
            await asyncio.wait_for(entered.wait(), 1)
            outcome = await adapter.aclose()
            assert outcome.state == CleanupState.PENDING_QUARANTINED
            assert outcome.native_exited is None
            permit_spawn.set()
            await asyncio.wait_for(process.kill_requested.wait(), 1)
            assert adapter.owned_process_ids == (1234,)
            process.finish_pipe()
            outcome = await adapter.aclose(wait_budget_s=0.5)
            assert outcome.state == CleanupState.COMPLETED
            assert not adapter.owned_process_ids
            assert process.kills == 1
        finally:
            permit_spawn.set()
            process.release()
            await adapter.aclose(wait_budget_s=0.5)
            await settle(task)

    asyncio.run(run())


@pytest.mark.parametrize("order", ["cancel_first", "finish_first"])
def test_completion_adjacent_to_cancellation_never_returns_stale_pcm(monkeypatch, order):
    async def run():
        process = FakeProcess()
        adapter, _ = adapter_for(monkeypatch, [process])
        token = CancellationToken("boundary")
        task = await started(adapter, process, token)
        if order == "cancel_first":
            token.cancel()
        process.finish_pipe()
        process.stdout.feed_data(pcm_wave())
        process.stdout.feed_eof()
        process.stderr.feed_eof()
        process.returncode = 0
        process.reaped.set()
        if order == "finish_first":
            token.cancel()
        try:
            done, _ = await asyncio.wait([task], timeout=1)
            assert task in done
            with pytest.raises(OperationCancelled):
                await task
            await checkpoint()
            assert adapter.cleanup_status.state == CleanupState.COMPLETED
            assert not process.pipe_closed.cancelled()
        finally:
            process.release()
            await adapter.aclose(wait_budget_s=0.5)
            await settle(task)

    asyncio.run(run())


def test_cleanup_discard_is_memory_and_work_bounded():
    async def run():
        class Reader:
            def __init__(self):
                self.reads = 0
                self.requested = []

            async def read(self, count):
                self.reads += 1
                self.requested.append(count)
                return bytes(count)

        reader = Reader()
        with pytest.raises(RuntimeError, match="drain limit"):
            await _discard(reader)
        assert max(reader.requested) <= 65536
        assert reader.reads == 513  # 32 MiB plus one overflow byte; no retries.

    asyncio.run(run())


def test_file_growth_cannot_bypass_pcm_read_bound(monkeypatch):
    monkeypatch.setattr(system, "_MAX_WAVE_BYTES", 16)

    class Path:
        def open(self, mode):
            assert mode == "rb"
            return io.BytesIO(bytes(100))

    with pytest.raises(TextToSpeechError, match="bounded limit"):
        system._read_wave_file(Path())


def test_temporary_file_has_one_finalizer_after_admission(tmp_path, monkeypatch):
    async def run():
        process = FakeProcess()
        adapter, _ = adapter_for(monkeypatch, [process])
        path = tmp_path / "owned.wav"
        path.write_bytes(pcm_wave())
        calls = []
        path_type = type(path)
        unlink = path_type.unlink

        def remove(self, *args, **kwargs):
            if self == path:
                calls.append(self)
            return unlink(self, *args, **kwargs)

        monkeypatch.setattr(path_type, "unlink", remove)
        token = CancellationToken("file-owner")
        task = asyncio.create_task(
            adapter._request(adapter.command, b"input", path, token, timeout_s=1, maximum=1024)
        )
        try:
            await asyncio.wait_for(process.pipe_waiting.wait(), 1)
            token.cancel()
            await asyncio.wait_for(process.wait_returned.wait(), 1)
            assert path.exists()  # Retain until pipe owner actually completes.
            process.finish_pipe()
            await settle(task)
            assert (await adapter.aclose(wait_budget_s=0.5)).state == CleanupState.COMPLETED
            assert not path.exists()
            assert len(calls) == 1
        finally:
            process.release()
            await adapter.aclose(wait_budget_s=0.5)
            await settle(task)

    asyncio.run(run())


def test_cancelled_caller_uses_one_cleanup_budget(monkeypatch):
    async def run():
        process = FakeProcess()
        adapter, _ = adapter_for(monkeypatch, [process])
        token = CancellationToken("one-budget")
        task = await started(adapter, process, token)
        operation = adapter._operation
        original = operation.wait
        waits = []

        async def wait(budget):
            waits.append(budget)
            await original(budget)

        monkeypatch.setattr(operation, "wait", wait)
        try:
            token.cancel("one-budget-stop")
            await settle(task)
            assert waits == [adapter.cleanup_wait_s]
            assert adapter.cleanup_status.state == CleanupState.PENDING_QUARANTINED
            assert not process.pipe_closed.cancelled()
        finally:
            process.release()
            await adapter.aclose(wait_budget_s=0.5)
            await settle(task)

    asyncio.run(run())
