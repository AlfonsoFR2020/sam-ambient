"""Device-free I1 retirement audit; every process and pipe here is a fake.

The pipe's completion future belongs to the fake transport, not its waiters.
Event barriers establish ordering. Short watchdogs observe liveness only; every
scenario releases its fake resources before asserting or leaving the event loop.
"""

import asyncio
import io
import wave

import pytest

from sam_ambient.adapters.tts.system import SystemTextToSpeech, TextToSpeechError
from sam_ambient.core.cleanup import CleanupState
from sam_ambient.core.turns import CancellationToken, OperationCancelled
from sam_ambient.core.voice.speech import SpeechVoice, VoiceSelection

SELECTION = VoiceSelection("en", SpeechVoice("fake", "en"), "offline audit")


@pytest.fixture(autouse=True)
def forbid_native_spawn(monkeypatch):
    async def forbidden(*_args, **_kwargs):
        raise AssertionError("this audit must never launch a native helper")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)


async def checkpoint():
    """One controlled event-loop turn, not a timing-based ordering assumption."""
    ready = asyncio.get_running_loop().create_future()
    asyncio.get_running_loop().call_soon(ready.set_result, None)
    await ready


class FakeProcess:
    def __init__(self, *, reap_on_kill=True, wait_error=False):
        self.pipe_closed = asyncio.get_running_loop().create_future()
        self.pipe_waiting = asyncio.Event()
        self.kill_requested = asyncio.Event()
        self.reaped = asyncio.Event()
        self.wait_returned = asyncio.Event()
        self.wait_entered = asyncio.Event()
        self.stdout = asyncio.StreamReader()
        self.stderr = asyncio.StreamReader()
        self.returncode = None
        self.reap_on_kill = reap_on_kill
        self.wait_error = wait_error
        self.kills = 0
        self.writes = []
        self.stdin = self

    def write(self, data):
        self.writes.append(data)

    async def drain(self):
        pass

    def close(self):
        pass

    async def wait_closed(self):
        self.pipe_waiting.set()
        await self.pipe_closed

    def kill(self):
        self.kills += 1
        self.kill_requested.set()
        if self.reap_on_kill:
            self.finish_process()

    async def wait(self):
        self.wait_entered.set()
        if self.wait_error:
            raise RuntimeError("fake native wait failed; process not reaped")
        await self.reaped.wait()
        self.wait_returned.set()
        return self.returncode

    def finish_process(self):
        if self.returncode is None:
            self.returncode = -1
            self.stdout.feed_eof()
            self.stderr.feed_eof()
            self.reaped.set()

    def finish_pipe(self):
        # A late transport callback cannot successfully complete a cancelled
        # future. The owner must remain able to perform this exact operation.
        self.pipe_closed.set_result(None)

    def release(self):
        self.finish_process()
        if not self.pipe_closed.done():
            self.finish_pipe()


def adapter_for(monkeypatch, processes, *, timeout=60):
    pending = iter(processes)
    spawned = []

    async def spawn(*_args, **_kwargs):
        process = next(pending)
        spawned.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    # Explicit command avoids discovery and installed voice enumeration entirely.
    return SystemTextToSpeech(
        ("never-launch-offline-fake",), timeout_s=timeout, cleanup_wait_s=0.005
    ), spawned


async def started(adapter, process, token):
    task = asyncio.create_task(adapter._synthesize_wave("text", token, selection=SELECTION))
    await asyncio.wait_for(process.pipe_waiting.wait(), 1)
    return task


async def settle(*tasks):
    return await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 1)


@pytest.mark.parametrize("stop", ["cancellation", "synthesis_timeout"])
def test_caller_is_bounded_when_pipe_owner_never_completes(monkeypatch, stop):
    async def run():
        process = FakeProcess()
        adapter, _ = adapter_for(
            monkeypatch, [process], timeout=0.01 if stop == "synthesis_timeout" else 60
        )
        token = CancellationToken("bounded-close")
        task = await started(adapter, process, token)
        try:
            if stop == "cancellation":
                token.cancel()
            await asyncio.wait_for(process.wait_returned.wait(), 1)
            done, _ = await asyncio.wait([task], timeout=0.03)
            returned_without_owner = task in done
            owner_still_intact = not process.pipe_closed.done()
        finally:
            process.release()
            await adapter.aclose(wait_budget_s=0.5)
            await settle(task)
        assert owner_still_intact
        assert returned_without_owner, "caller exceeded the explicitly configured cleanup budget"

    asyncio.run(run())


