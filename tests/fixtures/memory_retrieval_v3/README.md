# S32 hybrid Memory evaluation

Use `python -m scripts.evaluate_memory_retrieval --version 3 --summary` for the lexical baseline and add `--strategy hybrid` for the same queries and labels with vector ranking. Both commands use disposable SQLite. Version 3 has five development queries and seven separately authored held-out queries. The frozen v1 and v2 files remain separate.

| Split | Strategy | Recall@6 | MRR | Irrelevant inclusions | Maximum serialized characters |
| --- | --- | ---: | ---: | ---: | ---: |
| Development | Lexical | 0.250 | 0.250 | 0 | 350 |
| Development | Hybrid | 1.000 | 1.000 | 0 | 361 |
| Held out | Lexical | 0.167 | 0.167 | 0 | 624 |
| Held out | Hybrid | 1.000 | 1.000 | 2 | 3,750 |

The fixture supplies hand-authored vectors for absent whole-term matches, cross-language references, and ambiguous or irrelevant neighbors. Hybrid ranks recovered more labeled claims and included two irrelevant held-out claims. Both strategies omitted context for the held-out negative query. This compares ranking against synthetic mathematical inputs. Human relevance and actual multilingual embedding behavior require a separately authorized model evaluation.

The optional strategy uses a snapshot scoped to one Memory owner and at most two scopes, a pinned embedding model identity and version, and current record revisions. Snapshot creation reads at most 64 deduplicated reviewed claims and fails if that would omit eligible records. The in-memory entries keep IDs, revisions and normalized vectors. A five-minute snapshot lifetime and revision checks are independent of the clock used for record updates. A changed, unavailable, or malformed snapshot falls back to the current lexical result. Hybrid recall keeps the original six-entry and 4,800-character limits. Reviewed quotation and independently conflicting claims retain their existing data status. The strategy does not treat similar claims as owner-approved corrections.
