# Final report: RFP Analysis and Proposal Automation Platform

## What was built
- Backend (FastAPI, Python 3.12, PostgreSQL + pgvector): projects and roles, RFP upload and parsing (DOCX, PDF through Document AI), requirement extraction, knowledge base ingestion (PDF, DOCX, PPTX, XLSX, Markdown), hybrid retrieval (vector plus full-text, rank fusion), cited draft generation, review and approval, proposal assembly with DOCX and PDF export, audit log, `GET /projects`, `GET /users`, env-driven CORS.
- Frontend (React, Vite, TypeScript): project list, RFP files, requirements and compliance matrix, drafts, review, proposal export, audit screens.
- Infrastructure as code (Terraform) for Cloud Run, Cloud SQL (private IP), CMEK buckets, KMS, Cloud Tasks, Secret Manager, Artifact Registry; `cloudbuild.yaml`. Nothing was applied or deployed.
- Tests: backend unit, property and database integration tests; end-to-end integration tests; Vitest; Playwright; Locust smoke.

## Final checkpoint results (this run)
| Check | Result |
|---|---|
| Backend suite, temporary PostgreSQL 18 + pgvector, `TEST_DATABASE_URL` | 345 passed, 2 skipped (both need LibreOffice, not installed) |
| Frontend `npm ci`, `npm run build` | build succeeded |
| Frontend Vitest | 59 passed |
| Playwright (2 flows) | 2 passed on a fresh database. The first run of the day failed the main journey once (34 s, cause not captured); two later runs, one on a fresh cluster, passed 2/2. Treat as a possible flake |
| Secret scan, working tree and all git history | project id: 0 matches in tracked files and history; AWS, Google API, private key, GitHub token and `client_secret` patterns: 0 matches; no tracked `.env`, tfvars, node_modules, reports or key files |
| Temporary clusters | all deleted (including one left over from an earlier step) |

The real project id exists only in the git-ignored local `infra/terraform/terraform.tfvars`. It is not tracked and not in history.

## How to run everything
See `README.md`, section "Run everything locally": backend tests, database cluster, frontend, Playwright, Locust smoke, secret scan.

## Measured numbers (`perf-results.md`; local, fake providers, smoke level)
| Target | Requirement | Measured | Limit |
|---|---|---|---|
| Parse of generated 100-page DOCX | 14.1 | 1.94 s | 180 s |
| Retrieval, 25 users | 14.2, 14.6 | 1105 requests, 0 failures, p95 37 ms | 3 s |
| One draft, 25 users | 14.3, 14.6 | 291 requests, 0 failures, p95 84 ms | 30 s |
Whole run: 1712 requests, 0 failures, about 28.7 requests/s. These numbers exclude real Vertex AI latency.

## Unverified items
- Real Google Cloud: Vertex AI, Document AI, Cloud Run, Cloud SQL, IAP, Cloud Tasks, KMS were never called. Vertex and Document AI fixtures were written by hand and cannot detect drift.
- Terraform was never planned or applied; Cloud Build never ran.
- PDF export with real LibreOffice (tests skipped).
- Real 30 s draft budget with a real LLM; PDF/OCR of scanned 100-page documents; retrieval on a production-size corpus.
- Playwright was run on Chromium only.

## Gaps and conflicts (`gaps.md`)
- No local mode for the real app: no dev token verifier, no local object store, no in-process job queue, no admin bootstrap. Tests and e2e use fakes.
- `GET /projects/{id}/files` does not return `parse_job_id`, so the project page does not refresh after upload until reload.
- Audit filters take actor and project UUIDs; pickers are not built.
- PDF export untested with real LibreOffice; Document AI page limit; knowledge base ingestion is synchronous; original knowledge base files are not stored.
- Integration test files must run serially (the end-to-end setup clears `knowledge_documents`).
- The Locust draft limit check fails a run that produced no draft request (very short runs).
- Stale entry about the matrix `draft_id` removed from `gaps.md` (it was implemented).

## Open questions
1. Requirement 6.6 (document access scope) remains an open product decision. Nothing was invented.
2. `GET /users` shows every user's display name to every signed-in role. Keep, or restrict to Administrators?
3. Should a local dev mode (dev verifier, filesystem store, in-process queue, admin seed) be built?
4. Which identity setup (IAP or Identity Platform) and which real project values go into `terraform.tfvars` before a first plan?
