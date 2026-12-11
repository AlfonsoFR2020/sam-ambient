import asyncio
from dataclasses import replace

import pytest

from sam_ambient.core.memory import MemoryError, MemoryStore
from sam_ambient.core.memory.hybrid import (
    EmbeddingIdentity,
    HybridMemoryStrategy,
    SemanticUnavailable,
    build_semantic_index,
)
from sam_ambient.core.memory.retrieval import LexicalMemoryRetriever, serialize_context
from sam_ambient.core.providers import DataBoundary
from sam_ambient.core.turns import CancellationToken, OperationCancelled
from scripts.evaluate_memory_retrieval import evaluate


class SyntheticAdapter:
    data_boundary = DataBoundary.LOCAL
    identity = EmbeddingIdentity("fixture", "vector-fixture", "1", 3)

    def __init__(self, vectors):
        self.vectors = vectors
        self.calls = []
        self.before_query = None

    async def embed_many(self, texts, *, cancellation, authorize=None):
        self.calls.append(texts)
        if self.before_query:
            await self.before_query(cancellation)
        return [self.vectors[text] for text in texts]


def claim(store, content, *, scope="personal", source="owner"):
    return store.create(
        store.owner_id,
        kind="fact",
        scope=scope,
        content=content,
        source_kind=source,
        source_ref="s32 fixture",
    )


def test_hybrid_recall_fuses_bilingual_evidence_and_filters_before_embedding(tmp_path):
    async def run():
        store = MemoryStore(tmp_path / "memory.db")
        atlas = claim(store, "Los planos impresos del museo están en la vitrina grande")
        recency = claim(store, "Where is the paper map? Ask at the kiosk")
        duplicate = claim(store, atlas.content, source="conversation")
        store.approve(
            store.owner_id,
            duplicate.id,
            expected_revision=duplicate.revision,
            action_ref="s32 fixture",
        )
        foreign = claim(store, "Museum map on the secret desk", scope="workspace:foreign")
        proposal = claim(store, "Use the private museum map instead", source="model")
        query = "Where is the paper map?"
        adapter = SyntheticAdapter(
            {atlas.content: [1, 0, 0], recency.content: [0, 1, 0], query: [1, 0, 0]}
        )
        token = CancellationToken()
        index = await build_semantic_index(store, adapter, scopes=("personal",), cancellation=token)
        assert adapter.calls[0].count(atlas.content) == 1 and recency.content in adapter.calls[0]
        assert all(row not in adapter.calls[0] for row in (foreign.content, proposal.content))
        strategy = HybridMemoryStrategy(adapter, index)
        assert strategy.snapshot_status(store, ("personal",)) == "current"
        assert strategy.snapshot_status(store, ("personal", "workspace:foreign")) == "fallback"
        assert len(adapter.calls) == 1
        entries = await strategy.retrieve(store, query, scopes=("personal",), cancellation=token)
        assert {entry.record.id for entry in entries} == {recency.id, atlas.id}
        assert len(serialize_context(entries)) < 4800
        assert not await strategy.retrieve(
            store, query, scopes=("workspace:foreign",), cancellation=token
        )

    asyncio.run(run())


def test_untrusted_embedding_boundary_and_retired_authority_admit_no_query(tmp_path):
    async def run():
        store = MemoryStore(tmp_path / "memory.db")
        row = claim(store, "Un antiguo mapa del museo")
        query = "Where is my document?"
        adapter = SyntheticAdapter({row.content: [1, 0, 0], query: [1, 0, 0]})
        token = CancellationToken()
        adapter.data_boundary = DataBoundary.CLOUD
        with pytest.raises(SemanticUnavailable, match="local adapter"):
            await build_semantic_index(store, adapter, scopes=("personal",), cancellation=token)
        assert not adapter.calls
        adapter.data_boundary = DataBoundary.LOCAL
        index = await build_semantic_index(store, adapter, scopes=("personal",), cancellation=token)
        checks = 0

        def authorize():
            nonlocal checks
            checks += 1
            if checks > 1:
                raise MemoryError("fixture authority retired")

        with pytest.raises(MemoryError, match="authority retired"):
            await HybridMemoryStrategy(adapter, index).retrieve(
                store, query, scopes=("personal",), cancellation=token, authorize=authorize
            )
        assert adapter.calls == [(row.content,)]

    asyncio.run(run())


def test_snapshot_status_distinguishes_empty_and_stale_without_embedding(tmp_path):
    async def run():
        store = MemoryStore(tmp_path / "memory.db")
        adapter = SyntheticAdapter({})
        scopes = ("personal",)
        unbuilt = HybridMemoryStrategy(adapter)
        assert unbuilt.snapshot_status(store, scopes) == "unbuilt"
        adapter.data_boundary = DataBoundary.CLOUD
        assert unbuilt.snapshot_status(store, scopes) == "unavailable"
        adapter.data_boundary = DataBoundary.LOCAL
        index = await build_semantic_index(
            store, adapter, scopes=scopes, cancellation=CancellationToken()
        )
        strategy = HybridMemoryStrategy(adapter, index)
        assert strategy.snapshot_status(store, scopes) == "empty"
        claim(store, "The archive has a new floor plan")
        assert strategy.snapshot_status(store, scopes) == "fallback"
        assert not adapter.calls

    asyncio.run(run())


