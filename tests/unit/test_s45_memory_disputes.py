import asyncio
import sqlite3

import pytest

from sam_ambient.core.memory.retrieval import (
    MAX_CONTEXT_CHARS,
    LexicalMemoryRetriever,
    contextualize_disputes,
    serialize_context,
)
from sam_ambient.core.memory.store import MemoryError, MemoryStore
from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import EventType
from sam_ambient.core.storage.backup import BackupKind, create_private_backup, verify_private_backup
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from tests.unit.test_cli import FakeProvider
from tests.unit.test_console_preview import dispatch, wait_for_state


def test_disputes_are_durable_revision_bound_and_only_frame_relevant_recall(tmp_path):
    path = tmp_path / "memory.db"
    store = MemoryStore(path)
    owner = store.owner_id

    def claim(content, scope="personal"):
        return store.create(
            owner,
            kind="fact",
            scope=scope,
            content=content,
            source_kind="owner",
            source_ref="disposable comparison",
        )

    first = claim("The rehearsal uses Birch Hall")
    second = claim("The rehearsal uses Oak Hall")
    third = claim("The rehearsal uses Ash Hall")
    other_scope = claim("The rehearsal uses Pine Hall", "workspace:other")

    def link(left, right, *, unresolved=True):
        return store.set_dispute(
            owner,
            (left.id, left.revision),
            (right.id, right.revision),
            unresolved=unresolved,
            scopes=("personal",),
        )

    with pytest.raises(MemoryError, match="scope"):
        link(first, other_scope)
    link(first, second)
    link(second, third)
    store = MemoryStore(path)
    pairs = [(row.id, row.revision) for row in (first, second, third)]
    relations = store.dispute_peers(owner, ("personal",), pairs)
    assert relations[pairs[0]] == (second.id,)
    assert set(relations[pairs[1]]) == {first.id, third.id}
    assert store.dispute_peers(owner, ("workspace:other",), pairs) == {}
    entries = LexicalMemoryRetriever(store).retrieve("Birch Hall", scopes=("personal",))
    contextualized = contextualize_disputes(store, entries, ("personal",))
    assert {row.record.id for row in contextualized} == {row.record.id for row in entries}
    text = serialize_context(contextualized)
    assert "owner_disputed_claim" in text
    assert len(text) == len(serialize_context(entries)) <= MAX_CONTEXT_CHARS
    assert other_scope.content not in text

    backup = tmp_path / "snapshot.db"
    receipt = create_private_backup(path, backup, kind=BackupKind.MEMORY)
    assert receipt.schema_version == 3
    assert (
        verify_private_backup(backup, kind=BackupKind.MEMORY, expected_sha256=receipt.sha256)
        == receipt
    )
    assert MemoryStore(backup).dispute_peers(owner, ("personal",), pairs) == relations

    link(second, first, unresolved=False)
    assert store.dispute_peers(owner, ("personal",), pairs)[pairs[1]] == (third.id,)
    link(second, first)
    current = store.correct(
        owner,
        second.id,
        content="The rehearsal uses Alder Hall",
        expected_revision=second.revision,
        action_ref="fixture",
    )
    assert store.dispute_peers(owner, ("personal",), pairs) == {}
    with pytest.raises(MemoryError, match="changed"):
        link(first, second)
    link(first, current)
    store.supersede(
        owner,
        first.id,
        expected_revision=first.revision,
        replacement_id=third.id,
        replacement_revision=third.revision,
        allowed_scopes=("personal",),
        action_ref="fixture",
    )
    assert store.dispute_peers(owner, ("personal",), pairs) == {}
    link(current, third)
    store.delete(owner, third.id, expected_revision=third.revision)
    assert store.dispute_peers(owner, ("personal",), [(current.id, current.revision)]) == {}


def test_migrates_existing_v2_memory_without_changing_records(tmp_path):
    path = tmp_path / "v2.db"
    store = MemoryStore(path)
    row = store.create(
        store.owner_id,
        kind="fact",
        scope="personal",
        content="Original claim",
        source_kind="owner",
        source_ref="v2 fixture",
    )
    connection = sqlite3.connect(path)
    try:
        connection.execute("DROP TABLE IF EXISTS memory_disputes")
        connection.execute("PRAGMA user_version=2")
        connection.commit()
    finally:
        connection.close()
    migrated = MemoryStore(path)
    assert migrated.get(store.owner_id, row.id) == row
    assert migrated.dispute_peers(store.owner_id, ("personal",), [(row.id, row.revision)]) == {}


def test_dispute_requires_authenticated_owner_and_projects_current_peers(tmp_path):
    async def run():
        runtime = SamRuntime(
            FakeProvider(), RuntimeConfig(tmp_path, memory_db=tmp_path / "memory.db")
        )
        store = runtime.memory
        assert store is not None
        owner = OwnerConnection(runtime.bridge.owner, "reviewer")
        events = await runtime.events.subscribe()
        left, right = [
            store.create(
                store.owner_id,
                kind="fact",
                scope="personal",
                content=content,
                source_kind="owner",
                source_ref="review fixture",
            )
            for content in ("Tuesday meeting", "Thursday meeting")
        ]

        async def submit(capability, name, sequence, args, connection):
            return await dispatch(
                runtime,
                "control.capability.execute",
                name,
                {"capability": capability, "sequence": sequence, "arguments": args},
                connection,
            )

        try:
            assert "memory.dispute" not in {
                schema.name for schema in runtime.tools.provider_schemas()
            }
            args = {
                "id": left.id,
                "revision": left.revision,
                "peer_id": right.id,
                "peer_revision": right.revision,
                "unresolved": True,
            }
            denied = await submit("memory.dispute", "guest", 1, args, None)
            assert denied.type == EventType.CONTROL_REJECTED
            result = await submit("memory.dispute", "record", 1, args, owner)
            assert result.type == EventType.CONTROL_ACKNOWLEDGED
            marked = await wait_for_state(events, "record", "completed")
            assert marked["result"]["record"]["unresolved_with"] == (right.id,)
            await submit("memory.list", "list", 2, {}, owner)
            listing = await wait_for_state(events, "list", "completed")
            assert {row["id"]: row["unresolved_with"] for row in listing["result"]["records"]} == {
                left.id: (right.id,),
                right.id: (left.id,),
            }
            await submit("memory.dispute", "clear", 3, {**args, "unresolved": False}, owner)
            cleared = await wait_for_state(events, "clear", "completed")
            assert "unresolved_with" not in cleared["result"]["record"]
        finally:
            await runtime.close()

    asyncio.run(run())
