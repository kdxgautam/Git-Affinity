# M2: Tasks

Owners: P primary, S1 database, S2 providers, S3 documents/features. Pipeline,
retrieval, evaluation and the experiment are done by P after S1–S3.

- [x] 1. (P) Live provider probe: pricing, locations, batching, usage, truncation, token counting
- [x] 2. (P) Shared contracts: settings, schemas/embeddings.py, protocols, errors, redaction, deps, compose pgvector
- [x] 3. (S1) Migration 0002, models, `db/embedding_store.py`, integration tests [R3, R4, R5, R6, R8]
- [x] 4. (S2) `embeddings/` providers, formatting, token validation, retry, mocked tests [R1, R2, R7]
- [x] 5. (S3) `documents/` builders and chunker, `quality/features.py`, subset selector, unit tests [R10, R11, R13]
- [x] 6. (P) Budget ledger service, embedding pipeline, CLI `embed`, `features` [R7, R8, R9]
- [x] 7. (P) Retrieval + strategies, evaluation harness, query sets, labelling CLI [R6, R12]
- [x] 8. (P) Neon migration, subset experiment (both providers, v1 + v1-ki), provisional labels, metrics
- [x] 9. (P) Review, full gates, `docs/milestones/M2.md`, local commit (no push)
- [ ] 10. Human review of provisional discovery judgments (`eval label`)
- [x] 11. Full-catalogue embedding: Gemini profile-only, manifest prod-20261208, 1,297/1,297, $0.5174
