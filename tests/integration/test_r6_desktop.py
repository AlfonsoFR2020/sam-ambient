"""One actual in-process owner workflow; no listener, device, service or subprocess."""

import asyncio
import json
import os
import re
from pathlib import Path

from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import ControlCommand, EventType
from sam_ambient.core.storage.sqlite import SQLiteSessionStore
from sam_ambient.runtime import ProviderRefresh, RuntimeConfig, SamRuntime
from tests.unit.test_conversation_context import ConversationProvider


def test_r6_integrated_release_workflow(tmp_path):
    async def run():
        store = SQLiteSessionStore(tmp_path / "state.db")
        original = store.session_id()
        store.append(
            session_id="r6-retained",
            turn_id="saved",
            role="user",
            content="Synthetic retained question",
            committed_at_ms=1,
        )
        provider = ConversationProvider()
        catalog = ({"id": "fake", "running": True, "models": [], "installed_models": ["r6-exact"]},)

        async def refresh(_provider, _model):
            return ProviderRefresh(provider, "r6-exact", "Synthetic exact route", catalog)

        runtime = SamRuntime(
            provider,
            RuntimeConfig(
                tmp_path,
                model="r6-exact",
                model_unavailable_reason="No local model ready",
                state_db=store.path,
                memory_db=tmp_path / "memory.db",
            ),
            provider_refresher=refresh,
        )
        runtime._provider_catalog = catalog
        owner = OwnerConnection(runtime.bridge.owner, "r6-owner")
        events, stages = [], []
        runtime.events.add_observer(events.append)
        entered, release = asyncio.Event(), asyncio.Event()
        execute = runtime.tool_executor.execute

        async def gated_execute(invocation, token):
            if invocation.tool_id == "files.read":
                entered.set()
                await release.wait()
            return await execute(invocation, token)

        runtime.tool_executor.execute = gated_execute

        def stage(name):
            stages.append({"name": name, "events": [event.to_dict() for event in events]})
            events.clear()

        async def command(kind, identity, payload, *, connection=None, unauthorized=False):
            result = await runtime.controls.dispatch(
                ControlCommand(
                    type=kind,
                    command_id=identity,
                    session_id=runtime.session_id,
                    monotonic_ms=1,
                    payload=payload,
                ),
                owner_connection=None if unauthorized else connection or owner,
            )
            events.append(result)
            return result

        async def capability(identity, sequence, kind, args, *, unauthorized=False):
            result = await command(
                "control.capability.execute",
                identity,
                {"sequence": sequence, "capability": kind, "arguments": args},
                unauthorized=unauthorized,
            )
            action = runtime.owner_actions.active.get(identity)
            if action and kind != "files.read":
                await asyncio.wait_for(action.task, 2)
            return result

        try:
            events.append(runtime._ready_event())
            stage("startup")
            await command(
                "control.model.select",
                "load",
                {"provider": "fake", "model": "r6-exact", "remember": False},
            )
            await runtime._provider_refresh_task
            assert runtime._model == "r6-exact" and runtime._model_unavailable_reason is None
            stage("recovered")
            await command(
                "control.user_message.submit", "typed", {"text": "Synthetic first answer"}
            )
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert len(runtime.conversations.history) == 2
            stage("answer")
            rejected = await command(
                "control.audio_settings.set", "gain", {"input_gain": 99, "output_gain": 1}
            )
            assert (
                rejected.type == EventType.CONTROL_REJECTED
                and runtime._ready_event().payload["audio_settings"]["input_gain"] == 1
            )
            stage("preference-rejected")
            resumed = await command(
                "control.conversation.select",
                "resume",
                {
                    "action": "resume",
                    "target_session_id": "r6-retained",
                    "expected_revision": runtime.conversations.revision,
                },
            )
            assert resumed.type == EventType.CONTROL_ACKNOWLEDGED
            assert runtime.session_id == "r6-retained" and len(provider.contexts) == 1
            stage("resumed")
            denied = await capability(
                "memory-denied",
                1,
                "memory.create",
                {"kind": "fact", "scope": "personal", "content": "Forbidden synthetic text"},
                unauthorized=True,
            )
            assert denied.type == EventType.CONTROL_REJECTED and not runtime.memory.list(
                runtime.memory.owner_id
            )
            await capability(
                "memory-create",
                1,
                "memory.create",
                {
                    "kind": "preference",
                    "scope": "personal",
                    "content": "Synthetic reviewed preference",
                },
            )
            await capability("memory-list", 2, "memory.list", {})
            reviewed = next(
                event
                for event in reversed(events)
                if event.type == EventType.CAPABILITY_STATE
                and event.payload["request_id"] == "memory-create"
            )
            assert reviewed.payload["result"]["record"]["review"] == "reviewed"
            stage("memory")
            await asyncio.to_thread(
                (tmp_path / "notes.txt").write_text, "Synthetic file", encoding="utf8"
            )
            await capability("console", 3, "files.read", {"root": "workspace", "path": "notes.txt"})
            await asyncio.wait_for(entered.wait(), 1)
            action = runtime.owner_actions.active["console"]
            stage("console-pending")
            # Fake bridge retirement: fence the owner, then release only the owned fake task.
            owner.retire()
            action.token.cancel("owner_connection_retired")
            release.set()
            await asyncio.wait_for(action.task, 2)
            await runtime.owner_actions.detach(owner)
            assert not runtime.owner_actions.active
            assert not any(
                event.type == EventType.CAPABILITY_STATE
                and event.payload.get("request_id") == "console"
                for event in events
            )
            owner = OwnerConnection(runtime.bridge.owner, "r6-owner-next")
            events.append(runtime._ready_event())
            stage("reattach")
            await command("control.capabilities.revoke_all", "revoke", {})
            stage("revoked")
            await capability("memory-revoked", 1, "memory.list", {})
            stage("denied-after-revoke")
            assert (
                runtime.state.read_conversation(original).history[-1].content
                == "Your color is green."
            )
            assert runtime.session_id == "r6-retained" and len(provider.contexts) == 1
            events.append(runtime._ready_event())
            stage("final")
            output = os.environ.get("SAM_R6_TRACE")
            if output:
                aliases = {original: "r6-original"}

                def replace_id(match):
                    aliases.setdefault(match[0], f"identity-{len(aliases)}")
                    return aliases[match[0]]

                def normalize(value):
                    if isinstance(value, str):
                        return aliases.get(
                            value,
                            re.sub(
                                r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32}",
                                replace_id,
                                value,
                            ),
                        )
                    if isinstance(value, list):
                        return [normalize(item) for item in value]
                    if isinstance(value, dict):
                        return {
                            key: (
                                "2026-01-01T00:00:00+00:00"
                                if key in {"created_at", "updated_at"}
                                else 0
                                if key
                                in {"monotonic_ms", "updated_at_ms", "created_at_ms", "elapsed_ms"}
                                else normalize(item)
                            )
                            for key, item in value.items()
                        }
                    return value

                normalized = normalize(stages)
                sequence = 0
                for section in normalized:
                    for event in section["events"]:
                        sequence += 1
                        event["monotonic_ms"] = sequence
                await asyncio.to_thread(
                    Path(output).write_text,
                    json.dumps(normalized, indent=2) + "\n",
                    encoding="utf8",
                )
        finally:
            release.set()
            assert (await runtime.close()).state.value == "completed"

    asyncio.run(run())
