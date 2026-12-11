"""Owner preferences use the private dispatch path and operational SQLite."""

import asyncio
import sqlite3
from dataclasses import replace

from sam_ambient.adapters.tts.system import SystemTextToSpeech, TextToSpeechError
from sam_ambient.core.conversational_identity import ConversationPreferences
from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import ControlCommand, EventType
from sam_ambient.core.voice.speech import SpeechCapabilities, SpeechVoice, select_voice
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from tests.integration.test_incremental_delivery import Output, Tts
from tests.integration.test_voice_stream_lifecycle import HandoffProvider

READ = "control.conversation.preferences.read"
SET = "control.conversation.preferences.set"


def test_owner_voice_refresh_reports_a_stale_confirmed_list_after_failure(tmp_path, monkeypatch):
    async def run():
        tts = SystemTextToSpeech(("fixture",), backend_id="windows-system-speech")
        calls = 0

        async def enumerate_voices(*args, **kwargs):
            nonlocal calls
            calls += 1
            assert kwargs["timeout_s"] == 2
            if calls == 2:
                raise TextToSpeechError("SAM_SPEECH_INITIALIZATION")
            return (
                b'{"default":{"voice_id":"Helena","locale":"es-ES"},'
                b'"voices":[{"voice_id":"Helena","locale":"es-ES"}]}'
            )

        monkeypatch.setattr(tts, "_request", enumerate_voices)
        runtime = SamRuntime(
            HandoffProvider(), RuntimeConfig(tmp_path), tts=tts, audio_output=Output()
        )
        owner = OwnerConnection(runtime.bridge.owner, "fixture")
        commands = 0

        async def read(who, payload):
            nonlocal commands
            commands += 1
            return await runtime.controls.dispatch(
                ControlCommand(READ, str(commands), 1, payload, session_id=runtime.session_id),
                owner_connection=who,
            )

        try:
            denied = await read(None, {"refresh_voices": True})
            assert denied.type == EventType.CONTROL_REJECTED
            assert (await read(owner, {})).payload["conversation_preferences"]["speech_voices"][
                "status"
            ] == "awaiting_inventory"
            assert calls == 0
            runtime._active_done.clear()
            busy = await read(owner, {"refresh_voices": True})
            assert busy.type == EventType.CONTROL_REJECTED and calls == 0
            runtime._active_done.set()
            fetched = await read(owner, {"refresh_voices": True})
            checked = fetched.payload["conversation_preferences"]["speech_voices"]
            assert checked["status"] == "available" and checked["voices"][0]["id"] == "Helena"
            failed = await read(owner, {"refresh_voices": True})
            stale = failed.payload["conversation_preferences"]["speech_voices"]
            assert stale == {
                "status": "stale",
                "voices": checked["voices"],
                "issue": "initialization",
            }
            retried = await read(owner, {"refresh_voices": True})
            assert retried.payload["conversation_preferences"]["speech_voices"] == checked
        finally:
            await runtime.close()

    asyncio.run(run())


def test_authenticated_preference_persists_and_is_excluded_from_ready(tmp_path):
    class RecordingProvider(HandoffProvider):
        async def stream_chat(self, messages, tools, *, model, cancellation):
            self.system_message = messages[0].content
            async for event in super().stream_chat(
                messages, tools, model=model, cancellation=cancellation
            ):
                yield event

    async def scenario():
        config = RuntimeConfig(tmp_path, port=0, state_db=tmp_path / "state.db")
        formatted = ("**España**. Una frase debe mantenerse en orden. " * 110).strip()
        provider = RecordingProvider(first_answer=formatted)
        tts = Tts()
        tts.max_synthesis_chars = 4000
        runtime = SamRuntime(provider, config, tts=tts, audio_output=Output())
        owner = OwnerConnection(runtime.bridge.owner, "owner")
        try:
            cmd = ControlCommand(READ, "read", 1, session_id=runtime.session_id)
            denied = await runtime.controls.dispatch(cmd)
            assert denied.type == EventType.CONTROL_REJECTED
            current = await runtime.controls.dispatch(cmd, owner_connection=owner)
            view = current.payload["conversation_preferences"]
            assert view["sources"]["persona"] == "default"
            command = ControlCommand(
                SET,
                "save",
                2,
                payload={
                    "expected_revision": view["revision"],
                    "changes": {
                        "reply_language": "es-ES",
                        "response_style": "concise",
                        "tone": "warm",
                        "persona": "private example",
                        "assistant_name": "Local alias",
                        "preferred_address": "Private address",
                    },
                },
                session_id=runtime.session_id,
            )
            saved = await runtime.controls.dispatch(command, owner_connection=owner)
            assert saved.type == EventType.CONTROL_ACKNOWLEDGED
            assert (
                saved.payload["conversation_preferences"]["effective"]["persona"]
                == "private example"
            )
            assert "private example" not in runtime._ready_event().to_json()
            assert "Private address" not in runtime._ready_event().to_json()
            generation = runtime.submit_user_message("Hello")
            await asyncio.wait_for(runtime._active_done.wait(), 3)
            assert "private example" in provider.system_message
            assert '"assistant_name": "Local alias"' in provider.system_message
            assert '"preferred_address": "Private address"' in provider.system_message
            assert "concise conversational" in provider.system_message
            assert runtime.conversations.history[-1].content == formatted
            assert len(tts.calls) > 1 and {call[2] for call in tts.calls} == {"es-ES"}
            assert runtime.delivery.snapshot(generation).completed
        finally:
            await runtime.close()
        pinned = replace(
            config,
            conversation=ConversationPreferences(
                reply_language="en-GB", assistant_name="Pinned name"
            ),
            conversation_sources={
                "reply_language": "explicit TOML",
                "assistant_name": "explicit TOML",
            },
        )
        for settings, language, name, source in (
            (pinned, "en-GB", "Pinned name", "explicit TOML"),
            (config, "es-ES", "Local alias", "saved"),
        ):
            reopened = SamRuntime(HandoffProvider(), settings)
            try:
                new_owner = OwnerConnection(reopened.bridge.owner, "new-owner")
                reply = await reopened.controls.dispatch(
                    ControlCommand(READ, "reopen", 1, session_id=reopened.session_id),
                    owner_connection=new_owner,
                )
                assert reply.type == EventType.CONTROL_ACKNOWLEDGED
                view = reply.payload["conversation_preferences"]
                assert view["effective"]["reply_language"] == language
                assert view["sources"]["reply_language"] == source
                assert view["effective"]["response_style"] == "concise"
                assert view["effective"]["tone"] == "warm"
                assert view["effective"]["assistant_name"] == name
                assert view["sources"]["assistant_name"] == source
                assert view["effective"]["preferred_address"] == "Private address"
                assert view["effective"]["persona"] == "private example"
                assert view["revision"] == 1
            finally:
                await reopened.close()

    asyncio.run(scenario())


