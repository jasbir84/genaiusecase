# Context digest for tasks 10-13 (response generation, review, matrix/proposal, quality)

Sources: spec (requirements, design, tasks), foundation notes, rfp-3-6 and rfp-7-9 gaps, README, code survey.
No real GCP project id is recorded here. Config uses `REPLACE_WITH_...` placeholders.

## Repo state
- `git status --short`: only untracked files, all under `.agents/tasks/` (`rfp-3-6/review3-5.{json,md}`, `rfp-7-9/`). No modified tracked files.
- `git log --oneline -5` (branch `main`, in sync with `origin/main`):
  - 02696f9 fix: log hnsw.iterative_scan failure, test denying access in Property 12
  - 867e58a feat: knowledge retrieval and checkpoint (tasks 8.1-8.3, 9)
  - 62f7c6f feat: knowledge base ingestion (tasks 7.1-7.4)
  - 5e72cac chore: tick checkpoint task 6 (RFP analysis)
  - 0f13012 feat: requirement extraction, management and RFP summary (tasks 5.1-5.8)
- **LibreOffice: NOT installed.** `soffice` and `libreoffice` are not on PATH, and nothing office-related is in /Applications. Task 12.8 (PDF export through headless LibreOffice) can only be tested with a fake converter unless it is installed (`brew install --cask libreoffice`, needs user approval). Put the converter behind an interface and test with a fake.

## Test commands
- All tests, offline (fake providers): `uv run --project backend pytest backend` from repo root (or `uv run pytest -q` in `backend/`). Python 3.12 comes from uv. System python is 3.15, do not use it.
- DB tests (`backend/tests/integration/*_db.py`) skip unless `TEST_DATABASE_URL` is set (PostgreSQL 16+ with pgvector). Last full run with pgvector: 227 passed, 0 skipped.
- Property tests use hypothesis, profile in `backend/tests/conftest.py` (max_examples=100). Each property test names its design Property number and requirements.
- Unit tests live in `backend/tests/unit/test_*.py`, one file per area.

## Temporary pgvector cluster (README)
```sh
B=/opt/homebrew/opt/postgresql@18/bin; PORT=54329; D=$(mktemp -d)
trap '$B/pg_ctl -D "$D/data" stop -m fast >/dev/null 2>&1; rm -rf "$D"' EXIT
$B/initdb -D "$D/data" -U postgres --auth=trust >/dev/null
$B/pg_ctl -D "$D/data" -o "-p $PORT -k $D -c listen_addresses=localhost" -l "$D/log" -w start
$B/createdb -h localhost -p $PORT -U postgres rfp_test
TEST_DATABASE_URL=postgresql://postgres@localhost:$PORT/rfp_test uv run --project backend pytest backend
```
Needs Homebrew `postgresql@18` and `pgvector`. Cluster and temp dir are removed on exit.

## Conventions
- Layers: `backend/app/api` (routes only), `services` (one module per component, Protocol-based repositories), `infrastructure` (Postgres repos in `repositories.py`, providers, object store, job queue). Migrations are ordered SQL in `backend/migrations` (latest `0007_extraction.sql`; next is `0008`).
- Services depend on Protocols; tests use in-memory repos plus `FakeLLMProvider` / `FakeEmbeddingProvider`. Postgres repo tests go in `tests/integration/test_*_db.py`, guarded by `TEST_DATABASE_URL`.
- Wiring: collaborators on `app.state`, lazy Postgres defaults in `create_app`; `app.worker:app` is the worker. Job handlers are registered in `services/job_wiring.py::build_job_service` and in `create_app`.
- Audit is written after the change is saved (an audit failure leaves a saved change and a 500). Denied actions: 403 plus `ACCESS_DENIED` entry. Audit action names are upper-snake strings (e.g. `REQUIREMENT_EDITED`).
- Column is `sort_order` (not `order`). Embedding is `vector(768)`.
- Commit messages: conventional (`feat:`, `fix:`, `chore:`). Never commit the GCP project id or secrets.
- Mark finished tasks `[x]` in `.kiro/specs/rfp-analysis-proposal-platform/tasks.md`. Optional `*` tasks are the property tests; the user has had them written so far.

