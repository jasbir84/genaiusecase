# Task 15.2: Playwright end-to-end results

A real browser run was possible and passed (Chromium headless shell 161, installed into the user cache `~/Library/Caches/ms-playwright`, no system changes).

## Setup
- Playwright: `@playwright/test` dev dependency in `frontend/`. Config `frontend/playwright.config.ts`, flows `frontend/e2e/journey.e2e.ts`, script `npm run test:e2e`.
- Backend: `backend/tests/e2e_server.py` serves the real FastAPI app on a temporary PostgreSQL 18 + pgvector cluster (Homebrew, port 54339, deleted afterwards). Fakes: recorded LLM, deterministic embeddings, disk object store, in-process job queue (drained by a thread), fake PDF converter. No Google Cloud call, no credentials.
- Auth: the browser context sends `X-Goog-IAP-JWT-Assertion: e2e-consultant|e2e-reviewer`. The backend maps these literals to seeded users with a fake token verifier.
- Frontend: Vite dev server proxying `/api` to the backend.

## Command
```
TEST_DATABASE_URL=postgresql://postgres@localhost:54339/rfp_e2e npx playwright test   # in frontend/
```

## Result: 2 passed (about 7 s)
1. Main journey: create project, upload DOCX RFP, wait for PARSED, view 3 extracted requirements, generate draft from the compliance matrix (citation from `kb_hosting`), submit, approve as a second user (reviewer), assemble proposal, DOCX export blocked by 2 pending requirements until "Export anyway", downloaded `proposal.docx` is a zip.
2. A token with no account sees "Access denied".

Also run: `npx vitest run` in `frontend/`, 59 passed (the e2e files do not match vitest's pattern).

## Finding (not fixed, product code untouched)
`GET /projects/{id}/files` never returns `parse_job_id` (the repository does not select it), so after an upload the project page shows PENDING and never polls or refreshes; the user must reload. The flow reloads until PARSED. A fix would be to return the active job id in the file list, or poll the file list while a file is PENDING or PARSING.