def test_personal_instructions_write_failure_preserves_effective_value_and_revision(
    tmp_path, monkeypatch
):
    async def run():
        runtime = SamRuntime(
            HandoffProvider(), RuntimeConfig(tmp_path, port=0, state_db=tmp_path / "state.db")
        )
        owner = OwnerConnection(runtime.bridge.owner, "owner")
        try:

            async def save(sequence, revision, changes):
                return await runtime.controls.dispatch(
                    ControlCommand(
                        SET,
                        f"save-{sequence}",
                        sequence,
                        payload={"expected_revision": revision, "changes": changes},
                        session_id=runtime.session_id,
                    ),
                    owner_connection=owner,
                )

            first = await save(1, 0, {"persona": "Use astronomy examples", "tone": "warm"})
            assert first.type == EventType.CONTROL_ACKNOWLEDGED
            assert runtime.state is not None
            with monkeypatch.context() as override:

                def unavailable(*_args):
                    raise sqlite3.OperationalError("fixture write failed")

                override.setattr(runtime.state, "write_conversation_preferences", unavailable)
                failed = await save(2, 1, {"persona": "Unsaved change"})
                assert failed.type == EventType.CONTROL_REJECTED
            assert runtime._conversation_preferences().persona == "Use astronomy examples"
            assert runtime.state.conversation_preferences()[0] == 1
            reset = await save(3, 1, {"persona": None})
            assert reset.type == EventType.CONTROL_ACKNOWLEDGED
            saved = reset.payload["conversation_preferences"]
            assert saved["effective"]["persona"] == ""
            assert saved["sources"]["persona"] == "default"
            assert saved["effective"]["tone"] == "warm"
        finally:
            await runtime.close()

    asyncio.run(run())