## Existing modules to reuse
- **Access_Control** `services/access_control.py`: `Role` (CONSULTANT, REVIEWER, ADMIN), `Action` enum with `GENERATE_DRAFT, EDIT_DRAFT, COMMENT_DRAFT, APPROVE_DRAFT, REJECT_DRAFT, MANAGE_TEMPLATES, VIEW_QUALITY_REPORT, VIEW_AUDIT_LOG`, the `PERMISSIONS` table, `is_permitted(role, action)`, `can_access_project(user, member_ids)`, `can_access_document(user)`, `User`. Route guards live in `api/deps.py` (`require_role`, project-member check). Approve/reject = REVIEWER and ADMIN only; templates and quality report = ADMIN only. Property 17 covers 12.4.
- **AuditService** `services/audit.py`: `record(actor, action, target, details, project_id=)` (project_id is stored in `details.project_id`), `query(AuditFilter, limit, offset)`. App role has INSERT/SELECT only on `audit_log`. Generation entries (13.2) need Requirement ID, Passage IDs, model id in `details`.
- **Resumable job queue** `services/jobs.py`: `JobService.submit(type, payload, created_by=, project_id=)`, `get`, `resume`, `run`; handler Protocol `total(payload) -> int` and `process_item(index, payload)`. Cursor `next_item` advances after each item, so handlers must be idempotent (crash between write and cursor repeats one item). Each new handler needs its own idempotency test. Register batch generation as a job type (e.g. `generate_batch`) in `job_wiring.py` and `create_app`. Existing patterns: `parse_job.py`, `extract_job.py`. Failed job returns 200 to Cloud Tasks and the user calls `POST /jobs/{id}/resume`. `InMemoryJobRepository` is available for tests.
- **Retriever** `services/retriever.py`: `Retriever.retrieve(query, user, RetrievalFilters, k=10) -> RetrievalResult` of `ScoredPassage` (document name, category, location, score in [0,1]); `build_retriever(settings)`. Falls back to full-text when embeddings fail (result carries a notice). Statuses other than ACTIVE are excluded. Use the Requirement text as the query.
- **Requirement management** `services/requirements.py`: `Requirement` (has `mandatory`, `assignee_id`, `compliance_status`, `needs_review`, `user_edited`), `RequirementRepository`, `RequirementService`, `RequirementDetail`. `api/requirements.py` has routes. Assignee column exists but there is no assign endpoint or assignee filter yet (task 11.1 adds them). `compliance_status` is on `requirements`.
- **Providers** `infrastructure/providers/base.py`: `LLMProvider.generate(prompt, *, system, temperature, max_output_tokens, response_schema) -> LLMResponse(text, model_id)`; `EmbeddingProvider.embed(texts, task="document"|"query") -> list[list[float]]`, `model_id`, `dimensions`. `fakes.py`: `FakeLLMProvider(responder=callable, model_id)` records `calls` (use to assert "no LLM call" in 7.3), `FakeEmbeddingProvider(dimensions=768)` is deterministic (usable for answer-similarity cosine in 15.4). `retry.py`: retry with backoff for rate-limit/timeout errors (max attempts 3, `PROVIDER_MAX_ATTEMPTS`). Provider errors are `ProviderError` subclasses (see `translate_error` in `vertex.py`).
- **Vertex AI adapters** `providers/vertex.py` (`VertexLLMProvider`, `VertexEmbeddingProvider`), built through `build_llm_provider(settings)` / `build_embedding_provider(settings)` in `providers/__init__.py`; used only when `LLM_PROVIDER=vertex` / `EMBEDDING_PROVIDER=vertex`. They refuse placeholder project/region. Never run against real Vertex in tests.
- **DB schema already present** (migration 0002): `draft_responses` (status, current_version_id deferred FK, confidence, suggested_compliance, unsupported_claims jsonb, needs_review, rating), `draft_versions` (text, author_id, model_id, edit_distance 0..1), `citations` (unique draft_id+passage_id), `comments`, `templates` (section_order, style_ref, standard_content), `proposal_drafts` (sections jsonb, pending_requirement_ids jsonb). Missing for optimistic locking (11.1): no `version`/`updated_at` column on `draft_responses`; needs a migration. `rfp_summary_items` and `summary.py` hold the RFP summary used for the executive summary.
- Libraries already declared: `python-docx`, `openpyxl`, `hypothesis`. Check `pyproject.toml` before adding any (no edit-distance library; implement Levenshtein normalised to [0,1] yourself or add one deliberately).