def test_repeated_cancellation_preserves_transport_completion_authority(monkeypatch):
    async def run():
        process = FakeProcess()
        adapter, _ = adapter_for(monkeypatch, [process])
        token = CancellationToken("double-cancel")
        task = await started(adapter, process, token)
        try:
            token.cancel()
            await asyncio.wait_for(process.wait_returned.wait(), 1)
            await checkpoint()
            task.cancel()  # Runtime shutdown can cancel the already-cancelled task.
            await settle(task)
            try:
                process.finish_pipe()  # Simulate the transport's delayed callback.
            except asyncio.InvalidStateError:
                owner_can_finish = False
            else:
                owner_can_finish = True
        finally:
            process.release()
            await adapter.aclose(wait_budget_s=0.5)
            await settle(task)
        assert owner_can_finish, "teardown waiter cancelled the transport-owned future"

    asyncio.run(run())


@pytest.mark.parametrize("case", ["bounded_wait", "concurrent", "cancelled_waiter", "wait_error"])
def test_shutdown_does_not_claim_retirement_of_unreaped_process(monkeypatch, case):
    async def run():
        process = FakeProcess(reap_on_kill=False, wait_error=case == "wait_error")
        adapter, _ = adapter_for(monkeypatch, [process])
        task = await started(adapter, process, CancellationToken("close-pending"))
        operation = adapter._operation
        first = asyncio.create_task(adapter.aclose(wait_budget_s=0.5))
        second = None
        try:
            await asyncio.wait_for(process.kill_requested.wait(), 1)
            await asyncio.wait_for(process.wait_entered.wait(), 1)
            if case == "cancelled_waiter":
                first.cancel()
                assert isinstance((await settle(first))[0], asyncio.CancelledError)
            second = asyncio.create_task(adapter.aclose(wait_budget_s=0.005))
            outcome = await asyncio.wait_for(second, 1)
            assert outcome.operation_id == operation.operation_id
            assert outcome.state == (
                CleanupState.FAILED if case == "wait_error" else CleanupState.PENDING_QUARANTINED
            )
            assert not outcome.resources_released
            assert not outcome.native_exited
            assert not process.pipe_closed.done()
            assert adapter._operation is operation
            if case != "cancelled_waiter":
                other = await asyncio.wait_for(first, 1)
                assert other.operation_id == outcome.operation_id
                assert other.state == outcome.state
        finally:
            process.release()
            await adapter.aclose(wait_budget_s=0.5)
            await settle(task, first, *([second] if second else []))
        if case == "wait_error":
            assert adapter.cleanup_status.state == CleanupState.FAILED
            assert adapter._operation is operation
        else:
            assert adapter.cleanup_status.state == CleanupState.COMPLETED

    asyncio.run(run())


def test_shutdown_retains_pipe_owner_after_native_exit(monkeypatch):
    async def run():
        process = FakeProcess()
        adapter, _ = adapter_for(monkeypatch, [process])
        token = CancellationToken("native-exited-pipe-pending")
        task = await started(adapter, process, token)
        try:
            token.cancel()
            await asyncio.wait_for(process.wait_returned.wait(), 1)
            result = await adapter.aclose()
            assert process.reaped.is_set()
            assert not process.pipe_closed.done()
            assert not adapter._operation.owner.done()
            assert result.state == CleanupState.PENDING_QUARANTINED
            assert result.native_exited and not result.pipe_closed
            retained = process in adapter._processes and adapter._operation is not None
        finally:
            process.release()
            await adapter.aclose(wait_budget_s=0.5)
            await settle(task)
        assert retained, "aclose clears its only resource ledger before pipe cleanup completes"

    asyncio.run(run())


def pcm_wave():
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(16000)
        target.writeframes(bytes(3 * 640))
    return output.getvalue()


def test_adapter_revocation_fences_already_buffered_frames(monkeypatch):
    async def run():
        adapter, spawned = adapter_for(monkeypatch, [])

        async def synthesized(*_args, **_kwargs):
            return pcm_wave()

        monkeypatch.setattr(adapter, "_synthesize_wave", synthesized)
        token = CancellationToken("buffered-old-generation")
        frames = adapter.synthesize("text", voice="default", language="en", cancellation=token)
        try:
            assert len((await anext(frames)).data) == 640
            await adapter.aclose()
            try:
                await anext(frames)
            except (OperationCancelled, StopAsyncIteration, TextToSpeechError):
                fenced = True
            else:
                fenced = False
        finally:
            await frames.aclose()
        assert not spawned
        assert fenced, "adapter close alone permits further buffered PCM; runtime must fence it"

    asyncio.run(run())


def test_pending_cleanup_prevents_additional_native_admission(monkeypatch):
    async def run():
        processes = [FakeProcess(), FakeProcess()]
        adapter, spawned = adapter_for(monkeypatch, processes)
        tasks = []
        try:
            token = CancellationToken("generation-0")
            tasks.append(await started(adapter, processes[0], token))
            token.cancel()
            await asyncio.wait_for(processes[0].wait_returned.wait(), 1)
            tasks.append(
                asyncio.create_task(
                    adapter._synthesize_wave(
                        "new text", CancellationToken("generation-1"), selection=SELECTION
                    )
                )
            )
            await checkpoint()
            await checkpoint()
            native_admissions = len(spawned)
        finally:
            for process in processes:
                process.release()
            await adapter.aclose(wait_budget_s=0.5)
            results = await settle(*tasks)
            assert isinstance(results[1], TextToSpeechError)
        assert native_admissions == 1, "quarantined operation must consume the sole admission slot"

    asyncio.run(run())