def test_pins_stale_edits_and_private_bridge_routing(tmp_path):
    class Socket:
        def __init__(self, command):
            self.command = command
            self.sent = []

        async def __aiter__(self):
            yield self.command.to_json()

        async def send(self, message):
            self.sent.append(message)

    async def scenario():
        runtime = SamRuntime(
            HandoffProvider(),
            RuntimeConfig(
                tmp_path,
                port=0,
                state_db=tmp_path / "state.db",
                conversation=ConversationPreferences(reply_language="es-ES"),
                conversation_sources={"reply_language": "explicit TOML"},
            ),
        )
        owner = OwnerConnection(runtime.bridge.owner, "owner")
        broadcast = []
        runtime.events.add_observer(broadcast.append)

        async def dispatch(kind, request_id, payload):
            command = ControlCommand(kind, request_id, 1, payload, session_id=runtime.session_id)
            return await runtime.controls.dispatch(command, owner_connection=owner)

        try:
            rejected = await dispatch(
                SET,
                "pin",
                {
                    "expected_revision": 0,
                    "changes": {"reply_language": "en"},
                },
            )
            assert rejected.type == EventType.CONTROL_REJECTED
            command = ControlCommand(
                SET,
                "private",
                2,
                {
                    "expected_revision": 0,
                    "changes": {"persona": "confidential", "preferred_address": "Private address"},
                },
                session_id=runtime.session_id,
            )
            socket = Socket(command)
            await runtime.bridge._consume(socket, owner.owner, owner)
            assert len(socket.sent) == 1 and "confidential" in socket.sent[0]
            assert not broadcast
            stale = await dispatch(
                SET,
                "stale",
                {
                    "expected_revision": 0,
                    "changes": {"persona": "stale write"},
                },
            )
            assert stale.type == EventType.CONTROL_REJECTED
            assert runtime._conversation_preferences().persona == "confidential"
            reset = await dispatch(
                SET,
                "reset",
                {
                    "expected_revision": 1,
                    "changes": {"persona": None, "preferred_address": None},
                },
            )
            view = reset.payload["conversation_preferences"]
            assert view["effective"] == {
                "persona": "",
                "assistant_name": "",
                "preferred_address": "",
                "reply_language": "es-ES",
                "response_style": "standard",
                "speech_voice": "default",
                "tone": "neutral",
            }
            assert view["sources"]["reply_language"] == "explicit TOML"
            owner.retire()
            assert (await dispatch(READ, "old", {})).type == EventType.CONTROL_REJECTED
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_admitted_turn_keeps_preferences_during_pending_user_write(tmp_path, monkeypatch):
    class RecordingProvider(HandoffProvider):
        def __init__(self):
            super().__init__()
            self.prompts = []

        async def stream_chat(self, messages, tools, *, model, cancellation):
            self.prompts.append(messages[0].content)
            async for event in super().stream_chat(
                messages, tools, model=model, cancellation=cancellation
            ):
                yield event

    async def scenario():
        provider = RecordingProvider()
        tts = Tts()
        tts.capabilities = SpeechCapabilities(voice_enumeration=True)
        tts.cached_voices = (SpeechVoice("local-en", "en-GB"), SpeechVoice("local-es", "es-ES"))
        runtime = SamRuntime(
            provider,
            RuntimeConfig(tmp_path, port=0, state_db=tmp_path / "state.db"),
            tts=tts,
            audio_output=Output(),
        )
        owner = OwnerConnection(runtime.bridge.owner, "owner")
        write_entered, resume_write = asyncio.Event(), asyncio.Event()
        remember = runtime._remember_conversation_message

        async def delayed_write(session_id, turn_id, role, text):
            if role == "user" and text == "First request":
                write_entered.set()
                await resume_write.wait()
            return await remember(session_id, turn_id, role, text)

        monkeypatch.setattr(runtime, "_remember_conversation_message", delayed_write)

        async def save(revision, language, persona, voice):
            result = await runtime.controls.dispatch(
                ControlCommand(
                    SET,
                    f"save-{revision}",
                    revision,
                    {
                        "expected_revision": revision,
                        "changes": {
                            "reply_language": language,
                            "persona": persona,
                            "preferred_address": "First address"
                            if revision == 0
                            else "Second address",
                            "speech_voice": voice,
                        },
                    },
                    session_id=runtime.session_id,
                ),
                owner_connection=owner,
            )
            assert result.type == EventType.CONTROL_ACKNOWLEDGED

        try:
            await save(0, "en-GB", "first private guidance", "local-en")
            runtime.submit_user_message("First request")
            await asyncio.wait_for(write_entered.wait(), 3)
            await save(1, "es-ES", "second private guidance", "local-es")
            resume_write.set()
            await asyncio.wait_for(runtime._active_done.wait(), 3)

            runtime.submit_user_message("Segunda pregunta")
            await asyncio.wait_for(runtime._active_done.wait(), 3)
            assert "first private guidance" in provider.prompts[0]
            assert "second private guidance" not in provider.prompts[0]
            assert "second private guidance" in provider.prompts[1]
            assert (
                "First address" in provider.prompts[0]
                and "Second address" not in provider.prompts[0]
            )
            assert "Second address" in provider.prompts[1]
            assert [call[2] for call in tts.calls] == ["en-GB", "es-ES"]
            assert [call[1] for call in tts.calls] == ["local-en", "local-es"]
            assert runtime.state.conversation_preferences()[1]["speech_voice"] == "local-es"
        finally:
            resume_write.set()
            await runtime.close()

    asyncio.run(scenario())


def test_voice_fallback_distinguishes_incompatible_and_missing_selection():
    english = SpeechVoice("english", "en-GB")
    spanish = SpeechVoice("spanish", "es-ES")
    voices = (english, spanish)
    incompatible = select_voice(voices, "es-ES", "english", english)
    assert incompatible.voice == spanish and "different language" in incompatible.reason
    missing = select_voice(voices, "es-ES", "removed", english)
    assert missing.voice == spanish and "configured voice unavailable" in missing.reason
    unavailable = select_voice((english,), "es-ES", "removed", english)
    assert unavailable.voice == english and "requested language unavailable" in unavailable.reason
