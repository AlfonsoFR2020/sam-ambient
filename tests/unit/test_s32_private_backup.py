import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from shutil import copyfile

import pytest

from sam_ambient.core.memory.store import MemoryStore
from sam_ambient.core.storage import SQLiteSessionStore


def test_operational_snapshot_preserves_privacy_marker_and_exact_history(tmp_path: Path):
    from sam_ambient.core.storage.backup import (
        BackupKind,
        create_private_backup,
        verify_private_backup,
    )

    source, destination = tmp_path / "operational.db", tmp_path / "private-copy.db"
    store = SQLiteSessionStore(source)
    store.append(
        session_id="s",
        turn_id="attached",
        role="user",
        content="Private question",
        committed_at_ms=1,
        workspace_context=True,
    )
    store.append(
        session_id="s",
        turn_id="attached",
        role="assistant",
        content="Private reply",
        committed_at_ms=2,
    )
    store.append(
        session_id="s",
        turn_id="normal",
        role="user",
        content="Ordinary question",
        committed_at_ms=3,
    )
    with closing(sqlite3.connect(source)) as connection:
        # Hold WAL open so the backup must observe committed sidecar pages.
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            "UPDATE committed_messages SET content=? WHERE turn_id='normal'",
            ("Latest ordinary question",),
        )
        connection.commit()
        receipt = create_private_backup(source, destination, kind=BackupKind.OPERATIONAL)

    assert receipt.workspace_context_markers is True
    assert (
        verify_private_backup(
            destination, kind=BackupKind.OPERATIONAL, expected_sha256=receipt.sha256
        )
        == receipt
    )
    restored = SQLiteSessionStore(destination)
    assert [row.content for row in restored.recent(session_id="s")] == [
        "Private question",
        "Private reply",
        "Latest ordinary question",
    ]
    assert [row.content for row in restored.recent(session_id="s", for_context=True)] == [
        "Latest ordinary question",
    ]


