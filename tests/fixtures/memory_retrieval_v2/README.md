# Memory revision evaluation

Run `python -m scripts.evaluate_memory_retrieval --version 2 --summary` with the existing Python environment. The evaluator uses disposable SQLite and synthetic claims. The v1 development and held-out files remain the regression baseline.

The version 2 development (four queries) and separate held-out (five queries) split both returned all labeled relevant claims at six results and recorded zero irrelevant inclusions. MRR was 1.000 in each split. Maximum serialized context was 599 and 621 characters respectively, within 4,800. Supersession removed the archived claim from retrieval, repeated corrections kept the current revision, deletion did not restore the predecessor, and a separate workspace claim remained eligible in scope. Two independently reviewed claims remained eligible before the owner explicitly selected a replacement.

These fixtures exercise explicit revision behavior. They do not establish semantic contradiction detection. The unchanged v1 held-out split returned recall@6 and MRR of 0.917 with two irrelevant inclusions.
