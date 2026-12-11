"""Actual owner dispatcher, STT pipeline, runtime and SQLite with controlled fakes."""

import asyncio
import json
import os
import re
from pathlib import Path

from sam_ambient.core.owner import OwnerConnection, OwnerSession
from sam_ambient.core.protocol import ControlCommand, EventType
from sam_ambient.core.turns import CancellationToken, OperationCancelled, TurnManager, VoiceState
from sam_ambient.runtime import RuntimeConfig, RuntimeVoiceAdapters, SamRuntime
from tests.integration.test_incremental_delivery import Answer, Output, Tts
from tests.integration.test_recognition_integrity import run_pipeline
from tests.integration.test_voice_input_pipeline import (
    FakeCapture,
    FakeStt,
    FinalOnlyStt,
    SequenceVad,
)


def test_connected_noise_cancellation_typed_recovery_and_recognized_turn(tmp_path):
    async def run():
        entered, release, delta, finish = (asyncio.Event() for _ in range(4))

        class Provider(Answer):
            first = True

            async def stream_chat(self, *args, cancellation, **kwargs):
                input_policies.append(args[0][0].content)
                if self.first:
                    self.first = False
                    entered.set()
                    await release.wait()
                    from sam_ambient.core.providers import ModelEvent, ModelEventKind

                    yield ModelEvent(ModelEventKind.TEXT_DELTA, "Synthetic unsaved partial")
                    delta.set()
                    await finish.wait()
                    raise OperationCancelled(cancellation.cancellation_id, "synthetic_retirement")
                async for item in super().stream_chat(*args, cancellation=cancellation, **kwargs):
                    yield item

        input_policies: list[str] = []
        events, stages = [], []
        provider = Provider("Synthetic durable answer.")
        runtime = SamRuntime(
            provider,
            RuntimeConfig(tmp_path, model="fake", state_db=tmp_path / "state.db"),
            voice=RuntimeVoiceAdapters(FakeCapture([]), SequenceVad(), FakeStt()),
            tts=Tts(),
            audio_output=Output(),
        )
        runtime.events.add_observer(events.append)
        owner = OwnerConnection(OwnerSession(), runtime.session_id)

        def stage(name):
            # Retain protocol authority/terminal facts, not per-frame level/VAD telemetry.
            retained = {
                EventType.SYSTEM_READY,
                EventType.VOICE_STATE_CHANGED,
                EventType.TURN_COMMITTED,
                EventType.TRANSCRIPT_FINAL,
                EventType.MODEL_DELTA,
                EventType.MODEL_COMPLETED,
                EventType.MODEL_CANCELLED,
                EventType.TTS_STARTED,
                EventType.TTS_COMPLETED,
                EventType.TTS_CANCELLED,
                EventType.COMPONENT_ERROR,
            }
            stages.append(
                {"name": name, "events": [e.to_dict() for e in events if e.type in retained]}
            )
            events.clear()

        async def typed(identity):
            ack = await runtime.controls.dispatch(
                ControlCommand(
                    type="control.user_message.submit",
                    command_id=identity,
                    session_id=runtime.session_id,
                    monotonic_ms=1,
                    payload={"text": "Synthetic " + identity},
                ),
                owner_connection=owner,
            )
            assert ack.type == EventType.CONTROL_ACKNOWLEDGED

        try:
            events.append(runtime._ready_event())
            stage("ready")
            pipeline, _, _ = await run_pipeline()
            pipeline._stt = FinalOnlyStt("")
            pipeline._turn_manager = TurnManager(runtime.session_id)
            pipeline._publish = runtime.events.publish
            result = await pipeline.run(CancellationToken())
            assert not result.transcript.text
            assert not runtime.state.read_conversation(runtime.session_id).history
            assert not any(e.type == EventType.TURN_COMMITTED for e in events)
            stage("noise-rejected")

            await typed("first")
            await asyncio.wait_for(entered.wait(), 1)
            assert runtime.voice_turns.state == VoiceState.THINKING
            assert not runtime._active_done.is_set()
            release.set()
            await asyncio.wait_for(delta.wait(), 1)
            assert runtime.voice_turns.state == VoiceState.THINKING
            assert len(runtime.state.read_conversation(runtime.session_id).history) == 1
            finish.set()
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert runtime.voice_turns.state == VoiceState.IDLE
            stage("cancelled")

            await typed("recovery")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert [
                e.role for e in runtime.state.read_conversation(runtime.session_id).history
            ] == ["user", "user", "assistant"]
            assert "typed text" in input_policies[-1]
            stage("typed-recovery")

            pipeline, _, _ = await run_pipeline()
            runtime.voice_turns = pipeline._turn_manager = TurnManager(runtime.session_id)
            pipeline._publish = runtime.events.publish
            token = runtime.cancellations.create()
            result = await pipeline.run(token)
            assert sum(e.type == EventType.TURN_COMMITTED for e in events) == 1
            task = await runtime._start_voice_turn(result.transcript, token)
            await asyncio.wait_for(task, 2)
            assert len(runtime.state.read_conversation(runtime.session_id).history) == 5
            assert runtime.voice_turns.state == VoiceState.IDLE
            stage("recognized")
            assert "recognized speech" in input_policies[-1]
            destination = os.environ.get("SAM_S2_TRACE")
            if destination:
                aliases = {runtime.session_id: "s2-session"}

                def normalize(value):
                    if isinstance(value, str):

                        def identity(match):
                            aliases.setdefault(match[0], f"identity-{len(aliases)}")
                            return aliases[match[0]]

                        return aliases.get(
                            value,
                            re.sub(
                                r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32}",
                                identity,
                                value,
                            ),
                        )
                    if isinstance(value, list):
                        return [normalize(item) for item in value]
                    if isinstance(value, dict):
                        return {
                            key: 0 if key in {"monotonic_ms", "updated_at_ms"} else normalize(item)
                            for key, item in value.items()
                        }
                    return value

                normalized = normalize(stages)
                for seq, event in enumerate((e for s in normalized for e in s["events"]), 1):
                    event["monotonic_ms"] = seq
                await asyncio.to_thread(
                    Path(destination).write_text,
                    json.dumps(normalized, indent=2) + "\n",
                    encoding="utf8",
                )
        finally:
            release.set()
            finish.set()
            await runtime.close()

    asyncio.run(run())
