# Knowledge base ingestion (tasks 7.1-7.4)

Adds a synchronous Knowledge_Ingestor for PDF, DOCX, PPTX, XLSX and Markdown. It chunks text into Passages (at most 500 new words plus a 50-word overlap), embeds them in batches of 64, and skips duplicates by SHA-256. Failed documents are stored with a reason, and replace, delete and ACTIVE/EXPIRED/DEPRECATED status changes are exposed on administrator-only `/kb` routes. Properties 9 and 10 each run 100 examples, and tasks 7 and 7.1-7.4 are ticked.

Watch for: ingestion runs in the request instead of the worker, which departs from design.md (confirmed, and flagged in the plan and the commit message). "Tokens" are whitespace-separated words (confirmed). `FAILED` rows accumulate on retry (likely).

**Verdict**: APPROVED

## High-level view

The ingestor reuses the existing RFP parser for PDF, DOCX and XLSX through a thin `KnowledgeParser`, and adds PPTX and Markdown parsing. It builds sections with `build_outline` and chunks them per section. Parsing, chunking and embedding finish before any transaction opens, so a provider failure never leaves partial Passages.

Replace and delete are single database transactions, and the in-memory repository mimics the same atomic swap for the property tests. Duplicate detection relies on the existing partial unique index on `content_hash` for non-FAILED rows, and a lost race is turned into a duplicate result.

Every route is gated by `MANAGE_KNOWLEDGE_BASE` through the existing Access_Control and writes an audit entry through the existing AuditService. The commit message records 196 passed with 7 skipped without a database, and 211 passed with 0 skipped on a temporary pgvector cluster. It also records one flaky Hypothesis deadline in the existing `test_property_24`, which passed on rerun. I did not re-run the suites.

<details>
<summary>Issues (3)</summary>

1. **Synchronous ingestion departs from design.md** — Sections 2 and 3 of design.md put ingestion in the worker. A large file can run into request timeouts, and the request path then does the Document AI and embedding calls. Keep it as an accepted, recorded departure and confirm it appears in gaps.md (task 9 owns that file). Confidence: confirmed, non-blocking.
2. **Token approximation** — Chunk sizes count words, so real model tokens per Passage can exceed 500 or 550. Acceptable for the 768-dimension embedder; document it. Confidence: confirmed, non-blocking.
3. **FAILED rows accumulate** — Every failed ingest of the same file inserts a new FAILED row, because the unique hash index excludes FAILED. There is no cleanup other than manual delete. Confidence: likely, non-blocking.

</details>

<details>
<summary>Details</summary>

## Synchronous ingestion instead of a worker job

The plan chose request-time ingestion because replace and delete must be single transactions and Requirement 5.4 needs the failure reason returned to the administrator. The upload is capped at `MAX_UPLOAD_BYTES`. The job queue is not touched, so no idempotency handler is owed. The risk is request timeouts on scanned PDFs that need Document AI, which are bounded only by the upload cap. The Cloud Run request timeout should be at least as long as the worst case. Not tested: a large scanned PDF through `/kb/documents`.

## Duplicate handling and failed documents

Hash lookup happens before parsing, and a unique violation on insert falls back to returning the winner as a duplicate, so concurrent identical uploads yield one document (5.5). Failed ingests are stored as `FAILED` with a reason that is either the parser's safe message or only the exception type name, so no internals leak. Because the unique index ignores FAILED rows, retrying the same bad file adds a row each time (see Issues). A failed replace keeps the old version and records only `failure_reason`, and the next successful replace clears it.

## Tests

Unit tests cover chunk bounds and overlap (including a Hypothesis chunking property), batching of 64, task `document` for embeddings, category validation, oversize rejection, failure recording and retry, a wrong embedding dimension raising a configuration error, and every route's administrator gate with its audit entries. Property 9 and Property 10 carry the required `# Feature: rfp-analysis-proposal-platform, Property N: <title>` comments and `max_examples=100`. `test_knowledge_db.py` exercises the Postgres repository on real pgvector only when `TEST_DATABASE_URL` is set. Not tested: concurrent identical uploads against Postgres (the `HashConflict` path is covered only through the in-memory repository).

</details>

<details>
<summary>File map</summary>

- `backend/app/services/knowledge.py`: ingestor, chunker, domain types
- `backend/app/services/knowledge_parser.py`: PPTX and Markdown parsing, delegation to the RFP parser
- `backend/app/api/knowledge.py`: administrator-only `/kb` routes with audit
- `backend/app/infrastructure/repositories.py`: in-memory and Postgres knowledge repositories
- `backend/app/main.py`: router and lazy ingestor wiring
- `backend/app/services/rfp_parser.py`: `ParsedDocument.format` type widened
- `backend/pyproject.toml`, `backend/uv.lock`: python-pptx
- `backend/tests/unit/test_knowledge_ingestion.py`, `backend/tests/integration/test_knowledge_db.py`: tests including Properties 9 and 10
- `README.md`: commands and routes
- `.kiro/specs/rfp-analysis-proposal-platform/tasks.md`: tick 7 and 7.1-7.4 only

Full diff: `git diff 5e72cac 62f7c6f`

</details>
