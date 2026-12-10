import asyncio
import json
import os
from pathlib import Path

import pytest

from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import ControlCommand, ControlCommandType, EventType
from sam_ambient.core.voice import AudioFormat, AudioFrame
from tests.integration.test_incremental_delivery import Output, completed, runtime_for


def owner_for(runtime):
    challenge = runtime.bridge.owner.challenge("conv08-core")
    assert runtime.bridge.owner.verify(challenge, runtime.bridge.owner.proof(challenge))
    return OwnerConnection(runtime.bridge.owner, "conv08-core")


async def select(runtime, owner, identity="policy", policy="explicit_only", session=None):
    return await runtime.controls.dispatch(
        ControlCommand(
            type=ControlCommandType.INTERRUPTION_POLICY_SET,
            command_id=identity,
            session_id=session or runtime.session_id,
            monotonic_ms=1,
            payload={"policy": policy},
        ),
        owner_connection=owner,
    )


@pytest.mark.parametrize(
    "blocked", ["microphone", "response", "model", "foreign_session", "unauthenticated"]
)
def test_policy_admission_fails_closed(tmp_path, blocked):
    async def run():
        runtime, _, _, _ = runtime_for(tmp_path)
        owner = owner_for(runtime)
        if blocked == "microphone":
            runtime.controls.microphone_enabled = True
        if blocked == "response":
            runtime._active_done.clear()
        if blocked == "model":
            runtime._provider_scan_active = True
        try:
            result = await select(
                runtime,
                None if blocked == "unauthenticated" else owner,
                session="foreign" if blocked == "foreign_session" else None,
            )
            assert result.type == EventType.CONTROL_REJECTED
            assert runtime._interruption_policy == "standard"
        finally:
            runtime._active_done.set()
            runtime._provider_scan_active = False
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("incremental", [False, True])
def test_owner_policy_stop_and_next_turn_preserve_text_and_fence_late_pcm(tmp_path, incremental):
    async def run():
        output = Output()
        runtime, _, _, events = runtime_for(tmp_path, enabled=incremental, output=output)
        owner = owner_for(runtime)
        assert runtime._ready_event().payload["interruption_policy"] == "standard"
        result = await select(runtime, owner)
        assert result.type == EventType.CONTROL_ACKNOWLEDGED
        assert runtime._interruption_policy == "explicit_only"
        assert await select(runtime, owner) == result  # Existing command replay is idempotent.

        async def stop():
            output.action = None
            await runtime._cancel_active_playback("ui_stop_speaking")

        output.action = stop
        try:
            old = runtime.submit_user_message("synthetic first")
            await completed(runtime)
            history = list(runtime.conversations.history)
            assert len(history) == 2 and history[-1].role == "assistant"
            assert not runtime.delivery.snapshot(old).completed
            assert any(e.type == EventType.TTS_CANCELLED for e in events)
            accepted = len(output.accepted)
            old_callback = output.observers[0]
            new = runtime.submit_user_message("synthetic next")
            await completed(runtime)
            meters = sum(e.type == EventType.TTS_LEVEL for e in events)
            await old_callback(AudioFrame(AudioFormat(), bytes(640), 9000, 999))
            assert sum(e.type == EventType.TTS_LEVEL for e in events) == meters
            assert runtime.delivery.snapshot(new).completed
            assert len(runtime.conversations.history) == 4
            assert runtime.conversations.history[:2] == history
            assert len(output.accepted) > accepted
            assert runtime.owner_actions.active == {}
            trace = [
                {
                    "type": e.type,
                    "generation_id": e.generation_id,
                    "cancellation_id": e.cancellation_id,
                    "turn_id": e.turn_id,
                }
                for e in events
                if e.type
                in {EventType.MODEL_COMPLETED, EventType.TTS_CANCELLED, EventType.TTS_COMPLETED}
            ]
            return [
                {
                    "type": result.type,
                    "policy": result.payload["interruption_policy"],
                    "command_id": result.payload["command_id"],
                },
                *trace,
            ]
        finally:
            await runtime.close()

    trace = asyncio.run(run())
    if os.environ.get("SAM_CONV08_TRACE"):
        Path(os.environ["SAM_CONV08_TRACE"] + f"-{incremental}.json").write_text(
            json.dumps(trace, indent=2) + "\n"
        )


def test_standard_monitor_and_cancelled_explicit_wait_keep_generation_ownership(tmp_path):
    async def run():
        runtime, _, _, _ = runtime_for(tmp_path)
        calls = []

        async def capture(response):
            calls.append(response)
            return None

        runtime._monitor_barge_in = capture
        release = asyncio.Event()
        response = asyncio.create_task(release.wait())
        try:
            assert await runtime._monitor_response_capture(response) is None
            assert calls == [response]
            runtime._interruption_policy = "explicit_only"
            waiter = asyncio.create_task(runtime._monitor_response_capture(response))
            barrier = asyncio.get_running_loop().create_future()
            asyncio.get_running_loop().call_soon(barrier.set_result, None)
            await barrier
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            assert not response.done()
        finally:
            release.set()
            await response
            await runtime.close()

    asyncio.run(run())


def test_explicit_policy_suspends_response_capture_without_retiring_response(tmp_path):
    async def run():
        runtime, _, _, _ = runtime_for(tmp_path)
        runtime._interruption_policy = "explicit_only"
        entered = asyncio.Event()

        async def capture(_response):
            entered.set()
            return None

        runtime._monitor_barge_in = capture
        done = asyncio.Event()
        response = asyncio.create_task(done.wait())
        monitor = asyncio.create_task(
            runtime._monitor_response_capture(response, response_done=done)
        )
        barrier = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_soon(barrier.set_result, None)
        await barrier
        try:
            assert not entered.is_set()
            assert not response.done()
            done.set()
            assert await monitor is None
        finally:
            done.set()
            await response
            await monitor
            await runtime.close()

    asyncio.run(run())
