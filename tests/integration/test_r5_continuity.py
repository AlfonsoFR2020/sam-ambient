"""Actual SQLite/runtime owner path; in-process fakes, no listener or speech engine."""

import asyncio
import json
import os
import re
from pathlib import Path

import pytest

from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import ControlCommand, EventType
from sam_ambient.core.session.conversation import ConversationView
from sam_ambient.core.storage.sqlite import SQLiteSessionStore
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from tests.unit.test_conversation_context import ConversationProvider
from tests.unit.test_conversation_sessions import select


def test_r5_durable_resume_owner_revision_and_recovery_trace(tmp_path):
    async def run():
        store = SQLiteSessionStore(tmp_path / "state.db")
        original = store.session_id()
        for session, turn, role, text in (
            (original, "saved", "user", "Synthetic retained question"),
            (original, "saved", "assistant", "Synthetic retained answer"),
            ("r5-retained", "unfinished", "user", "Synthetic unfinished request"),
        ):
            store.append(
                session_id=session, turn_id=turn, role=role, content=text, committed_at_ms=1
            )
        provider = ConversationProvider()
        runtime = SamRuntime(
            provider,
            RuntimeConfig(
                tmp_path, model="r5-exact", state_db=store.path, memory_db=tmp_path / "memory.db"
            ),
        )
        owner = OwnerConnection(runtime.bridge.owner, "r5-owner")
        events, stages = [], []
        runtime.events.add_observer(events.append)

        def stage(name):
            stages.append({"name": name, "events": [event.to_dict() for event in events]})
            events.clear()

        try:
            events.append(runtime._ready_event())
            stage("restored")
            assert not provider.contexts
            denied = await select(runtime, None, "resume", "r5-retained", identity="denied")
            assert denied.type == EventType.CONTROL_REJECTED
            events.append(denied)
            stale = await select(
                runtime, owner, "resume", "r5-retained", revision=999, identity="stale"
            )
            assert stale.type == EventType.CONTROL_REJECTED and runtime.session_id == original
            events.append(stale)
            stage("denied-and-stale")
            accepted = await select(runtime, owner, "resume", "r5-retained", identity="resume")
            assert accepted.type == EventType.CONTROL_ACKNOWLEDGED
            events.append(accepted)
            stage("resumed")
            assert runtime.conversations.snapshot()["incomplete_turns"] == ["unfinished"]
            assert not provider.contexts  # Selection/rehydration never repeats saved inference.
            duplicate = await select(runtime, owner, "resume", "r5-retained", identity="resume")
            assert duplicate == accepted and runtime.conversations.revision == 1
            submitted = await runtime.controls.dispatch(
                ControlCommand(
                    type="control.user_message.submit",
                    command_id="typed",
                    session_id=runtime.session_id,
                    monotonic_ms=1,
                    payload={"text": "Synthetic next turn"},
                ),
                owner_connection=owner,
            )
            assert submitted.type == EventType.CONTROL_ACKNOWLEDGED
            events.append(submitted)
            await asyncio.wait_for(runtime._active_done.wait(), 2)
            assert (
                runtime.state.read_conversation(original).history[0].content
                == "Synthetic retained question"
            )
            assert runtime.conversations.history[-1].content == "Your color is green."
            stage("answered")
            events.append(runtime._ready_event())
            stage("fresh-snapshot")
            changed = await select(runtime, owner, "resume", original, identity="return")
            assert changed.type == EventType.CONTROL_ACKNOWLEDGED
            events.append(changed)
            stage("returned")
            assert len(runtime.conversations.history) == 2 and len(provider.contexts) == 1
            assert not runtime.memory.list(runtime.memory.owner_id)
            assert not runtime.owner_actions.active
            output = os.environ.get("SAM_R5_TRACE")
            if output:
                aliases = {original: "r5-original"}

                def normalize(value):
                    if isinstance(value, str):
                        if re.fullmatch(r"[0-9a-f-]{36}", value):
                            aliases.setdefault(value, f"identity-{len(aliases)}")
                        return aliases.get(value, value)
                    if isinstance(value, list):
                        return [normalize(item) for item in value]
                    if isinstance(value, dict):
                        return {
                            key: (
                                0 if key in {"monotonic_ms", "updated_at_ms"} else normalize(item)
                            )
                            for key, item in value.items()
                        }
                    return value

                trace = normalize(stages)
                sequence = 0
                for section in trace:
                    for event in section["events"]:
                        sequence += 1
                        event["monotonic_ms"] = sequence
                await asyncio.to_thread(
                    Path(output).write_text, json.dumps(trace, indent=2) + "\n", encoding="utf-8"
                )
        finally:
            assert (await runtime.close()).state.value == "completed"

    asyncio.run(run())


@pytest.mark.parametrize("count", [0, 2, 65, 510])
def test_r5_snapshot_and_storage_cost_bounds(tmp_path, count):
    store = SQLiteSessionStore(tmp_path / "state.db")
    session = store.session_id()
    for index in range(count):
        store.append(
            session_id=session,
            turn_id=f"turn-{index}",
            role="user" if index % 2 == 0 else "assistant",
            content="😀" * 16001,
            committed_at_ms=index,
        )
    selected = store.read_conversation(session)
    snapshot = ConversationView(session, selected).snapshot()
    assert len(store.recent(limit=500)) == min(count, 500)
    assert len(selected.history) == min(count, 50)
    assert sum(len(item["text"]) for item in snapshot["history"]) <= 48000
    assert len(snapshot["retained"]) <= 32
    assert len({(item["turn_id"], item["role"]) for item in snapshot["history"]}) == len(
        snapshot["history"]
    )
    if count:
        assert snapshot["history"][-1]["turn_id"] == f"turn-{count - 1}"


def test_r5_late_durable_message_cannot_cross_active_session(tmp_path):
    store = SQLiteSessionStore(tmp_path / "state.db")
    original = store.session_id()
    selection = store.change_conversation(session_id=original, expected_revision=0, action="new")
    view = ConversationView(selection.session_id, selection)
    late = store.append(
        session_id=original,
        turn_id="late",
        role="assistant",
        content="Synthetic old session text",
        committed_at_ms=2,
    )
    view.remember(late)
    assert not view.history and view.snapshot()["draft"] is None
    assert store.read_conversation(original).history[0].content == late.content
