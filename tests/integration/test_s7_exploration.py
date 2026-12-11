"""Actual dispatcher/SQLite/provider and direct fake socket; no services or devices."""

import asyncio
import json
import os
import threading
from pathlib import Path
from uuid import uuid4

import pytest

from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import ControlCommand, EventType
from sam_ambient.core.storage.sqlite import SQLiteSessionStore
from sam_ambient.runtime import ProviderRefresh, RuntimeConfig, SamRuntime
from tests.unit.test_conversation_context import ConversationProvider
from tests.unit.test_conversation_sessions import select


def read_command(runtime, target, **changes):
    data = {
        "target_session_id": target,
        "runtime_id": runtime.conversations.runtime_id,
        "expected_revision": runtime.conversations.revision,
        "cursor": None,
        "limit": 20,
    }
    data.update(changes)
    return ControlCommand(
        type="control.conversation.history.read",
        command_id=str(uuid4()),
        monotonic_ms=1,
        session_id=runtime.session_id,
        payload=data,
    )


def test_connected_exploration_journey(tmp_path):
    async def run():
        store = SQLiteSessionStore(tmp_path / "synthetic.db")
        original = store.session_id()
        for i in range(81):
            store.append(
                session_id="s7-retained",
                turn_id=f"old-{i}",
                role="user" if i % 2 == 0 else "assistant",
                content=f"Synthetic retained {i}",
                committed_at_ms=1,
            )
        provider = ConversationProvider()
        catalog = ({"id": "fake", "running": True, "models": [], "installed_models": ["s7-exact"]},)

        async def refresh(_provider, _model):
            return ProviderRefresh(provider, "s7-exact", "Synthetic", catalog)

        runtime = SamRuntime(
            provider,
            RuntimeConfig(
                tmp_path,
                model="s7-exact",
                model_unavailable_reason="No ready model",
                state_db=store.path,
            ),
            provider_refresher=refresh,
        )
        runtime._provider_catalog = catalog
        owner = OwnerConnection(runtime.bridge.owner, "s7-owner")
        events = []
        trace = []
        runtime.events.add_observer(events.append)

        def stage(name, extra=()):
            trace.append({"name": name, "events": [e.to_dict() for e in [*events, *extra]]})
            events.clear()

        async def command(kind, identity, data):
            c = ControlCommand(
                type=kind,
                command_id=identity,
                monotonic_ms=1,
                session_id=runtime.session_id,
                payload=data,
            )
            ack = await runtime.controls.dispatch(c, owner_connection=owner)
            return ack

        try:
            stage("startup", [runtime._ready_event()])
            await command(
                "control.model.select",
                "s7-load",
                {"provider": "fake", "model": "s7-exact", "remember": False},
            )
            await runtime._provider_refresh_task
            assert runtime._model_unavailable_reason is None
            stage("recovered", [runtime._ready_event()])
            await command(
                "control.user_message.submit", "s7-typed", {"text": "Synthetic typed request"}
            )
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert [v.role for v in runtime.state.read_conversation(original).history] == [
                "user",
                "assistant",
            ]
            stage("answer", [runtime._ready_event()])
            await runtime._revoke_capabilities("synthetic tool retirement")
            stage("revoked", [runtime._ready_event()])
            denied = await runtime.controls.dispatch(read_command(runtime, "s7-retained"))
            assert denied.type == EventType.CONTROL_REJECTED
            first = read_command(runtime, "s7-retained")
            result = await runtime.controls.dispatch(first, owner_connection=owner)
            assert result.type == EventType.CONTROL_ACKNOWLEDGED and runtime.session_id == original
            assert await runtime.controls.dispatch(first, owner_connection=owner) == result
            stage("preview", [result])
            runtime.state.append(
                session_id="s7-retained",
                turn_id="concurrent",
                role="user",
                content="Synthetic concurrent",
                committed_at_ms=1,
            )
            older = read_command(
                runtime, "s7-retained", cursor=result.payload["history_page"]["next_cursor"]
            )
            page = await runtime.controls.dispatch(older, owner_connection=owner)
            assert page.payload["history_page"]["messages"][-1]["turn_id"] == "old-60"
            assert not any(
                v["turn_id"] == "concurrent" for v in page.payload["history_page"]["messages"]
            )
            stage("older", [page])
            beyond = await runtime.controls.dispatch(
                read_command(
                    runtime, "s7-retained", cursor=page.payload["history_page"]["next_cursor"]
                ),
                owner_connection=owner,
            )
            assert beyond.payload["history_page"]["messages"][0]["turn_id"] == "old-21"
            # Beyond the latest 50 snapshot records, still private and read-only.
            assert runtime.session_id == original and len(provider.contexts) == 1

            assert len(provider.contexts) == 1 and runtime.session_id == original
            await select(runtime, owner, "new", identity="s7-new")
            await select(runtime, owner, "resume", "s7-retained", identity="s7-resume")
            assert runtime.session_id == "s7-retained"
            stage("resumed", [runtime._ready_event()])
            stale = await runtime.controls.dispatch(
                read_command(
                    runtime, "s7-retained", cursor=page.payload["history_page"]["next_cursor"]
                ),
                owner_connection=owner,
            )
            assert stale.type == EventType.CONTROL_REJECTED
            rejected = await command(
                "control.audio_settings.set", "s7-bad-gain", {"input_gain": 99, "output_gain": 1}
            )
            assert rejected.type == EventType.CONTROL_REJECTED
            stage("rejected", [rejected])
        finally:
            await runtime.close()
        return trace

    trace = asyncio.run(run())
    if path := os.environ.get("SAM_S7_TRACE"):
        Path(path).write_text(json.dumps(trace, indent=2) + "\n", encoding="utf8")


