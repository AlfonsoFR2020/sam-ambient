import asyncio
from dataclasses import replace

import pytest

from sam_ambient.core.turns import CancellationToken, OperationCancelled
from sam_ambient.core.voice import AudioFormat, AudioFrame, SampleFormat
from sam_ambient.core.voice.incremental import (
    MAX_CHUNK_CHARS,
    MAX_CHUNKS,
    MAX_FRAME_BYTES,
    QUEUE_ITEMS,
    DeliveryProgress,
    IncrementalOptions,
    IncrementalSynthesis,
    IncrementalSynthesisError,
    speech_chunks,
)
from sam_ambient.core.voice.text import speech_text


@pytest.mark.parametrize(
    "answer",
    [
        "Yes.",
        "Sí, claro.",
        "   ",
        "El Dr. García recibió 3.14 euros. La Sra. Ruiz dijo: «¡Gracias!» ¿Seguimos? " * 12,
        "Mr. Smith said, “Hello!” Visit https://example.test/a?x=3.14 and read e.g. this note. "
        * 12,
        "uno " * 1600,
        "界" * 4000,
        "🙂 café e\u0301 ¿qué? " * 100,
        "# Title\n\n**Bold** [name](https://example.test)\n```python\nprint(3.14)\n```\n" * 20,
        "Short fragment; a clause: then another, followed by an answer without a final stop " * 10,
    ],
    ids=[
        "short-en",
        "short-es",
        "blank",
        "spanish",
        "english",
        "unpunctuated",
        "unicode-long",
        "unicode-mixed",
        "markdown",
        "clauses",
    ],
)
def test_chunk_partition_preserves_existing_speech_projection(answer):
    projected = speech_text(answer)
    chunks = speech_chunks(projected)
    assert "".join(chunks) == projected
    assert all(c.strip() and len(c) <= MAX_CHUNK_CHARS for c in chunks)
    assert len(chunks) <= MAX_CHUNKS


def test_chunk_boundaries_do_not_split_abbreviations_decimals_or_normal_links():
    text = "This first sentence introduces a careful multilingual example without rushing. "
    text += "The Dr. García and Mr. Smith discussed 3.14 at https://example.test/page. "
    text += "Otra frase suficientemente larga sirve para continuar el ejemplo. " * 10
    chunks = speech_chunks(text)
    assert all(not c.rstrip().endswith(("Dr.", "Mr.", "3.", "https://example.")) for c in chunks)
    assert len(chunks[0]) < MAX_CHUNK_CHARS


@pytest.mark.parametrize("text", ["x" * 64001, "x " * 32001], ids=["long-token", "long-prose"])
def test_limits_reject_instead_of_truncating_authoritative_projection(text):
    with pytest.raises(ValueError):
        speech_chunks(text)


class FakeTts:
    def __init__(self, frames=3, *, failure=None):
        self.calls = []
        self.frames = frames
        self.failure = failure
        self.closed = 0

    async def synthesize(self, text, *, voice, language, cancellation):
        self.calls.append((text, voice, language, cancellation.cancellation_id))
        index = len(self.calls)
        try:
            if self.failure == index:
                raise RuntimeError("synthetic refusal")
            for sequence in range(self.frames):
                cancellation.raise_if_cancelled()
                yield AudioFrame(AudioFormat(), bytes(640), sequence * 20, sequence)
        finally:
            self.closed += 1


async def consume(
    tts, *, text="A long sentence with a natural end. " * 35, token=None, action=None
):
    coordinator = IncrementalSynthesis(tts, IncrementalOptions())
    token = token or CancellationToken("c")
    progress = DeliveryProgress()
    frames = coordinator.frames(
        text,
        voice="default",
        language="es-ES",
        cancellation=token,
        is_current=lambda: True,
        progress=progress,
    )
    observed = []
    try:
        async for value in frames:
            observed.append(value)
            assert progress.accepted(value)
            assert not progress.accepted(value)  # duplicate callback
            if action is not None:
                await action(coordinator, progress, token)
    finally:
        await frames.aclose()
        assert await coordinator.aclose()
    return observed, progress


def test_frames_and_acceptance_are_generation_wide_with_bounded_lookahead():
    tts = FakeTts()
    frames, progress = asyncio.run(consume(tts))
    assert [f.sequence for f in frames] == list(range(len(frames)))
    assert [f.monotonic_ms for f in frames] == [i * 20 for i in range(len(frames))]
    assert "".join(c[0] for c in tts.calls) == "A long sentence with a natural end. " * 35
    assert all(c[1:] == ("default", "es-ES", "c") for c in tts.calls)
    assert progress.fully_accepted and progress.synthesized_chunks == len(tts.calls)
    assert progress.peak_queue_items <= QUEUE_ITEMS
    assert progress.peak_queue_bytes <= QUEUE_ITEMS * MAX_FRAME_BYTES
    assert 1 <= progress.peak_chunks_ahead <= 2
    assert tts.closed == len(tts.calls)


