"""Controlled lifecycle boundaries; no devices, services or real audio synthesis."""

import asyncio

import pytest

from sam_ambient.core.protocol import CancellationTarget, EventType
from sam_ambient.core.providers import ModelEvent, ModelEventKind, ProviderTimeout
from sam_ambient.core.turns import OperationCancelled, VoiceState
from sam_ambient.runtime import RuntimeConfig, RuntimeVoiceAdapters, SamRuntime
from tests.integration.test_incremental_delivery import Answer, Output, Tts, runtime_for
from tests.integration.test_voice_input_pipeline import FakeCapture, FakeStt, SequenceVad


def with_voice(runtime):
    runtime.voice = RuntimeVoiceAdapters(FakeCapture([]), SequenceVad(), FakeStt())
    runtime.controls.microphone_enabled = True


@pytest.mark.parametrize("voice_managed", [False, True])
def test_typed_timeout_keeps_its_terminal_outcome_and_next_turn_can_commit(
    tmp_path,
    voice_managed,
):
    class TimeoutOnce(Answer):
        first = True

        async def stream_chat(self, *args, **kwargs):
            if self.first:
                self.first = False
                raise ProviderTimeout("Generation deadline exceeded")
            async for event in super().stream_chat(*args, **kwargs):
                yield event

    async def run():
        runtime = SamRuntime(
            TimeoutOnce("Respuesta guardada."),
            RuntimeConfig(tmp_path, model="fake", state_db=tmp_path / "state.db"),
        )
        if voice_managed:
            with_voice(runtime)
        events = []
        runtime.events.add_observer(events.append)
        try:
            old = runtime.submit_user_message("First request", origin_command_id="first")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            (failure,) = [event for event in events if event.type == EventType.COMPONENT_ERROR]
            assert failure.generation_id == old
            assert failure.payload["outcome"] == "timeout"
            assert failure.payload["command_id"] == "first"
            runtime.submit_user_message("¿Puedes responder en español?")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert [(row.role, row.content) for row in runtime.state.recent()] == [
                ("user", "First request"),
                ("user", "¿Puedes responder en español?"),
                ("assistant", "Respuesta guardada."),
            ]
        finally:
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("stage", ["before-text", "after-text", "after-pcm"])
def test_provider_cancellation_retires_matching_manager_and_allows_recovery(tmp_path, stage):
    class CancelProvider(Answer):
        first = True

        async def stream_chat(self, *args, cancellation, **kwargs):
            if self.first and stage != "after-pcm":
                self.first = False
                if stage == "after-text":
                    yield ModelEvent(ModelEventKind.TEXT_DELTA, "Unsaved partial")
                raise OperationCancelled(cancellation.cancellation_id, "provider_retired")
            async for event in super().stream_chat(*args, cancellation=cancellation, **kwargs):
                yield event

    class CancelTts(Tts):
        first = True

        async def synthesize(self, *args, cancellation, **kwargs):
            async for frame in super().synthesize(*args, cancellation=cancellation, **kwargs):
                yield frame
                if self.first and stage == "after-pcm":
                    self.first = False
                    raise OperationCancelled(cancellation.cancellation_id, "synthesis_retired")

    async def run():
        output, events = Output(), []
        runtime = SamRuntime(
            CancelProvider("Saved answer."),
            RuntimeConfig(tmp_path, model="fake", state_db=tmp_path / "state.db"),
            tts=CancelTts(),
            audio_output=output,
            voice=RuntimeVoiceAdapters(FakeCapture([]), SequenceVad(), FakeStt()),
        )
        runtime.events.add_observer(events.append)
        try:
            old = runtime.submit_user_message("Synthetic first")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert runtime.voice_turns.state is VoiceState.IDLE
            assert runtime._active_response_task is None
            assert sum(e.type == EventType.MODEL_CANCELLED for e in events) == (
                0 if stage == "after-pcm" else 1
            )
            if stage == "after-pcm":
                assert output.accepted
                assert (
                    runtime.state.read_conversation(runtime.session_id).history[-1].role
                    == "assistant"
                )
                assert not runtime.delivery.snapshot(old).completed
                assert not any(e.type == EventType.TTS_COMPLETED for e in events)
            else:
                assert not output.accepted
                assert (
                    runtime.state.read_conversation(runtime.session_id).history[-1].role == "user"
                )
            new = runtime.submit_user_message("Synthetic explicit recovery")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert new != old
            assert runtime.voice_turns.state is VoiceState.IDLE
            assert any(
                e.type == EventType.MODEL_COMPLETED and e.generation_id == new for e in events
            )
        finally:
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("incremental", [False, True], ids=["whole-answer", "opt-in"])
@pytest.mark.parametrize("durable", [False, True], ids=["before-write", "after-write"])
def test_cancel_during_assistant_save_never_speaks_or_rolls_back_saved_facts(
    tmp_path, monkeypatch, incremental, durable
):
    async def run():
        runtime, tts, output, events = runtime_for(tmp_path, enabled=incremental)
        entered, release = asyncio.Event(), asyncio.Event()
        remember = runtime._remember_conversation_message

        async def gated(session, turn, role, text):
            if role != "assistant":
                return await remember(session, turn, role, text)
            if durable:
                await remember(session, turn, role, text)
            entered.set()
            await release.wait()
            if not durable:
                await remember(session, turn, role, text)

        monkeypatch.setattr(runtime, "_remember_conversation_message", gated)
        try:
            generation = runtime.submit_user_message("Synthetic save boundary")
            await asyncio.wait_for(entered.wait(), 1)
            task = runtime._active_response_task
            assert len(runtime.state.read_conversation(runtime.session_id).history) == (
                2 if durable else 1
            )
            await runtime._cancel_active(frozenset(CancellationTarget), "owner_interrupt")
            release.set()
            await asyncio.wait_for(task, 1)
            assert len(runtime.state.read_conversation(runtime.session_id).history) == (
                2 if durable else 1
            )
            assert not tts.calls and not output.accepted
            assert not any(
                e.type == EventType.MODEL_COMPLETED and e.generation_id == generation
                for e in events
            )
            assert sum(e.type == EventType.MODEL_CANCELLED for e in events) == 1
        finally:
            release.set()
            await runtime.close()

    asyncio.run(run())


