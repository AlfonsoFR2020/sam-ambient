import asyncio
import sys

import pytest

from sam_ambient.adapters.tts.system import SystemTextToSpeech, TextToSpeechError
from sam_ambient.core.turns import CancellationToken
from sam_ambient.core.voice.language import response_language
from sam_ambient.core.voice.speech import SpeechVoice, select_voice


@pytest.mark.parametrize(
    ("text", "fallback", "expected"),
    [
        ("La capital de España es Madrid y tiene muchos museos interesantes.", "en", "es"),
        ("The capital of Spain is Madrid and there are many interesting museums.", "es", "en"),
        ("La capitale de la France est Paris et cette ville est très intéressante.", "es", "fr"),
        ("Sí.", "es-MX", "es-MX"),
        ("1234 {}", "auto", "auto"),
        ("Your favourite fruit is the orange and I remember it from our conversation.", "es", "en"),
        ("La capital de España es Madrid y tiene muchos museos interesantes.", "es-MX", "es-MX"),
    ],
)
def test_response_evidence_and_short_text_context(text, fallback, expected):
    assert response_language(text, fallback) == expected
    assert response_language(text, fallback) == expected


@pytest.mark.parametrize(
    ("language", "configured", "expected", "reason"),
    [
        ("es-MX", "English", "Mexican", "exact locale; configured voice has a different language"),
        (
            "es-AR",
            "English",
            "Mexican",
            "same-language regional fallback; configured voice has a different language",
        ),
        ("ja", "English", "English", "requested language unavailable; configured voice"),
        (
            "ja",
            "missing",
            "Default",
            "requested language unavailable; system default; configured voice unavailable",
        ),
    ],
)
def test_installed_voice_selection(language, configured, expected, reason):
    voices = (SpeechVoice("English", "en-US"), SpeechVoice("Mexican", "es-MX"))
    selection = select_voice(voices, language, configured, SpeechVoice("Default", "en-GB"))
    assert selection.voice.voice_id == expected
    assert selection.reason == reason


def test_multilingual_default_persona_and_explicit_preference_are_deterministic():
    david = SpeechVoice("Microsoft David Desktop", "en-US", "male")
    zira = SpeechVoice("Microsoft Zira Desktop", "en-US", "female")
    helena = SpeechVoice("Microsoft Helena Desktop", "es-ES", "female")
    voices = (david, zira, helena)
    assert select_voice(voices, "en", "default", david).voice == zira
    assert select_voice(voices, "es", "default", david).voice == helena
    assert select_voice(tuple(reversed(voices)), "en", "missing", david).voice == zira
    assert select_voice(voices, "en", david.voice_id, david).voice == david
    mismatch = select_voice(voices, "es", david.voice_id, david)
    assert mismatch.voice == helena
    assert "persona unavailable" in mismatch.reason
    assert select_voice((david,), "es", "default", david).voice == david
    assert "language unavailable" in select_voice((david,), "es", "default", david).reason


def test_failed_inventory_is_distinct_from_unobserved_inventory_and_can_recover(monkeypatch):
    async def scenario():
        adapter = SystemTextToSpeech(("unused",), backend_id="windows-system-speech")
        assert adapter.cached_voices is None and not adapter.voice_inventory_failed

        async def failed(*args, **kwargs):
            raise TextToSpeechError("synthetic native inventory failure")

        monkeypatch.setattr(adapter, "_request", failed)
        with pytest.raises(TextToSpeechError, match="synthetic native inventory failure"):
            await adapter.list_voices()
        assert adapter.cached_voices is None and adapter.voice_inventory_failed

        async def recovered(*args, **kwargs):
            return b'{"default":{"voice_id":"Helena","locale":"es-ES"},"voices":[]}'

        monkeypatch.setattr(adapter, "_request", recovered)
        assert await adapter.list_voices() == ()
        assert not adapter.voice_inventory_failed

    asyncio.run(scenario())


def test_windows_passes_selected_voice_and_unicode_as_data(monkeypatch):
    async def scenario():
        adapter = SystemTextToSpeech(("unused",), backend_id="windows-system-speech")
        adapter._voices = (SpeechVoice("Installed Spanish", "es-ES"),)
        calls = []

        async def synthesize(text, token, *, selection):
            calls.append((text, selection))
            return b"wave"

        monkeypatch.setattr(adapter, "_synthesize_wave", synthesize)
        monkeypatch.setattr(adapter, "_decode_wave", lambda data: b"\0\0" * 320)
        frames = [
            frame
            async for frame in adapter.synthesize(
                "¡Buenos días!",
                voice="absent",
                language="es-MX",
                cancellation=CancellationToken("speak"),
            )
        ]
        assert frames
        assert calls[0][0] == "¡Buenos días!"
        assert calls[0][1].voice.voice_id == "Installed Spanish"
        assert adapter.last_selection == calls[0][1]
        await adapter.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize("replacement", ["New Spanish", "Old Spanish"])
