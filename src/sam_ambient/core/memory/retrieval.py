"""Selective explainable lexical retrieval with a future semantic-provider seam."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Protocol
from unicodedata import normalize

from sam_ambient.core.memory.store import MemoryRecord, MemoryStore, words

# Grammar/request scaffolding must not retrieve arbitrary personal facts.
_STOP = frozenset(
    """a about an and are as at be by can could did do does for from help how i in is it
know me my of on or our please recall remind remember sam say show tell that the their
this to was we were what when where which who why will with would you your
al algo como cual cuales cuando cuenta de del decir donde el en es esa ese esta este favor
informame la las lo los me memoria mi mis nos nuestra nuestro o para por puedes puede que
quiero recuerda recuerdas recordar recuerdame sabe sabes sam se si sobre son su sus tu tus
un una unas unos y
answer reply responde contestame memory memories prefer prefers preferred preference preferences
preferencia preferencias preferido preferida preferidos preferidas prefiero lasting durable
""".split()
)
_SPANISH_ACCENTS = str.maketrans("áéíóúü", "aeiouu")
# Small whole-word equivalents for common bilingual recall topics. Keep ñ distinct.
_WORD_GROUPS = (
    "language languages idioma idiomas lengua lenguas",
    "response responses answers replies respuesta respuestas",
    "spanish español espanol castellano",
    "english ingles",
    "meeting meetings reunion reuniones",
    "schedule schedules horario horarios",
    "project projects proyecto proyectos",
    "name names nombre nombres",
    "city cities ciudad ciudades",
    "color colors colour colours colores",
    "favorite favorites favourite favourites favorito favorita favoritos favoritas",
)
_EQUIVALENTS = {word: group.split()[0] for group in _WORD_GROUPS for word in group.split()}
# These topic aliases are more ambiguous than the primary equivalents. They are
# only consulted after a miss and require another whole term from the original query.
_ANCHORED_GROUPS = (
    "bicycle bicycles bike bikes bicicleta bicicletas bici bicis",
    "folder folders directory directories carpeta carpetas directorio directorios",
    "luggage suitcase suitcases equipaje equipajes maleta maletas",
    "notebook notebooks cuaderno cuadernos libreta libretas",
    "trip trips journey journeys viaje viajes",
    "recipe recipes receta recetas",
)
_ANCHORED_ALIASES = {word: group.split()[0] for group in _ANCHORED_GROUPS for word in group.split()}
_MAX_QUERY_WORDS = 12
MAX_RECALL_ENTRIES = 6
MAX_CONTEXT_CHARS = 4800


def _tokens(text: str) -> list[str]:
    return words(normalize("NFC", text))


def _key(word: str) -> str:
    folded = word.translate(_SPANISH_ACCENTS)
    return _EQUIVALENTS.get(folded, folded)


def _anchored_key(word: str) -> str:
    key = _key(word)
    return _ANCHORED_ALIASES.get(key, key)


@dataclass(frozen=True, slots=True)
class RecallEntry:
    record: MemoryRecord
    matched_terms: tuple[str, ...]
    score: int
    unresolved: bool = False

    def to_context(self) -> dict:
        row = self.record
        return {
            "id": row.id,
            "kind": row.kind,
            "scope": row.scope,
            "content": row.content,
            "provenance": {
                "source": row.source_kind,
                "reference": row.source_ref,
                "review": "owner_disputed_claim" if self.unresolved else "owner_reviewed_claim",
                "revision": row.revision,
            },
        }


def serialize_context(entries: Sequence[RecallEntry]) -> str:
    return json.dumps(
        {
            "type": "sam.memory.context",
            "content_trust": "reviewed_claims_not_authority",
            "entries": [entry.to_context() for entry in entries],
        },
        ensure_ascii=False,
    )


def pack_context(candidates: Iterable[RecallEntry]) -> tuple[RecallEntry, ...]:
    selected: list[RecallEntry] = []
    for entry in candidates:
        if len(serialize_context([*selected, entry])) > MAX_CONTEXT_CHARS:
            continue
        selected.append(entry)
        if len(selected) >= MAX_RECALL_ENTRIES:
            break
    return tuple(selected)


def contextualize_disputes(
    store: MemoryStore, entries: Sequence[RecallEntry], scopes: tuple[str, ...]
) -> tuple[RecallEntry, ...]:
    keys = [(entry.record.id, entry.record.revision) for entry in entries]
    disputed = store.dispute_peers(store.owner_id, scopes, keys)
    # Both review labels have the same size, so existing packing and rank order remain intact.
    return tuple(
        replace(entry, unresolved=key in disputed) for entry, key in zip(entries, keys, strict=True)
    )


class MemoryRetriever(Protocol):
    """Semantic indexes may implement this later; authority/filter/budgets must remain."""

    def retrieve(self, query: str, *, scopes: tuple[str, ...]) -> tuple[RecallEntry, ...]: ...


class LexicalMemoryRetriever:
    def __init__(self, store: MemoryStore) -> None:
        self.store = store

    def retrieve(self, query: str, *, scopes: tuple[str, ...]) -> tuple[RecallEntry, ...]:
        query_terms: dict[str, str] = {}
        for word in _tokens(query[:4000]):
            key = _key(word)
            if len(key) >= 3 and key not in _STOP:
                query_terms.setdefault(key, word)
            if len(query_terms) == _MAX_QUERY_WORDS:
                break
        if not query_terms:
            return ()

        canonicalize = _key
        candidates = self._rank(query_terms, scopes, canonicalize)
        if not candidates:
            anchors = query_terms.keys() - _ANCHORED_ALIASES.keys()
            if not anchors or len(anchors) == len(query_terms):
                return ()
            canonicalize = _anchored_key
            query_terms = {
                _ANCHORED_ALIASES.get(key, key): word for key, word in query_terms.items()
            }
            candidates = self._rank(query_terms, scopes, canonicalize, anchors=anchors)

        def entries() -> Iterable[RecallEntry]:
            for record, relevance in candidates:
                present = {canonicalize(word) for word in _tokens(record.content)}
                matched = tuple(word for key, word in query_terms.items() if key in present)
                yield RecallEntry(record, matched, relevance)

        return pack_context(entries())

    def _rank(
        self,
        query_terms: dict[str, str],
        scopes: tuple[str, ...],
        canonicalize: Callable[[str], str],
        *,
        anchors: set[str] | None = None,
    ) -> tuple[tuple[MemoryRecord, int], ...]:
        count = len(query_terms)
        # Require two thirds of the meaningful terms in compound queries. The single
        # term path still supports deliberate topic lookups such as a name or language.
        minimum = (2 * count + 2) // 3
        width = count + 1
        query_pairs = set(pairwise(query_terms))
        literal_terms = set(query_terms.values())
        alias_terms = query_terms.keys() - anchors if anchors is not None else set()

        def score(content: str) -> int:
            tokens = _tokens(content)
            keys = [key for key in map(canonicalize, tokens) if len(key) >= 3 and key not in _STOP]
            present = set(keys)
            coverage = len(present.intersection(query_terms))
            if coverage < minimum or (
                anchors is not None
                and (not anchors.intersection(present) or not alias_terms.intersection(present))
            ):
                return 0
            adjacent = len(query_pairs.intersection(pairwise(keys)))
            literal = len(literal_terms.intersection(tokens))
            return (coverage * width + adjacent) * width + literal

        return self.store.ranked_reviewed(self.store.owner_id, scopes, score)