@pytest.mark.parametrize("kind", ["absent", "retired", "session", "runtime", "revision", "size"])
def test_private_read_admission(tmp_path, kind):
    async def run():
        runtime = SamRuntime(
            ConversationProvider(), RuntimeConfig(tmp_path, state_db=tmp_path / "s.db")
        )
        owner = OwnerConnection(runtime.bridge.owner, "owner")
        c = read_command(runtime, runtime.session_id)
        if kind == "retired":
            owner.retire()
        if kind == "session":
            c = ControlCommand(
                type=c.type,
                command_id=c.command_id,
                monotonic_ms=1,
                session_id="other",
                payload=dict(c.payload),
            )
        if kind in {"runtime", "revision", "size"}:
            c = read_command(
                runtime,
                runtime.session_id,
                **(
                    {"runtime_id": "foreign"}
                    if kind == "runtime"
                    else {"expected_revision": 10}
                    if kind == "revision"
                    else {"target_session_id": "x" * 5000}
                ),
            )
        try:
            result = await runtime.controls.dispatch(
                c, owner_connection=None if kind == "absent" else owner
            )
            assert (
                result.type == EventType.CONTROL_REJECTED and "history_page" not in result.payload
            )
        finally:
            await runtime.close()

    asyncio.run(run())


def test_owner_retired_during_query_cannot_receive_page(tmp_path):
    async def run():
        runtime = SamRuntime(
            ConversationProvider(), RuntimeConfig(tmp_path, state_db=tmp_path / "s.db")
        )
        owner = OwnerConnection(runtime.bridge.owner, "owner")
        entered, release = threading.Event(), threading.Event()
        read = runtime.state.history_page

        def blocked(*a, **kw):
            entered.set()
            assert release.wait(2)
            return read(*a, **kw)

        runtime.state.history_page = blocked
        task = asyncio.create_task(
            runtime.controls.dispatch(
                read_command(runtime, runtime.session_id), owner_connection=owner
            )
        )
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            owner.retire()
            release.set()
            result = await asyncio.wait_for(task, 2)
            assert (
                result.type == EventType.CONTROL_REJECTED and "history_page" not in result.payload
            )
        finally:
            release.set()
            await task
            await runtime.close()

    asyncio.run(run())


def test_history_result_uses_only_requester_not_event_bus(tmp_path):
    async def run():
        runtime = SamRuntime(
            ConversationProvider(), RuntimeConfig(tmp_path, state_db=tmp_path / "s.db")
        )
        owner = OwnerConnection(runtime.bridge.owner, "owner")
        c = read_command(runtime, runtime.session_id)
        sent = []

        class Socket:
            def __aiter__(self):
                async def values():
                    yield c.to_json()

                return values()

            async def send(self, value):
                sent.append(json.loads(value))

            async def close(self, *_):
                raise AssertionError("Unexpected close")

        async def forbidden(_):
            raise AssertionError("Private history must not be broadcast")

        publish = runtime.events.publish
        runtime.events.publish = forbidden
        try:
            await runtime.bridge._consume(Socket(), runtime.bridge.owner, owner)
            assert len(sent) == 1 and sent[0]["payload"]["history_page"]["messages"] == []
        finally:
            runtime.events.publish = publish
            await runtime.close()

    asyncio.run(run())


def test_private_page_dedup_window_is_bounded(tmp_path):
    async def run():
        runtime = SamRuntime(
            ConversationProvider(), RuntimeConfig(tmp_path, state_db=tmp_path / "s.db")
        )
        owner = OwnerConnection(runtime.bridge.owner, "owner")
        try:
            for _ in range(12):
                result = await runtime.controls.dispatch(
                    read_command(runtime, runtime.session_id), owner_connection=owner
                )
                assert result.type == EventType.CONTROL_ACKNOWLEDGED
            reads = [
                v
                for v in runtime.controls._history.values()
                if v.payload.get("command_type") == "control.conversation.history.read"
            ]
            assert len(reads) == 8
        finally:
            await runtime.close()

    asyncio.run(run())


def test_current_session_can_read_beyond_restored_window_without_a_model(tmp_path):
    store = SQLiteSessionStore(tmp_path / "current.db")
    session = store.session_id()
    for i in range(101):
        store.append(
            session_id=session,
            turn_id=f"saved-{i}",
            role="user",
            content=f"Synthetic {i}",
            committed_at_ms=1,
        )

    async def run():
        provider = ConversationProvider()
        runtime = SamRuntime(
            provider,
            RuntimeConfig(
                tmp_path, state_db=store.path, model_unavailable_reason="Synthetic unavailable"
            ),
        )
        owner = OwnerConnection(runtime.bridge.owner, "owner")
        try:
            assert len(runtime.conversations.history) == 50
            cursor = None
            for _ in range(3):
                result = await runtime.controls.dispatch(
                    read_command(runtime, session, cursor=cursor), owner_connection=owner
                )
                assert result.type == EventType.CONTROL_ACKNOWLEDGED
                page = result.payload["history_page"]
                cursor = page["next_cursor"]
            assert page["messages"][0]["turn_id"] == "saved-41"
            assert "saved-41" not in {m.turn_id for m in runtime.conversations.history}
            assert runtime.session_id == session and not provider.contexts
        finally:
            await runtime.close()

    asyncio.run(run())
