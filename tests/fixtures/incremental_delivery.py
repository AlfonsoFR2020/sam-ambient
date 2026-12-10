"""Deterministic discrete-event timing, not wall-clock or acoustic performance."""

import asyncio
import heapq

from sam_ambient.core.turns import CancellationToken, OperationCancelled
from sam_ambient.core.voice import AudioFormat, AudioFrame
from sam_ambient.core.voice.incremental import (
    DeliveryProgress,
    IncrementalOptions,
    IncrementalSynthesis,
)
from sam_ambient.core.voice.text import speech_text


class VirtualClock:
    def __init__(self):
        self.now = 0
        self._events = []
        self._serial = 0

    async def sleep(self, ms):
        future = asyncio.get_running_loop().create_future()
        self._serial += 1
        heapq.heappush(self._events, (self.now + ms, self._serial, future))
        await future

    async def run(self, coroutine):
        task = asyncio.create_task(coroutine)
        try:
            for _ in range(20000):
                # Let bounded queue/producer bookkeeping settle before advancing
                # virtual time. No real sleep, worker or hardware is involved.
                for _ in range(24):
                    await asyncio.sleep(0)
                    if task.done():
                        return task.result()
                while self._events and self._events[0][2].done():
                    heapq.heappop(self._events)
                if not self._events:
                    raise AssertionError("fake scheduling stalled without a timed event")
                stamp = self._events[0][0]
                self.now = stamp
                while self._events and self._events[0][0] == stamp:
                    _, _, future = heapq.heappop(self._events)
                    if not future.done():
                        future.set_result(None)
            raise AssertionError("synthetic event count exceeded")
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


class SimulatedTts:
    def __init__(self, clock, *, per_char=2, fail_call=0):
        self.clock, self.per_char, self.fail_call = clock, per_char, fail_call
        self.calls = 0

    async def synthesize(self, text, *, voice, language, cancellation):
        self.calls += 1
        await self.clock.sleep(80 + self.per_char * len(text))
        cancellation.raise_if_cancelled()
        if self.calls == self.fail_call:
            raise RuntimeError("synthetic synthesis failure")
        # Equal total PCM for equal text: 1 ms / code point. This deliberately
        # models mechanics, not language, cadence or a real TTS model.
        for sequence, start in enumerate(range(0, len(text), 20)):
            cancellation.raise_if_cancelled()
            count = min(20, len(text) - start)
            yield AudioFrame(AudioFormat(), bytes(count * 32), self.clock.now, sequence)


