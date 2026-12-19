# Playwright end-to-end flows for the main user journey (task 15.2)

Commit 8e486c0 adds a Playwright suite that drives the React app in a real browser against the real FastAPI backend. The backend runs on a throwaway PostgreSQL with pgvector, using the existing fake providers (recorded LLM, deterministic embeddings, disk object store, in-process queue, fake PDF converter). Identity comes from literal `X-Goog-IAP-JWT-Assertion` values mapped to seeded users by a fake token verifier. The recorded run (2 passed, vitest 59 passed) is honestly written up, including a product bug the test works around. Review is from the recorded results; the suites were not re-run.

Watch for: the main journey reloads the page in a retry loop until the file shows PARSED, because of a known product gap (`parse_job_id` is missing from the file list). The flow therefore does not prove the page updates itself after upload (confirmed, documented in e2e-results.md). Minor: the README heading is glued to the previous paragraph (confirmed).

**Verdict**: APPROVED

## High-level view

The flows cover each step in the task: create project, upload RFP, view requirements, generate and approve a draft with a second user, assemble, and export DOCX through the pending-requirements dialog. A second test covers the access-denied path.

The backend is started by Playwright itself with fakes only. The auth header values are plain strings that exist only in the test server, so no credential or Google Cloud call is involved.

Generated output (HTML report, test results, node_modules, generated RFP artifacts, browser cache) is ignored or lives outside the repo. The checkbox for 15.2 is ticked and nothing else in the task file changed.

<details>
<summary>Issues (2)</summary>

1. **Reload loop masks missing auto-refresh** — the journey reloads until PARSED because the file list lacks `parse_job_id` (confirmed). The product fix is tracked in e2e-results.md; once it lands, replace the reload loop with a plain wait so the test guards the behavior.
2. **README formatting** — "### Run the end-to-end flows" directly follows the Infrastructure paragraph with no blank line, which can break Markdown rendering. Add a blank line (confirmed, cosmetic).

</details>

<details>
<summary>Details</summary>

## Fake providers and local auth header

`backend/tests/e2e_server.py` reuses `tests/integration/support.E2E`, so the fakes are the same ones as the integration suite. It seeds the knowledge base from two fixtures and maps `e2e-consultant`, `e2e-reviewer` and `e2e-admin` to seeded users. The unknown-token test goes through the same verifier and shows "Access denied". The server is a test module, not a production entry point, and `TEST_DATABASE_URL` is required (a missing value fails fast with KeyError). The frontend config passes it through from the environment with an empty default.

## Hygiene checks

`playwright-report/`, `test-results/` and `blob-report/` were already in the root `.gitignore`. The commit adds `frontend/e2e/.generated/` and `frontend/playwright/.cache/`, and `frontend/.gitignore` covers `node_modules`. `git ls-files` shows no report, result or node_modules files tracked. Browsers install into `~/Library/Caches/ms-playwright`, outside the repo. A grep of the changed files for the project id prefix, API key patterns and private key markers found nothing. The only token-like strings are the literal test values. Ports 54339, 8765 and 5199 are local test ports. The lockfile gains only the Playwright packages.

## Journey fidelity

The journey asserts real outcomes: three extracted requirements by text, a citation from `kb_hosting`, status moving DRAFT, IN_REVIEW, APPROVED across two users, the "2 requirement(s) have no approved response" dialog, a download named `proposal.docx` with a zip header, and the success status. The `retries: 0` and `workers: 1` settings keep the shared-database flow deterministic.

</details>

<details>
<summary>File map</summary>

- `frontend/e2e/journey.e2e.ts`: the two flows
- `frontend/playwright.config.ts`: starts the backend and Vite dev server
- `backend/tests/e2e_server.py`: local backend with fakes and test auth tokens
- `frontend/package.json`, `package-lock.json`: `@playwright/test` and `test:e2e` script
- `.gitignore`: ignores generated artifacts and Playwright cache
- `README.md`: how to run the flows
- `.kiro/specs/.../tasks.md`: 15.2 ticked
- `.agents/tasks/rfp-15-16/e2e-results.md`: recorded results and finding

Full diff: `git show 8e486c0`

</details>
