"""Authoritative runtime + fake synthesis/output, never devices or live models."""

import asyncio
import builtins

import pytest

from sam_ambient.core.protocol import EventType
from sam_ambient.core.providers import ModelEvent, ModelEventKind
from sam_ambient.core.turns import CancellationToken, OperationCancelled
from sam_ambient.core.voice import AudioFormat, AudioFrame
from sam_ambient.core.voice.incremental import IncrementalOptions
from sam_ambient.core.voice.text import speech_text
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from tests.unit.test_phase9_packaging import _AnswerProvider

ANSWER = (
    "Primera frase suficientemente larga para una entrega clara y natural. "
    "The next sentence continues the same authoritative answer without a new turn.\n\n"
) * 10


class Answer(_AnswerProvider):
    def __init__(self, text=ANSWER):
        self.text = text

    async def stream_chat(self, *args, cancellation, **kwargs):
        cancellation.raise_if_cancelled()
        yield ModelEvent(ModelEventKind.TEXT_DELTA, self.text)
        yield ModelEvent(ModelEventKind.COMPLETED)


class Tts:
    def __init__(self, *, fail=0):
        self.calls = []
        self.fail = fail
        self.closed = 0
        self.check = lambda: None

    async def synthesize(self, text, *, voice, language, cancellation):
        self.check()
        self.calls.append((text, voice, language, cancellation.cancellation_id))
        try:
            if len(self.calls) == self.fail:
                raise RuntimeError("synthetic synthesis refusal")
            for n in range(6):
                cancellation.raise_if_cancelled()
                yield AudioFrame(AudioFormat(), bytes(640), n * 20, n)
        finally:
            self.closed += 1

    async def aclose(self):
        pass


class Output:
    def __init__(self, *, fail_after=0, duplicate=False, early=False):
        self.calls = 0
        self.accepted = []
        self.observers = []
        self.fail_after = fail_after
        self.duplicate = duplicate
        self.early = early
        self.action = None

    async def play(self, frames, cancellation, *, on_frame=None):
        self.calls += 1
        self.observers.append(on_frame)
        async for frame in frames:
            cancellation.raise_if_cancelled()
            self.accepted.append((cancellation.cancellation_id, frame))
            if on_frame is not None:
                await on_frame(frame)
                if self.duplicate:
                    await on_frame(frame)
            if self.action is not None:
                await self.action()
            if self.fail_after and len(self.accepted) >= self.fail_after:
                raise RuntimeError("synthetic output failure")
            if self.early:
                return


def runtime_for(tmp_path, *, enabled=True, tts=None, output=None, answer=ANSWER):
    tts, output = tts or Tts(), output or Output()
    runtime = SamRuntime(
        Answer(answer),
        RuntimeConfig(tmp_path, port=0, model="fake", state_db=tmp_path / "state.db"),
        tts=tts,
        audio_output=output,
        incremental_delivery=IncrementalOptions() if enabled else None,
    )
    observed = []
    runtime.events.add_observer(observed.append)
    return runtime, tts, output, observed


async def completed(runtime):
    await asyncio.wait_for(runtime._active_done.wait(), 3)