@pytest.mark.parametrize("failure", [1, 3])
def test_synthesis_refusal_does_not_restart_or_fabricate_completion(failure):
    async def scenario():
        tts = FakeTts(failure=failure)
        coordinator = IncrementalSynthesis(tts, IncrementalOptions())
        progress = DeliveryProgress()
        frames = coordinator.frames(
            "Sentence with enough detail to create several chunks. " * 40,
            voice="default",
            language="en",
            cancellation=CancellationToken(),
            is_current=lambda: True,
            progress=progress,
        )
        try:
            with pytest.raises(IncrementalSynthesisError):
                async for frame in frames:
                    progress.accepted(frame)
            assert not progress.fully_accepted
            assert len(tts.calls) == failure  # no whole-answer restart
            if failure == 1:
                assert progress.accepted_bytes == 0
            else:
                assert progress.accepted_bytes > 0
        finally:
            await frames.aclose()
            assert await coordinator.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize("bad", ["empty", "duplicate", "format", "nan", "oversized", "refused"])
def test_bad_provider_audio_is_bounded_and_fails_closed(bad):
    class Bad(FakeTts):
        async def synthesize(self, *args, **kwargs):
            value = AudioFrame(AudioFormat(), bytes(640), 0, 0)
            if bad == "empty":
                return
            if bad == "refused":
                raise RuntimeError("no voice")
            if bad == "nan":
                yield AudioFrame(
                    AudioFormat(sample_format=SampleFormat.PCM_F32LE), b"\x00\x00\xc0\x7f", 0, 0
                )
            elif bad == "oversized":
                yield replace(value, data=bytes(MAX_FRAME_BYTES + 2))
            elif bad == "format":
                yield replace(value, format=AudioFormat(sample_rate_hz=96000))
            else:
                yield value
                yield value

    with pytest.raises(IncrementalSynthesisError):
        asyncio.run(consume(Bad(), text="hello"))


def test_backpressure_stops_synthesis_at_two_chunks_without_a_consumer():
    async def scenario():
        tts = FakeTts(frames=1)
        coordinator = IncrementalSynthesis(tts, IncrementalOptions())
        progress = DeliveryProgress()
        frames = coordinator.frames(
            "Lengthy sentence for one bounded speech chunk. " * 40,
            voice="default",
            language="en",
            cancellation=CancellationToken(),
            is_current=lambda: True,
            progress=progress,
        )
        try:
            await anext(frames)
            for _ in range(10):
                await asyncio.sleep(0)
            assert len(tts.calls) <= 2 and progress.peak_queue_items <= QUEUE_ITEMS
        finally:
            await frames.aclose()
            assert await coordinator.aclose()

    asyncio.run(scenario())


def test_noncooperative_synthesis_has_one_retirement_slot_and_no_stale_yield():
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        class Stubborn(FakeTts):
            async def synthesize(self, *args, **kwargs):
                self.calls.append(args[0])
                entered.set()
                while not release.is_set():
                    try:
                        await release.wait()
                    except asyncio.CancelledError:
                        pass
                yield AudioFrame(AudioFormat(), bytes(640), 0, 0)

        tts = Stubborn()
        coordinator = IncrementalSynthesis(tts, IncrementalOptions(0.02, 0.005))
        token = CancellationToken("old")
        progress = DeliveryProgress()
        frames = coordinator.frames(
            "old",
            voice="default",
            language="en",
            cancellation=token,
            is_current=lambda: True,
            progress=progress,
        )
        task = asyncio.create_task(anext(frames))
        try:
            await entered.wait()
            token.cancel("superseded")
            with pytest.raises(OperationCancelled):
                await task
            assert coordinator.retirement_pending
            new = coordinator.frames(
                "new",
                voice="default",
                language="en",
                cancellation=CancellationToken("new"),
                is_current=lambda: True,
                progress=DeliveryProgress(),
            )
            with pytest.raises(IncrementalSynthesisError):
                await anext(new)
            assert len(tts.calls) == 1 and progress.accepted_bytes == 0
        finally:
            release.set()
            assert await coordinator.aclose()
            await frames.aclose()

    asyncio.run(scenario())


def test_retired_ownership_and_idle_timeout_do_not_need_a_token_cancel():
    async def scenario():
        tts = FakeTts()
        c = IncrementalSynthesis(tts, IncrementalOptions())
        token = CancellationToken()
        frames = c.frames(
            "answer",
            voice="default",
            language="en",
            cancellation=token,
            is_current=lambda: False,
            progress=DeliveryProgress(),
        )
        try:
            with pytest.raises(OperationCancelled):
                await anext(frames)
            assert not tts.calls and not token.is_cancelled
        finally:
            await frames.aclose()
            assert await c.aclose()

    asyncio.run(scenario())


