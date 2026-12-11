"""Explicit, scoped SQLite snapshots for a trusted local owner workflow."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
from uuid import UUID, uuid4

from sam_ambient.core.memory.store import MAX_DISPUTES_PER_CLAIM, SCHEMA_VERSION
from sam_ambient.core.storage.sqlite import SQLiteSessionStore

_MEMORY_FILENAME = re.compile(r"sam-memory-[0-9a-f]{32}\.sqlite3")
_MAX_BYTES = 64 * 1024 * 1024
_MAX_SECONDS = 10.0
_SQLITE_INTERNAL_TABLES = {"sqlite_sequence", "sqlite_stat1", "sqlite_stat4"}
_OPERATIONAL_TABLES = {
    "runtime_metadata",
    "committed_messages",
    "conversation_sessions",
    "workspace_context_turns",
    "connection_profiles",
    "ollama_profile_settings",
    "supervisor_metadata",
    "component_status",
    "crash_journal",
    "update_transactions",
    "component_versions",
}
_MEMORY_COLUMNS = {
    "id",
    "owner_id",
    "kind",
    "scope",
    "content",
    "source_kind",
    "source_ref",
    "review",
    "reviewed_by",
    "revision",
    "created_at",
    "updated_at",
    "update_ref",
    "search_text",
}


class BackupKind(StrEnum):
    OPERATIONAL = "operational"
    MEMORY = "memory"


class PrivateBackupError(RuntimeError):
    """A bounded status safe to report without database data or local paths."""


@dataclass(frozen=True, slots=True)
class BackupReceipt:
    kind: BackupKind
    schema_version: int
    workspace_context_markers: bool
    byte_count: int
    sha256: str


def _local_path(path: Path, *, missing_leaf: bool = False, directory: bool = False) -> Path:
    # Reject alternate path resolutions for private data, even in trusted caller code.
    if ".." in path.parts:
        raise PrivateBackupError("Use an explicit local path for a private backup.")
    path = path.absolute()
    if os.name == "nt":
        import ctypes

        if len(path.drive) != 2 or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3:
            raise PrivateBackupError("Choose a fixed local drive for the private backup.")
        if path.is_reserved() or any(
            ":" in part or part.endswith((".", " ")) for part in path.parts[1:]
        ):
            raise PrivateBackupError("Use an ordinary Windows path for a private backup.")
    for part in (*reversed(path.parents), path):
        try:
            attrs = part.lstat()
        except FileNotFoundError:
            if missing_leaf and part == path:
                break
            raise
        if stat.S_ISLNK(attrs.st_mode) or (
            getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise PrivateBackupError("Private backup paths cannot include links or reparse points.")
        if part != path or directory:
            if not stat.S_ISDIR(attrs.st_mode):
                raise PrivateBackupError(
                    "Private backup destination must be an existing directory."
                )
        elif not stat.S_ISREG(attrs.st_mode):
            raise PrivateBackupError("Private backup requires an ordinary database file.")
    return path


def _directory_identity(path: Path) -> tuple[tuple[int, int], ...]:
    identities = []
    for part in (*reversed(path.parents), path):
        attributes = part.lstat()
        if not attributes.st_ino:
            raise PrivateBackupError("Cannot verify the private backup destination identity.")
        identities.append((attributes.st_dev, attributes.st_ino))
    return tuple(identities)


@dataclass(frozen=True, slots=True)
class _SavedMemoryBackup:
    filename: str
    receipt: BackupReceipt
    file_identity: tuple[int, int]

    @classmethod
    def load(cls, data: dict[str, object] | None, binding: str) -> _SavedMemoryBackup | None:
        if data is None or data.get("binding") != binding:
            return None
        name, digest, size, version, identity = (
            data.get(key) for key in ("filename", "sha256", "size", "schema", "file")
        )
        if (
            not isinstance(name, str)
            or not _MEMORY_FILENAME.fullmatch(name)
            or not isinstance(digest, str)
            or not re.fullmatch(r"[a-f0-9]{64}", digest)
            or type(size) is not int
            or not 1 <= size <= _MAX_BYTES
            or type(version) is not int
            or not 1 <= version <= SCHEMA_VERSION
            or not isinstance(identity, list)
            or len(identity) != 2
            or not all(type(part) is int and part >= 0 for part in identity)
            or not identity[1]
        ):
            return None
        return cls(
            name, BackupReceipt(BackupKind.MEMORY, version, False, size, digest), tuple(identity)
        )


@dataclass(slots=True)
class _MemoryBackupSession:
    latest: _SavedMemoryBackup | None = None
    create_lock: Lock = field(default_factory=Lock)


@dataclass(frozen=True, slots=True)
class MemoryBackupDestination:
    """Existing private host directory pinned at runtime startup."""

    path: Path
    identity: tuple[tuple[int, int], ...]
    _state: SQLiteSessionStore | None = field(default=None, repr=False, compare=False)
    _binding: str = field(default="", repr=False)
    _session: _MemoryBackupSession = field(
        default_factory=_MemoryBackupSession, init=False, repr=False, compare=False
    )

    @property
    def latest(self) -> tuple[str, BackupReceipt] | None:
        saved = self._session.latest
        return (saved.filename, saved.receipt) if saved else None

    @classmethod
    def select(
        cls,
        path: Path,
        *,
        workspace_root: Path,
        state: SQLiteSessionStore | None = None,
        memory_owner: str | None = None,
    ) -> MemoryBackupDestination:
        try:
            if not path.is_absolute():
                raise PrivateBackupError("Use an absolute private backup destination.")
            path = _local_path(path, directory=True)
            if path.is_relative_to(workspace_root.resolve()):
                raise PrivateBackupError(
                    "The private backup destination must be outside the workspace."
                )
            identity = _directory_identity(path)
            binding = hashlib.sha256(
                json.dumps([os.path.normcase(str(path)), identity, memory_owner]).encode("utf-8")
            ).hexdigest()
            destination = cls(path, identity, state if memory_owner else None, binding)
            if destination._state is not None:
                destination._session.latest = _SavedMemoryBackup.load(
                    destination._state.memory_backup_receipt(), binding
                )
            return destination
        except (OSError, ValueError):
            raise PrivateBackupError("The private backup destination is unavailable.") from None

    def require_current(self) -> None:
        try:
            identity = _directory_identity(_local_path(self.path, directory=True))
        except (OSError, ValueError):
            raise PrivateBackupError("The private backup destination is unavailable.") from None
        if identity != self.identity:
            raise PrivateBackupError(
                "The private backup destination changed. Restart after checking it."
            )

    def create(self, source: Path, *, authorize: Callable[[], None]) -> tuple[str, BackupReceipt]:
        filename = f"sam-memory-{uuid4().hex}.sqlite3"

        def check() -> None:
            authorize()
            self.require_current()

        with self._session.create_lock:
            path = self.path / filename
            receipt = create_private_backup(source, path, kind=BackupKind.MEMORY, authorize=check)
            check()
            identity = self._saved_file_identity(path)
            self._session.latest = _SavedMemoryBackup(filename, receipt, identity)
            if self._state is not None:
                try:
                    self._state.remember_memory_backup_receipt(
                        {
                            "binding": self._binding,
                            "filename": filename,
                            "sha256": receipt.sha256,
                            "size": receipt.byte_count,
                            "schema": receipt.schema_version,
                            "file": list(identity),
                        },
                        authorize=check,
                    )
                except sqlite3.Error:
                    raise PrivateBackupError(
                        "Backup created. Its receipt could not be saved for restart."
                    ) from None
        return filename, receipt

    @staticmethod
    def _saved_file_identity(path: Path) -> tuple[int, int]:
        try:
            info = _local_path(path).stat()
            if info.st_ino:
                return info.st_dev, info.st_ino
        except (OSError, ValueError):
            pass
        raise PrivateBackupError("The original backup file is unavailable.")

    def verify_latest(self, filename: str, *, authorize: Callable[[], None]) -> BackupReceipt:
        authorize()
        approved = self._session.latest
        if approved is None or filename != approved.filename:
            raise PrivateBackupError("Refresh Memory to select the latest known backup.")
        path = self.path / approved.filename

        def check() -> None:
            authorize()
            self.require_current()
            if self._saved_file_identity(path) != approved.file_identity:
                raise PrivateBackupError("The backup file was replaced and could not be verified.")
            if self._session.latest is not approved:
                raise PrivateBackupError(
                    "A newer backup is available. Refresh Memory and try again."
                )

        receipt = verify_private_backup(
            path,
            kind=BackupKind.MEMORY,
            expected_sha256=approved.receipt.sha256,
            authorize=check,
        )
        if receipt != approved.receipt:
            raise PrivateBackupError("Private backup does not match its saved receipt.")
        return receipt


def _columns(db: sqlite3.Connection, name: str) -> set[str]:
    # Table names originate in the fixed schema checks below.
    return {row[1] for row in db.execute(f"PRAGMA table_info({name})")}


def _inspect_disputes(db: sqlite3.Connection, owner: str) -> None:
    if _columns(db, "memory_disputes") != {
        "left_id",
        "right_id",
        "left_revision",
        "right_revision",
    }:
        raise PrivateBackupError("Unrecognized Memory relationship schema.")
    invalid = db.execute(
        """
        SELECT 1 FROM memory_disputes AS link
        LEFT JOIN memories AS first ON first.id=link.left_id
        LEFT JOIN memories AS second ON second.id=link.right_id
        WHERE link.left_id IS NULL OR link.right_id IS NULL OR link.left_id >= link.right_id
            OR first.id IS NULL OR second.id IS NULL
            OR first.scope IS NOT second.scope
            OR first.reviewed_by IS NOT ? OR second.reviewed_by IS NOT ?
            OR first.review IS NOT 'reviewed' OR second.review IS NOT 'reviewed'
            OR first.superseded_by IS NOT NULL OR second.superseded_by IS NOT NULL
            OR first.revision IS NOT link.left_revision
            OR second.revision IS NOT link.right_revision
        LIMIT 1
        """,
        (owner, owner),
    ).fetchone()
    too_many = db.execute(
        """
        WITH sides AS (SELECT left_id AS id FROM memory_disputes
                       UNION ALL SELECT right_id FROM memory_disputes)
        SELECT 1 FROM sides GROUP BY id HAVING COUNT(*) > ? LIMIT 1
        """,
        (MAX_DISPUTES_PER_CLAIM,),
    ).fetchone()
    duplicates = db.execute(
        "SELECT 1 FROM memory_disputes GROUP BY left_id,right_id HAVING COUNT(*)>1 LIMIT 1"
    ).fetchone()
    if invalid or too_many or duplicates:
        raise PrivateBackupError("Memory relationship integrity check failed.")


def _inspect(db: sqlite3.Connection, kind: BackupKind) -> tuple[int, bool]:
    db.execute("PRAGMA trusted_schema=OFF")
    schema = db.execute("SELECT name,type,sql FROM sqlite_schema WHERE type!='index'").fetchall()
    if any(
        type_ != "table" or (sql or "").upper().startswith("CREATE VIRTUAL")
        for _, type_, sql in schema
    ):
        raise PrivateBackupError("Unrecognized private database schema.")
    tables = {name for name, _, _ in schema} - _SQLITE_INTERNAL_TABLES
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if kind is BackupKind.MEMORY:
        expected_tables = {"memory_meta", "memories"}
        if version >= 3:
            expected_tables.add("memory_disputes")
        if tables != expected_tables or version not in (1, 2, SCHEMA_VERSION):
            raise PrivateBackupError("Unrecognized Memory scope or schema version.")
        columns = _columns(db, "memories")
        expected = _MEMORY_COLUMNS | ({"superseded_by", "superseded_at"} if version >= 2 else set())
        if columns != expected or _columns(db, "memory_meta") != {"key", "value"}:
            raise PrivateBackupError("Incomplete or unrecognized Memory schema.")
        owner = db.execute("SELECT value FROM memory_meta WHERE key='owner'").fetchone()
        if not owner:
            raise PrivateBackupError("Memory backup requires an existing owner identity.")
        UUID(owner[0])
        if db.execute(
            "SELECT 1 FROM memories WHERE owner_id != ? OR revision < 1 LIMIT 1", (owner[0],)
        ).fetchone():
            raise PrivateBackupError("Memory owner or revision integrity check failed.")
        if (
            version >= 2
            and db.execute("""
            SELECT 1 FROM memories AS old LEFT JOIN memories AS replacement
              ON replacement.id = old.superseded_by
            WHERE (old.superseded_by IS NULL) != (old.superseded_at IS NULL)
               OR old.superseded_by = old.id
               OR (replacement.id IS NOT NULL AND replacement.scope != old.scope)
            LIMIT 1
        """).fetchone()
        ):
            raise PrivateBackupError("Memory supersession integrity check failed.")
        if version >= 3:
            _inspect_disputes(db, owner[0])
    elif kind is BackupKind.OPERATIONAL:
        if (
            not {"runtime_metadata", "committed_messages"} <= tables <= _OPERATIONAL_TABLES
            or version != 0
        ):
            raise PrivateBackupError("Unrecognized operational scope or schema version.")
        row = db.execute(
            "SELECT value FROM runtime_metadata WHERE key='conversation_schema'"
        ).fetchone()
        if row is not None and row[0] != "1":
            raise PrivateBackupError("Unrecognized conversation schema version.")
        if _columns(db, "runtime_metadata") != {"key", "value"} or _columns(
            db, "committed_messages"
        ) != {
            "sequence",
            "session_id",
            "turn_id",
            "role",
            "content",
            "committed_at_ms",
            "truncated",
        }:
            raise PrivateBackupError("Incomplete operational database schema.")
        # Legacy files lack a marker table. Preserve that shape rather than migrating in place.
        if "workspace_context_turns" in tables and _columns(db, "workspace_context_turns") != {
            "session_id",
            "turn_id",
        }:
            raise PrivateBackupError("Incomplete private context marker schema.")
    else:
        raise PrivateBackupError("An explicit supported private backup scope is required.")
    if (
        db.execute("PRAGMA integrity_check(1)").fetchone() != ("ok",)
        or db.execute("PRAGMA foreign_key_check").fetchone() is not None
    ):
        raise PrivateBackupError("Private database integrity check failed.")
    return version, "workspace_context_turns" in tables


def _check_time(deadline: float) -> None:
    if monotonic() >= deadline:
        raise PrivateBackupError("Private backup exceeded its time budget.")


def _check_sidecars(path: Path) -> None:
    if any(os.path.lexists(f"{path}{suffix}") for suffix in ("-wal", "-shm", "-journal")):
        raise PrivateBackupError("Use a standalone snapshot path without SQLite sidecars.")


def _file_identity(attributes: os.stat_result) -> tuple[int, int, int, int]:
    return attributes.st_dev, attributes.st_ino, attributes.st_size, attributes.st_mtime_ns


def _verify(
    path: Path,
    kind: BackupKind,
    deadline: float,
    *,
    expected_sha256: str | None = None,
    authorize: Callable[[], None] | None = None,
) -> BackupReceipt:
    def check() -> None:
        _check_time(deadline)
        if authorize is not None:
            authorize()

    check()
    _check_sidecars(path)
    identity = _file_identity(path.stat())
    size = identity[2]
    if not 0 < size <= _MAX_BYTES:
        raise PrivateBackupError("Private backup is empty or exceeds its size budget.")
    digest = hashlib.sha256()
    with path.open("rb") as snapshot:
        if _file_identity(os.fstat(snapshot.fileno())) != identity:
            raise PrivateBackupError("Private backup changed during verification.")
        remaining = size
        while remaining:
            check()
            chunk = snapshot.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise PrivateBackupError("Private backup changed during verification.")
            digest.update(chunk)
            remaining -= len(chunk)
    sha256 = digest.hexdigest()
    if expected_sha256 is not None and sha256 != expected_sha256:
        raise PrivateBackupError("Private backup digest does not match the expected receipt.")
    check()
    if _file_identity(_local_path(path).stat()) != identity:
        raise PrivateBackupError("Private backup changed during verification.")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.set_progress_handler(lambda: int(monotonic() >= deadline), 1000)
        version, markers = _inspect(db, kind)
    check()
    _check_sidecars(path)
    if _file_identity(_local_path(path).stat()) != identity:
        raise PrivateBackupError("Private backup changed during verification.")
    return BackupReceipt(kind, version, markers, size, sha256)


def verify_private_backup(
    path: Path,
    *,
    kind: BackupKind,
    expected_sha256: str | None = None,
    authorize: Callable[[], None] | None = None,
) -> BackupReceipt:
    """Check a completed standalone snapshot, without opening it for migration."""
    if not isinstance(kind, BackupKind):
        raise PrivateBackupError("An explicit supported private backup scope is required.")
    try:
        if authorize is not None:
            authorize()
        return _verify(
            _local_path(path),
            kind,
            monotonic() + _MAX_SECONDS,
            expected_sha256=expected_sha256,
            authorize=authorize,
        )
    except (OSError, sqlite3.Error, ValueError, TypeError):
        raise PrivateBackupError("Private backup verification failed.") from None


def _publish(stage: Path, final: Path) -> None:
    if os.name == "nt":
        os.rename(stage, final)  # Windows rename fails if final exists.
    else:
        os.link(stage, final)  # Exclusive publication without replacement on POSIX.


def create_private_backup(
    source: Path,
    destination: Path,
    *,
    kind: BackupKind,
    authorize: Callable[[], None] | None = None,
) -> BackupReceipt:
    """Copy one explicitly selected database into a trusted private local directory.

    This plaintext primitive has no automatic backup or restore entry point. The
    caller provides the authority and ensures that the directory is private. A
    receipt identifies one consistent database snapshot, not a multi-database bundle.
    """
    if not isinstance(kind, BackupKind):
        raise PrivateBackupError("An explicit supported private backup scope is required.")
    deadline = monotonic() + _MAX_SECONDS

    def check() -> None:
        _check_time(deadline)
        if authorize is not None:
            authorize()

    try:
        check()
        source = _local_path(source)
        destination = _local_path(destination, missing_leaf=True)
        if os.path.lexists(destination):
            raise PrivateBackupError("Private backup destination already exists.")
        _check_sidecars(destination)
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db,
            closing(sqlite3.connect(":memory:")) as snapshot,
        ):
            page_size = db.execute("PRAGMA page_size").fetchone()[0]
            snapshot.execute(f"PRAGMA page_size={page_size}")

            def bounded_backup(_status: int, _remaining: int, total: int) -> None:
                check()
                if total * page_size > _MAX_BYTES:
                    raise PrivateBackupError("Private database exceeds the backup size budget.")

            bounded_backup(0, 0, db.execute("PRAGMA page_count").fetchone()[0])
            db.backup(snapshot, pages=64, progress=bounded_backup, sleep=0.025)
            snapshot.set_progress_handler(lambda: int(monotonic() >= deadline), 1000)
            version, markers = _inspect(snapshot, kind)
            check()
            with TemporaryDirectory(prefix=".sam-backup-", dir=destination.parent) as tmp:
                stage = Path(tmp) / "snapshot.sqlite3"
                os.close(os.open(stage, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
                # Compact the in-memory copy to omit deleted page contents from the export.
                snapshot.execute("VACUUM INTO ?", (str(stage),))
                receipt = _verify(stage, kind, deadline)
                if (receipt.schema_version, receipt.workspace_context_markers) != (
                    version,
                    markers,
                ):
                    raise PrivateBackupError(
                        "Private backup schema changed during snapshot creation."
                    )
                with stage.open("r+b") as handle:
                    os.fsync(handle.fileno())
                check()
                _check_sidecars(destination)
                final = _local_path(destination, missing_leaf=True)
                check()
                _publish(stage, final)
                return receipt
    except FileExistsError:
        raise PrivateBackupError("Private backup destination already exists.") from None
    except (OSError, sqlite3.Error, ValueError, TypeError):
        raise PrivateBackupError(
            "Private backup failed. Check the selected database and destination."
        ) from None