@pytest.mark.parametrize("reap_on_kill", [False, True], ids=["native-pending", "native-reaped"])
def test_observational_deadline_is_not_native_retirement(monkeypatch, reap_on_kill):
    async def run():
        process = FakeProcess(reap_on_kill=reap_on_kill)
        adapter, _ = adapter_for(monkeypatch, [process])
        token = CancellationToken("late-close")
        task = await started(adapter, process, token)
        try:
            token.cancel()
            await asyncio.wait_for(process.kill_requested.wait(), 1)
            done, _ = await asyncio.wait([task], timeout=0.05)
            assert task in done
            with pytest.raises(OperationCancelled):
                await task
            assert adapter.cleanup_status.state == CleanupState.PENDING_QUARANTINED
            assert not process.pipe_closed.done()
            assert process in adapter._processes
            assert process.reaped.is_set() == reap_on_kill
            # Completion immediately after the observational deadline belongs to
            # the transport. Merely giving up waiting did not reap the native job.
            process.finish_pipe()
            process.finish_process()
            # gather(return_exceptions=True) normalizes subclasses of
            # CancelledError; await the task directly to verify Sam's identity.
            assert (await adapter.aclose(wait_budget_s=0.5)).state == CleanupState.COMPLETED
            assert process.kills == 1
            assert not adapter._processes
            assert not process.pipe_closed.cancelled()
            await adapter.aclose()
            await adapter.aclose()
        finally:
            process.release()
            await adapter.aclose(wait_budget_s=0.5)
            await settle(task)

    asyncio.run(run())


def test_cancelled_before_admission_spawns_nothing(monkeypatch):
    async def run():
        adapter, spawned = adapter_for(monkeypatch, [])
        token = CancellationToken("before-admission")
        token.cancel()
        frames = adapter.synthesize("text", voice="default", language="en", cancellation=token)
        with pytest.raises(OperationCancelled):
            await anext(frames)
        await frames.aclose()
        await adapter.aclose()
        assert not spawned

    asyncio.run(run())


def test_cancellation_before_pipe_close_reaps_fake_process(monkeypatch):
    async def run():
        process = FakeProcess()
        draining = asyncio.Event()
        blocked = asyncio.get_running_loop().create_future()

        async def drain():
            draining.set()
            await blocked

        process.drain = drain
        adapter, spawned = adapter_for(monkeypatch, [process])
        token = CancellationToken("cancel-during-drain")
        task = asyncio.create_task(adapter._synthesize_wave("text", token, selection=SELECTION))
        try:
            await asyncio.wait_for(draining.wait(), 1)
            token.cancel()
            done, _ = await asyncio.wait([task], timeout=1)
            assert task in done
            with pytest.raises(OperationCancelled) as stopped:
                await task
            assert stopped.value.cancellation_id == token.cancellation_id
            assert len(spawned) == process.kills == 1
            assert process.reaped.is_set()
            assert process.pipe_waiting.is_set()
            assert not process.pipe_closed.done()
            assert adapter.cleanup_status.state == CleanupState.PENDING_QUARANTINED
            assert adapter._processes
            process.finish_pipe()
            assert (await adapter.aclose(wait_budget_s=0.5)).state == CleanupState.COMPLETED
        finally:
            process.release()
            await adapter.aclose(wait_budget_s=0.5)
            await settle(task)

    asyncio.run(run())


@pytest.mark.parametrize("cycles", [1, 6])
def test_cooperative_start_stop_has_no_pending_tasks_or_loop_errors(monkeypatch, cycles):
    async def run():
        loop = asyncio.get_running_loop()
        errors = []
        loop.set_exception_handler(lambda _loop, context: errors.append(context))
        initial_tasks = asyncio.all_tasks()
        try:
            for index in range(cycles):
                process = FakeProcess()
                adapter, _ = adapter_for(monkeypatch, [process])
                token = CancellationToken(f"cycle-{index}")
                task = await started(adapter, process, token)
                token.cancel("controlled_stop")
                await asyncio.wait_for(process.wait_returned.wait(), 1)
                assert not process.pipe_closed.done()
                process.finish_pipe()
                done, _ = await asyncio.wait([task], timeout=1)
                assert task in done
                with pytest.raises(OperationCancelled) as stopped:
                    await task
                assert stopped.value.cancellation_id == token.cancellation_id
                assert stopped.value.reason == "controlled_stop"
                await adapter.aclose()
                await adapter.aclose()
                assert process.kills == 1
                assert not adapter._processes
            await checkpoint()
            assert asyncio.all_tasks() == initial_tasks
            assert not errors
        finally:
            loop.set_exception_handler(None)

    asyncio.run(run())
