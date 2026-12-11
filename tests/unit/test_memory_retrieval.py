import json

import pytest

from sam_ambient.core.memory import MemoryStore
from sam_ambient.core.memory.retrieval import MAX_CONTEXT_CHARS, LexicalMemoryRetriever


def create(store, text, *, scope="personal", source="owner"):
    return store.create(
        store.owner_id,
        kind="preference",
        scope=scope,
        content=text,
        source_kind=source,
        source_ref="source-1",
    )


def test_selective_rank_scope_review_and_provenance(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    best = create(store, "Preferred language Spanish; concise explanations")
    weaker = create(store, "Spanish recipes are interesting")
    create(
        store,
        "Preferred language Spanish; concise explanations for another workspace",
        scope="other",
    )
    create(store, "Preferred language Spanish; concise explanations unverified", source="web")
    create(store, "Favourite animal is a fox")
    recall = LexicalMemoryRetriever(store)
    entries = recall.retrieve(
        "What is my preferred language for concise explanations?",
        scopes=("personal", "workspace:current"),
    )
    assert [entry.record.id for entry in entries] == [best.id]
    assert "language" in entries[0].matched_terms and entries[0].score >= 3
    assert entries[0].to_context()["provenance"]["review"] == "owner_reviewed_claim"
    assert recall.retrieve("Spanish", scopes=("personal",))[0].record.id == weaker.id
    assert not recall.retrieve("What is 7 times 8?", scopes=("personal",))
    assert not recall.retrieve("Please tell me", scopes=("personal",))


def test_correction_deletion_review_and_whole_entry_budgets(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    pending = create(store, "Preferred language Spanish", source="model")
    recall = LexicalMemoryRetriever(store)
    assert not recall.retrieve("Preferred language", scopes=("personal",))
    updated = store.correct(
        store.owner_id,
        pending.id,
        content="Preferred language English",
        expected_revision=1,
        action_ref="correction",
    )
    assert not recall.retrieve("Spanish", scopes=("personal",))
    assert recall.retrieve("English", scopes=("personal",))[0].record.id == updated.id
    store.delete(store.owner_id, pending.id, expected_revision=2)
    assert not recall.retrieve("English", scopes=("personal",))
    for n in range(12):
        create(store, f"Context memory {n} " + "x" * 1100)
    entries = recall.retrieve("Context memory", scopes=("personal",))
    assert 0 < len(entries) <= 6
    assert (
        len(json.dumps([entry.to_context() for entry in entries], ensure_ascii=False))
        < MAX_CONTEXT_CHARS
    )
    assert all(len(entry.record.content) > 1100 for entry in entries)


def test_unicode_tokens_are_whole_words_and_case_insensitive(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    create(store, "Idioma preferido español y respuestas concisas")
    recall = LexicalMemoryRetriever(store)
    assert recall.retrieve("ESPAÑOL", scopes=("personal",))
    assert not recall.retrieve("spa", scopes=("personal",))


@pytest.mark.parametrize(
    ("query", "claims", "expected"),
    [
        (
            "What is my folding bike frame size?",
            (
                "Folding bike frame size is 54 cm",
                "Bike and frame are tags in the photography catalog",
                "Bike lock storage is under the stairs",
                "The kitchen window frame is painted blue",
            ),
            (0,),
        ),
        (
            "¿Cuál es el horario de las reuniones?",
            ("Meeting schedule: Thursday mornings", "El horario del tren cambia en verano"),
            (0,),
        ),
        (
            "What is my preferred language for responses?",
            ("Idioma preferido para las respuestas: castellano", "Python is a language"),
            (0,),
        ),
        (
            "pelicula",
            ("Mi peli\u0301cula favorita es Azul", "Película documental del taller"),
            (1, 0),
        ),
        ("año", ("El año fiscal empieza en enero", "Ano figura en el glosario"), (0,)),
        (
            "What is my telescope mount?",
            ("I own a telescope", "We can mount the shelves next Friday"),
            (),
        ),
        (
            "¿Me puedes decir, por favor, qué sabes de mis preferencias?",
            ("Puedes probar el caldo de verduras", "Mis preferencias cambian con el tiempo"),
            (),
        ),
        (
            "Green paint shade",
            ("Green paint shade B12", "Green tiles are available. Paint samples list each shade."),
            (0, 1),
        ),
    ],
)
def test_ranked_recall_comparison(tmp_path, query, claims, expected):
    store = MemoryStore(tmp_path / "memory.db")
    rows = [create(store, claim) for claim in claims]
    entries = LexicalMemoryRetriever(store).retrieve(query, scopes=("personal",))
    assert [entry.record.id for entry in entries] == [rows[index].id for index in expected]


def test_duplicate_reviewed_claims_leave_room_for_distinct_scoped_context(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    original = create(store, "Project Orion contacts the Arts Council")
    duplicate = create(store, "Project Orion CONTACTS the Arts Council", source="web")
    store.approve(store.owner_id, duplicate.id, expected_revision=1, action_ref="review")
    workspace = create(store, "Project Orion contacts the Arts Council", scope="workspace:current")
    second = create(store, "Project Orion contacts the City Museum")
    recall = LexicalMemoryRetriever(store)

    entries = recall.retrieve("Project Orion contacts", scopes=("personal", "workspace:current"))
    assert {entry.record.id for entry in entries} == {original.id, second.id, workspace.id}
    assert len(entries) == 3
    personal = recall.retrieve("Project Orion contacts", scopes=("personal",))
    assert [entry.record.id for entry in personal] == [second.id, original.id]
    assert entries[-1].to_context()["provenance"]["source"] == "owner"


def test_recall_packs_whole_claims_using_the_serialized_context_budget(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    rows = []
    for index, size in enumerate((350, 1150, 1150, 1150)):
        prefix = f"Orion schedule {index} "
        rows.append(create(store, prefix + "x" * (size - len(prefix))))
    create(store, "Orion schedule " + "\x01" * 1170)  # JSON escapes this past the budget.

    entries = LexicalMemoryRetriever(store).retrieve("Orion schedule", scopes=("personal",))
    assert [entry.record.id for entry in entries] == [row.id for row in reversed(rows)]
    serialized = json.dumps(
        {
            "type": "sam.memory.context",
            "content_trust": "reviewed_claims_not_authority",
            "entries": [entry.to_context() for entry in entries],
        },
        ensure_ascii=False,
    )
    assert MAX_CONTEXT_CHARS - 100 < len(serialized) <= MAX_CONTEXT_CHARS