@pytest.mark.parametrize("text", ["Sí.", ANSWER], ids=["short", "long"])
def test_committed_text_stays_exact_and_one_output_spans_all_chunks(tmp_path, text):
    async def scenario():
        runtime, tts, output, events = runtime_for(
            tmp_path, answer=text, output=Output(duplicate=True)
        )

        def check():
            assert any(e.type == EventType.MODEL_COMPLETED for e in events)
            assert any(
                e.type == EventType.TRANSCRIPT_FINAL and e.payload.get("role") == "assistant"
                for e in events
            )
            assert runtime.conversations.history[-1].content == text

        tts.check = check
        try:
            generation = runtime.submit_user_message("committed request")
            await completed(runtime)
            assert output.calls == 1
            assert "".join(c[0] for c in tts.calls) == speech_text(text)
            assert len({c[3] for c in tts.calls}) == 1
            levels = [e for e in events if e.type == EventType.TTS_LEVEL]
            assert [e.payload["sequence"] for e in levels] == list(range(len(output.accepted)))
            assert all(e.generation_id == generation for e in levels)
            assert sum(e.type == EventType.TTS_COMPLETED for e in events) == 1
            snapshot = runtime.delivery.snapshot(generation)
            assert snapshot.completed and snapshot.generated_text == text
            assert snapshot.spoken_text == snapshot.prepared_text == speech_text(text)
            assert snapshot.unspoken_text == ""
            assert snapshot.accepted_pcm_bytes == len(output.accepted) * 640
            assert snapshot.synthesized_chunks == len(tts.calls)
            assert runtime.conversations.history[-1].content == text
            assert not runtime.speech_queue.pending
        finally:
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("stage", ["before", "after", "output", "early_output"])
def test_partial_failure_preserves_text_without_replay_and_typed_recovery(tmp_path, stage):
    async def scenario():
        tts = Tts(fail=1 if stage == "before" else 3 if stage == "after" else 0)
        output = Output(fail_after=1 if stage == "output" else 0, early=stage == "early_output")
        runtime, _, _, events = runtime_for(tmp_path, tts=tts, output=output)
        try:
            generation = runtime.submit_user_message("first")
            await completed(runtime)
            failed = [e for e in events if e.type == EventType.TTS_FAILED]
            assert len(failed) == 1 and not any(e.type == EventType.TTS_COMPLETED for e in events)
            assert failed[0].payload["delivery_outcome"] == (
                "no_audio_accepted" if stage == "before" else "partial_audio_accepted"
            )
            assert runtime.conversations.history[-1].content == ANSWER
            assert not runtime.delivery.snapshot(generation).completed
            if stage in ("before", "after"):
                assert len(tts.calls) == (1 if stage == "before" else 3)
            output.fail_after, output.early, tts.fail = 0, False, 0
            new = runtime.submit_user_message("typed recovery")
            await completed(runtime)
            assert runtime.delivery.snapshot(new).completed
            assert sum(e.type == EventType.MODEL_COMPLETED for e in events) == 2
        finally:
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("stop_after", [1, 6, 24], ids=["first-pcm", "chunk-boundary", "late"])
def test_stop_after_pcm_keeps_committed_answer_and_late_callbacks_cannot_relight(
    tmp_path, stop_after
):
    async def scenario():
        output = Output()
        runtime, _, _, events = runtime_for(tmp_path, output=output)

        async def stop():
            if len(output.accepted) != stop_after:
                return
            output.action = None
            await runtime._cancel_active_playback("ui_stop_speaking")

        output.action = stop
        try:
            old = runtime.submit_user_message("first")
            await completed(runtime)
            assert runtime.conversations.history[-1].content == ANSWER
            assert len(output.accepted) == stop_after
            cancelled = [e for e in events if e.type == EventType.TTS_CANCELLED]
            assert (
                len(cancelled) == 1
                and cancelled[0].payload["accepted_pcm_bytes"] == 640 * stop_after
            )
            old_callback = output.observers[0]
            new = runtime.submit_user_message("second")
            await completed(runtime)
            before = len([e for e in events if e.type == EventType.TTS_LEVEL])
            await old_callback(AudioFrame(AudioFormat(), bytes(640), 9000, 999))
            assert len([e for e in events if e.type == EventType.TTS_LEVEL]) == before
            assert runtime.delivery.snapshot(new).completed
            assert not runtime.delivery.snapshot(old).completed
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_provisional_tokens_never_admit_synthesis(tmp_path):
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        class Gated(Answer):
            async def stream_chat(self, *args, **kwargs):
                yield ModelEvent(ModelEventKind.TEXT_DELTA, "Provisional content. ")
                entered.set()
                await release.wait()
                yield ModelEvent(ModelEventKind.TEXT_DELTA, "Final committed content.")
                yield ModelEvent(ModelEventKind.COMPLETED)

        tts, output = Tts(), Output()
        runtime = SamRuntime(
            Gated(),
            RuntimeConfig(tmp_path, port=0, model="fake"),
            tts=tts,
            audio_output=output,
            incremental_delivery=IncrementalOptions(),
        )
        try:
            runtime.submit_user_message("question")
            await entered.wait()
            assert not tts.calls and not output.calls
            release.set()
            await completed(runtime)
            assert (
                "".join(c[0] for c in tts.calls) == "Provisional content. Final committed content."
            )
        finally:
            release.set()
            await runtime.close()

    asyncio.run(scenario())


