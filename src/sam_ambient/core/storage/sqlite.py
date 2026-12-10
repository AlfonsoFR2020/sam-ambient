"""Minimal durable committed conversation state; raw audio is never stored."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from sam_ambient.core.providers.connection_profiles import ConnectionProfile, ProfileGeneration

_MAX_MESSAGE_CHARS = 16_384
_MAX_CONNECTION_PROFILES = 20


class RuntimeStateError(RuntimeError):
    """Durable runtime state is invalid or unavailable."""


@dataclass(frozen=True, slots=True)
class StoredMessage:
    session_id: str
    turn_id: str
    role: str
    content: str
    committed_at_ms: int
    truncated: bool
    newly_committed: bool = field(default=False, compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class ConversationSelection:
    session_id: str
    revision: int
    launch_policy: str
    history: tuple[StoredMessage, ...]
    retained: tuple[dict[str, object], ...]


class SQLiteSessionStore:
    """Small SQLite seam for committed text and stable session identity."""

    def __init__(self, path: Path, *, maximum_messages: int = 500) -> None:
        if maximum_messages < 1:
            raise ValueError("maximum_messages must be positive")
        self.path = path.resolve(strict=False)
        self.maximum_messages = maximum_messages
        self._history_key = secrets.token_bytes(32)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._connect() as connection:
                connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS runtime_metadata (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS committed_messages (
                        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL,
                        turn_id TEXT NOT NULL,
                        role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                        content TEXT NOT NULL,
                        committed_at_ms INTEGER NOT NULL,
                        truncated INTEGER NOT NULL CHECK(truncated IN (0, 1)),
                        UNIQUE(session_id, turn_id, role)
                    );
                    CREATE TABLE IF NOT EXISTS conversation_sessions (
                        session_id TEXT PRIMARY KEY,
                        created_at_ms INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS workspace_context_turns (
                        session_id TEXT NOT NULL,
                        turn_id TEXT NOT NULL,
                        PRIMARY KEY (session_id, turn_id)
                    );
                    CREATE TABLE IF NOT EXISTS connection_profiles (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        name_key TEXT NOT NULL UNIQUE,
                        provider TEXT NOT NULL,
                        model TEXT NOT NULL,
                        endpoint_key TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS ollama_profile_settings (
                        profile_id TEXT PRIMARY KEY, endpoint TEXT NOT NULL,
                        temperature REAL, response_tokens INTEGER
                    );
                    """
                )
        except sqlite3.DatabaseError as error:
            raise RuntimeStateError("runtime state database is corrupt") from error

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # sqlite3.Connection.__exit__ commits/rolls back but does not close.
        # Each short transaction owns its handle, including exceptional exits.
        with closing(sqlite3.connect(self.path, timeout=5)) as connection:
            connection.execute("PRAGMA busy_timeout = 5000")
            with connection:
                yield connection

    def last_local_model(self) -> tuple[str, str] | None:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT value FROM runtime_metadata WHERE key='last_local_model'"
                ).fetchone()
            value = json.loads(row[0]) if row else None
            if (
                isinstance(value, list)
                and len(value) == 2
                and value[0] in {"ollama", "lm-studio", "openai-compatible"}
                and isinstance(value[1], str)
                and 0 < len(value[1]) <= 256
                and not value[1].startswith("-")
                and all(ord(c) >= 32 for c in value[1])
            ):
                return value[0], value[1]
        except (sqlite3.DatabaseError, ValueError, TypeError):
            pass  # Optional preference must never block startup.
        return None

    def remember_local_model(self, provider: str, model: str) -> None:
        if provider not in {"ollama", "lm-studio", "openai-compatible"}:
            return
        if (
            not model
            or len(model) > 256
            or model.startswith("-")
            or any(ord(c) < 32 for c in model)
        ):
            return
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO runtime_metadata(key,value) VALUES ('last_local_model',?)",
                (json.dumps([provider, model]),),
            )

    def connection_profiles(self) -> tuple[ConnectionProfile, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT id, name, provider, model, endpoint_key, endpoint,
                          temperature, response_tokens
                   FROM connection_profiles LEFT JOIN ollama_profile_settings ON profile_id = id
                   ORDER BY name_key LIMIT ?""",
                (_MAX_CONNECTION_PROFILES,),
            ).fetchall()
        # Reuse the S31 configured-profile table. Ownership now comes from the parent row.
        return tuple(ConnectionProfile(*row[:6], ProfileGeneration(*row[6:])) for row in rows)

    def save_connection_profile(
        self,
        name: str,
        provider: str,
        model: str,
        endpoint_key: str,
        *,
        endpoint: str | None = None,
        generation: ProfileGeneration | None = None,
    ) -> None:
        profile_id = uuid4().hex
        generation = generation or ProfileGeneration()
        ConnectionProfile(profile_id, name, provider, model, endpoint_key, endpoint, generation)
        try:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                count = connection.execute("SELECT COUNT(*) FROM connection_profiles").fetchone()[0]
                if count >= _MAX_CONNECTION_PROFILES:
                    raise ValueError("Connection profile limit reached")
                connection.execute(
                    "INSERT INTO connection_profiles VALUES (?, ?, ?, ?, ?, ?)",
                    (profile_id, name, name.casefold(), provider, model, endpoint_key),
                )
                if endpoint is not None:
                    connection.execute(
                        "INSERT INTO ollama_profile_settings VALUES (?, ?, ?, ?)",
                        (profile_id, endpoint, generation.temperature, generation.response_tokens),
                    )
        except sqlite3.IntegrityError as error:
            raise ValueError("A profile already uses that name") from error

    def configure_local_profile(self, profile: ConnectionProfile) -> None:
        if profile.endpoint is None:
            raise ValueError("A configured profile requires a loopback endpoint")
        with self._connect() as connection:
            changed = connection.execute(
                "UPDATE connection_profiles SET model=?, endpoint_key=? WHERE id=? AND provider=?",
                (profile.model, profile.endpoint_key, profile.id, profile.provider),
            )
            if changed.rowcount != 1:
                raise ValueError("Profile is no longer saved for the selected adapter")
            connection.execute(
                "INSERT OR REPLACE INTO ollama_profile_settings VALUES (?, ?, ?, ?)",
                (
                    profile.id,
                    profile.endpoint,
                    profile.generation.temperature,
                    profile.generation.response_tokens,
                ),
            )

    def rename_connection_profile(self, profile_id: str, name: str) -> None:
        try:
            with self._connect() as connection:
                changed = connection.execute(
                    "UPDATE connection_profiles SET name=?, name_key=? WHERE id=?",
                    (name, name.casefold(), profile_id),
                )
                if changed.rowcount != 1:
                    raise ValueError("Connection profile is no longer saved")
        except sqlite3.IntegrityError as error:
            raise ValueError("A profile already uses that name") from error

    def delete_connection_profile(self, profile_id: str) -> None:
        with self._connect() as connection:
            deleted = connection.execute(
                "DELETE FROM connection_profiles WHERE id=?", (profile_id,)
            )
            if deleted.rowcount != 1:
                raise ValueError("Connection profile is no longer saved")
            connection.execute(
                "DELETE FROM ollama_profile_settings WHERE profile_id=?", (profile_id,)
            )

    def visual_preferences(self) -> dict[str, object] | None:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT value FROM runtime_metadata WHERE key='visual_preferences'"
                ).fetchone()
            value = json.loads(row[0]) if row else None
            return dict(value) if isinstance(value, dict) else None
        except (sqlite3.DatabaseError, ValueError, TypeError):
            return None

    def remember_visual_preferences(self, value: dict[str, object]) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT OR REPLACE INTO runtime_metadata(key,value)
                   VALUES ('visual_preferences',?)""",
                (json.dumps(value, sort_keys=True, allow_nan=False),),
            )

    def memory_backup_receipt(self) -> dict[str, object] | None:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT value FROM runtime_metadata WHERE key='memory_backup_receipt'"
                ).fetchone()
            data = json.loads(row[0]) if row and len(row[0]) <= 1024 else None
            return data if isinstance(data, dict) else None
        except (sqlite3.DatabaseError, ValueError, TypeError):
            return None

    def remember_memory_backup_receipt(
        self, value: dict[str, object], *, authorize: Callable[[], None]
    ) -> None:
        with self._connect() as connection:
            authorize()
            connection.execute(
                """INSERT OR REPLACE INTO runtime_metadata(key,value)
                   VALUES ('memory_backup_receipt',?)""",
                (json.dumps(value, sort_keys=True, allow_nan=False),),
            )
            authorize()

    def audio_preferences(self) -> dict[str, object] | None:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT value FROM runtime_metadata WHERE key='audio_preferences'"
                ).fetchone()
            value = json.loads(row[0]) if row else None
            return dict(value) if isinstance(value, dict) else None
        except (sqlite3.DatabaseError, ValueError, TypeError):
            return None

    def remember_audio_preferences(self, value: dict[str, object]) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT OR REPLACE INTO runtime_metadata(key,value)
                   VALUES ('audio_preferences',?)""",
                (json.dumps(value, sort_keys=True, allow_nan=False),),
            )

    def lifecycle_preferences(self) -> dict[str, object] | None:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT value FROM runtime_metadata WHERE key='lifecycle_preferences'"
                ).fetchone()
            value = json.loads(row[0]) if row else None
            return dict(value) if isinstance(value, dict) else None
        except (sqlite3.DatabaseError, ValueError, TypeError):
            return None

    def voice_input_mode(self) -> str:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT value FROM runtime_metadata WHERE key='voice_input_mode'"
                ).fetchone()
            return "push_to_talk" if row and row[0] == "push_to_talk" else "ordinary"
        except sqlite3.DatabaseError:
            return "ordinary"

    def remember_voice_input_mode(self, mode: str) -> None:
        if mode not in {"ordinary", "push_to_talk"}:
            raise ValueError("unsupported voice input mode")
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO runtime_metadata(key,value) VALUES ('voice_input_mode',?)",
                (mode,),
            )

    @staticmethod
    def _conversation_preferences_row(connection) -> tuple[int, dict[str, str]]:
        row = connection.execute(
            "SELECT value FROM runtime_metadata WHERE key='conversation_preferences'"
        ).fetchone()
        if row is None:
            return 0, {}
        try:
            revision, values = json.loads(row[0])
            if (
                type(revision) is not int
                or revision < 0
                or not isinstance(values, dict)
                or set(values)
                - {
                    "reply_language",
                    "response_style",
                    "persona",
                    "speech_voice",
                    "tone",
                    "assistant_name",
                    "preferred_address",
                }
                or any(not isinstance(value, str) for value in values.values())
            ):
                raise ValueError
            return revision, values
        except (TypeError, ValueError) as error:
            raise RuntimeStateError("Saved conversation preferences are invalid") from error

    def conversation_preferences(self) -> tuple[int, dict[str, str]]:
        with self._connect() as connection:
            return self._conversation_preferences_row(connection)

    def write_conversation_preferences(self, expected_revision: int, values: dict[str, str]) -> int:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            revision, _ = self._conversation_preferences_row(connection)
            if revision != expected_revision:
                raise ValueError("Preferences changed. Refresh before saving again.")
            next_revision = revision + 1
            self._metadata_set(
                connection, "conversation_preferences", json.dumps([next_revision, values])
            )
            return next_revision

    def recognition_language(self) -> str | None:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT value FROM runtime_metadata WHERE key='recognition_language'"
                ).fetchone()
            return row[0] if row and row[0] in {"auto", "en", "es"} else None
        except sqlite3.DatabaseError:
            return None

    def remember_recognition_language(self, language: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT OR REPLACE INTO runtime_metadata(key,value)
                   VALUES ('recognition_language',?)""",
                (language,),
            )

    def remember_lifecycle_preferences(self, value: dict[str, object]) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT OR REPLACE INTO runtime_metadata(key,value)
                   VALUES ('lifecycle_preferences',?)""",
                (json.dumps(value, sort_keys=True, allow_nan=False),),
            )

    def instance_resource_ownership(self, application_instance_id: str) -> dict[str, object]:
        if not application_instance_id.strip() or len(application_instance_id) > 128:
            return {}
        key = "resource_ownership:" + application_instance_id
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT value FROM runtime_metadata WHERE key=?", (key,)
                ).fetchone()
            value = json.loads(row[0]) if row else None
            return dict(value) if isinstance(value, dict) else {}
        except (sqlite3.DatabaseError, ValueError, TypeError):
            return {}

    def remember_instance_resource_ownership(
        self, application_instance_id: str, value: dict[str, object]
    ) -> None:
        if not application_instance_id.strip() or len(application_instance_id) > 128:
            raise ValueError("application instance identity is invalid")
        key = "resource_ownership:" + application_instance_id
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO runtime_metadata(key,value) VALUES (?,?)",
                (key, json.dumps(value, sort_keys=True, allow_nan=False)),
            )

    def forget_instance_resource_ownership(self, application_instance_id: str) -> None:
        if not application_instance_id.strip() or len(application_instance_id) > 128:
            return
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM runtime_metadata WHERE key=?",
                ("resource_ownership:" + application_instance_id,),
            )

    def session_id(self) -> str:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT value FROM runtime_metadata WHERE key = 'session_id'"
                ).fetchone()
                if row is not None:
                    persisted = str(row[0])
                    if not persisted.strip() or len(persisted) > 128:
                        raise RuntimeStateError("invalid durable session identity")
                    return persisted
                session_id = str(uuid4())
                connection.execute(
                    "INSERT INTO runtime_metadata(key, value) VALUES ('session_id', ?)",
                    (session_id,),
                )
                return session_id
        except sqlite3.DatabaseError as error:
            raise RuntimeStateError("failed to load durable session identity") from error

    def append(
        self,
        *,
        session_id: str,
        turn_id: str,
        role: str,
        content: str,
        committed_at_ms: int,
        workspace_context: bool = False,
    ) -> StoredMessage:
        if role not in {"user", "assistant"}:
            raise ValueError("only committed user/assistant text may be persisted")
        bounded = content[:_MAX_MESSAGE_CHARS]
        truncated = len(bounded) != len(content)
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT OR IGNORE INTO conversation_sessions VALUES (?,?)",
                    (session_id, committed_at_ms),
                )
                inserted = connection.execute(
                    """INSERT OR IGNORE INTO committed_messages(
                        session_id, turn_id, role, content, committed_at_ms, truncated
                    ) VALUES (?, ?, ?, ?, ?, ?)""",
                    (session_id, turn_id, role, bounded, committed_at_ms, int(truncated)),
                )
                if inserted.rowcount == 0:
                    original = connection.execute(
                        """SELECT content, committed_at_ms, truncated FROM committed_messages
                           WHERE session_id = ? AND turn_id = ? AND role = ?""",
                        (session_id, turn_id, role),
                    ).fetchone()
                    if original is None:
                        raise RuntimeStateError("committed message could not be confirmed")
                    return StoredMessage(
                        session_id, turn_id, role, original[0], original[1], bool(original[2])
                    )
                if workspace_context:
                    connection.execute(
                        "INSERT OR IGNORE INTO workspace_context_turns VALUES (?, ?)",
                        (session_id, turn_id),
                    )
                connection.execute(
                    """DELETE FROM committed_messages WHERE sequence NOT IN (
                        SELECT sequence FROM committed_messages ORDER BY sequence DESC LIMIT ?
                    )""",
                    (self.maximum_messages,),
                )
                connection.execute(
                    """DELETE FROM workspace_context_turns WHERE NOT EXISTS (
                        SELECT 1 FROM committed_messages
                        WHERE session_id = workspace_context_turns.session_id
                          AND turn_id = workspace_context_turns.turn_id
                    )"""
                )
                current = connection.execute(
                    "SELECT value FROM runtime_metadata WHERE key='session_id'"
                ).fetchone()
                self._trim_empty_conversations(connection, current[0] if current else session_id)
        except sqlite3.DatabaseError as error:
            raise RuntimeStateError("failed to persist committed message") from error
        return StoredMessage(session_id, turn_id, role, bounded, committed_at_ms, truncated, True)

    def recent(
        self,
        *,
        limit: int = 50,
        session_id: str | None = None,
        for_context: bool = False,
    ) -> tuple[StoredMessage, ...]:
        if not 1 <= limit <= self.maximum_messages:
            raise ValueError("message limit is outside the configured bound")
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    """SELECT session_id, turn_id, role, content, committed_at_ms, truncated
                       FROM committed_messages WHERE (? IS NULL OR session_id = ?)
                        AND (NOT ? OR NOT EXISTS (
                          SELECT 1 FROM workspace_context_turns
                          WHERE session_id = committed_messages.session_id
                            AND turn_id = committed_messages.turn_id
                        ))
                       ORDER BY sequence DESC LIMIT ?""",
                    (session_id, session_id, for_context, limit),
                ).fetchall()
        except sqlite3.DatabaseError as error:
            raise RuntimeStateError("failed to load committed messages") from error
        return tuple(StoredMessage(*row[:-1], bool(row[-1])) for row in reversed(rows))

    @staticmethod
    def _conversation_metadata(connection) -> tuple[int, str]:
        values = dict(
            connection.execute(
                "SELECT key,value FROM runtime_metadata WHERE key IN "
                "('conversation_schema','conversation_revision','conversation_launch_policy')"
            )
        )
        if values.get("conversation_schema", "1") != "1":
            raise RuntimeStateError("unsupported conversation state schema")
        try:
            revision = int(values.get("conversation_revision", "0"))
            if not 0 <= revision < 2**53 - 1:
                raise ValueError
        except ValueError as error:
            raise RuntimeStateError("invalid conversation revision") from error
        policy = values.get("conversation_launch_policy", "resume")
        return revision, policy if policy in {"resume", "new"} else "resume"

    @staticmethod
    def _metadata_set(connection, key: str, value: str) -> None:
        connection.execute(
            "INSERT OR REPLACE INTO runtime_metadata(key,value) VALUES (?,?)", (key, value)
        )

    @staticmethod
    def _trim_empty_conversations(connection, active_session: str) -> None:
        # Message retention owns saved-text deletion. Only empty inactive descriptors
        # can be removed here, including those emptied by the existing message bound.
        connection.execute(
            """DELETE FROM conversation_sessions WHERE session_id != ?
               AND session_id NOT IN (SELECT session_id FROM committed_messages)
               AND rowid NOT IN (SELECT rowid FROM conversation_sessions
                                 ORDER BY rowid DESC LIMIT 64)""",
            (active_session,),
        )

    def _conversation_selection(self, connection, session_id: str) -> ConversationSelection:
        revision, policy = self._conversation_metadata(connection)
        rows = connection.execute(
            """SELECT session_id,turn_id,role,content,committed_at_ms,truncated
               FROM committed_messages WHERE session_id=? ORDER BY sequence DESC LIMIT 50""",
            (session_id,),
        ).fetchall()
        retained = connection.execute(
            """SELECT s.session_id,COUNT(m.sequence),
                      COALESCE(MAX(m.committed_at_ms),s.created_at_ms)
               FROM conversation_sessions s LEFT JOIN committed_messages m
               ON m.session_id=s.session_id GROUP BY s.session_id
               ORDER BY (s.session_id=?) DESC,3 DESC,s.rowid DESC LIMIT 32""",
            (session_id,),
        ).fetchall()
        return ConversationSelection(
            session_id,
            revision,
            policy,
            tuple(StoredMessage(*row[:-1], bool(row[-1])) for row in reversed(rows)),
            tuple(
                {"session_id": row[0], "message_count": row[1], "updated_at_ms": row[2]}
                for row in retained
            ),
        )

    def open_conversation(
        self, application_instance_id: str | None = None
    ) -> ConversationSelection:
        """Additive legacy upgrade; a supervisor launch is distinct from core recovery."""
        current = self.session_id()
        try:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                revision, policy = self._conversation_metadata(connection)
                connection.execute(
                    """INSERT OR IGNORE INTO conversation_sessions
                       SELECT session_id,MIN(committed_at_ms) FROM committed_messages
                       GROUP BY session_id"""
                )
                self._metadata_set(connection, "conversation_schema", "1")
                if application_instance_id:
                    if (
                        len(application_instance_id) > 128
                        or application_instance_id.strip() != application_instance_id
                    ):
                        raise ValueError("invalid application launch identity")
                    row = connection.execute(
                        "SELECT value FROM runtime_metadata "
                        "WHERE key='conversation_launch_instance'"
                    ).fetchone()
                    if (not row or row[0] != application_instance_id) and policy == "new":
                        current = str(uuid4())
                        self._metadata_set(connection, "session_id", current)
                        self._metadata_set(connection, "conversation_revision", str(revision + 1))
                    self._metadata_set(
                        connection, "conversation_launch_instance", application_instance_id
                    )
                connection.execute(
                    "INSERT OR IGNORE INTO conversation_sessions VALUES (?,?)",
                    (current, time.time_ns() // 1_000_000),
                )
                self._trim_empty_conversations(connection, current)
                return self._conversation_selection(connection, current)
        except sqlite3.DatabaseError as error:
            raise RuntimeStateError("conversation state is unavailable") from error

    def history_page(
        self, session_id: str, *, revision: int, cursor: str | None = None, limit: int = 20
    ) -> dict[str, object]:
        """Signed keyset read of committed rows only; never changes selected session."""
        if (
            not isinstance(session_id, str)
            or not 1 <= len(session_id) <= 128
            or session_id.strip() != session_id
            or any(ord(c) < 32 for c in session_id)
        ):
            raise ValueError("Invalid history session")
        if type(limit) is not int or not 1 <= limit <= 25:
            raise ValueError("History page size must be between 1 and 25")
        if type(revision) is not int or not 0 <= revision < 2**53 - 1:
            raise ValueError("Invalid history revision")
        token = None
        if cursor is not None:
            try:
                if not isinstance(cursor, str) or not 1 <= len(cursor) <= 512:
                    raise ValueError
                raw = base64.b64decode(cursor.encode("ascii"), altchars=b"-_", validate=True)
                body, mac = raw[:-32], raw[-32:]
                if not hmac.compare_digest(hmac.digest(self._history_key, body, "sha256"), mac):
                    raise ValueError
                token = json.loads(body)
                if (
                    not isinstance(token, list)
                    or len(token) != 4
                    or token[0] != hashlib.sha256(session_id.encode()).hexdigest()
                    or token[1] != revision
                    or any(type(v) is not int for v in token[1:])
                    or not 0 < token[3] <= token[2] < 2**53
                ):
                    raise ValueError
            except (ValueError, TypeError, UnicodeError) as error:
                raise ValueError(
                    "Invalid or stale history cursor; request latest saved history"
                ) from error
        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                if self._conversation_metadata(connection)[0] != revision:
                    raise ValueError("Conversation changed; request latest saved history")
                if not connection.execute(
                    "SELECT 1 FROM conversation_sessions WHERE session_id=?", (session_id,)
                ).fetchone():
                    raise ValueError("Saved conversation is unavailable")
                ceiling = (
                    token[2]
                    if token
                    else connection.execute(
                        "SELECT COALESCE(MAX(sequence),0) FROM committed_messages "
                        "WHERE session_id=?",
                        (session_id,),
                    ).fetchone()[0]
                )
                before = token[3] if token else ceiling + 1
                if token and connection.execute(
                    "SELECT COUNT(*) FROM committed_messages "
                    "WHERE session_id=? AND sequence IN (?,?)",
                    (session_id, before, ceiling),
                ).fetchone()[0] != (1 if before == ceiling else 2):
                    raise ValueError(
                        "History cursor was retired by retention; request latest saved history"
                    )
                rows = connection.execute(
                    "SELECT sequence,turn_id,role,length(CAST(content AS BLOB)),"
                    "committed_at_ms,truncated "
                    "FROM committed_messages WHERE session_id=? AND sequence<=? AND sequence<? "
                    "ORDER BY sequence DESC LIMIT ?",
                    (session_id, ceiling, before, limit + 1),
                ).fetchall()
                candidates = rows[:limit]
                if any(row[3] > 4 * _MAX_MESSAGE_CHARS for row in candidates):
                    raise RuntimeStateError("Saved history record exceeds supported size")
                chosen, messages = [], []
                remaining = 48_000
                if candidates:
                    marks = ",".join("?" for _ in candidates)
                    # Byte-bounded candidate reads; exact Unicode budgeting includes embedded NUL.
                    for r in connection.execute(
                        "SELECT sequence,turn_id,role,content,committed_at_ms,truncated, "
                        "EXISTS (SELECT 1 FROM workspace_context_turns "
                        "WHERE session_id = committed_messages.session_id "
                        "AND turn_id = committed_messages.turn_id) "
                        f"FROM committed_messages WHERE sequence IN ({marks}) "
                        "ORDER BY sequence DESC",
                        tuple(row[0] for row in candidates),
                    ).fetchall():
                        if not isinstance(r[3], str) or len(r[3]) > _MAX_MESSAGE_CHARS:
                            raise RuntimeStateError("Saved history record exceeds supported size")
                        if len(r[3]) > remaining:
                            break
                        remaining -= len(r[3])
                        chosen.append(r)
                        messages.append(
                            {
                                "sequence": r[0],
                                "turn_id": r[1],
                                "role": r[2],
                                "text": r[3],
                                "committed_at_ms": r[4],
                                "truncated": bool(r[5]),
                                **({"workspace_context_excluded": True} if r[6] else {}),
                            }
                        )
                messages.reverse()
                more = len(rows) > len(chosen)
                next_cursor = None
                if more and chosen:
                    body = json.dumps(
                        [
                            hashlib.sha256(session_id.encode()).hexdigest(),
                            revision,
                            ceiling,
                            chosen[-1][0],
                        ],
                        separators=(",", ":"),
                    ).encode()
                    next_cursor = base64.urlsafe_b64encode(
                        body + hmac.digest(self._history_key, body, "sha256")
                    ).decode()
                return {
                    "target_session_id": session_id,
                    "revision": revision,
                    "messages": messages,
                    "has_more": more,
                    "next_cursor": next_cursor,
                }
        except sqlite3.DatabaseError as error:
            raise RuntimeStateError("Saved history is temporarily unavailable") from error

    def read_conversation(self, session_id: str) -> ConversationSelection:
        """Consistent bounded history/catalog after normal message retention."""
        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                return self._conversation_selection(connection, session_id)
        except sqlite3.DatabaseError as error:
            raise RuntimeStateError("saved conversation is unavailable") from error

    def change_conversation(
        self,
        *,
        session_id: str,
        expected_revision: int,
        action: str,
        target: str | None = None,
    ) -> ConversationSelection:
        """Atomic compare-and-select; no message deletion or inference replay."""
        try:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                revision, _ = self._conversation_metadata(connection)
                current = connection.execute(
                    "SELECT value FROM runtime_metadata WHERE key='session_id'"
                ).fetchone()
                if not current or current[0] != session_id or revision != expected_revision:
                    raise ValueError("Conversation changed; refresh before trying again")
                if action == "new":
                    target = str(uuid4())
                    connection.execute(
                        "INSERT INTO conversation_sessions VALUES (?,?)",
                        (target, time.time_ns() // 1_000_000),
                    )
                elif action == "resume":
                    if not connection.execute(
                        "SELECT 1 FROM conversation_sessions WHERE session_id=?", (target,)
                    ).fetchone():
                        raise ValueError("Retained conversation is unavailable")
                elif action == "policy" and target in {"resume", "new"}:
                    self._metadata_set(connection, "conversation_launch_policy", target)
                    target = session_id
                else:
                    raise ValueError("Unsupported conversation operation")
                assert target is not None
                self._metadata_set(connection, "session_id", target)
                self._metadata_set(connection, "conversation_revision", str(revision + 1))
                self._trim_empty_conversations(connection, target)
                return self._conversation_selection(connection, target)
        except sqlite3.DatabaseError as error:
            raise RuntimeStateError("conversation change could not be saved") from error
