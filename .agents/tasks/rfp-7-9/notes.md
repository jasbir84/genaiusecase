## Tasks 7.1 to 7.4 (ingestion)
- Baseline: all pre-existing DB tests (165) passed on a real PostgreSQL 18 + pgvector 1.0.0 cluster (vector(768), HNSW, GIN, migrations 0001-0007). No pre-existing failure. `test_property_24` once failed on a hypothesis 200 ms deadline (first-call timing flake under DB load), passed on rerun; not changed.
- Departures from design.md: ingestion is synchronous in the API request (design says worker); originals are not stored in Cloud Storage; tokens are whitespace words.
- Access scope is still undefined (Req 6.6); decision 11 of the plan applies in task 8.
- Admin-only KB routes: POST/GET /kb/documents, GET/PUT/DELETE /kb/documents/{id}, PATCH /kb/documents/{id}/status. Failed ingest returns 422 with `document_id` and `failure_reason`, the FAILED row is kept and listed. Unsupported format is 422 (stored as FAILED), not 415.
- Repository method `list` renamed `list_all` (a method named `list` breaks `list[...]` annotations in the same class).
- Passages have no order column, so `passages_for` in Postgres is ordered by location, id.
- PPTX: no zip-bomb protection (same as RFP upload); a slide without a title gets the heading `Slide N`; speaker notes are not ingested. Markdown paragraphs are joined onto one line.
- No migration needed.

## Tasks 8.1 to 8.3 and checkpoint 9 (retrieval)
- Full suite on a temporary PostgreSQL 18 + pgvector 1.0.0 cluster (port 54329): 227 passed, 0 skipped. Without a database: 211 passed, 16 skipped (all database tests, they need `TEST_DATABASE_URL`). `\d passages` shows `passages_embedding_hnsw` and `passages_tsv_gin`. Cluster stopped and deleted.
- Access scope (Req 6.6) is still undefined in requirements/design. `can_access_document(user)` returns True for any user; every authenticated user reads every ACTIVE document. Needs a product decision.
- Score is RRF normalized to [0,1] (design gives no scale); `RELEVANCE_THRESHOLD` default 0.0 means nothing is dropped by default. Vector search ranks every passage, so any non-blank query returns up to 10 results unless the threshold is raised.
- No `requirement_id` route; task 10 calls the retriever with `requirement.text`.
- Postgres vector query sets `hnsw.iterative_scan = relaxed_order` (inside a savepoint, ignored on pgvector < 0.8). Candidate lists are 50 per search before access filtering.
- Retrieval is not audited.