def test_slow_synthesis_has_a_bounded_idle_wait_and_cooperative_cleanup():
    async def scenario():
        closed = asyncio.Event()

        class Waiting(FakeTts):
            async def synthesize(self, *args, **kwargs):
                try:
                    await asyncio.Event().wait()
                    yield None
                finally:
                    closed.set()

        c = IncrementalSynthesis(Waiting(), IncrementalOptions(0.01, 0.01))
        token = CancellationToken()
        frames = c.frames(
            "answer",
            voice="default",
            language="en",
            cancellation=token,
            is_current=lambda: True,
            progress=DeliveryProgress(),
        )
        try:
            with pytest.raises(IncrementalSynthesisError, match="idle budget"):
                await anext(frames)
            assert closed.is_set() and not c.retirement_pending and not token.is_cancelled
        finally:
            await frames.aclose()
            assert await c.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize("limit", ["MAX_CHUNK_BYTES", "MAX_TOTAL_BYTES", "MAX_TOTAL_FRAMES"])
def test_audio_work_limits_fail_without_retaining_unbounded_pcm(monkeypatch, limit):
    import sam_ambient.core.voice.incremental as module

    monkeypatch.setattr(module, limit, 640 if "BYTES" in limit else 1)
    with pytest.raises(IncrementalSynthesisError, match="PCM limit"):
        asyncio.run(consume(FakeTts(), text="bounded"))


def test_audio_evidence_does_not_mark_text_spoken_or_mutate_retired_records():
    from sam_ambient.core.voice import AssistantDeliveryLedger

    ledger = AssistantDeliveryLedger()
    ledger.start_generation(turn_id="t", generation_id="g", cancellation_id="c")
    ledger.record_generated("g", "The complete authoritative answer.")
    chunk = ledger.queue_chunk("g", "The complete authoritative answer.", 1)
    ledger.mark_playing(chunk, 2)
    assert ledger.record_audio_progress(
        "g", accepted_frames=1, accepted_bytes=640, synthesized_chunks=1
    )
    snapshot = ledger.cancel_unspoken("g", 3)
    assert snapshot.accepted_pcm_bytes == 640 and snapshot.spoken_text == ""
    assert snapshot.unspoken_text == snapshot.generated_text and not snapshot.completed
    assert not ledger.record_audio_progress(
        "g", accepted_frames=99, accepted_bytes=64000, synthesized_chunks=3
    )
    assert ledger.snapshot("g") == snapshot


def test_repeated_cancellation_cannot_leave_a_permanent_busy_coordinator():
    async def scenario():
        entered, cancellation_seen, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class StubbornFirst(FakeTts):
            async def synthesize(self, text, **kwargs):
                if not self.calls:
                    self.calls.append(text)
                    entered.set()
                    while not release.is_set():
                        try:
                            await release.wait()
                        except asyncio.CancelledError:
                            cancellation_seen.set()
                    yield AudioFrame(AudioFormat(), bytes(640), 0, 0)
                else:
                    async for frame in super().synthesize(text, **kwargs):
                        yield frame

        c = IncrementalSynthesis(StubbornFirst(), IncrementalOptions(1, 0.2))
        token = CancellationToken("old")
        frames = c.frames(
            "old",
            voice="default",
            language="en",
            cancellation=token,
            is_current=lambda: True,
            progress=DeliveryProgress(),
        )
        task = asyncio.create_task(anext(frames))
        try:
            await entered.wait()
            token.cancel("first_stop")
            await cancellation_seen.wait()
            task.cancel()  # second stop while the first cleanup waits
            with pytest.raises((OperationCancelled, asyncio.CancelledError)):
                await task
            pending = c._pending
            release.set()
            await asyncio.gather(pending, return_exceptions=True)
            new = c.frames(
                "new",
                voice="default",
                language="en",
                cancellation=CancellationToken(),
                is_current=lambda: True,
                progress=DeliveryProgress(),
            )
            try:
                assert isinstance(await anext(new), AudioFrame)
            finally:
                await new.aclose()
        finally:
            release.set()
            await frames.aclose()
            await c.aclose()

    asyncio.run(scenario())


def test_output_failure_retirement_fences_late_pcm_without_cancelling_authoritative_token():
    async def scenario():
        waiting, release = asyncio.Event(), asyncio.Event()

        class Late(FakeTts):
            async def synthesize(self, *args, **kwargs):
                yield AudioFrame(AudioFormat(), bytes(640), 0, 0)
                waiting.set()
                while not release.is_set():
                    try:
                        await release.wait()
                    except asyncio.CancelledError:
                        pass
                for i in range(1, 3):
                    yield AudioFrame(AudioFormat(), bytes(640), i * 20, i)

        token = CancellationToken("still-authoritative")
        c = IncrementalSynthesis(Late(), IncrementalOptions(1, 0.005))
        progress = DeliveryProgress()
        frames = c.frames(
            "committed",
            voice="default",
            language="en",
            cancellation=token,
            is_current=lambda: True,
            progress=progress,
        )
        try:
            await anext(frames)
            await waiting.wait()
            await frames.aclose()  # output failed; core token is deliberately still live
            assert c.retirement_pending and not token.is_cancelled
            pending = c._pending
            release.set()
            await asyncio.gather(pending, return_exceptions=True)
            assert progress.produced_frames == 1
            assert not progress.source_exhausted and not token.is_cancelled
        finally:
            release.set()
            await c.aclose()
            await frames.aclose()

    asyncio.run(scenario())
