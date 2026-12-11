"""Transactional, content-removing single-owner SQLite memory storage."""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from unicodedata import normalize
from uuid import UUID, uuid4

SCHEMA_VERSION = 3
MAX_DISPUTES_PER_CLAIM = 8
MAX_CONTENT = 1200
KINDS = ("fact", "preference", "project")
SOURCES = ("owner", "model", "conversation", "tool", "web")
MAX_PROPOSED = 100
MAX_EMBEDDING_RECORDS = 64
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_GUARD: ContextVar[Callable[[], None]] = ContextVar(
    "memory_transaction_guard", default=lambda: None
)
_SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk|ghp|github_pat)[-_][\w-]{16,}"
    r"|\b(?:password|passwd|api[_ -]?key|auth[_ -]?token|secret)\s*[:=]\s*\S+"
    r"|\bBearer\s+[\w./+-]{12,}|https?://[^\s/@]+:[^\s/@]+@",
    re.IGNORECASE,
)


class MemoryError(ValueError):
    """A sanitized memory failure, safe to report without content or SQL details."""


@contextmanager
def guarded_transaction(check: Callable[[], None]) -> Iterator[None]:
    handle = _GUARD.set(check)
    try:
        yield
    finally:
        _GUARD.reset(handle)


def default_memory_path() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "Sam" / "memory.sqlite3"