def test_historical_memory_migration_is_explicit_and_repeatable(tmp_path: Path):
    from sam_ambient.core.storage.backup import BackupKind, create_private_backup

    source, destination = tmp_path / "historical.db", tmp_path / "migration-copy.db"
    store = MemoryStore(source)
    claim = store.create(
        store.owner_id,
        kind="fact",
        scope="personal",
        content="Existing claim",
        source_kind="owner",
        source_ref="historical fixture",
    )
    with closing(sqlite3.connect(source)) as connection, connection:
        connection.execute("ALTER TABLE memories DROP COLUMN superseded_by")
        connection.execute("ALTER TABLE memories DROP COLUMN superseded_at")
        connection.execute("DROP TABLE memory_disputes")
        connection.execute("PRAGMA user_version=1")

    receipt = create_private_backup(source, destination, kind=BackupKind.MEMORY)
    assert receipt.schema_version == 1
    with closing(sqlite3.connect(source)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (1,)
    for _ in range(2):
        reopened = MemoryStore(destination)
        assert reopened.owner_id == store.owner_id
        assert reopened.get(store.owner_id, claim.id) == claim


def test_disposable_memory_recovery_preserves_review_scope_and_snapshot(tmp_path: Path):
    from sam_ambient.core.memory.retrieval import LexicalMemoryRetriever
    from sam_ambient.core.storage.backup import (
        BackupKind,
        create_private_backup,
        verify_private_backup,
    )

    source, snapshot, recovered_path = (
        tmp_path / name for name in ("memory.db", "backup.db", "restored.db")
    )
    store = MemoryStore(source)

    def claim(text, scope, source_kind="owner"):
        return store.create(
            store.owner_id,
            kind="fact",
            scope=scope,
            content=text,
            source_kind=source_kind,
            source_ref="fixture",
        )

    older = claim("Cedar cabinet has brass handles.", "personal")
    current = claim("Cedar cabinet has blue handles.", "personal")
    proposal = claim("Cedar cabinet has green handles.", "personal", "web")
    unrelated = claim("Cedar cabinet has yellow handles.", "workspace:other")
    archived = store.supersede(
        store.owner_id,
        older.id,
        replacement_id=current.id,
        expected_revision=older.revision,
        replacement_revision=current.revision,
        allowed_scopes=("personal",),
        action_ref="fixture",
    )
    receipt = create_private_backup(source, snapshot, kind=BackupKind.MEMORY)
    assert (
        verify_private_backup(snapshot, kind=BackupKind.MEMORY, expected_sha256=receipt.sha256)
        == receipt
    )
    copyfile(snapshot, recovered_path)
    recovered = MemoryStore(recovered_path)
    assert recovered.owner_id == store.owner_id
    for record in (archived, current, proposal, unrelated):
        assert recovered.get(store.owner_id, record.id) == record
    entries = LexicalMemoryRetriever(recovered).retrieve(
        "cedar cabinet handles", scopes=("personal",)
    )
    assert [entry.record.id for entry in entries] == [current.id]
    assert sha256(snapshot.read_bytes()).hexdigest() == receipt.sha256


def test_compacted_export_preserves_archive_but_omits_deleted_page_contents(tmp_path: Path):
    from sam_ambient.core.storage.backup import BackupKind, create_private_backup

    source, destination = tmp_path / "records.db", tmp_path / "snapshot.db"
    store = MemoryStore(source)

    def claim(text):
        return store.create(
            store.owner_id,
            kind="fact",
            scope="personal",
            content=text,
            source_kind="owner",
            source_ref="fixture",
        )

    first, second = claim("The original reviewed answer"), claim("The revised reviewed answer")
    archived = store.supersede(
        store.owner_id,
        first.id,
        expected_revision=first.revision,
        replacement_id=second.id,
        replacement_revision=second.revision,
        allowed_scopes=("personal",),
        action_ref="confirmed fixture",
    )
    sentinel = "A discarded historical SQLite fixture value"
    discarded = claim(sentinel)
    with closing(sqlite3.connect(source)) as connection, connection:
        connection.execute("PRAGMA secure_delete=OFF")
        connection.execute("DELETE FROM memories WHERE id=?", (discarded.id,))
    assert sentinel.encode() in source.read_bytes()
    create_private_backup(source, destination, kind=BackupKind.MEMORY)
    assert sentinel.encode() not in destination.read_bytes()
    reopened = MemoryStore(destination)
    assert reopened.get(reopened.owner_id, archived.id) == archived
    assert reopened.get(reopened.owner_id, second.id) == second


def test_wrong_scope_corruption_and_partial_migration_fail_closed(tmp_path: Path):
    from sam_ambient.core.storage.backup import (
        BackupKind,
        PrivateBackupError,
        create_private_backup,
    )

    source, destination = tmp_path / "memory.db", tmp_path / "copy.db"
    MemoryStore(source)
    with pytest.raises(PrivateBackupError, match=r"scope|schema"):
        create_private_backup(source, destination, kind=BackupKind.OPERATIONAL)
    with closing(sqlite3.connect(source)) as connection, connection:
        connection.execute("ALTER TABLE memories DROP COLUMN superseded_at")
    with pytest.raises(PrivateBackupError, match="schema"):
        create_private_backup(source, destination, kind=BackupKind.MEMORY)
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"Invalid SQLite data with private contents")
    with pytest.raises(PrivateBackupError) as raised:
        create_private_backup(corrupt, destination, kind=BackupKind.MEMORY)
    assert "private contents" not in str(raised.value)
    assert not destination.exists()
    assert not list(tmp_path.glob(".sam-backup-*"))


def test_no_clobber_including_race_and_wrong_digest(tmp_path: Path, monkeypatch):
    from sam_ambient.core.storage import backup

    source, destination = tmp_path / "memory.db", tmp_path / "copy.db"
    MemoryStore(source)
    publish = backup._publish

    def race(stage, final):
        final.write_bytes(b"Existing private file")
        publish(stage, final)

    monkeypatch.setattr(backup, "_publish", race)
    with pytest.raises(backup.PrivateBackupError, match="already exists"):
        backup.create_private_backup(source, destination, kind=backup.BackupKind.MEMORY)
    assert destination.read_bytes() == b"Existing private file"
    assert not list(tmp_path.glob(".sam-backup-*"))

    monkeypatch.setattr(backup, "_publish", publish)
    unused = tmp_path / "good.db"
    backup.create_private_backup(source, unused, kind=backup.BackupKind.MEMORY)
    with pytest.raises(backup.PrivateBackupError, match="digest"):
        backup.verify_private_backup(
            unused, kind=backup.BackupKind.MEMORY, expected_sha256="0" * 64
        )

    sidecar = tmp_path / "old.db-wal"
    sidecar.write_bytes(b"Unrelated data")
    with pytest.raises(backup.PrivateBackupError, match="sidecars"):
        backup.create_private_backup(source, tmp_path / "old.db", kind=backup.BackupKind.MEMORY)
    assert sidecar.read_bytes() == b"Unrelated data"
