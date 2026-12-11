import asyncio
import subprocess
import sys
import threading
from array import array
from collections.abc import AsyncIterator

import pytest

from sam_ambient.adapters.audio import (
    AudioDeviceError,
    AudioInputOverflow,
    SoundDeviceCapture,
    SoundDeviceOutput,
)
from sam_ambient.adapters.audio import sounddevice as sounddevice_adapter
from sam_ambient.adapters.audio.sounddevice import scale_audio_frame
from sam_ambient.core.turns import CancellationToken, OperationCancelled
from sam_ambient.core.voice import AudioFormat, AudioFrame


def test_text_capable_modules_import_without_portaudio() -> None:
    script = """
import builtins

original_import = builtins.__import__

def import_without_portaudio(name, globals=None, locals=None, fromlist=(), level=0):
    if name == "sounddevice":
        raise OSError("PortAudio library not found")
    return original_import(name, globals, locals, fromlist, level)

builtins.__import__ = import_without_portaudio
import sam_ambient.cli
import sam_ambient.runtime
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        check=False,
        text=True,
        timeout=10,
    )
    assert completed.returncode == 0, completed.stderr


@pytest.mark.parametrize(
    "constructor",
    [SoundDeviceCapture, lambda: SoundDeviceOutput(AudioFormat())],
)
def test_default_audio_adapters_report_missing_portaudio(monkeypatch, constructor) -> None:
    def unavailable(_name: str):
        raise OSError("PortAudio library not found")

    monkeypatch.setattr(sounddevice_adapter, "import_module", unavailable)
    with pytest.raises(AudioDeviceError, match="PortAudio audio backend is unavailable"):
        constructor()


class FakeInputStream:
    def __init__(self, reads: list[tuple[bytes, bool]]) -> None:
        self.reads = reads
        self.started = False
        self.aborted = False
        self.closed = False

    def start(self) -> None:
        self.started = True

    def read(self, _frames: int) -> tuple[bytes, bool]:
        return self.reads.pop(0)

    def abort(self) -> None:
        self.aborted = True

    def close(self) -> None:
        self.closed = True


def test_application_gain_scales_and_saturates_pcm_without_touching_unity() -> None:
    samples = array("h", [-20_000, -1_000, 0, 1_000, 20_000])
    frame = AudioFrame(AudioFormat(), samples.tobytes(), 1, 1)
    assert scale_audio_frame(frame, 1) is frame
    assert array("h", scale_audio_frame(frame, 0).data).tolist() == [0, 0, 0, 0, 0]
    assert array("h", scale_audio_frame(frame, 2).data).tolist() == [
        -32_768,
        -2_000,
        0,
        2_000,
        32_767,
    ]
    with pytest.raises(ValueError, match="between 0 and 2"):
        scale_audio_frame(frame, 2.1)


class BlockingInputStream(FakeInputStream):
    def __init__(self) -> None:
        super().__init__([])
        self.reading = threading.Event()
        self._released = threading.Event()

    def read(self, _frames: int) -> tuple[bytes, bool]:
        self.reading.set()
        self._released.wait(timeout=2)
        return b"\0" * 640, False

    def abort(self) -> None:
        super().abort()
        self._released.set()


def test_repeated_input_cancellation_retains_lease_until_fake_close_completes():
    async def scenario():
        class SlowClose(BlockingInputStream):
            def __init__(self):
                super().__init__()
                self.closing = threading.Event()
                self.release_close = threading.Event()

            def close(self):
                self.closing.set()
                self.release_close.wait(timeout=2)
                super().close()

        stream = SlowClose()
        capture = SoundDeviceCapture(stream_factory=lambda **_: stream)
        token = CancellationToken()

        async def read():
            async for _ in capture.frames(token):
                pass

        task = asyncio.create_task(read())
        try:
            assert await asyncio.to_thread(stream.reading.wait, 0.5)
            token.cancel("ptt_release")
            assert await asyncio.to_thread(stream.closing.wait, 0.5)
            task.cancel()  # A focus/owner cancellation while close is already running.
            for _ in range(4):
                await asyncio.sleep(0)
            assert not task.done(), "Capture ownership must outlive physical adapter cleanup"
        finally:
            stream.release_close.set()
            await asyncio.gather(task, return_exceptions=True)
        assert stream.closed

    asyncio.run(scenario())


class FakeOutputStream:
    def __init__(self, *, underflow: bool = False) -> None:
        self.underflow = underflow
        self.started = False
        self.stopped = False
        self.aborted = False
        self.closed = False
        self.writes: list[bytes] = []

    def start(self) -> None:
        self.started = True

    def write(self, data: bytes) -> bool:
        self.writes.append(data)
        return self.underflow

    def stop(self) -> None:
        self.stopped = True

    def abort(self) -> None:
        self.aborted = True

    def close(self) -> None:
        self.closed = True


class BlockingOutputStream(FakeOutputStream):
    def __init__(self) -> None:
        super().__init__()
        self.writing = threading.Event()
        self._released = threading.Event()

    def write(self, data: bytes) -> bool:
        self.writing.set()
        self._released.wait(timeout=2)
        return super().write(data)

    def abort(self) -> None:
        super().abort()
        self._released.set()


def test_capture_reads_fixed_frames_and_surfaces_overflow() -> None:
    async def scenario() -> None:
        stream = FakeInputStream([(b"\0" * 640, False), (b"\0" * 640, True)])
        capture = SoundDeviceCapture(
            stream_factory=lambda **_options: stream,
            clock_ms=iter((10, 30)).__next__,
        )
        frames = capture.frames(CancellationToken("capture"))

        first = await anext(frames)
        assert first.sequence == 0
        assert first.monotonic_ms == 10
        with pytest.raises(AudioInputOverflow):
            await anext(frames)
        assert stream.started and stream.aborted and stream.closed

    asyncio.run(scenario())


def test_capture_cancellation_aborts_and_closes_blocking_stream() -> None:
    async def scenario() -> None:
        stream = BlockingInputStream()
        capture = SoundDeviceCapture(stream_factory=lambda **_options: stream)
        token = CancellationToken("capture-cancel")

        async def consume() -> None:
            async for _frame in capture.frames(token):
                pass

        consumer = asyncio.create_task(consume())
        await asyncio.to_thread(stream.reading.wait, 1)
        token.cancel("barge-in")
        with pytest.raises(OperationCancelled):
            await consumer
        assert stream.aborted and stream.closed

    asyncio.run(scenario())


def test_output_plays_in_order_and_recovers_underflow() -> None:
    async def source(audio_format: AudioFormat) -> AsyncIterator[AudioFrame]:
        yield AudioFrame(audio_format, b"\0\0", monotonic_ms=0, sequence=0)
        yield AudioFrame(audio_format, b"\1\0", monotonic_ms=1, sequence=1)

    async def scenario() -> None:
        audio_format = AudioFormat(sample_rate_hz=1_000)
        normal = FakeOutputStream()
        output = SoundDeviceOutput(
            audio_format,
            stream_factory=lambda **_options: normal,
        )
        await output.play(source(audio_format), CancellationToken("play"))
        assert normal.writes == [b"\0\0", b"\1\0"]
        assert normal.stopped and normal.closed and not normal.aborted

        broken = FakeOutputStream(underflow=True)
        output = SoundDeviceOutput(
            audio_format,
            stream_factory=lambda **_options: broken,
        )
        await output.play(source(audio_format), CancellationToken("underflow"))
        assert broken.writes == normal.writes
        assert broken.stopped and broken.closed and not broken.aborted

    asyncio.run(scenario())


def test_output_waits_for_synthesis_before_starting_and_uses_default_device():
    async def scenario():
        stream = FakeOutputStream()
        options = {}

        def factory(**kwargs):
            options.update(kwargs)
            return stream

        audio_format = AudioFormat()

        async def source():
            assert not stream.started
            await asyncio.sleep(0)
            assert not stream.started
            yield AudioFrame(audio_format, b"\0\0", 0, 0)

        await SoundDeviceOutput(audio_format, stream_factory=factory).play(
            source(), CancellationToken("delayed-synthesis")
        )
        assert options["device"] is None
        assert stream.started and stream.stopped and not stream.aborted

    asyncio.run(scenario())


def test_cancellation_while_draining_last_frame_is_not_reported_as_completed():
    async def scenario():
        token = CancellationToken("last-frame")

        class Stream(FakeOutputStream):
            def stop(self):
                super().stop()
                token.cancel("interruption during drain")

        audio_format = AudioFormat()
        stream = Stream()

        async def source():
            yield AudioFrame(audio_format, b"\0\0", 0, 0)

        with pytest.raises(OperationCancelled):
            await SoundDeviceOutput(audio_format, stream_factory=lambda **_: stream).play(
                source(), token
            )
        assert stream.closed and stream.aborted

    asyncio.run(scenario())


def test_output_cancellation_aborts_and_closes_blocking_stream() -> None:
    async def source(audio_format: AudioFormat) -> AsyncIterator[AudioFrame]:
        yield AudioFrame(audio_format, b"\0\0", monotonic_ms=0, sequence=0)

    async def scenario() -> None:
        audio_format = AudioFormat(sample_rate_hz=1_000)
        stream = BlockingOutputStream()
        output = SoundDeviceOutput(
            audio_format,
            stream_factory=lambda **_options: stream,
        )
        token = CancellationToken("play-cancel")

        playback = asyncio.create_task(output.play(source(audio_format), token))
        await asyncio.to_thread(stream.writing.wait, 1)
        assert token.cancel("barge-in") is True
        assert token.cancel("again") is False
        with pytest.raises(OperationCancelled) as caught:
            await playback
        assert caught.value.cancellation_id == "play-cancel"
        assert stream.aborted and stream.closed and not stream.stopped

    asyncio.run(scenario())


def test_output_rejects_format_changes_and_wraps_open_failures() -> None:
    async def source(audio_format: AudioFormat) -> AsyncIterator[AudioFrame]:
        yield AudioFrame(audio_format, b"\0\0", monotonic_ms=0, sequence=0)

    async def scenario() -> None:
        expected = AudioFormat(sample_rate_hz=1_000)
        stream = FakeOutputStream()
        output = SoundDeviceOutput(expected, stream_factory=lambda **_options: stream)
        with pytest.raises(AudioDeviceError, match="format changed"):
            await output.play(
                source(AudioFormat(sample_rate_hz=2_000)),
                CancellationToken("format"),
            )
        assert stream.aborted and stream.closed

        def fail_open(**_options):
            raise OSError("device unavailable")

        broken = SoundDeviceOutput(expected, stream_factory=fail_open)
        with pytest.raises(AudioDeviceError, match="failed to open audio output"):
            await broken.play(source(expected), CancellationToken("open"))

    asyncio.run(scenario())


def test_output_observes_only_accepted_pcm_in_bounded_blocks():
    async def scenario():
        audio_format = AudioFormat(sample_rate_hz=1_000)
        stream = FakeOutputStream()
        observed = []
        pcm = array("h", [1_000] * 40 + [0] * 40 + [5_000] * 25).tobytes()

        async def source():
            # A whole utterance may be synthesized before the output pulls it.
            assert observed == []
            yield AudioFrame(audio_format, pcm, 0, 99)

        async def accepted(frame):
            assert stream.writes[-1] == frame.data
            assert stream.started and not stream.stopped
            observed.append(frame)

        await SoundDeviceOutput(audio_format, stream_factory=lambda **_: stream).play(
            source(), CancellationToken("observed"), on_frame=accepted
        )
        assert b"".join(frame.data for frame in observed) == pcm
        assert [frame.duration_ms for frame in observed] == [20] * 5 + [5]
        assert [frame.sequence for frame in observed] == list(range(6))
        assert stream.stopped and stream.closed

    asyncio.run(scenario())


def test_delayed_or_cancelled_write_never_reports_unaccepted_audio():
    async def scenario():
        stream = BlockingOutputStream()
        token = CancellationToken("delayed-write")
        observed = []

        async def source():
            yield AudioFrame(AudioFormat(), b"\1\0" * 320, 0, 0)

        async def accepted(frame):
            observed.append(frame)

        task = asyncio.create_task(
            SoundDeviceOutput(AudioFormat(), stream_factory=lambda **_: stream).play(
                source(), token, on_frame=accepted
            )
        )
        try:
            assert await asyncio.to_thread(stream.writing.wait, 1)
            assert observed == []
            token.cancel("owner stop")
            with pytest.raises(OperationCancelled):
                await task
            assert observed == []
        finally:
            stream.abort()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_optional_meter_failure_cannot_abort_delivery():
    async def scenario():
        stream = FakeOutputStream()

        async def source():
            for sequence in range(3):
                yield AudioFrame(AudioFormat(), b"\1\0" * 320, sequence * 20, sequence)

        async def unavailable(_frame):
            raise RuntimeError("optional visual observer unavailable")

        await SoundDeviceOutput(AudioFormat(), stream_factory=lambda **_: stream).play(
            source(), CancellationToken("optional-meter"), on_frame=unavailable
        )
        assert len(stream.writes) == 3
        assert stream.stopped and not stream.aborted

    asyncio.run(scenario())


def test_output_token_cancellation_from_last_write_retires_the_stream() -> None:
    async def scenario() -> None:
        stream = FakeOutputStream()
        audio_format = AudioFormat(sample_rate_hz=1_000)
        output = SoundDeviceOutput(audio_format, stream_factory=lambda **_: stream)
        token = CancellationToken("observed-stop")

        async def source() -> AsyncIterator[AudioFrame]:
            yield AudioFrame(audio_format, b"\0" * 80, monotonic_ms=0, sequence=0)

        async def stop_after_first_write(_frame: AudioFrame) -> None:
            token.cancel("stop_speaking")

        with pytest.raises(OperationCancelled) as stopped:
            await output.play(source(), token, on_frame=stop_after_first_write)
        assert stopped.value.cancellation_id == "observed-stop"
        assert stopped.value.reason == "stop_speaking"
        assert len(stream.writes) == 1
        assert stream.aborted and stream.closed and not stream.stopped

    asyncio.run(scenario())
