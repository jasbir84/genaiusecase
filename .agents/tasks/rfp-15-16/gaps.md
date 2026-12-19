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