def test_query_falls_back_when_owner_refresh_replaces_the_snapshot_in_flight(tmp_path):
    async def run():
        store = MemoryStore(tmp_path / "memory.db")
        row = claim(store, "Los directorios están en la estantería")
        query = "Where is the project map?"
        scopes = ("personal",)
        token = CancellationToken()
        adapter = SyntheticAdapter({row.content: [1, 0, 0], query: [1, 0, 0]})
        index = await build_semantic_index(store, adapter, scopes=scopes, cancellation=token)
        strategy = HybridMemoryStrategy(adapter, index)

        async def replace_snapshot(_):
            adapter.before_query = None
            adapter.vectors[row.content] = [0, 1, 0]
            await strategy.refresh(
                store, adapter.identity, scopes=scopes, cancellation=token, authorize=lambda: None
            )

        adapter.before_query = replace_snapshot
        assert not await strategy.retrieve(store, query, scopes=scopes, cancellation=token)
        assert strategy.index is not index
        assert strategy.snapshot_status(store, scopes) == "current"

    asyncio.run(run())


def test_v3_fixture_reports_gains_and_false_neighbors_with_same_budgets(tmp_path):
    baseline = evaluate("held_out", tmp_path / "lexical", version=3)
    candidate = evaluate("held_out", tmp_path / "hybrid", version=3, strategy="hybrid")
    assert candidate["fixture_sha256"] == baseline["fixture_sha256"]
    assert candidate["metrics"]["recall_at_6"] > baseline["metrics"]["recall_at_6"]
    assert candidate["metrics"]["maximum_characters"] <= 4800
    assert candidate["metrics"]["negative_queries_with_context"] == 0
    assert candidate["metrics"]["irrelevant_inclusions"] > 0
    cases = {case["case"]: case["returned"] for case in candidate["cases"]}
    assert cases["scope-and-review/current-workspace"] == ("active",)
    assert cases["superseded-neighbor/current-only"] == ("current",)
    assert set(cases["contradictory-reviewed-claims/keep-both"]) == {"monday", "tuesday"}


@pytest.mark.parametrize(
    "change",
    ["correct", "supersede", "delete", "new", "identity", "expire", "failure", "malformed"],
)
def test_stale_or_failed_vectors_fall_back_to_current_lexical_retrieval(tmp_path, change):
    async def run():
        store = MemoryStore(tmp_path / "memory.db")
        target = claim(store, "El directorio está archivado en la estantería")
        other = claim(store, "Project Atlas folder is purple")
        query = "Where is the Project Atlas folder?"
        adapter = SyntheticAdapter(
            {target.content: [1, 0, 0], other.content: [0, 1, 0], query: [1, 0, 0]}
        )
        token = CancellationToken()
        index = await build_semantic_index(store, adapter, scopes=("personal",), cancellation=token)
        if change == "correct":
            store.correct(
                store.owner_id,
                target.id,
                expected_revision=target.revision,
                content="El directorio está en el garaje",
                action_ref="s32",
            )
        elif change == "supersede":
            store.supersede(
                store.owner_id,
                target.id,
                expected_revision=target.revision,
                replacement_id=other.id,
                replacement_revision=other.revision,
                allowed_scopes=("personal",),
                action_ref="s32",
            )
        elif change == "delete":
            store.delete(store.owner_id, target.id, expected_revision=target.revision)
        elif change == "new":
            claim(store, "Project Atlas folder is now in the red cabinet")
        elif change == "identity":
            adapter.identity = replace(adapter.identity, version="2")
        elif change == "expire":
            index = replace(index, created_monotonic=index.created_monotonic - 10_000)
        elif change == "failure":
            adapter.vectors.pop(query)
        elif change == "malformed":
            adapter.vectors[query] = [float("nan"), 0, 0]
        strategy = HybridMemoryStrategy(adapter, index)
        entries = await strategy.retrieve(store, query, scopes=("personal",), cancellation=token)
        assert entries == LexicalMemoryRetriever(store).retrieve(query, scopes=("personal",))

    asyncio.run(run())


def test_adapter_cannot_publish_vectors_after_cancellation_or_inflight_revision(tmp_path):
    async def run():
        store = MemoryStore(tmp_path / "memory.db")
        target = claim(store, "El mapa está en el sótano")
        query = "Where did I keep the paper atlas?"
        adapter = SyntheticAdapter({target.content: [1, 0, 0], query: [1, 0, 0]})
        token = CancellationToken()
        index = await build_semantic_index(store, adapter, scopes=("personal",), cancellation=token)
        strategy = HybridMemoryStrategy(adapter, index)

        async def change(_token):
            store.correct(
                store.owner_id,
                target.id,
                expected_revision=target.revision,
                content="El mapa está en la cocina",
                action_ref="s32",
            )

        adapter.before_query = change
        assert not await strategy.retrieve(store, query, scopes=("personal",), cancellation=token)
        adapter.before_query = None
        updated = store.get(store.owner_id, target.id)
        adapter.vectors[updated.content] = [1, 0, 0]
        index = await build_semantic_index(store, adapter, scopes=("personal",), cancellation=token)
        strategy = HybridMemoryStrategy(adapter, index)

        async def cancel(request):
            request.cancel("fixture cancelled")
            await asyncio.sleep(0)

        adapter.before_query = cancel
        with pytest.raises(OperationCancelled):
            await strategy.retrieve(store, query, scopes=("personal",), cancellation=token)

    asyncio.run(run())