## Spec points for tasks 10-13 (from design.md)
- Generate: retrieve, prompt, LLM structured output `{answer, claims[{text, passage_ids}], suggested_compliance}`, validate, score, save. Drop passage_ids not retrieved; claims without valid ids go to `unsupported_claims` and are removed from the answer. No passages: skip LLM, fixed "no supporting knowledge found" draft, confidence LOW, suggestion NOT_ASSESSED.
- Confidence: HIGH if >=3 passages with score >= `HIGH_SCORE` and 0 unsupported; MEDIUM if >=1 passage >= `MEDIUM_SCORE` and <=1 unsupported; else LOW. Thresholds configurable. Note scores are RRF normalised to [0,1], so defaults need care (see gaps).
- Status machine: DRAFT -> IN_REVIEW -> APPROVED | REJECTED; editing APPROVED returns to DRAFT; editing REJECTED returns to DRAFT. FAILED draft keeps a retry action. Optimistic locking returns 409.
- REST paths: `POST /requirements/{id}/draft`, `POST /projects/{id}/drafts/batch`, `GET /citations/{id}`, `PATCH /drafts/{id}`, `POST /drafts/{id}/comments`, `POST /drafts/{id}/approve`, `GET /projects/{id}/matrix`, `GET /projects/{id}/matrix.xlsx`, `POST /projects/{id}/proposal`, `POST /proposals/{id}/export`, `POST /drafts/{id}/rating`, `GET /quality`, `POST /quality/evaluations`. Proposal export needs `confirm_pending=true` when pending Requirements exist. Executive summary uses the RFP summary and APPROVED drafts only.
- Proposal sections order: executive summary, understanding of customer need, proposed solution, responses to Requirements, compliance matrix (a template overrides). PDF = DOCX converted by headless LibreOffice.
- Evaluation run: retrieval hit rate (reference source passage in top 10) and answer similarity by embedding cosine.

## Known gaps affecting tasks 10-13
- **Access scope (Req 6.6, 12):** no access-scope column; `can_access_document(user)` is True for everyone, so the access half of Property 12 and generation-time filtering are only testable with an injected denying `access` callable. Needs a product decision; generation must pass the real user through `Retriever.retrieve` so that rule applies when it exists. Retriever calls `access(user)` once per query.
- **Retrieval score scale:** RRF score normalised to [0,1]; `RELEVANCE_THRESHOLD` default 0.0. `HIGH_SCORE` / `MEDIUM_SCORE` have no spec defaults; pick defaults against this scale and document them (product-visible choice, state the assumption).
- **Project membership:** a project with no member rows is open to all authenticated users; removing the last member re-opens it. Draft, matrix and proposal routes should follow the same check (12.5). Job visibility follows the same rule.
- **Job handlers at-least-once:** batch generation must be idempotent per Requirement (skip one that already has a draft), which matches Property 15.
- **Re-parse sets `requirements.section_id` to NULL** (FK SET NULL). Matrix and proposal must not rely on section links.
- **Edited vs generated summary:** edited summary items skip regeneration; the executive summary should use the edited value when present (the generated value may be stale).
- **Audit after save:** an audit failure leaves the change saved and the request 500s. Same pattern is acceptable for new code; keep consistent.
- **Ingestion is synchronous in the API request, and original KB files are not stored in Cloud Storage:** the citation "source document link" (8.2) has no file to link to. Return document id, name and effective date; flag this in the report.
- **Document AI page limit, zip-bomb checks, DOCX page numbers approximate:** do not affect 10-13.
- **`hnsw.iterative_scan` needs pgvector 0.8+:** older servers may return fewer candidates (warning logged).
- **No real Google Cloud call has ever been made** (Vertex AI, Cloud Tasks, Cloud Storage, Document AI untested live). Treat Vertex adapters as fake-tested only.
- **LibreOffice absent** (see above) affects 12.8 PDF export tests.
- **Optimistic locking:** `draft_responses` has no version column; needs migration 0008 (or reuse an `updated_at`). Mind that `draft_responses.rating` is a single value per draft (no per-user rating).
- **Template management:** `MANAGE_TEMPLATES` action exists (ADMIN), `templates` table exists, but no template routes exist. Task 12.5 needs an Administrator endpoint, not named in the REST table.
- **Foundation note:** the enclosing git root is now `/Users/jasb5857/genaiusecase` (own repo, remote `origin`); earlier "not its own repo" notes are obsolete. Do not push (caller integrates).
