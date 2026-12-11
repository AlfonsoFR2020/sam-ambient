"""Opt-in committed-text synthesis, subordinate to the existing single output.

No capture, device, model, thread, history or turn authority. One producer owns
one TTS iterator; a two-chunk credit window and four-item queue bound lookahead.
The caller must close the frame iterator on output failure and retain this
coordinator until noncooperative retirement actually completes.
"""

from __future__ import annotations

import asyncio
import math
import re
import struct
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace

from sam_ambient.core.turns import CancellationToken, OperationCancelled
from sam_ambient.core.voice.interfaces import TextToSpeech
from sam_ambient.core.voice.models import AudioFrame, SampleFormat

MAX_TEXT_CHARS = 64_000
MAX_CHUNKS = 256
MAX_CHUNK_CHARS = 320
QUEUE_ITEMS = 4
CHUNK_WINDOW = 2
MAX_FRAME_BYTES = 8192
MAX_CHUNK_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_TOTAL_FRAMES = 65_536
_SENTENCE_TERMINALS = ".!?\u3002\uff01\uff1f"
_QUOTE_CLOSERS = "\"'\u201d\u2019\u00bb)]"
_ABBREVIATIONS = frozenset(
    {
        "mr",
        "mrs",
        "ms",
        "dr",
        "dra",
        "sr",
        "sra",
        "srta",
        "prof",
        "ud",
        "uds",
        "etc",
        "e.g",
        "i.e",
        "p.ej",
        "ee.uu",
        "vs",
    }
)


class IncrementalSynthesisError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class IncrementalOptions:
    idle_timeout_s: float = 45.0
    retire_grace_s: float = 0.05

    def __post_init__(self):
        for value, limit in ((self.idle_timeout_s, 45), (self.retire_grace_s, 0.25)):
            if type(value) not in (int, float) or not 0 < value <= limit:
                raise ValueError("positive bounded synthesis/retirement wait required")


def speech_chunks(text: str) -> tuple[str, ...]:
    """Partition an already normalized speech projection; never rewrite it.

    Sentence punctuation is preferred, clauses/whitespace are fallback boundaries.
    Abbreviations, decimals and internal URL punctuation do not end sentences.
    Pathological unbroken tokens are split at the hard code-point bound.
    """
    if not isinstance(text, str) or len(text) > MAX_TEXT_CHARS:
        raise ValueError("committed speech projection exceeds its bounded limit")
    if not text.strip():
        return ()
    chunks = []
    start = 0
    while start < len(text):
        limit = min(len(text), start + MAX_CHUNK_CHARS)
        if limit == len(text):
            end = limit
        else:
            sentences, clauses, spaces = [], [], []
            for i in range(start, limit):
                char = text[i]
                if char.isspace():
                    spaces.append(i + 1)
                if char not in _SENTENCE_TERMINALS + ";,:":
                    continue
                end_punctuation = i + 1
                while end_punctuation < limit and text[end_punctuation] in _QUOTE_CLOSERS:
                    end_punctuation += 1
                if end_punctuation < len(text) and not text[end_punctuation].isspace():
                    continue
                if char == ".":
                    token = re.search(r"[\w.]+$", text[start:i], re.UNICODE)
                    word = token.group().casefold() if token else ""
                    if word in _ABBREVIATIONS or (len(word) == 1 and word.isalpha()):
                        continue
                if end_punctuation < limit and text[end_punctuation].isspace():
                    end_punctuation += 1
                if end_punctuation - start >= 48:
                    (sentences if char in _SENTENCE_TERMINALS else clauses).append(end_punctuation)
            candidates = sentences or clauses or spaces
            target = start + (160 if not chunks else 240)
            eligible = [p for p in candidates if p >= min(target, limit)]
            end = eligible[0] if eligible else (candidates[-1] if candidates else limit)
        part = text[start:end]
        if not part.strip():
            raise ValueError("speech projection contains an oversized whitespace region")
        chunks.append(part)
        if len(chunks) > MAX_CHUNKS:
            raise ValueError("speech chunk count exceeds its bounded limit")
        start = end
    return tuple(chunks)


