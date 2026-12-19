# Task 15.1 integration tests: DB-backed end-to-end suite (commit 9f019d3)

The commit adds `backend/tests/integration/test_end_to_end_db.py` and `support.py`, plus recorded fixtures. The tests run the real FastAPI app, services and job handlers against PostgreSQL with pgvector. A local-disk object store, recorded LLM and Document AI fixtures, a fake embedding provider and a fake PDF converter replace all Google Cloud calls. The commit message records 345 passed and 2 skipped on the full suite. The new file alone had 16 passed and 1 skipped. I did not re-run anything.

Watch for: the recorded fixtures are hand-written, so they cannot detect drift in the real services (confirmed, documented in gaps.md). Real LibreOffice conversion is untested here (confirmed, skipped).

**Verdict**: APPROVED

## High-level view

All four named flows and every named example and edge case has at least one test. The module skips as a whole unless TEST_DATABASE_URL is set. The LibreOffice export path runs through a fake converter, and one real-converter test skips with a clear reason when `soffice` is missing. The 15.1 checkbox is ticked and parent 15 stays open, which is correct because 15.2 and 15.3 are optional and 16 is pending. No secrets, project id or Google endpoints appear in the added lines.

<details>
<summary>Issues (3)</summary>

1. **Serial-only runs** (confirmed) — the E2E setup deletes all `knowledge_documents` rows, so parallel runs against one database give false failures. Run serially, or give each suite its own schema later.
2. **Hand-written fixtures** (confirmed) — Document AI and Vertex fixtures are not real recordings. Refresh them from real responses when practical.
3. **Real LibreOffice path unexercised** (confirmed) — the real-converter test skipped in the recorded run. Run it once on a machine with `soffice`.

None of these block approval.

</details>

<details>
<summary>Details</summary>

## Coverage against the task text

Upload to parse and extraction is covered by `test_upload_to_parse_and_extraction` and the extraction resume test. Ingestion to retrieval is covered by `test_ingestion_to_retrieval_and_ingestion_rules`. Generation to approval is covered by `test_generation_to_approval_with_citations` and the batch test. Assembly to DOCX and PDF is covered by `test_assembly_to_docx_and_pdf_export`.

The examples and edge cases map as follows: authentication to `test_authentication_examples`, OCR to `test_pdf_upload_applies_ocr_to_pages_without_text`, empty retrieval and no supporting passages to their own tests, LLM failure and retry to the draft test and the extraction outage and resume test, and blocked export to `test_export_with_pending_requirements_is_blocked_until_confirmed`. The embedding outage and executive-summary failure tests are additions.

## Test isolation

The fake embedder ranks by hash, so the empty-retrieval tests use a 0.9 threshold and disjoint vocabulary. That works but ties the tests to the fake's behavior (likely fragile if the fake changes).

## Secrets

A grep of the added lines found no credentials, project id or Google endpoints. The one "password" hit is a comment on an encrypted-PDF fixture.

</details>

<details>
<summary>File map</summary>

- tests/integration/test_end_to_end_db.py: 16 DB-backed tests and 1 conditional LibreOffice test
- tests/integration/support.py: local object store, fake providers, fixture loader
- tests/integration/fixtures/*: recorded LLM and Document AI payloads, knowledge base samples
- tasks.md: 15.1 ticked
- .agents/tasks/rfp-15-16/gaps.md: gaps recorded

Full diff: `git show 9f019d3`

</details>