def words(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


def terms(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(words(text)))


def _claim_key(content: str) -> str:
    return " ".join(normalize("NFC", content.casefold()).split())


def validate_content(content: str) -> str:
    if not isinstance(content, str) or not content.strip() or len(content) > MAX_CONTENT:
        raise MemoryError(f"Memory must contain 1-{MAX_CONTENT} characters")
    if "\x00" in content or _SECRET.search(content):
        raise MemoryError("Credentials or secret-like material cannot be ordinary memory")
    return content.strip()


def _text(value: str, maximum: int, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or "\x00" in value:
        raise MemoryError(f"Invalid memory {name}")
    if _SECRET.search(value):
        raise MemoryError("Credentials cannot be memory metadata")
    return value.strip()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    id: str
    owner_id: str
    kind: str
    scope: str
    content: str = field(repr=False)
    source_kind: str
    source_ref: str
    review: str
    reviewed_by: str | None
    revision: int
    created_at: str
    updated_at: str
    update_ref: str | None
    superseded_by: str | None = None
    superseded_at: str | None = None

    def to_data(self) -> dict:
        return asdict(self)


class MemoryStore:
    """No shared connection, transcript import, deleted-content audit or background loop."""

    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        self._transaction_lock = RLock()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version not in {0, 1, 2, SCHEMA_VERSION}:
                    raise MemoryError("Unsupported memory schema; database left unchanged")
                if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                    raise MemoryError("Memory database integrity check failed")
                db.execute(
                    "CREATE TABLE IF NOT EXISTS memory_meta "
                    "(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
                )
                db.execute(
                    "CREATE TABLE IF NOT EXISTS memories ("
                    "id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, kind TEXT NOT NULL, "
                    "scope TEXT NOT NULL, content TEXT NOT NULL, source_kind TEXT NOT NULL, "
                    "source_ref TEXT NOT NULL, review TEXT NOT NULL, reviewed_by TEXT, "
                    "revision INTEGER NOT NULL, created_at TEXT NOT NULL, "
                    "updated_at TEXT NOT NULL, "
                    "update_ref TEXT, search_text TEXT NOT NULL)"
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS memory_scope ON memories(owner_id, scope, review)"
                )
                if version < 2:
                    db.execute("ALTER TABLE memories ADD COLUMN superseded_by TEXT")
                    db.execute("ALTER TABLE memories ADD COLUMN superseded_at TEXT")
                db.execute("INSERT OR IGNORE INTO memory_meta VALUES ('owner', ?)", (str(uuid4()),))
                self.owner_id = db.execute(
                    "SELECT value FROM memory_meta WHERE key='owner'"
                ).fetchone()[0]
                UUID(self.owner_id)
                # A supported version with incompatible columns is not a recoverable empty store.
                db.execute(
                    "SELECT "
                    + ",".join(MemoryRecord.__dataclass_fields__)
                    + ",search_text FROM memories LIMIT 0"
                )
                if version < 3:
                    db.execute("""
                        CREATE TABLE memory_disputes (
                            left_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                            right_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                            left_revision INTEGER NOT NULL,
                            right_revision INTEGER NOT NULL,
                            PRIMARY KEY(left_id, right_id),
                            CHECK(left_id < right_id AND left_revision > 0 AND right_revision > 0)
                        )
                    """)
                    db.execute("CREATE INDEX memory_dispute_peer ON memory_disputes(right_id)")
                db.execute(
                    "SELECT left_id,right_id,left_revision,right_revision "
                    "FROM memory_disputes LIMIT 0"
                )
                db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        except (OSError, ValueError, TypeError, sqlite3.Error) as error:
            if isinstance(error, MemoryError):
                raise
            raise MemoryError("Memory database unavailable or invalid") from None

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        # One store's workers must not consume SQLite's bounded external-lock
        # wait while another worker of that same store is committing.
        with self._transaction_lock, self._connection() as db:
            yield db

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = None
        try:
            db = sqlite3.connect(self.path, timeout=0.25)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                _GUARD.get()()
                yield db
                _GUARD.get()()
        except sqlite3.Error:
            raise MemoryError(
                "Memory database unavailable; text conversation remains usable"
            ) from None
        finally:
            if db is not None:
                db.close()

    def _owner(self, owner: str) -> None:
        if owner != self.owner_id:
            raise MemoryError("Memory owner scope denied")

    @staticmethod
    def _record(row: sqlite3.Row) -> MemoryRecord:
        try:
            record = MemoryRecord(
                **{field: row[field] for field in MemoryRecord.__dataclass_fields__}
            )
            UUID(record.id)
            UUID(record.owner_id)
            validate_content(record.content)
            if (
                record.kind not in KINDS
                or record.source_kind not in SOURCES
                or record.review not in {"reviewed", "proposed"}
                or not isinstance(record.revision, int)
                or record.revision < 1
            ):
                raise MemoryError("Invalid stored memory record")
            _text(record.scope, 128, "scope")
            _text(record.source_ref, 256, "source reference")
            if record.superseded_by is not None:
                UUID(record.superseded_by)
                if record.id == record.superseded_by or record.review != "reviewed":
                    raise MemoryError("Invalid stored memory supersession")
                _text(record.superseded_at, 40, "supersession timestamp")
            elif record.superseded_at is not None:
                raise MemoryError("Invalid stored memory supersession")
            return record
        except (TypeError, ValueError, KeyError, IndexError):
            raise MemoryError("Invalid stored memory record; database left unchanged") from None

    def create(
        self,
        owner: str,
        *,
        kind: str,
        scope: str,
        content: str,
        source_kind: str,
        source_ref: str,
    ) -> MemoryRecord:
        self._owner(owner)
        content = validate_content(content)
        scope = _text(scope, 128, "scope")
        source_ref = _text(source_ref, 256, "source reference")
        if kind not in KINDS or source_kind not in SOURCES:
            raise MemoryError("Unsupported memory kind or provenance")
        reviewed = source_kind == "owner"
        now, record_id = _now(), str(uuid4())
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            # Repeated proposals do not accumulate duplicate unreviewed claims.
            prior = db.execute(
                "SELECT * FROM memories WHERE owner_id=? AND scope=? AND kind=? "
                "AND content=? AND source_kind=? AND superseded_by IS NULL "
                "ORDER BY created_at LIMIT 1",
                (owner, scope, kind, content, source_kind),
            ).fetchone()
            if prior is not None:
                return self._record(prior)
            if (
                not reviewed
                and db.execute(
                    "SELECT count(*) FROM memories WHERE owner_id=? AND review='proposed'", (owner,)
                ).fetchone()[0]
                >= MAX_PROPOSED
            ):
                raise MemoryError("Proposal inbox full; review or delete existing claims first")
            db.execute(
                "INSERT INTO memories (id,owner_id,kind,scope,content,source_kind,source_ref,"
                "review,reviewed_by,revision,created_at,updated_at,update_ref,search_text) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    record_id,
                    owner,
                    kind,
                    scope,
                    content,
                    source_kind,
                    source_ref,
                    "reviewed" if reviewed else "proposed",
                    owner if reviewed else None,
                    1,
                    now,
                    now,
                    None,
                    " " + " ".join(terms(content)) + " ",
                ),
            )
            return self._record(
                db.execute("SELECT * FROM memories WHERE id=?", (record_id,)).fetchone()
            )

    def get(self, owner: str, record_id: str) -> MemoryRecord:
        self._owner(owner)
        with self._db() as db:
            row = db.execute(
                "SELECT * FROM memories WHERE owner_id=? AND id=?", (owner, record_id)
            ).fetchone()
            if row is None:
                raise MemoryError("Memory not found")
            return self._record(row)

    def list(
        self,
        owner: str,
        *,
        query: str = "",
        scope: str | None = None,
        review: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[MemoryRecord, ...]:
        self._owner(owner)
        if (
            type(limit) is not int
            or type(offset) is not int
            or not 1 <= limit <= 20
            or not 0 <= offset <= 100_000
        ):
            raise MemoryError("Invalid memory page bounds")
        if not isinstance(query, str) or len(query) > 256:
            raise MemoryError("Memory query exceeds its bound")
        sql = "SELECT * FROM memories WHERE owner_id=?"
        values: list = [owner]
        if scope is not None:
            sql += " AND scope=?"
            values.append(_text(scope, 128, "scope"))
        if review is not None:
            if review not in {"reviewed", "proposed"}:
                raise MemoryError("Invalid memory review filter")
            sql += " AND review=?"
            values.append(review)
        words = terms(query)[:12]
        if words:
            sql += " AND " + " AND ".join("instr(search_text,?)>0" for _ in words)
            values.extend(" " + word + " " for word in words)
        sql += " ORDER BY updated_at DESC,id LIMIT ? OFFSET ?"
        values.extend((limit, offset))
        with self._db() as db:
            return tuple(self._record(row) for row in db.execute(sql, values))

    def correct(
        self,
        owner: str,
        record_id: str,
        *,
        content: str,
        expected_revision: int,
        action_ref: str,
    ) -> MemoryRecord:
        self._owner(owner)
        content = validate_content(content)
        action_ref = _text(action_ref, 256, "action reference")
        with self._db() as db:
            changed = db.execute(
                "UPDATE memories SET content=?, search_text=?, review='reviewed', "
                "reviewed_by=?, revision=revision+1, updated_at=?, update_ref=? "
                "WHERE id=? AND owner_id=? AND revision=?",
                (
                    content,
                    " " + " ".join(terms(content)) + " ",
                    owner,
                    _now(),
                    action_ref,
                    record_id,
                    owner,
                    expected_revision,
                ),
            ).rowcount
            if not changed:
                raise MemoryError("Memory changed or missing; refresh before correcting")
            self._retire_disputes(db, record_id)
            return self._record(
                db.execute("SELECT * FROM memories WHERE id=?", (record_id,)).fetchone()
            )

    def ranked_reviewed(
        self,
        owner: str,
        scopes: tuple[str, ...],
        score: Callable[[str], int],
        *,
        limit: int = 32,
    ) -> tuple[tuple[MemoryRecord, int], ...]:
        self._owner(owner)
        if not scopes:
            return ()
        if len(scopes) > 2 or not 1 <= limit <= MAX_EMBEDDING_RECORDS + 1:
            raise MemoryError("Memory retrieval bounds exceeded")
        sql = (
            "WITH ranked AS (SELECT *, recall_score(content) AS relevance FROM memories "
            "WHERE owner_id=? AND reviewed_by=? AND review='reviewed' "
            "AND superseded_by IS NULL AND scope IN ("
            + ",".join("?" for _ in scopes)
            + ")), unique_claims AS (SELECT *, row_number() OVER ("
            "PARTITION BY scope, kind, recall_claim_key(content) "
            "ORDER BY (source_kind='owner') DESC, updated_at DESC, id) AS duplicate_rank "
            "FROM ranked WHERE relevance>0) SELECT * FROM unique_claims WHERE duplicate_rank=1 "
            "ORDER BY relevance DESC,updated_at DESC,id LIMIT ?"
        )
        with self._db() as db:
            db.create_function("recall_score", 1, score, deterministic=True)
            db.create_function("recall_claim_key", 1, _claim_key, deterministic=True)
            return tuple(
                (self._record(row), row["relevance"])
                for row in db.execute(sql, (owner, owner, *scopes, limit))
            )

    def embedding_candidates(self, scopes: tuple[str, ...]) -> tuple[MemoryRecord, ...]:
        """Read a bounded, current, scoped set with the lexical provenance rules."""
        rows = self.ranked_reviewed(
            self.owner_id, scopes, lambda _: 1, limit=MAX_EMBEDDING_RECORDS + 1
        )
        if len(rows) > MAX_EMBEDDING_RECORDS:
            raise MemoryError("Memory embedding snapshot exceeds its record bound")
        return tuple(row for row, _ in rows)

    def supersede(
        self,
        owner: str,
        record_id: str,
        *,
        expected_revision: int,
        replacement_id: str,
        replacement_revision: int,
        allowed_scopes: tuple[str, ...],
        action_ref: str,
    ) -> MemoryRecord:
        self._owner(owner)
        if record_id == replacement_id:
            raise MemoryError("Choose a different replacement memory")
        action_ref = _text(action_ref, 256, "action reference")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = {
                row["id"]: self._record(row)
                for row in db.execute(
                    "SELECT * FROM memories WHERE owner_id=? AND id IN (?, ?)",
                    (owner, record_id, replacement_id),
                )
            }
            old, replacement = rows.get(record_id), rows.get(replacement_id)
            if (
                old is None
                or replacement is None
                or old.revision != expected_revision
                or replacement.revision != replacement_revision
            ):
                raise MemoryError(
                    "Memory changed or missing; refresh both entries before superseding"
                )
            if old.scope != replacement.scope or old.scope not in allowed_scopes:
                raise MemoryError("Supersession requires memories in the same authorized scope")
            if any(
                row.review != "reviewed" or row.reviewed_by != owner or row.superseded_by
                for row in (old, replacement)
            ):
                raise MemoryError("Supersession requires two current, owner-reviewed memories")
            now = _now()
            db.execute(
                "UPDATE memories SET superseded_by=?, superseded_at=?, revision=revision+1, "
                "updated_at=?, update_ref=? WHERE id=? AND owner_id=?",
                (replacement.id, now, now, action_ref, old.id, owner),
            )
            self._retire_disputes(db, old.id)
            return self._record(
                db.execute("SELECT * FROM memories WHERE id=?", (old.id,)).fetchone()
            )

    def approve(
        self, owner: str, record_id: str, *, expected_revision: int, action_ref: str
    ) -> MemoryRecord:
        self._owner(owner)
        action_ref = _text(action_ref, 256, "action reference")
        with self._db() as db:
            if not db.execute(
                "UPDATE memories SET review='reviewed', reviewed_by=?, revision=revision+1, "
                "updated_at=?, update_ref=? WHERE id=? AND owner_id=? AND revision=?",
                (owner, _now(), action_ref, record_id, owner, expected_revision),
            ).rowcount:
                raise MemoryError("Memory changed or missing; refresh before approving")
            self._retire_disputes(db, record_id)
            return self._record(
                db.execute("SELECT * FROM memories WHERE id=?", (record_id,)).fetchone()
            )

    @staticmethod
    def _retire_disputes(db: sqlite3.Connection, record_id: str) -> None:
        db.execute(
            "DELETE FROM memory_disputes WHERE left_id=? OR right_id=?", (record_id, record_id)
        )

    def set_dispute(
        self,
        owner: str,
        first: tuple[str, int],
        second: tuple[str, int],
        *,
        unresolved: bool,
        scopes: tuple[str, ...],
    ) -> MemoryRecord:
        self._owner(owner)
        left, right = sorted((first, second))
        if left[0] == right[0]:
            raise MemoryError("Choose two different reviewed claims")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = {
                row["id"]: self._record(row)
                for row in db.execute(
                    "SELECT * FROM memories WHERE owner_id=? AND id IN (?, ?)",
                    (owner, left[0], right[0]),
                )
            }
            if any(
                key not in rows or rows[key].revision != revision for key, revision in (left, right)
            ):
                raise MemoryError(
                    "A claim changed or is missing. Refresh both claims before marking it"
                )
            if rows[left[0]].scope != rows[right[0]].scope or rows[left[0]].scope not in scopes:
                raise MemoryError("An unresolved relationship requires the same authorized scope")
            if any(
                row.review != "reviewed" or row.reviewed_by != owner or row.superseded_by
                for row in rows.values()
            ):
                raise MemoryError("Choose two current owner-reviewed claims")
            exists = db.execute(
                "SELECT 1 FROM memory_disputes WHERE left_id=? AND right_id=?", (left[0], right[0])
            ).fetchone()
            if unresolved and not exists:
                for key in rows:
                    count = db.execute(
                        "SELECT COUNT(*) FROM memory_disputes WHERE left_id=? OR right_id=?",
                        (key, key),
                    ).fetchone()[0]
                    if count >= MAX_DISPUTES_PER_CLAIM:
                        raise MemoryError("A claim has reached its unresolved-relationship limit")
                db.execute(
                    "INSERT INTO memory_disputes VALUES (?, ?, ?, ?)",
                    (left[0], right[0], left[1], right[1]),
                )
            elif not unresolved and exists:
                db.execute(
                    "DELETE FROM memory_disputes WHERE left_id=? AND right_id=?",
                    (left[0], right[0]),
                )
            return rows[first[0]]

    def dispute_peers(
        self, owner: str, scopes: tuple[str, ...], current: list[tuple[str, int]]
    ) -> dict[tuple[str, int], tuple[str, ...]]:
        self._owner(owner)
        if not current or not scopes:
            return {}
        ids = tuple(dict.fromkeys(key for key, _ in current))
        id_marks = ",".join("?" for _ in ids)
        scope_marks = ",".join("?" for _ in scopes)
        requested = set(current)
        found: dict[tuple[str, int], list[str]] = {}
        with self._db() as db:
            rows = db.execute(
                f"""
                SELECT link.left_id,link.right_id,link.left_revision,link.right_revision
                FROM memory_disputes AS link
                JOIN memories AS left_claim ON left_claim.id=link.left_id
                JOIN memories AS right_claim ON right_claim.id=link.right_id
                WHERE (link.left_id IN ({id_marks}) OR link.right_id IN ({id_marks}))
                  AND left_claim.owner_id=? AND right_claim.owner_id=?
                  AND left_claim.reviewed_by=? AND right_claim.reviewed_by=?
                  AND left_claim.review='reviewed' AND right_claim.review='reviewed'
                  AND left_claim.superseded_by IS NULL AND right_claim.superseded_by IS NULL
                  AND left_claim.scope=right_claim.scope AND left_claim.scope IN ({scope_marks})
                  AND left_claim.revision=link.left_revision
                  AND right_claim.revision=link.right_revision
                ORDER BY link.left_id,link.right_id
                """,
                (*ids, *ids, owner, owner, owner, owner, *scopes),
            )
            for left, right, left_revision, right_revision in rows:
                for record, peer in (
                    ((left, left_revision), right),
                    ((right, right_revision), left),
                ):
                    if record in requested:
                        found.setdefault(record, []).append(peer)
        return {key: tuple(peers) for key, peers in found.items()}

    def delete(self, owner: str, record_id: str, *, expected_revision: int) -> None:
        self._owner(owner)
        with self._db() as db:
            if not db.execute(
                "DELETE FROM memories WHERE owner_id=? AND id=? AND revision=?",
                (owner, record_id, expected_revision),
            ).rowcount:
                raise MemoryError("Memory changed or missing; refresh before deleting")
