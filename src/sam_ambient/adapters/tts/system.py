"""Real local TTS through an installed operating-system speech command."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import os
import re
import shutil
import tempfile
import time
import wave
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from uuid import uuid4

from sam_ambient.adapters.tts._operation import SpeechOperation
from sam_ambient.core.cleanup import CleanupOutcome, CleanupState
from sam_ambient.core.turns import CancellationToken, OperationCancelled
from sam_ambient.core.voice import AudioFormat, AudioFrame, SampleFormat
from sam_ambient.core.voice.speech import (
    SpeechCapabilities,
    SpeechVoice,
    VoiceSelection,
    select_voice,
)

log = logging.getLogger(__name__)

_MAX_TEXT_CHARS = 4_000
_MAX_WAVE_BYTES = 32 * 1024 * 1024
_MAX_ERROR_BYTES = 16 * 1024


class TextToSpeechUnavailable(RuntimeError):
    pass


class TextToSpeechError(RuntimeError):
    pass


class SystemTextToSpeech:
    """Synthesize PCM using Windows System.Speech or an external eSpeak process."""

    max_synthesis_chars = _MAX_TEXT_CHARS

    def __init__(
        self,
        command: Sequence[str] | None = None,
        *,
        backend_id: str | None = None,
        audio_format: AudioFormat | None = None,
        timeout_s: float = 45.0,
        cleanup_wait_s: float = 0.25,
    ) -> None:
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("TTS timeout must be positive")
        if command is None:
            discovered_command, discovered_backend, discovered_format = _discover_backend()
        else:
            discovered_command = tuple(command)
            discovered_backend = "custom-system-tts"
            discovered_format = AudioFormat()
        self.command = tuple(discovered_command)
        if not self.command or any(not item or "\x00" in item for item in self.command):
            raise TextToSpeechUnavailable("no supported system TTS backend was found")
        self.backend_id = backend_id or discovered_backend
        self.audio_format = audio_format or discovered_format
        self.timeout_s = timeout_s
        if not math.isfinite(cleanup_wait_s) or not 0 <= cleanup_wait_s <= 1:
            raise ValueError("TTS cleanup wait must be between zero and one second")
        self.cleanup_wait_s = cleanup_wait_s
        self._operation: SpeechOperation | None = None
        self._last_cleanup = CleanupOutcome(
            str(uuid4()), CleanupState.COMPLETED, None, None, True, True
        )
        self._processes: set[asyncio.subprocess.Process] = set()
        self._closed = False
        self.capabilities = SpeechCapabilities(
            voice_enumeration=self.backend_id == "windows-system-speech"
        )
        self.last_selection: VoiceSelection | None = None
        self._voices: tuple[SpeechVoice, ...] | None = None
        self._default_voice = SpeechVoice("default", "auto")
        self.voice_inventory_failed = False
        self.voice_inventory_issue: str | None = None
        self._voice_inventory_lock = asyncio.Lock()

    @property
    def cached_voices(self) -> tuple[SpeechVoice, ...] | None:
        """Inventory already observed by this adapter, without launching a command."""
        return self._voices

    async def list_voices(self) -> tuple[SpeechVoice, ...]:
        async with self._voice_inventory_lock:
            return await self._list_voices(refresh=False)

    async def refresh_voices(
        self, cancellation: CancellationToken | None = None
    ) -> tuple[SpeechVoice, ...]:
        """Explicit owner inspection. No synthesis and no output device."""
        async with self._voice_inventory_lock:
            return await self._list_voices(refresh=True, cancellation=cancellation)

    async def _list_voices(
        self, *, refresh: bool, cancellation: CancellationToken | None = None
    ) -> tuple[SpeechVoice, ...]:
        if self._closed:
            raise TextToSpeechUnavailable("system TTS is closed")
        if not self.capabilities.voice_enumeration:
            return ()  # External eSpeak resolves its own installed language voices.
        if self._voices is not None and not refresh:
            return self._voices
        try:
            raw = await self._request(
                (*self.command, "-ListVoices"),
                None,
                None,
                cancellation,
                timeout_s=min(self.timeout_s, 2.0 if refresh else 5.0),
                maximum=_MAX_ERROR_BYTES,
            )
        except (OSError, TextToSpeechError) as error:
            self.voice_inventory_failed = True
            detail = str(error)
            self.voice_inventory_issue = (
                "runtime"
                if isinstance(error, OSError) or "SAM_SPEECH_RUNTIME" in detail
                else "initialization"
                if "SAM_SPEECH_INITIALIZATION" in detail
                else "enumeration"
            )
            raise
        if self._closed:
            raise TextToSpeechUnavailable("system TTS is closed")
        try:
            inventory = json.loads(raw)
            default = SpeechVoice(**inventory["default"])
            voices = tuple(SpeechVoice(**item) for item in inventory["voices"])
        except (KeyError, TypeError, ValueError) as error:
            self.voice_inventory_failed = True
            self.voice_inventory_issue = "enumeration"
            raise TextToSpeechError("The local speech voice list could not be read") from error
        self._default_voice = default
        self._voices = voices
        self.voice_inventory_failed = False
        self.voice_inventory_issue = None
        return self._voices

    async def synthesize(
        self,
        text: str,
        *,
        voice: str,
        language: str,
        cancellation: CancellationToken,
    ) -> AsyncIterator[AudioFrame]:
        if self._closed:
            raise RuntimeError("TTS adapter is closed")
        normalized = " ".join(text.split())
        if not normalized:
            raise ValueError("TTS text must be non-blank")
        if len(normalized) > _MAX_TEXT_CHARS:
            raise ValueError("TTS text exceeds 4000 characters")
        cancellation.raise_if_cancelled()
        task = asyncio.current_task()
        assert task is not None
        loop = asyncio.get_running_loop()
        remove = cancellation.add_callback(lambda _reason: loop.call_soon_threadsafe(task.cancel))
        try:
            voices = await self.list_voices()
        except asyncio.CancelledError as error:
            if cancellation.is_cancelled:
                raise OperationCancelled(cancellation.cancellation_id, "cancelled") from error
            raise
        finally:
            remove()
        cancellation.raise_if_cancelled()
        selection = select_voice(voices, language, voice, self._default_voice)
        if self.backend_id in {"espeak", "espeak-ng"}:
            selection = VoiceSelection(
                language,
                SpeechVoice(self.backend_id, ""),
                "external backend selects the voice; effective locale unavailable",
            )
        try:
            wave_bytes = await self._synthesize_wave(normalized, cancellation, selection=selection)
        except TextToSpeechError as error:
            if (
                self.backend_id != "windows-system-speech"
                or "SAM_SPEECH_VOICE_SELECTION" not in str(error)
            ):
                raise
            # An installed voice can disappear between inventory and SelectVoice.
            # This failure occurs before synthesis or playback can emit any PCM.
            cancellation.raise_if_cancelled()
            try:
                current = await self.refresh_voices(cancellation)
            except (OSError, TextToSpeechError, TextToSpeechUnavailable) as refresh_error:
                raise TextToSpeechError(
                    "Windows voice selection failed and inventory could not be refreshed"
                ) from refresh_error
            recovered = select_voice(current, language, voice, self._default_voice)
            if recovered.voice.voice_id == selection.voice.voice_id:
                raise TextToSpeechError(
                    "Windows could not select the listed speech voice"
                ) from error
            selection = recovered
            wave_bytes = await self._synthesize_wave(normalized, cancellation, selection=selection)
        cancellation.raise_if_cancelled()
        if self._closed:
            raise OperationCancelled(cancellation.cancellation_id, "tts_revoked")
        pcm = self._decode_wave(wave_bytes)
        self.last_selection = selection
        log.info(
            "TTS language=%s voice=%s locale=%s selection=%s",
            language,
            selection.voice.voice_id,
            selection.voice.locale,
            selection.reason,
        )
        samples_per_frame = self.audio_format.samples_for_ms(20)
        bytes_per_chunk = samples_per_frame * self.audio_format.bytes_per_frame
        started_ms = time.monotonic_ns() // 1_000_000
        for sequence, offset in enumerate(range(0, len(pcm), bytes_per_chunk)):
            cancellation.raise_if_cancelled()
            if self._closed:
                raise OperationCancelled(cancellation.cancellation_id, "tts_revoked")
            yield AudioFrame(
                self.audio_format,
                pcm[offset : offset + bytes_per_chunk],
                monotonic_ms=started_ms + sequence * 20,
                sequence=sequence,
            )

    async def probe(self) -> None:
        token = CancellationToken("system-tts-probe")
        async for _frame in self.synthesize(
            "Sam voice ready.",
            voice="default",
            language="en",
            cancellation=token,
        ):
            return
        raise TextToSpeechError("system TTS produced no audio")

    @property
    def cleanup_status(self) -> CleanupOutcome:
        return self._operation.snapshot() if self._operation else self._last_cleanup

    @property
    def owned_process_ids(self) -> tuple[int, ...]:
        return tuple(p.pid for p in self._processes if getattr(p, "pid", None) is not None)

    async def aclose(self, *, wait_budget_s: float | None = None) -> CleanupOutcome:
        budget = self.cleanup_wait_s if wait_budget_s is None else wait_budget_s
        if not math.isfinite(budget) or not 0 <= budget <= 1:
            raise ValueError("TTS close wait must be between zero and one second")
        self._closed = True
        operation = self._operation
        if operation is not None:
            operation.revoke()
            await operation.wait(budget)
        return self.cleanup_status

    def _finished(self, operation: SpeechOperation) -> None:
        operation.revocation_wait.cancel()
        if operation.released:
            if operation.process is not None:
                self._processes.discard(operation.process)
            if self._operation is operation:
                self._last_cleanup = operation.snapshot()
                self._operation = None

    async def _request(
        self, command, input_data, output_path, cancellation, *, timeout_s, maximum
    ) -> bytes:
        try:
            if self._closed:
                raise TextToSpeechUnavailable("system TTS is closed")
            if self._operation is not None:
                raise TextToSpeechError("previous system TTS operation is active or quarantined")
            if cancellation is not None:
                cancellation.raise_if_cancelled()
        except BaseException:
            if output_path is not None:
                output_path.unlink(missing_ok=True)
            raise
        operation = SpeechOperation(self._finished, self._processes)
        self._operation = operation
        operation.output_path = output_path
        operation.start(self._execute(operation, command, input_data, output_path, maximum))
        loop = asyncio.get_running_loop()
        remove = (
            cancellation.add_callback(lambda _reason: loop.call_soon_threadsafe(operation.revoke))
            if cancellation is not None
            else lambda: None
        )
        retirement_waited = False
        try:
            await asyncio.wait(
                (operation.owner, operation.revocation_wait),
                timeout=timeout_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not operation.owner.done():
                operation.revoke()
                retirement_waited = True
                await operation.wait(self.cleanup_wait_s)
                if cancellation is not None:
                    cancellation.raise_if_cancelled()
                if self._closed:
                    raise TextToSpeechUnavailable("system TTS is closed")
                raise TextToSpeechError(f"{self.backend_id} synthesis timed out")
            if cancellation is not None:
                cancellation.raise_if_cancelled()
            if self._closed or operation.revoked.is_set():
                raise TextToSpeechUnavailable("system TTS operation was revoked")
            if operation.error is not None:
                raise operation.error
            if operation.errors:
                raise TextToSpeechError("system TTS cleanup failed")
            assert operation.result is not None
            return operation.result
        except asyncio.CancelledError as error:
            operation.revoke()
            if not retirement_waited:
                await operation.wait(self.cleanup_wait_s)
            if cancellation is not None and cancellation.is_cancelled:
                raise OperationCancelled(
                    cancellation.cancellation_id, cancellation.reason or "cancelled"
                ) from error
            raise
        finally:
            remove()

    async def _execute(self, operation, command, input_data, output_path, maximum) -> bytes:
        operation.spawn = asyncio.create_task(
            asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.PIPE
                if input_data is not None
                else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        )
        process = await asyncio.shield(operation.spawn)
        operation.process = process
        self._processes.add(process)
        assert process.stdout is not None and process.stderr is not None
        stdout = asyncio.create_task(_read_bounded(process.stdout, maximum))
        stderr = asyncio.create_task(_read_bounded(process.stderr, _MAX_ERROR_BYTES))
        operation.readers.extend((stdout, stderr))
        if input_data is not None:
            assert process.stdin is not None
            process.stdin.write(input_data)
            await process.stdin.drain()
            process.stdin.close()
            operation.pipe = operation.track(process.stdin.wait_closed())
            await asyncio.shield(operation.pipe)
        raw, detail = await asyncio.gather(stdout, stderr)
        operation.native = operation.track(process.wait())
        exit_code = await asyncio.shield(operation.native)
        if exit_code:
            raise TextToSpeechError(
                f"{self.backend_id} exited with {exit_code}: "
                + detail.decode("utf-8", errors="replace").strip()[:500]
            )
        if output_path is not None:
            if output_path.stat().st_size > _MAX_WAVE_BYTES:
                raise TextToSpeechError("system TTS output exceeded its bounded limit")
            operation.file_read = operation.track(asyncio.to_thread(_read_wave_file, output_path))
            raw = await asyncio.shield(operation.file_read)
        if not raw:
            raise TextToSpeechError(f"{self.backend_id} produced no audio")
        return raw

    async def _synthesize_wave(
        self, text: str, cancellation: CancellationToken, *, selection: VoiceSelection
    ) -> bytes:
        output_path: Path | None = None
        command = self.command
        input_data = text.encode("utf-8")
        if self.backend_id == "windows-system-speech":
            descriptor, raw_path = tempfile.mkstemp(prefix="sam-tts-", suffix=".wav")
            os.close(descriptor)
            output_path = Path(raw_path)
            command = (*command, "-OutputPath", str(output_path))
            input_data = json.dumps({"text": text, "voice": selection.voice.voice_id}).encode()
        elif self.backend_id in {"espeak", "espeak-ng"}:
            language = selection.requested_language
            if language != "auto":
                if not re.fullmatch(r"[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*", language):
                    raise ValueError("invalid speech locale")
                command = (*command, "-v", language.replace("_", "-"))
        return await self._request(
            command,
            input_data,
            output_path,
            cancellation,
            timeout_s=self.timeout_s,
            maximum=_MAX_WAVE_BYTES,
        )

    def _decode_wave(self, data: bytes) -> bytes:
        try:
            with wave.open(io.BytesIO(data), "rb") as source:
                actual = AudioFormat(
                    sample_rate_hz=source.getframerate(),
                    channels=source.getnchannels(),
                    sample_format=SampleFormat.PCM_S16LE,
                )
                if source.getsampwidth() != 2 or source.getcomptype() != "NONE":
                    raise TextToSpeechError("system TTS returned unsupported non-PCM16 audio")
                if actual != self.audio_format:
                    raise TextToSpeechError(
                        f"system TTS format changed: expected {self.audio_format}, got {actual}"
                    )
                pcm = source.readframes(source.getnframes())
        except (EOFError, wave.Error) as error:
            raise TextToSpeechError("system TTS returned an invalid WAV stream") from error
        if not pcm:
            raise TextToSpeechError("system TTS WAV contains no PCM frames")
        return pcm


def _read_wave_file(path: Path) -> bytes:
    with path.open("rb") as source:
        data = source.read(_MAX_WAVE_BYTES + 1)
    if len(data) > _MAX_WAVE_BYTES:
        raise TextToSpeechError("system TTS output exceeded its bounded limit")
    return data


async def _read_bounded(reader: asyncio.StreamReader, maximum: int) -> bytes:
    result = bytearray()
    while chunk := await reader.read(64 * 1024):
        if len(result) + len(chunk) > maximum:
            raise TextToSpeechError("system TTS output exceeded its bounded limit")
        result.extend(chunk)
    return bytes(result)


def system_tts_status() -> tuple[bool, str]:
    try:
        _command, backend, _audio_format = _discover_backend()
    except TextToSpeechUnavailable as error:
        return False, str(error)
    return True, backend


def _discover_backend() -> tuple[tuple[str, ...], str, AudioFormat]:
    if os.name == "nt":
        powershell = shutil.which("powershell.exe") or shutil.which("powershell")
        script = Path(__file__).with_name("windows_system_speech.ps1")
        if powershell and script.is_file():
            return (
                (
                    powershell,
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script),
                ),
                "windows-system-speech",
                AudioFormat(sample_rate_hz=16_000),
            )
    for executable in ("espeak-ng", "espeak"):
        path = shutil.which(executable)
        if path:
            return (
                (path, "--stdin", "--stdout"),
                executable,
                AudioFormat(sample_rate_hz=22_050),
            )
    raise TextToSpeechUnavailable(
        "no supported TTS backend (Windows System.Speech or external eSpeak) was found"
    )