def test_retired_user_persistence_completion_cannot_publish_or_start_a_generation(
    tmp_path, monkeypatch
):
    async def run():
        runtime, _, _, events = runtime_for(tmp_path, enabled=False)
        with_voice(runtime)
        entered, release = asyncio.Event(), asyncio.Event()
        remember = runtime._remember_conversation_message
        first = True

        async def gated(session, turn, role, text):
            nonlocal first
            if role == "user" and first:
                first = False
                entered.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    # An already-admitted storage operation may complete after revocation.
                    await release.wait()
            await remember(session, turn, role, text)

        monkeypatch.setattr(runtime, "_remember_conversation_message", gated)
        try:
            old = runtime.submit_user_message("Synthetic old persisted request")
            await asyncio.wait_for(entered.wait(), 1)
            task = runtime._active_response_task
            new = runtime.submit_user_message("Synthetic current request")
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            boundary = len(events)
            release.set()
            await asyncio.wait_for(task, 1)
            assert runtime.voice_turns.generation_id == new
            assert not any(
                e.type
                in {
                    EventType.TURN_COMMITTED,
                    EventType.TRANSCRIPT_FINAL,
                    EventType.VOICE_STATE_CHANGED,
                }
                for e in events[boundary:]
            )
            assert not any(
                e.type == EventType.MODEL_COMPLETED and e.generation_id == old for e in events
            )
        finally:
            release.set()
            await runtime.close()

    asyncio.run(run())