@dataclass(slots=True)
class DeliveryProgress:
    chunks: int = 0
    synthesized_chunks: int = 0
    produced_frames: int = 0
    produced_bytes: int = 0
    accepted_frames: int = 0
    accepted_bytes: int = 0
    peak_queue_items: int = 0
    peak_queue_bytes: int = 0
    peak_chunks_ahead: int = 0
    source_exhausted: bool = False
    _accepted_sequence: int = -1
    _format: object = None

    def accepted(self, frame: AudioFrame) -> bool:
        if frame.sequence <= self._accepted_sequence:
            return False  # repeated/late telemetry is never counted twice
        if (
            frame.format != self._format
            or self.accepted_bytes + len(frame.data) > self.produced_bytes
        ):
            return False
        self._accepted_sequence = frame.sequence
        self.accepted_frames += 1
        self.accepted_bytes += len(frame.data)
        return True

    @property
    def fully_accepted(self):
        return (
            self.source_exhausted
            and self.produced_bytes > 0
            and self.accepted_bytes == self.produced_bytes
        )


@dataclass(frozen=True, slots=True)
class _EndChunk:
    index: int


class IncrementalSynthesis:
    def __init__(self, tts: TextToSpeech, options: IncrementalOptions):
        if not isinstance(options, IncrementalOptions):
            raise ValueError("explicit incremental options required")
        self.tts, self.options = tts, options
        self._pending: asyncio.Task | None = None
        self._busy = self._closed = False

    @property
    def retirement_pending(self):
        return self._pending is not None and not self._pending.done()

    def _retired(self, task):
        if not task.cancelled():
            task.exception()
        if self._pending is task:
            self._pending = None

    async def _retire(self, task):
        if task is not None and not task.done():
            if not task.cancelling():
                task.cancel()
            await asyncio.wait((task,), timeout=self.options.retire_grace_s)

    async def aclose(self) -> bool:
        self._closed = True
        await self._retire(self._pending)
        return not self.retirement_pending

    async def frames(
        self,
        text: str,
        *,
        voice: str,
        language: str,
        cancellation: CancellationToken,
        is_current: Callable[[], bool],
        progress: DeliveryProgress,
    ) -> AsyncIterator[AudioFrame]:
        cancellation.raise_if_cancelled()
        if self._closed or self._busy or self.retirement_pending:
            raise IncrementalSynthesisError("previous synthesis is unavailable or still retiring")
        chunks = speech_chunks(text)  # all limits checked before admitting any synthesis
        if not chunks:
            raise IncrementalSynthesisError("no speech-ready text")
        self._busy = True
        queue: asyncio.Queue[AudioFrame | _EndChunk] = asyncio.Queue(QUEUE_ITEMS)
        credits = asyncio.Semaphore(CHUNK_WINDOW)
        queued_bytes = ahead = 0
        retired = False

        def current():
            cancellation.raise_if_cancelled()
            if retired or not is_current() or self._closed:
                raise OperationCancelled(cancellation.cancellation_id, "delivery_retired")

        async def put(value):
            nonlocal queued_bytes
            current()
            await queue.put(value)
            current()
            if isinstance(value, AudioFrame):
                queued_bytes += len(value.data)
            progress.peak_queue_items = max(progress.peak_queue_items, queue.qsize())
            progress.peak_queue_bytes = max(progress.peak_queue_bytes, queued_bytes)

        async def produce():
            nonlocal ahead
            sequence = samples = 0
            origin_ms = None
            for index, chunk in enumerate(chunks):
                await credits.acquire()
                current()
                ahead += 1
                progress.peak_chunks_ahead = max(progress.peak_chunks_ahead, ahead)
                progress.chunks += 1
                iterator = self.tts.synthesize(
                    chunk, voice=voice, language=language, cancellation=cancellation
                )
                chunk_bytes = 0
                source_sequence = source_ms = -1
                try:
                    async for frame in iterator:
                        current()
                        if not isinstance(frame, AudioFrame) or len(frame.data) > MAX_FRAME_BYTES:
                            raise IncrementalSynthesisError("invalid or oversized synthesis frame")
                        if (
                            not 8000 <= frame.format.sample_rate_hz <= 48000
                            or frame.format.channels not in (1, 2)
                            or frame.duration_ms > 100
                            or frame.sequence <= source_sequence
                            or frame.monotonic_ms < source_ms
                            or frame.dropped_before
                        ):
                            raise IncrementalSynthesisError(
                                "unsupported or discontinuous synthesis PCM"
                            )
                        if frame.format.sample_format is SampleFormat.PCM_F32LE and any(
                            not math.isfinite(v) or abs(v) > 1
                            for (v,) in struct.iter_unpack("<f", frame.data)
                        ):
                            raise IncrementalSynthesisError("invalid floating-point synthesis PCM")
                        source_sequence, source_ms = frame.sequence, frame.monotonic_ms
                        if progress._format is None:
                            progress._format = frame.format
                            origin_ms = frame.monotonic_ms
                        if frame.format != progress._format:
                            raise IncrementalSynthesisError(
                                "synthesis format changed between chunks"
                            )
                        chunk_bytes += len(frame.data)
                        if (
                            chunk_bytes > MAX_CHUNK_BYTES
                            or progress.produced_bytes + len(frame.data) > MAX_TOTAL_BYTES
                            or sequence >= MAX_TOTAL_FRAMES
                        ):
                            raise IncrementalSynthesisError("synthesis PCM limit exceeded")
                        frame = replace(
                            frame,
                            sequence=sequence,
                            monotonic_ms=origin_ms + samples * 1000 // frame.format.sample_rate_hz,
                        )
                        sequence += 1
                        samples += frame.sample_count
                        progress.produced_frames += 1
                        progress.produced_bytes += len(frame.data)
                        await put(frame)
                    current()
                    if not chunk_bytes:
                        raise IncrementalSynthesisError("synthesis returned no PCM for a chunk")
                    progress.synthesized_chunks += 1
                    await put(_EndChunk(index))
                except (OperationCancelled, asyncio.CancelledError, IncrementalSynthesisError):
                    raise
                except Exception as error:
                    raise IncrementalSynthesisError("chunk synthesis failed") from error
                finally:
                    close = getattr(iterator, "aclose", None)
                    if close is not None:
                        await close()

        loop = asyncio.get_running_loop()
        cancelled = loop.create_future()

        def notify(_reason):
            def signal():
                if not cancelled.done():
                    cancelled.set_result(None)

            loop.call_soon_threadsafe(signal)

        remove = cancellation.add_callback(notify)
        producer = self._pending = asyncio.create_task(produce())

        def finished(task):
            self._retired(task)
            if retired:
                while not queue.empty():
                    queue.get_nowait()

        producer.add_done_callback(finished)
        take = None
        try:
            while True:
                current()
                if producer.done():
                    producer.result()
                    if queue.empty():
                        progress.source_exhausted = True
                        return
                take = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait(
                    (take, producer, cancelled),
                    timeout=self.options.idle_timeout_s,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                current()
                if producer.done():
                    producer.result()
                if take not in done:
                    if producer.done() and not queue.empty():
                        value = await take
                    elif producer.done():
                        take.cancel()
                        await asyncio.gather(take, return_exceptions=True)
                        take = None
                        progress.source_exhausted = True
                        return
                    else:
                        raise IncrementalSynthesisError("synthesis idle budget exhausted")
                else:
                    value = take.result()
                take = None
                if isinstance(value, _EndChunk):
                    ahead -= 1
                    credits.release()
                    continue
                queued_bytes -= len(value.data)
                current()
                yield value
        finally:
            retired = True  # delivery revocation, never cancellation of the core token
            remove()
            cancelled.cancel()
            if take is not None:
                take.cancel()
            if not producer.done() and not producer.cancelling():
                producer.cancel()
            try:
                if take is not None:
                    await asyncio.gather(take, return_exceptions=True)
                await self._retire(producer)
            finally:
                # Repeated owner cancellation may interrupt the bounded wait.
                # Keep the producer retirement slot, but never strand the busy
                # latch or queued PCM after actual retirement has completed.
                while not queue.empty():
                    queue.get_nowait()
                self._busy = False
