import asyncio

import pytest

from sam_ambient.core.memory import MemoryStore
from sam_ambient.core.memory.retrieval import LexicalMemoryRetriever
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from scripts.evaluate_memory_retrieval import evaluate
from tests.unit.test_cli import FakeProvider


@pytest.mark.parametrize(
    ("split", "expected"),
    [
        (
            "development",
            {
                "bike-anchor/mixed": ("bike",),
                "travel-anchor/maleta": ("maleta",),
                "workspace-anchor/active": ("folder",),
                "direct-over-alias/exact": ("notebook",),
                "bike-anchor/no-anchor": (),
                "bike-anchor/wrong-anchor": (),
            },
        ),
        (
            "held_out",
            {
                "plurals/bruma": ("bruma",),
                "plurals/kestrel": ("kestrel",),
                "ambiguous-topic/no-exact-anchor": (),
                "scope-lifecycle/select-owner": ("trip",),
                "scope-lifecycle/delete-last": (),
                "reviewed-data/data-only": ("quoted",),
            },
        ),
    ],
)
def test_versioned_offline_memory_contract(tmp_path, split, expected):
    report = evaluate(split, tmp_path)
    returned = {case["case"]: case["returned"] for case in report["cases"]}
    assert {case: returned[case] for case in expected} == expected


def test_synonym_collapse_never_admits_only_unexpanded_anchor_terms(tmp_path):
    store = MemoryStore(tmp_path / "memory.sqlite3")
    store.create(
        store.owner_id,
        kind="fact",
        scope="personal",
        source_kind="owner",
        source_ref="fixture",
        content="The Dalia shelf is behind a curtain.",
    )
    assert not LexicalMemoryRetriever(store).retrieve(
        "receta recipes Dalia shelf", scopes=("personal",)
    )


def test_long_history_stays_scoped_and_keeps_fitting_recent_pairs(tmp_path):
    async def scenario():
        runtime = SamRuntime(
            FakeProvider(), RuntimeConfig(tmp_path, state_db=tmp_path / "state.sqlite3")
        )
        assert runtime.state is not None
        session = runtime.session_id
        rows = [
            (session, f"old-{turn}", role, f"Retained {role} {turn}")
            for turn in range(15)
            for role in ("user", "assistant")
        ]
        rows.extend(
            [
                (session, "cut", "user", "A message cut by the retained-row limit"),
                (session, "cut", "assistant", "An orphaned retained answer"),
                (session, "old-large", "user", "a" * 1300),
                (session, "old-large", "assistant", "b" * 1300),
                (session, "fitting", "user", "¿Dónde está la libreta? " * 35),
                (session, "fitting", "assistant", "En el escritorio. " * 40),
                (session, "oversized", "user", "A very long question"),
                (session, "oversized", "assistant", "x" * 6100),
                (session, "recent", "user", "Describe the cedar cabinet. " * 50),
                (session, "recent", "assistant", "The cabinet has blue handles. " * 55),
                (session, "unanswered-older", "user", "Another pending thought."),
                (session, "unanswered", "user", "Keep my last unanswered request."),
                (session, "current", "user", "The current request is supplied separately."),
                ("another-session", "foreign", "user", "Never include another session."),
            ]
        )
        try:
            for index, (owner, turn, role, content) in enumerate(rows):
                runtime.state.append(
                    session_id=owner,
                    turn_id=turn,
                    role=role,
                    content=content,
                    committed_at_ms=index,
                )
            context = await runtime._conversation_context(session, "current")
            expected = [
                (role, content)
                for _, turn, role, content in rows
                if turn in {"fitting", "recent", "unanswered-older", "unanswered"}
            ]
            assert [(message.role.value, message.content) for message in context] == expected
            assert sum(len(message.content) for message in context) <= 6_000
        finally:
            await runtime.close()

    asyncio.run(scenario())


def test_latest_request_survives_an_oversized_answer_without_changing_history(tmp_path):
    async def scenario():
        runtime = SamRuntime(
            FakeProvider(), RuntimeConfig(tmp_path, state_db=tmp_path / "state.sqlite3")
        )
        try:
            assert runtime.state is not None
            session = runtime.session_id
            rows = (
                ("old", "user", "Earlier request"),
                ("old", "assistant", "Earlier reply"),
                ("recent", "user", "Explain my latest project decision."),
                ("recent", "assistant", "a" * 6_001),
                ("current", "user", "What was the question?"),
            )
            for index, (turn, role, content) in enumerate(rows):
                runtime.state.append(
                    session_id=session,
                    turn_id=turn,
                    role=role,
                    content=content,
                    committed_at_ms=index,
                )
            context = await runtime._conversation_context(session, "current")
            assert [message.content for message in context] == [row[2] for row in rows[:3]]
            assert [row.content for row in runtime.state.recent(limit=12, session_id=session)] == [
                row[2] for row in rows
            ]
        finally:
            await runtime.close()

    asyncio.run(scenario())