def test_windows_rechecks_inventory_only_once_when_select_voice_fails(monkeypatch, replacement):
    async def run():
        adapter = SystemTextToSpeech(("fixture",), backend_id="windows-system-speech")
        adapter._voices = (SpeechVoice("Old Spanish", "es-ES"),)
        calls = []

        async def voice_inventory(*args, **kwargs):
            assert args[3].cancellation_id == "speak"
            return (
                '{"default":{"voice_id":"Default","locale":"en-GB"},'
                f'"voices":[{{"voice_id":"{replacement}","locale":"es-ES"}}]}}'
            ).encode()

        async def synthesize(text, token, *, selection):
            calls.append(selection.voice.voice_id)
            if len(calls) == 1:
                raise TextToSpeechError("SAM_SPEECH_VOICE_SELECTION")
            return b"wave"

        monkeypatch.setattr(adapter, "_request", voice_inventory)
        monkeypatch.setattr(adapter, "_synthesize_wave", synthesize)
        monkeypatch.setattr(adapter, "_decode_wave", lambda _: b"\0\0" * 320)
        frames = adapter.synthesize(
            "Buenos días",
            voice="Old Spanish",
            language="es-ES",
            cancellation=CancellationToken("speak"),
        )
        try:
            if replacement == "Old Spanish":
                with pytest.raises(TextToSpeechError, match="could not select"):
                    await frames.__anext__()
                assert calls == ["Old Spanish"] and adapter.last_selection is None
            else:
                assert [frame async for frame in frames]
                assert calls == ["Old Spanish", "New Spanish"]
                assert adapter.last_selection.voice.voice_id == "New Spanish"
        finally:
            await adapter.aclose()

    asyncio.run(run())


def test_espeak_receives_locale_as_an_argument():
    from tests.unit.test_phase9_packaging import _WAVE_WRITER

    async def scenario():
        adapter = SystemTextToSpeech(
            (
                sys.executable,
                "-c",
                "import sys; assert sys.argv[1:] == ['-v', 'es-MX'];\n" + _WAVE_WRITER,
            ),
            backend_id="espeak-ng",
        )
        try:
            frames = [
                frame
                async for frame in adapter.synthesize(
                    "Hola",
                    voice="default",
                    language="es-MX",
                    cancellation=CancellationToken("espeak"),
                )
            ]
            assert frames
        finally:
            await adapter.aclose()

    asyncio.run(scenario())


def test_cloud_llm_permission_does_not_authorize_cloud_speech(tmp_path):
    from sam_ambient.core.voice.speech import SpeechCapabilities
    from sam_ambient.runtime import RuntimeConfig, SamRuntime
    from tests.unit.test_cli import FakeProvider
    from tests.unit.test_phase9_packaging import _FakeOutput, _FakeTts

    class NetworkTts(_FakeTts):
        capabilities = SpeechCapabilities(local=False)

    async def scenario():
        runtime = SamRuntime(
            FakeProvider(),
            RuntimeConfig(tmp_path, allow_cloud=True),
            tts=NetworkTts(),
            audio_output=_FakeOutput(),
        )
        try:
            with pytest.raises(RuntimeError, match="explicit trusted opt-in"):
                async for _ in runtime._metered_tts_frames(
                    "A response",
                    session_id=runtime.session_id,
                    turn_id="turn",
                    generation_id="generation",
                    cancellation=CancellationToken("network"),
                ):
                    pass
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_synthesis_timeout_covers_stdin_backpressure_and_reaps_readers(monkeypatch):
    class Input:
        def write(self, data):
            pass

        async def drain(self):
            await asyncio.Future()

        def close(self):
            pass

        async def wait_closed(self):
            pass

    class Process:
        returncode = None
        stdin = Input()

        def __init__(self):
            self.stdout = asyncio.StreamReader()
            self.stderr = asyncio.StreamReader()

        def kill(self):
            self.returncode = -1
            self.stdout.feed_eof()
            self.stderr.feed_eof()

        async def wait(self):
            return self.returncode

    async def scenario():
        process = Process()

        async def spawn(*args, **kwargs):
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
        adapter = SystemTextToSpeech(("unused",), timeout_s=0.01)
        with pytest.raises(TextToSpeechError, match="timed out"):
            async for _ in adapter.synthesize(
                "hello", voice="default", language="en", cancellation=CancellationToken("timeout")
            ):
                pass
        assert process.returncode == -1
        assert not adapter._processes
        assert not [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
        await adapter.aclose()

    asyncio.run(scenario())
