"""Read-only history contract: real in-process SQLite, synthetic contents only."""

import pytest

from sam_ambient.core.storage.sqlite import RuntimeStateError, SQLiteSessionStore


def store(tmp_path, count=0):
    s = SQLiteSessionStore(tmp_path / "history.db")
    session = s.open_conversation().session_id
    for i in range(count):
        s.append(
            session_id=session,
            turn_id=f"t{i}",
            role="user" if i % 2 == 0 else "assistant",
            content=f"Synthetic {i}",
            committed_at_ms=1,
        )
    return s, session


@pytest.mark.parametrize("count", [0, 1, 20, 21, 81, 500])
def test_pages_are_complete_ordered_and_do_not_activate(tmp_path, count):
    s, session = store(tmp_path, count)
    before = s.read_conversation(session)
    cursor = None
    groups = []
    while True:
        p = s.history_page(session, revision=before.revision, cursor=cursor)
        assert len(p["messages"]) <= 20
        groups.insert(0, p["messages"])
        if not p["has_more"]:
            break
        cursor = p["next_cursor"]
        assert len(cursor) <= 512
    rows = [r for group in groups for r in group]
    assert [r["turn_id"] for r in rows] == [f"t{i}" for i in range(count)]
    assert len({r["sequence"] for r in rows}) == count
    assert s.read_conversation(session) == before


def test_cursor_ceiling_excludes_concurrent_append_and_is_session_scoped(tmp_path):
    s, session = store(tmp_path, 41)
    rev = s.read_conversation(session).revision
    p = s.history_page(session, revision=rev)
    s.append(
        session_id=session, turn_id="new", role="user", content="New synthetic", committed_at_ms=0
    )
    older = s.history_page(session, revision=rev, cursor=p["next_cursor"])
    assert older["messages"][-1]["turn_id"] == "t20"
    assert s.history_page(session, revision=rev, cursor=p["next_cursor"]) == older
    with pytest.raises(ValueError):
        s.history_page("foreign", revision=rev, cursor=p["next_cursor"])
    with pytest.raises(ValueError):
        s.history_page(session, revision=rev, cursor=p["next_cursor"][:-2] + "xx")


@pytest.mark.parametrize("cursor", ["!", "a" * 513, "", 1, "e30="])
def test_malformed_cursor_fails(tmp_path, cursor):
    s, session = store(tmp_path)
    with pytest.raises(ValueError):
        s.history_page(session, revision=0, cursor=cursor)


@pytest.mark.parametrize("limit", [0, 26, True, 1.5])
def test_bad_limit_fails(tmp_path, limit):
    s, session = store(tmp_path)
    with pytest.raises(ValueError):
        s.history_page(session, revision=0, limit=limit)


def test_unicode_payload_budget_is_exact_and_no_new_truncation(tmp_path):
    s, session = store(tmp_path)
    text = "🌋" * 16384
    for i in range(5):
        s.append(session_id=session, turn_id=str(i), role="user", content=text, committed_at_ms=1)
    p = s.history_page(session, revision=0)
    assert len(p["messages"]) == 2 and p["has_more"]
    assert all(r["text"] == text and not r["truncated"] for r in p["messages"])
    with s._connect() as c:
        c.execute("UPDATE committed_messages SET content=?", ("x" * 17000,))
    with pytest.raises(RuntimeStateError, match="exceeds supported"):
        s.history_page(session, revision=0)


def test_missing_stale_and_failed_reads_recover_without_mutating(tmp_path):
    s, session = store(tmp_path, 50)
    p = s.history_page(session, revision=0)
    with pytest.raises(ValueError):
        s.history_page("missing", revision=0)
    other = SQLiteSessionStore(s.path)
    with pytest.raises(ValueError):
        other.history_page(session, revision=0, cursor=p["next_cursor"])
    with s._connect() as c:
        c.execute(
            "DELETE FROM committed_messages WHERE sequence=?", (p["messages"][0]["sequence"],)
        )
    with pytest.raises(ValueError, match="retention"):
        s.history_page(session, revision=0, cursor=p["next_cursor"])
    with s._connect() as c:
        c.execute("ALTER TABLE committed_messages RENAME TO held_messages")
    with pytest.raises(RuntimeStateError):
        s.history_page(session, revision=0)
    with s._connect() as c:
        c.execute("ALTER TABLE held_messages RENAME TO committed_messages")
    assert s.history_page(session, revision=0)["messages"]


def test_embedded_nul_cannot_bypass_exact_unicode_page_budget(tmp_path):
    s, session = store(tmp_path)
    text = "\0" + "x" * 16383
    for i in range(4):
        s.append(
            session_id=session, turn_id=f"nul-{i}", role="user", content=text, committed_at_ms=1
        )
    page = s.history_page(session, revision=0)
    assert len(page["messages"]) == 2 and page["has_more"]
    assert all(row["text"] == text for row in page["messages"])


def test_query_count_and_metadata_are_bounded(tmp_path):
    from contextlib import contextmanager

    s, session = store(tmp_path, 100)
    queries = []
    connect = s._connect

    @contextmanager
    def traced():
        with connect() as c:
            c.set_trace_callback(queries.append)
            yield c

    s._connect = traced
    p = s.history_page(session, revision=0, limit=25)
    selects = [q for q in queries if q.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 5 and len(p["messages"]) == 25
    assert any("LIMIT 26" in q for q in selects)
