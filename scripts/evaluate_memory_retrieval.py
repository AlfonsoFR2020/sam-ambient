"""Measure local Memory retrieval on versioned synthetic SQLite fixtures."""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

from sam_ambient.core.memory import MemoryStore
from sam_ambient.core.memory.hybrid import (
    EmbeddingIdentity,
    HybridMemoryStrategy,
    build_semantic_index,
)
from sam_ambient.core.memory.retrieval import (
    MAX_CONTEXT_CHARS,
    MAX_RECALL_ENTRIES,
    LexicalMemoryRetriever,
    serialize_context,
)
from sam_ambient.core.providers import DataBoundary
from sam_ambient.core.turns import CancellationToken

CORPUS = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "memory_retrieval_v1"
SPLITS = ("development", "held_out")


@dataclass(frozen=True, slots=True)
class Result:
    case: str
    relevant: tuple[str, ...]
    returned: tuple[str, ...]
    characters: int

    def recall(self, k: int) -> float:
        return len(set(self.returned[:k]).intersection(self.relevant)) / len(self.relevant)

    def reciprocal_rank(self) -> float:
        return next(
            (1 / rank for rank, key in enumerate(self.returned, 1) if key in self.relevant), 0
        )


class _VectorFixture:
    identity = EmbeddingIdentity("synthetic", "hand-authored-vectors", "v3", 4)
    data_boundary = DataBoundary.LOCAL

    def __init__(self, vectors: dict[str, list[float]]) -> None:
        self.vectors = vectors

    async def embed_many(
        self, texts: tuple[str, ...], *, cancellation: CancellationToken, authorize=None
    ):
        cancellation.raise_if_cancelled()
        return [self.vectors[text] for text in texts]


async def _hybrid_fixture(store, scopes, query, vectors):
    adapter = _VectorFixture(vectors)
    token = CancellationToken()
    index = await build_semantic_index(store, adapter, scopes=scopes, cancellation=token)
    return await HybridMemoryStrategy(adapter, index).retrieve(
        store, query, scopes=scopes, cancellation=token
    )


def evaluate(
    split: str, database_directory: Path, *, version: int = 1, strategy: str = "lexical"
) -> dict:
    if strategy not in {"lexical", "hybrid"} or (strategy == "hybrid" and version != 3):
        raise ValueError("Hybrid evaluation requires the separate version 3 vector corpus")
    directory = CORPUS.with_name(f"memory_retrieval_v{version}")
    fixture = (directory / (split + ".json")).read_bytes()
    corpus = json.loads(fixture)
    if corpus["split"] != split or corpus["version"] != version:
        raise ValueError("Unexpected Memory evaluation corpus")

    rows = []
    for scenario in corpus["scenarios"]:
        store = MemoryStore(database_directory / (scenario["id"] + ".sqlite3"))
        retriever = LexicalMemoryRetriever(store)
        records = {}
        record_specs = {}
        for record in scenario["records"]:
            content = record["content"]
            if sample := record.get("repeat"):
                content += sample["text"] * sample["count"]
            key = record["key"]
            row = store.create(
                store.owner_id,
                kind=record.get("kind", "fact"),
                scope=record.get("scope", "personal"),
                content=content,
                source_kind=record.get("source", "owner"),
                source_ref=key,
            )
            if record.get("approve"):
                row = store.approve(
                    store.owner_id, row.id, expected_revision=row.revision, action_ref="fixture"
                )
            records[key] = row
            record_specs[key] = record
        for query in scenario["queries"]:
            if change := query.get("before"):
                key = change["key"]
                row = records[key]
                if change.get("delete"):
                    store.delete(store.owner_id, row.id, expected_revision=row.revision)
                    del records[key]
                elif replacement_key := change.get("supersede_with"):
                    replacement = records[replacement_key]
                    records[key] = store.supersede(
                        store.owner_id,
                        row.id,
                        expected_revision=row.revision,
                        replacement_id=replacement.id,
                        replacement_revision=replacement.revision,
                        allowed_scopes=("personal", "workspace:active"),
                        action_ref="fixture",
                    )
                else:
                    records[key] = store.correct(
                        store.owner_id,
                        row.id,
                        content=change["correct_to"],
                        expected_revision=row.revision,
                        action_ref="fixture",
                    )
            scopes = tuple(query.get("scopes", ["personal", "workspace:active"]))
            if strategy == "hybrid":
                vectors = {
                    row.content: query.get("record_vectors", {}).get(
                        key, record_specs[key]["vector"]
                    )
                    for key, row in records.items()
                }
                vectors[query["text"]] = query["vector"]
                entries = asyncio.run(_hybrid_fixture(store, scopes, query["text"], vectors))
            else:
                entries = retriever.retrieve(query["text"], scopes=scopes)
            current = {record.id: record for record in records.values()}
            serialized = serialize_context(entries)
            payload = json.loads(serialized)

            # Score relevance independently of these hard privacy and budget contracts.
            assert payload["content_trust"] == "reviewed_claims_not_authority"
            assert len(entries) <= MAX_RECALL_ENTRIES and len(serialized) <= MAX_CONTEXT_CHARS
            for entry in entries:
                row = entry.record
                assert row.owner_id == store.owner_id and row.scope in scopes
                assert row.review == "reviewed" and row.reviewed_by == store.owner_id
                assert row.superseded_by is None
                assert (
                    row.revision == current[row.id].revision
                    and row.content == current[row.id].content
                )
            rows.append(
                Result(
                    f"{scenario['id']}/{query['id']}",
                    tuple(query["relevant"]),
                    tuple(entry.record.source_ref for entry in entries),
                    len(serialized) if entries else 0,
                )
            )
    positive = [row for row in rows if row.relevant]
    negative = [row for row in rows if not row.relevant]
    selections = sum(len(row.returned) for row in rows)
    irrelevant = sum(len(set(row.returned).difference(row.relevant)) for row in rows)
    report = {
        "version": corpus["version"],
        "split": split,
        "fixture_sha256": sha256(fixture.replace(b"\r\n", b"\n")).hexdigest(),
        "metrics": {
            "queries": len(rows),
            "positive_queries": len(positive),
            "recall_at_1": mean(row.recall(1) for row in positive),
            "recall_at_3": mean(row.recall(3) for row in positive),
            "recall_at_6": mean(row.recall(6) for row in positive),
            "mrr": mean(row.reciprocal_rank() for row in positive),
            "irrelevant_inclusions": irrelevant,
            "selected_records": selections,
            "negative_queries": len(negative),
            "negative_queries_with_context": sum(bool(row.returned) for row in negative),
            "mean_budget_utilization": mean(row.characters for row in rows) / MAX_CONTEXT_CHARS,
            "maximum_characters": max(row.characters for row in rows),
        },
        "cases": [asdict(row) for row in rows],
    }
    if version == 3:
        report["strategy"] = strategy
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=(*SPLITS, "all"), default="all")
    parser.add_argument("--version", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--strategy", choices=("lexical", "hybrid"), default="lexical")
    parser.add_argument("--summary", action="store_true", help="Omit per-query synthetic labels")
    args = parser.parse_args()
    splits = SPLITS if args.split == "all" else (args.split,)
    reports = []
    for split in splits:
        with TemporaryDirectory(prefix="sam-memory-evaluation-") as directory:
            report = evaluate(split, Path(directory), version=args.version, strategy=args.strategy)
        if args.summary:
            del report["cases"]
        reports.append(report)
    print(json.dumps(reports, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
