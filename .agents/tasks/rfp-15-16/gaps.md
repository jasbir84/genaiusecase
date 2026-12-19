# Tasks 15 and 16: gaps found while preparing end-to-end flows
## Fixed in this step
- `GET /projects` (projects the caller may open: all for an Administrator, else projects with no member list or with the caller as member). The frontend project list now uses it instead of browser-stored recent projects.
- `GET /users` for any signed-in user returns `id` and `name`; Administrators also get `email` and `role`. The Requirements screen uses it to show assignee names and to suggest ids in the assignee fields. Product-visible: non-admins can see every user's display name. Confirm.
- `CORS_ALLOWED_ORIGINS` (comma separated, explicit origins only, `*` is refused). Empty by default, so no CORS headers (same-origin through the Vite proxy or IAP). Credentials are not shared cross-origin.
## Not fixed (larger)
- **No local mode for the real app.** Running the API outside tests needs: a token verifier (`OIDC_ISSUER` and `OIDC_AUDIENCE` set to a real IAP or OIDC setup; no dev verifier exists), `GcsObjectStore` (no local filesystem object store), `CloudTasksJobQueue` (no in-process queue; `FakeJobQueue` is test only), and a seeded `users` row (no admin bootstrap or user-management route). Task 15.1 can use the in-memory and fake implementations in tests. A manual local run needs a dev-only wiring, which is a design decision.
- **Matrix still has no `draft_id`** (frontend gaps-b): a requirement with a draft returns 409 on generate and the id must be typed in.
- **Audit filters still take actor and project UUIDs**; the `/users` and `/projects` lists could feed pickers. Not done.
- **Requirement 6.6 (document access scope)** stays an open product decision. Nothing invented.
- Earlier gaps (PDF export untested with real LibreOffice, Document AI page limit, synchronous KB ingestion, original KB files not stored) are unchanged.

## Task 15.1 (integration tests): gaps found
- The shared test database is also used by the older `*_db.py` tests. `E2E` deletes every `knowledge_documents` row at start, so the integration test files must not run in parallel against one database (a concurrent run gave false duplicate and citation failures). Run them serially.
- The fake embedding provider ranks passages by hash, so vector order is arbitrary. The empty-retrieval and no-supporting-passage tests therefore use a 0.9 relevance threshold and text with no shared words; a threshold of 0.0 returns something whenever the knowledge base is not empty.
- PDF export is still only run with a fake converter here. `test_real_libreoffice_pdf_conversion_of_an_assembled_proposal` runs only when `soffice` is installed (skipped now, LibreOffice is not installed).
- Document AI and Vertex are covered by recorded fixtures (`tests/integration/fixtures`) that were written by hand to match the prompt contracts. They are not recordings of real responses, so they do not detect drift in the real services.
- The ingestion route accepts a document in a request and returns 200 for a duplicate and 201 for a new one; a failed ingestion returns 422 and also stores a FAILED document. Both are tested as they are today.
- Task 15.1 used a local filesystem object store defined in the test support module only. The app still has no local store (see "No local mode" above).