def test_disabled_runtime_never_constructs_coordinator_and_keeps_whole_answer_call(
    tmp_path, monkeypatch
):
    async def scenario():
        original = builtins.__import__

        def guarded(name, *args, **kwargs):
            assert "voice.incremental" not in name
            return original(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", guarded)
        runtime, tts, output, events = runtime_for(tmp_path, enabled=False)
        try:
            runtime.submit_user_message("ordinary")
            await completed(runtime)
            assert runtime._incremental_synthesis is None
            assert len(tts.calls) == output.calls == 1
            assert tts.calls[0][0] == speech_text(ANSWER)
            done = next(e for e in events if e.type == EventType.TTS_COMPLETED)
            assert "incremental" not in done.payload
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_uncommitted_direct_delivery_is_rejected(tmp_path):
    async def scenario():
        runtime, tts, output, _ = runtime_for(tmp_path)
        try:
            with pytest.raises(OperationCancelled):
                await runtime._deliver_assistant(
                    "uncommitted",
                    session_id=runtime.session_id,
                    turn_id="fake",
                    generation_id="fake",
                    cancellation=CancellationToken(),
                    turn_manager=None,
                )
            assert not tts.calls and not output.calls
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_two_rapid_generations_keep_noncooperative_synthesis_in_one_retirement_slot(tmp_path):
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        class StubbornFirst(Tts):
            async def synthesize(self, text, **kwargs):
                if not self.calls:
                    self.calls.append(
                        (text, "default", "en", kwargs["cancellation"].cancellation_id)
                    )
                    entered.set()
                    while not release.is_set():
                        try:
                            await release.wait()
                        except asyncio.CancelledError:
                            pass
                    yield AudioFrame(AudioFormat(), bytes(640), 0, 0)
                else:
                    async for value in super().synthesize(text, **kwargs):
                        yield value

        tts = StubbornFirst()
        runtime, _, output, events = runtime_for(tmp_path, tts=tts)
        try:
            old = runtime.submit_user_message("first")
            await asyncio.wait_for(entered.wait(), 2)
            new = runtime.submit_user_message("second")
            await completed(runtime)
            assert not output.accepted and len(tts.calls) == 1
            assert runtime.conversations.history[-1].content == ANSWER
            assert any(e.type == EventType.TTS_FAILED and e.generation_id == new for e in events)
            pending = runtime._incremental_synthesis._pending
            release.set()
            await asyncio.gather(pending, return_exceptions=True)
            recovered = runtime.submit_user_message("third")
            await completed(runtime)
            assert runtime.delivery.snapshot(recovered).completed
            old_levels = [
                e for e in events if e.type == EventType.TTS_LEVEL and e.generation_id == old
            ]
            assert not old_levels
        finally:
            release.set()
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("action", ["session", "shutdown"])
def test_active_delivery_session_and_shutdown_boundaries(tmp_path, action):
    from sam_ambient.core.owner import OwnerConnection, OwnerSession
    from tests.unit.test_conversation_sessions import select

    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        output = Output()
        runtime, _, _, events = runtime_for(tmp_path, output=output)

        async def hold():
            output.action = None
            entered.set()
            await release.wait()

        output.action = hold
        old_session = runtime.session_id
        try:
            old = runtime.submit_user_message("first")
            await asyncio.wait_for(entered.wait(), 2)
            if action == "session":
                owner = OwnerConnection(OwnerSession(), "owner")
                blocked = await select(runtime, owner, "new")
                assert (
                    blocked.type == EventType.CONTROL_REJECTED and runtime.session_id == old_session
                )
                await runtime._cancel_active_playback("session_preparation")
                release.set()
                await completed(runtime)
                changed = await select(runtime, owner, "new")
                assert changed.type == EventType.CONTROL_ACKNOWLEDGED
                assert runtime.session_id != old_session and not runtime.conversations.history
                await output.observers[0](AudioFrame(AudioFormat(), bytes(640), 9000, 999))
                assert len(output.accepted) == 1
            else:
                await runtime.close()
                assert not runtime._incremental_synthesis.retirement_pending
                assert not runtime.delivery.snapshot(old).completed
                assert not any(e.type == EventType.TTS_COMPLETED for e in events)
        finally:
            release.set()
            await runtime.close()

    asyncio.run(scenario())


def test_real_output_contract_with_fake_stream_keeps_one_open_and_global_meter_sequence(tmp_path):
    from sam_ambient.adapters.audio.sounddevice import SoundDeviceOutput
    from tests.unit.test_sounddevice_audio import FakeOutputStream

    async def scenario():
        streams = []

        def create(**kwargs):
            stream = FakeOutputStream()
            streams.append(stream)
            return stream

        output = SoundDeviceOutput(AudioFormat(), stream_factory=create)
        runtime, _, _, events = runtime_for(tmp_path, output=output)
        try:
            runtime.submit_user_message("first")
            await completed(runtime)
            assert len(streams) == 1 and streams[0].stopped and streams[0].closed
            levels = [e.payload["sequence"] for e in events if e.type == EventType.TTS_LEVEL]
            assert levels == list(range(len(streams[0].writes)))
            assert any(e.type == EventType.TTS_COMPLETED for e in events)
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_cancelled_drain_return_cannot_publish_success_after_stop(tmp_path):
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        class DelayedDrain(Output):
            async def play(self, *args, **kwargs):
                await super().play(*args, **kwargs)
                entered.set()
                await release.wait()
                # Deliberately does not check cancellation: the runtime must
                # still fence a late completion from a borrowed output adapter.

        output = DelayedDrain()
        runtime, _, _, events = runtime_for(tmp_path, output=output)
        try:
            generation = runtime.submit_user_message("first")
            await asyncio.wait_for(entered.wait(), 2)
            await runtime._cancel_active_playback("stop_at_drain")
            release.set()
            await completed(runtime)
            assert not runtime.delivery.snapshot(generation).completed
            assert not any(e.type == EventType.TTS_COMPLETED for e in events)
        finally:
            release.set()
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("enabled", [False, True], ids=["whole-answer", "incremental"])
def test_system_backend_character_bound_is_respected_per_call(tmp_path, enabled):
    class StrictTts(Tts):
        max_synthesis_chars = 4000

        async def synthesize(self, text, **kwargs):
            if len(text) > 4000:
                raise ValueError("system backend character limit")
            async for value in super().synthesize(text, **kwargs):
                yield value

    async def scenario():
        text = "This complete sentence belongs to a longer committed answer. " * 90
        assert len(text) > 4000
        runtime, tts, _, _ = runtime_for(tmp_path, enabled=enabled, tts=StrictTts(), answer=text)
        try:
            generation = runtime.submit_user_message("long")
            await completed(runtime)
            assert runtime.conversations.history[-1].content == text
            assert runtime.delivery.snapshot(generation).completed
            if enabled:
                assert len(tts.calls) > 1 and all(len(c[0]) <= 320 for c in tts.calls)
                assert "".join(c[0] for c in tts.calls) == speech_text(text)
            else:
                assert len(tts.calls) > 1 and all(len(c[0]) <= 4000 for c in tts.calls)
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_normalized_non_speech_content_is_not_synthesized_or_falsely_completed(tmp_path):
    async def scenario():
        runtime, tts, output, events = runtime_for(tmp_path, answer="***")
        try:
            generation = runtime.submit_user_message("format-only answer")
            await completed(runtime)
            assert not tts.calls and not output.accepted
            assert runtime.conversations.history[-1].content == "***"
            snapshot = runtime.delivery.snapshot(generation)
            assert snapshot.completed and snapshot.spoken_text == ""
            done = next(e for e in events if e.type == EventType.TTS_COMPLETED)
            assert done.payload["status"] == "skipped"
            assert done.payload["delivery_outcome"] == "not_requested"
            assert not any(e.type in {EventType.TTS_STARTED, EventType.TTS_FAILED} for e in events)
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_muted_output_is_reported_as_not_requested_not_spoken_success(tmp_path):
    async def scenario():
        runtime, tts, output, events = runtime_for(tmp_path)
        runtime.controls.tts_output_enabled = False
        try:
            runtime.submit_user_message("text only")
            await completed(runtime)
            assert not tts.calls and not output.calls
            done = next(e for e in events if e.type == EventType.TTS_COMPLETED)
            assert done.payload["spoken_text"] == ""
            assert done.payload["accepted_pcm_bytes"] == 0
            assert done.payload["delivery_outcome"] == "not_requested"
        finally:
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "stop", [False, True], ids=["voice-managed-complete", "voice-managed-stop"]
)
def test_opt_in_uses_existing_voice_turn_manager_without_starting_capture(tmp_path, stop):
    from sam_ambient.runtime import RuntimeVoiceAdapters
    from tests.integration.test_voice_input_pipeline import FakeStt, SequenceVad

    class NoCapture:
        async def frames(self, cancellation):
            raise AssertionError("typed delivery cannot start capture")
            yield

    async def scenario():
        tts, output = Tts(), Output()
        runtime = SamRuntime(
            Answer(),
            RuntimeConfig(tmp_path, port=0, model="fake"),
            voice=RuntimeVoiceAdapters(NoCapture(), SequenceVad(), FakeStt()),
            tts=tts,
            audio_output=output,
            incremental_delivery=IncrementalOptions(),
        )
        events = []
        runtime.events.add_observer(events.append)

        async def stop_once():
            output.action = None
            await runtime._cancel_active_playback("owner_stop")

        output.action = stop_once if stop else None
        try:
            generation = runtime.submit_user_message("typed with voice configured")
            await completed(runtime)
            snapshot = runtime.delivery.snapshot(generation)
            assert snapshot.completed is not stop
            assert runtime.conversations.history[-1].content == ANSWER
            terminal = [
                e
                for e in events
                if e.type == (EventType.TTS_CANCELLED if stop else EventType.TTS_COMPLETED)
            ]
            assert len(terminal) == 1 and terminal[0].payload["incremental"] is True
            assert terminal[0].payload["accepted_pcm_bytes"] > 0
        finally:
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("length", [3999, 4000, 4001])
def test_whole_answer_length_boundary(tmp_path, length):
    async def scenario():
        text = ("Castellano. " * length)[:length].rstrip()
        text = text + "x" * (length - len(text))
        tts = Tts()
        tts.max_synthesis_chars = 4000
        runtime, _, output, events = runtime_for(tmp_path, enabled=False, answer=text, tts=tts)
        try:
            generation = runtime.submit_user_message("Continue.")
            await completed(runtime)
            assert runtime.conversations.history[-1].content == text
            assert "".join(c[0] for c in tts.calls) == text
            assert output.calls == (1 if length <= 4000 else 2)
            assert runtime.delivery.snapshot(generation).spoken_text == text
            assert sum(e.type == EventType.TTS_COMPLETED for e in events) == 1
        finally:
            await runtime.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["stop", "synthesis"])
