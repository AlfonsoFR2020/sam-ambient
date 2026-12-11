"""Opt-in hybrid recall over a temporary snapshot from an explicitly chosen local adapter."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from time import monotonic
from typing import ClassVar, Literal, Protocol

from sam_ambient.core.memory.retrieval import LexicalMemoryRetriever, RecallEntry, pack_context
from sam_ambient.core.memory.store import MemoryError, MemoryRecord, MemoryStore
from sam_ambient.core.providers import DataBoundary
from sam_ambient.core.turns import CancellationToken

_MAX_VECTOR_DIMENSIONS = 1024
_MAX_SNAPSHOT_AGE_S = 300
_COSINE_FLOOR = 0.60  # Conservative fixture threshold. Calibrate against the selected model.
_RRF_OFFSET = 60
SemanticSnapshotStatus = Literal["current", "empty", "fallback", "unbuilt", "unavailable"]


class SemanticUnavailable(ValueError):
    """Sanitized failure to use the optional embedding path."""


class EmbeddingRouteFailure(SemanticUnavailable):
    """A fixed operational message, independent of adapter or retrieved text."""

    _messages: ClassVar[dict[str, str]] = {
        "unavailable": "Local embedding service unavailable. Check the trusted startup endpoint.",
        "identity": (
            "Local embedding model identity changed. "
            "Check its exact alias and digest in startup settings."
        ),
        "vectors": (
            "Local embedding service returned incompatible vectors. "
            "Check the configured dimensions."
        ),
        "timeout": "Local embedding request timed out. Check the local service before retrying.",
    }

    def __init__(self, reason: Literal["unavailable", "identity", "vectors", "timeout"]) -> None:
        self.reason = reason
        super().__init__(self._messages[reason])


@dataclass(frozen=True, slots=True)
class EmbeddingIdentity:
    provider: str
    model: str
    version: str
    dimensions: int

    def __post_init__(self) -> None:
        for value in (self.provider, self.model, self.version):
            if not isinstance(value, str) or not value.strip() or len(value) > 128:
                raise SemanticUnavailable("Embedding identity is incomplete")
        if type(self.dimensions) is not int or not 1 <= self.dimensions <= _MAX_VECTOR_DIMENSIONS:
            raise SemanticUnavailable("Embedding dimension exceeds its bound")


class EmbeddingAdapter(Protocol):
    """Trusted host code selects an on-device adapter before any text is shared."""

    @property
    def identity(self) -> EmbeddingIdentity: ...

    @property
    def data_boundary(self) -> DataBoundary: ...

    async def embed_many(
        self,
        texts: tuple[str, ...],
        *,
        cancellation: CancellationToken,
        authorize: Callable[[], None] | None = None,
    ) -> Sequence[Sequence[float]]: ...


@dataclass(frozen=True, slots=True)
class SemanticIndex:
    owner: str
    scopes: tuple[str, ...]
    identity: EmbeddingIdentity
    revisions: tuple[tuple[str, int], ...]
    created_monotonic: float
    vectors: tuple[tuple[float, ...], ...] = field(repr=False)


def _scope_key(scopes: tuple[str, ...]) -> tuple[str, ...]:
    if not 1 <= len(scopes) <= 2 or any(not isinstance(s, str) or not s for s in scopes):
        raise SemanticUnavailable("Invalid embedding scopes")
    return tuple(sorted(set(scopes)))


def _revisions(rows: tuple[MemoryRecord, ...]) -> tuple[tuple[str, int], ...]:
    return tuple((row.id, row.revision) for row in rows)


def _unit_vector(row: Sequence[float], dimensions: int) -> tuple[float, ...]:
    if len(row) != dimensions or any(type(value) not in (int, float) for value in row):
        raise SemanticUnavailable("Unexpected embedding vector dimensions or type")
    magnitude = math.hypot(*row)
    if not math.isfinite(magnitude) or magnitude == 0:
        raise SemanticUnavailable("Invalid embedding magnitude")
    return tuple(value / magnitude for value in row)


async def _embed(
    adapter: EmbeddingAdapter,
    identity: EmbeddingIdentity,
    texts: tuple[str, ...],
    cancellation: CancellationToken,
    *,
    timeout_s: float,
    authorize: Callable[[], None] | None,
) -> tuple[tuple[float, ...], ...]:
    cancellation.raise_if_cancelled()
    if adapter.data_boundary is not DataBoundary.LOCAL or adapter.identity != identity:
        raise SemanticUnavailable("The selected local embedding model changed or is unavailable")
    loop = asyncio.get_running_loop()

    async def request() -> Sequence[Sequence[float]]:
        cancellation.raise_if_cancelled()
        if authorize is not None:
            authorize()
        return await adapter.embed_many(texts, cancellation=cancellation, authorize=authorize)

    task = asyncio.create_task(request())
    unbind = cancellation.add_callback(lambda _: loop.call_soon_threadsafe(task.cancel))
    try:
        async with asyncio.timeout(timeout_s):
            output = await task
        cancellation.raise_if_cancelled()
        if adapter.identity != identity or adapter.data_boundary is not DataBoundary.LOCAL:
            raise SemanticUnavailable("The selected local embedding model changed")
        if len(output) != len(texts):
            raise SemanticUnavailable("Unexpected embedding batch size")
        return tuple(_unit_vector(vector, identity.dimensions) for vector in output)
    except asyncio.CancelledError:
        cancellation.raise_if_cancelled()
        raise
    except EmbeddingRouteFailure as failure:
        raise EmbeddingRouteFailure(failure.reason) from None
    except TimeoutError:
        raise EmbeddingRouteFailure("timeout") from None
    except Exception:
        # A future adapter may include raw Memory or query text in a transport error.
        raise SemanticUnavailable("The selected local embedding request failed") from None
    finally:
        unbind()


async def build_semantic_index(
    store: MemoryStore,
    adapter: EmbeddingAdapter,
    *,
    scopes: tuple[str, ...],
    cancellation: CancellationToken,
    authorize: Callable[[], None] | None = None,
) -> SemanticIndex:
    """Explicitly refresh one in-memory snapshot. This function starts no background jobs."""
    cancellation.raise_if_cancelled()
    if authorize is not None:
        authorize()
    selected = _scope_key(scopes)
    identity = adapter.identity
    if adapter.data_boundary is not DataBoundary.LOCAL:
        raise SemanticUnavailable("Memory embedding requires an explicitly selected local adapter")
    rows = await asyncio.to_thread(store.embedding_candidates, selected)
    vectors = (
        await _embed(
            adapter,
            identity,
            tuple(row.content for row in rows),
            cancellation,
            timeout_s=10,
            authorize=authorize,
        )
        if rows
        else ()
    )
    if _revisions(rows) != _revisions(
        await asyncio.to_thread(store.embedding_candidates, selected)
    ):
        raise SemanticUnavailable("Memory changed during embedding refresh")
    cancellation.raise_if_cancelled()
    if authorize is not None:
        authorize()
    return SemanticIndex(store.owner_id, selected, identity, _revisions(rows), monotonic(), vectors)


class HybridMemoryStrategy:
    """Apply reciprocal rank fusion only while a matching local snapshot is current."""

    def __init__(self, adapter: EmbeddingAdapter, index: SemanticIndex | None = None) -> None:
        self.adapter = adapter
        self.index = index
        self._refreshing = False

    def local_identity(self) -> EmbeddingIdentity | None:
        try:
            if self.adapter.data_boundary is DataBoundary.LOCAL:
                return self.adapter.identity
        except SemanticUnavailable:
            pass
        return None

    def _matches_snapshot(
        self, index: SemanticIndex, store: MemoryStore, scopes: tuple[str, ...]
    ) -> bool:
        return (
            index.owner == store.owner_id
            and index.scopes == scopes
            and self.local_identity() == index.identity
            and 0 <= monotonic() - index.created_monotonic <= _MAX_SNAPSHOT_AGE_S
        )

    async def refresh(
        self,
        store: MemoryStore,
        identity: EmbeddingIdentity,
        *,
        scopes: tuple[str, ...],
        cancellation: CancellationToken,
        authorize: Callable[[], None],
    ) -> SemanticSnapshotStatus:
        """Publish one completed candidate, with no background index work."""

        def check() -> None:
            cancellation.raise_if_cancelled()
            authorize()
            if self.local_identity() != identity:
                raise SemanticUnavailable("Local embedding identity changed; reload Memory")

        check()
        if self._refreshing:
            raise SemanticUnavailable("A local Memory snapshot refresh is already running")
        self._refreshing = True
        try:
            candidate = await build_semantic_index(
                store, self.adapter, scopes=scopes, cancellation=cancellation, authorize=check
            )
            check()
            if candidate.identity != identity:
                raise SemanticUnavailable("Local embedding identity changed; reload Memory")
            self.index = candidate
            return "current" if candidate.vectors else "empty"
        finally:
            self._refreshing = False

    def snapshot_status(
        self, store: MemoryStore, scopes: tuple[str, ...]
    ) -> SemanticSnapshotStatus:
        """Report checked index freshness without making an embedding request."""
        try:
            selected = _scope_key(scopes)
            index = self.index
            if self.local_identity() is None:
                return "unavailable"
            if index is None:
                return "unbuilt"
            if not self._matches_snapshot(index, store, selected):
                return "fallback"
            if _revisions(store.embedding_candidates(selected)) != index.revisions:
                return "fallback"
            return "current" if index.vectors else "empty"
        except (SemanticUnavailable, MemoryError):
            return "fallback"

    async def retrieve(
        self,
        store: MemoryStore,
        query: str,
        *,
        scopes: tuple[str, ...],
        cancellation: CancellationToken,
        authorize: Callable[[], None] | None = None,
    ) -> tuple[RecallEntry, ...]:
        cancellation.raise_if_cancelled()
        if authorize is not None:
            authorize()
        lexical = LexicalMemoryRetriever(store)
        try:
            selected = _scope_key(scopes)
            index = self.index
            if (
                index is None
                or not self._matches_snapshot(index, store, selected)
                or not index.vectors
                or not query.strip()
            ):
                raise SemanticUnavailable("Embedding snapshot is unavailable for this query")
            rows = await asyncio.to_thread(store.embedding_candidates, selected)
            if _revisions(rows) != index.revisions:
                raise SemanticUnavailable("Memory embedding snapshot is stale")
            (vector,) = await _embed(
                self.adapter,
                index.identity,
                (query[:4000],),
                cancellation,
                timeout_s=1,
                authorize=authorize,
            )
            entries = await asyncio.to_thread(lexical.retrieve, query, scopes=scopes)
            rows = await asyncio.to_thread(store.embedding_candidates, selected)
            if (
                self.index is not index
                or not self._matches_snapshot(index, store, selected)
                or _revisions(rows) != index.revisions
            ):
                raise SemanticUnavailable("Memory changed during embedding retrieval")
        except (SemanticUnavailable, MemoryError):
            cancellation.raise_if_cancelled()
            if authorize is not None:
                authorize()
            current = await asyncio.to_thread(lexical.retrieve, query, scopes=scopes)
            cancellation.raise_if_cancelled()
            if authorize is not None:
                authorize()
            return current

        cancellation.raise_if_cancelled()
        if authorize is not None:
            authorize()
        return _fuse(entries, rows, index.vectors, vector)


def _fuse(
    lexical: tuple[RecallEntry, ...],
    rows: tuple[MemoryRecord, ...],
    vectors: tuple[tuple[float, ...], ...],
    query: tuple[float, ...],
) -> tuple[RecallEntry, ...]:
    semantic = []
    for row, vector in zip(rows, vectors, strict=True):
        cosine = math.fsum(a * b for a, b in zip(vector, query, strict=True))
        if cosine >= _COSINE_FLOOR:
            semantic.append((row, cosine))
    semantic.sort(key=lambda item: (-item[1], item[0].source_kind != "owner"))
    entries = {entry.record.id: entry for entry in lexical}
    lexical_ranks = {entry.record.id: rank for rank, entry in enumerate(lexical, 1)}
    semantic_ranks = {}
    for rank, (row, _) in enumerate(semantic, 1):
        entries.setdefault(row.id, RecallEntry(row, (), 0))
        semantic_ranks[row.id] = rank

    def rank_key(entry: RecallEntry) -> tuple[float, bool, bool]:
        identifier = entry.record.id
        rank_a = lexical_ranks.get(identifier)
        rank_b = semantic_ranks.get(identifier)
        fused = (1 / (_RRF_OFFSET + rank_a) if rank_a else 0) + (
            1 / (_RRF_OFFSET + rank_b) if rank_b else 0
        )
        return -fused, rank_a is None, entry.record.source_kind != "owner"

    return pack_context(sorted(entries.values(), key=rank_key))
