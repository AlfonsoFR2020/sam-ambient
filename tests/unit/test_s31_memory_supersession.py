import sqlite3

import pytest

from sam_ambient.core.memory import MemoryError, MemoryStore
from sam_ambient.core.memory.retrieval import LexicalMemoryRetriever, serialize_context
from sam_ambient.core.memory.store import SCHEMA_VERSION
from scripts.evaluate_memory_retrieval import evaluate


def claim(store, text, *, scope="personal", source="owner"):
    return store.create(
        store.owner_id,
        kind="fact",
        scope=scope,
        content=text,
        source_kind=source,
        source_ref="synthetic-claim",
    )


def replace(store, old, new, *, workspace="workspace:current"):
    return store.supersede(
        store.owner_id,
        old.id,
        expected_revision=old.revision,
        replacement_id=new.id,
        replacement_revision=new.revision,
        allowed_scopes=("personal", workspace),
        action_ref="synthetic-revision",
    )


def recall(store):
    return LexicalMemoryRetriever(store).retrieve(
        "observatorio cenit", scopes=("personal", "workspace:current")
    )


def test_reviewed_conflict_stays_ambiguous_until_owner_explicitly_supersedes(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    old = claim(store, "El observatorio Cenit abre los lunes.")
    new = claim(store, "El observatorio Cenit abre los martes.", source="web")
    new = store.approve(store.owner_id, new.id, expected_revision=1, action_ref="review")
    assert {entry.record.id for entry in recall(store)} == {old.id, new.id}

    retired = replace(store, old, new)
    reopened = MemoryStore(store.path)
    historical = reopened.get(store.owner_id, old.id)
    assert historical == retired and historical.revision == 2
    assert historical.content == old.content and historical.source_ref == old.source_ref
    assert historical.superseded_by == new.id and historical.superseded_at
    context = serialize_context(recall(reopened))
    assert "martes" in context and "lunes" not in context and len(context) <= 4800

    corrected = reopened.correct(
        reopened.owner_id,
        retired.id,
        content="El observatorio Cenit abría los lunes durante el invierno.",
        expected_revision=2,
        action_ref="archived wording",
    )
    assert corrected.superseded_by == new.id and corrected.superseded_at == retired.superseded_at
    reopened.delete(reopened.owner_id, new.id, expected_revision=new.revision)
    assert not recall(reopened)
    assert reopened.get(reopened.owner_id, old.id).superseded_by == new.id


def test_supersession_checks_scope_review_and_both_pinned_revisions(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    old = claim(store, "El observatorio Cenit tiene acceso norte.")
    new = claim(store, "El observatorio Cenit tiene acceso sur.")
    foreign = claim(store, "El observatorio Cenit tiene acceso oeste.", scope="workspace:other")
    proposal = claim(store, "El observatorio Cenit tiene acceso este.", source="model")
    for invalid in (old, foreign, proposal):
        with pytest.raises(MemoryError):
            replace(store, old, invalid)
    newest = store.correct(
        store.owner_id,
        new.id,
        content="El observatorio Cenit tiene acceso sur tras la reforma.",
        expected_revision=1,
        action_ref="correction",
    )
    with pytest.raises(MemoryError, match="refresh"):
        replace(store, old, new)
    assert not store.get(store.owner_id, old.id).superseded_by
    replace(store, old, newest)
    with pytest.raises(MemoryError):
        replace(store, newest, old)
    with pytest.raises(MemoryError):
        replace(store, old, newest)
    assert [entry.record.id for entry in recall(store)] == [new.id]


def test_schema_one_database_migrates_without_losing_owner_or_claim(tmp_path):
    path = tmp_path / "memory.db"
    store = MemoryStore(path)
    item = claim(store, "Existing reviewed claim")
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE memory_disputes")
        db.execute("ALTER TABLE memories DROP COLUMN superseded_by")
        db.execute("ALTER TABLE memories DROP COLUMN superseded_at")
        db.execute("PRAGMA user_version=1")
    reopened = MemoryStore(path)
    assert reopened.owner_id == store.owner_id and reopened.get(store.owner_id, item.id) == item
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert db.execute("SELECT COUNT(*) FROM memory_disputes").fetchone()[0] == 0


@pytest.mark.parametrize("split", ["development", "held_out"])
def test_revision_corpus_preserves_unresolved_claims_and_excludes_superseded(tmp_path, split):
    report = evaluate(split, tmp_path, version=2)
    metrics = report["metrics"]
    assert metrics["recall_at_6"] == metrics["mrr"] == 1
    assert metrics["irrelevant_inclusions"] == 0
    assert metrics["maximum_characters"] <= 4800
