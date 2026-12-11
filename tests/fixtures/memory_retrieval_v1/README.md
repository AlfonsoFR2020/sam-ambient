# Synthetic Memory retrieval evaluation v1

Use the checkout's prepared Python environment from the repository root. `python -m scripts.evaluate_memory_retrieval --summary` runs both splits. Omit `--summary` for per-query synthetic record labels, or use `--split development` during ranking work. The evaluator makes disposable SQLite stores and runs no service, model or device.

The 15 development and 15 held-out queries were fixed before the S30 change. Their records, queries and mutation scenarios are disjoint. Some alias families occur in both splits so the held-out test can exercise the same rule with new spellings and combinations. This is a small synthetic regression set designed by the implementation team. It does not estimate general multilingual relevance.

| Metric | Development baseline → S30C | Held-out baseline → S30C |
| --- | --- | --- |
| Macro recall @1 | 0.477 → 0.932 | 0.500 → 0.917 |
| Macro recall @3 | 0.523 → 0.977 | 0.500 → 0.917 |
| Macro recall @6 | 0.545 → 1.000 | 0.500 → 0.917 |
| Mean reciprocal rank | 0.545 → 1.000 | 0.500 → 0.917 |
| Irrelevant inclusions / all included records | 1/10 → 1/15 | 2/8 → 2/13 |
| Negative queries with any context | 0/4 → 0/4 | 1/3 → 1/3 |
| Average Memory context budget used | 9.13% → 11.52% | 3.68% → 6.07% |
| Maximum serialized characters | 4,646 → 4,646 | 580 → 580 |

The same evaluator ran before and after the S30C lexical change. Reports identify the line-ending-normalized corpus hash. Top-k recall and reciprocal rank average over relevant queries. Budget utilization treats a query with no supplied Memory as zero characters. Irrelevant counts include unrelated claims in positive and negative queries.

S30C adds an anchored alias pass only after the existing lexical ranker returns no eligible rows. It requires an independent unexpanded term and a match in a supported topic family. An unsupported paraphrase about a workshop laptop still misses. Shared words also confound a negative lookup after correction, because correcting one record does not revoke other reviewed claims. The suite preserves both cases so the aggregate improvement cannot hide these limits.

The evaluator enforces review, owner, scope, revision and serialized context boundaries separately from relevance scoring. The focused unit and integration checks also cover the 6,000-character conversation budget, retained-turn cuts and S28 attribution. Conversation history remains chronological after selection. Avoid topical pruning without evidence that short follow-ups and references to prior turns remain intact.