def test_later_segment_fences_future_and_retired_playback(tmp_path, failure):
    async def scenario():
        text = "**En España**, café, y banderas 🇪🇸. Read this sentence.\n\n" * 230
        tts = Tts(fail=2 if failure == "synthesis" else 0)
        tts.max_synthesis_chars = 4000
        output = Output(duplicate=True)
        runtime, _, _, events = runtime_for(
            tmp_path, enabled=False, answer=text, tts=tts, output=output
        )
        generation = runtime.submit_user_message("Continue.")

        async def on_write():
            if output.calls != 2:
                return
            output.action = None
            snapshot = runtime.delivery.snapshot(generation)
            assert snapshot.playback_reference_text == "".join(c[0] for c in tts.calls)
            assert len(snapshot.playback_reference_text) < len(speech_text(text))
            old = output.observers[0]
            await old(AudioFrame(AudioFormat(), bytes(640), 9000, 1))
            await runtime._cancel_active_playback("ui_stop_speaking")

        if failure == "stop":
            output.action = on_write
        try:
            await completed(runtime)
            snapshot = runtime.delivery.snapshot(generation)
            assert runtime.conversations.history[-1].content == text
            assert len(tts.calls) == 2
            assert snapshot.spoken_text == tts.calls[0][0]
            assert snapshot.unspoken_text == speech_text(text)[len(snapshot.spoken_text) :]
            assert not snapshot.completed
            types = [e.type for e in events]
            assert EventType.TTS_COMPLETED not in types
            expected = EventType.TTS_CANCELLED if failure == "stop" else EventType.TTS_FAILED
            assert types.count(expected) == 1
            count = types.count(EventType.TTS_LEVEL)
            await output.observers[0](AudioFrame(AudioFormat(), bytes(640), 9000, 999))
            assert sum(e.type == EventType.TTS_LEVEL for e in events) == count
        finally:
            await runtime.close()

    asyncio.run(scenario())