async def measure(
    text,
    *,
    incremental,
    per_char=2,
    output_scale=1,
    cancel_after=0,
    fail_call=0,
    fail_output_after=0,
):
    clock = VirtualClock()
    tts = SimulatedTts(clock, per_char=per_char, fail_call=fail_call)
    token = CancellationToken("synthetic")
    progress = DeliveryProgress()
    coordinator = IncrementalSynthesis(tts, IncrementalOptions()) if incremental else None
    first = last = cancelled_at = None
    accepted_frames = accepted_bytes = 0
    exhausted = False
    projection = speech_text(text)

    async def delivery():
        nonlocal first, last, cancelled_at, accepted_frames, accepted_bytes, exhausted
        frames = (
            coordinator.frames(
                projection,
                voice="default",
                language="en",
                cancellation=token,
                is_current=lambda: True,
                progress=progress,
            )
            if coordinator
            else tts.synthesize(projection, voice="default", language="en", cancellation=token)
        )
        status = "completed"
        try:
            async for frame in frames:
                token.raise_if_cancelled()
                await clock.sleep(round(frame.duration_ms * output_scale))
                token.raise_if_cancelled()
                if coordinator:
                    assert progress.accepted(frame)
                accepted_frames += 1
                accepted_bytes += len(frame.data)
                first = clock.now if first is None else first
                last = clock.now
                if cancel_after and accepted_frames == cancel_after:
                    cancelled_at = clock.now
                    token.cancel("synthetic_stop")
                if fail_output_after and accepted_frames == fail_output_after:
                    raise RuntimeError("synthetic output failure")
            token.raise_if_cancelled()
            exhausted = True
            await clock.sleep(50)  # simulated drain; never an acoustic timestamp
        except (OperationCancelled, asyncio.CancelledError):
            status = "cancelled"
        except Exception:
            status = "failed_after_audio" if accepted_bytes else "failed_before_audio"
        finally:
            await frames.aclose()
            if coordinator:
                assert await coordinator.aclose()
        return status

    status = await clock.run(delivery())
    return {
        "mode": "incremental" if incremental else "whole_answer",
        "status": status,
        "clock_basis": "discrete_event_simulation",
        "committed_projection_chars": len(projection),
        "first_accepted_pcm_ms": first,
        "last_accepted_pcm_ms": last,
        "final_output_boundary_ms": clock.now if exhausted else None,
        "synthesis_calls": tts.calls,
        "accepted_frames": accepted_frames,
        "accepted_bytes": accepted_bytes,
        "chunk_count": progress.chunks if coordinator else 1,
        "peak_queue_items": progress.peak_queue_items,
        "peak_queue_pcm_bytes": progress.peak_queue_bytes,
        "peak_chunks_ahead": progress.peak_chunks_ahead,
        "cancellation_ms": cancelled_at,
        "cancel_to_last_accept_ms": None if cancelled_at is None else last - cancelled_at,
        "fallbacks": 0,
    }


async def acceptance_matrix():
    long_en = (
        "A committed answer can be divided into natural sentences "
        "while its exact history stays intact. "
        "The next paragraph develops the explanation and remains part of the same turn.\n\n"
    ) * 8
    long_es = (
        "Una respuesta ya confirmada puede dividirse sin perder el texto original ni su identidad. "
        "La siguiente parte continúa la explicación y conserva la misma conversación.\n\n"
    ) * 8
    results = []
    for case, text, per_char, output_scale in (
        ("short", "Sí, claro.", 2, 1),
        ("long_en", long_en, 2, 1),
        ("long_es", long_es, 2, 1),
        ("slow_synthesis", long_en, 10, 1),
        ("slow_output", long_es, 1, 5),
        ("unpunctuated", "palabra " * 300, 2, 1),
        (
            "structured",
            "**Sam** [reference](https://example.test)\n```py\nx = 3.14\n```\n" * 12,
            2,
            1,
        ),
    ):
        pair = [
            await measure(text, incremental=enabled, per_char=per_char, output_scale=output_scale)
            for enabled in (False, True)
        ]
        assert all(r["status"] == "completed" for r in pair)
        assert pair[0]["accepted_bytes"] == pair[1]["accepted_bytes"]
        assert pair[1]["first_accepted_pcm_ms"] <= pair[0]["first_accepted_pcm_ms"]
        results.append({"case": case, "comparison": pair})
    negative = []
    for name, options in (
        ("cancel_during_output", {"cancel_after": 1}),
        ("cancel_late", {"cancel_after": 40}),
        ("failure_before_pcm", {"fail_call": 1}),
        ("failure_after_audio", {"fail_call": 3}),
        ("output_failure", {"fail_output_after": 10}),
    ):
        value = await measure(long_en, incremental=True, **options)
        assert value["status"] != "completed" and value["fallbacks"] == 0
        if options.get("cancel_after"):
            assert value["cancel_to_last_accept_ms"] == 0
        negative.append({"case": name, **value})
    return {
        "schema": 1,
        "baseline_dev": "cc69bc2b90eac4068c929af4beb1bb95705b14af",
        "simulated_comparisons": results,
        "negative_cases": negative,
        "limitations": (
            "Fake work costs and virtual acceptance/drain only; no physical latency, "
            "acoustic completion, bilingual quality or production performance acceptance."
        ),
    }
