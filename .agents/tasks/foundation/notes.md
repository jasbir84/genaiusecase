# Foundation notes

## Gaps and conflicts in the spec (requirements.md and design.md unchanged)
- design.md names `LLMProvider` and `EmbeddingProvider` but gives no signatures. Implemented in `backend/app/infrastructure/providers/base.py`: `LLMProvider.generate(prompt, *, system, temperature, max_output_tokens, response_schema) -> LLMResponse(text, model_id)` and `EmbeddingProvider.embed(texts, task="document"|"query") -> list[list[float]]`, plus `model_id` (and `dimensions`). Later tasks should use these.
- `sections.order` in design.md is a reserved SQL word; the column is `sort_order`.
- design.md says "Passages inherit access scope from their document" but defines no access-scope column on `knowledge_documents`. None added. Needs a decision before Req 6.6 / Property 12.
- design.md lists the document statuses `ACTIVE`, `EXPIRED`, `DEPRECATED` and also `FAILED` (5.4). The `document_status` enum has all four.
- `jobs` has extra `project_id` and `created_at` columns (ER diagram shows PROJECT runs JOB). Task 1.7 may add a resume cursor.
- Embedding column is `vector(768)` (text-embedding-005). Changing the model dimension needs a new migration.
- Cloud SQL users created through the API join `cloudsqlsuperuser`, which would bypass the audit_log grants. Terraform therefore creates only `rfp_migrator`; migration 0004 creates `rfp_app` as a plain LOGIN role and the migration job sets its password from Secret Manager (`APP_DB_PASSWORD`).
- Cloud Run worker uses `SERVICE_MODULE=app.worker:app`, which task 1.7 must provide.
- Cloud Tasks calls to the worker are authenticated by OIDC with the `rfp-tasks` service account (created, granted `run.invoker`); task 1.7 must set that on task creation.

## Environment
- Python 3.12 is not installed system-wide; `uv` provides it (`backend/.python-version`).
- No local PostgreSQL has pgvector (Homebrew postgresql@18 only). Migrations 0001-0004 were applied to a temporary PostgreSQL 18 cluster with `vector(768)` replaced by `real[]` and the HNSW index and `CREATE EXTENSION vector` removed: all tables, enums, GIN/B-tree indexes, grants and audit triggers applied without error, and DELETE on audit_log was rejected. The HNSW index and pgvector type were NOT run against a real server. `tests/integration/test_schema_db.py` covers that when `TEST_DATABASE_URL` is set.
- Docker was not used, so `backend/Dockerfile` and `cloudbuild.yaml` are unbuilt and unrun. No Google Cloud API was called and nothing was deployed.

## Verification (task 1.1 and 1.2)
- `uv run --project backend pytest backend`: 56 passed, 1 skipped (database test, no pgvector).
- `terraform init -backend=false && terraform fmt && terraform validate` in `infra/terraform`: configuration is valid.
- Not committed: `/Users/jasb5857/genaiusecase` is not its own git repository. `git rev-parse --show-toplevel` returns the home directory `/Users/jasb5857`, so committing there would mix this work into an unrelated repository. Left uncommitted for the caller to decide.
## Tasks 1.3 to 1.6 (Access_Control, audit)
- design.md does not say how the audit log is filtered by project, and `audit_log` has no project column. `AuditService.record(..., project_id=)` stores it in `details.project_id`; the query matches that key. Date range bounds are inclusive.
- design.md does not say what "defined member list" means in storage. Implemented as: a project with no rows in `project_members` is open to every authenticated user; with rows, only members and ADMIN. Consequence: removing the last member re-opens a project. Needs a product decision if that is not wanted.
- Status codes: missing or invalid token gives 401; a valid token with no row in `users` gives 403 and an `ACCESS_DENIED` entry (actor null).
- Real OIDC verifier (`GoogleOIDCTokenVerifier`, google-auth, `gcp` extra) is untested: no identity provider exists. It refuses to build while `OIDC_ISSUER`/`OIDC_AUDIENCE` are placeholders. Tests use `FakeTokenVerifier`.
- Denied-action audit writes happen in the same request as the 403; if the audit insert fails the request errors with 500 rather than silently skipping the record.
- Wiring: collaborators live on `app.state` (lazy Postgres defaults in `create_app`); tests replace them. Each repository call opens its own psycopg connection (no pool yet).
- Verification: `uv run pytest -q` in backend: 66 passed, 2 skipped (database tests need TEST_DATABASE_URL with pgvector). Properties 24 and 25 run 100 examples (conftest profile). Separately, `PostgresAuditRepository` insert and every filter were exercised as role `rfp_app` on a temporary PostgreSQL 18 cluster (migrations 0001, 0002, 0004 applied with vector columns replaced by real[]): all assertions passed and DELETE was refused with permission denied. Not committed (same reason as above: no repo of its own).
## Tasks 1.7 and 1.8 (jobs)
- Migration `0005_job_resume.sql` adds `payload`, `next_item` (resume cursor = items committed), `failed_item`, `updated_at` to `jobs`. design.md has no payload or cursor fields; this is the gap the earlier note anticipated.
- Resume: `POST /jobs/{id}/resume` (FAILED only, else 409) re-queues and re-enqueues; the run starts at `next_item`. `GET /jobs/{id}` returns status, progress, total, error, failed_item. Visibility: creator, ADMIN, or anyone if the job's project has no member list. Design has no job permission rule; this follows 12.5.
- Cursor advances after each item's handler returns. A crash between a handler's write and the cursor update repeats that one item, so handlers must be idempotent. Exactly-once holds for handlers that return normally or raise.
- Worker `POST /tasks/run` accepts only an OIDC token whose email equals `TASKS_SERVICE_ACCOUNT_EMAIL` (new setting, placeholder; audience is `WORKER_URL`). A failed job returns HTTP 200 so Cloud Tasks does not auto-retry; the user resumes. Duplicate deliveries are no-ops (conditional UPDATE claim).
- `app.worker:app` exists now. No job handlers are registered yet; tasks that add job types (parse, ingest, batch generation) register them in `_build_job_service` / `create_app`.
- `CloudTasksJobQueue` (extra `gcp`, `google-cloud-tasks` added to pyproject, uv.lock regenerated) is untested: no Google Cloud API was called.
- Verification: `uv run pytest -q` in backend: 71 passed, 3 skipped (database tests). Property 26 runs 100 examples. `PostgresJobRepository` fail/resume test run against a temporary PostgreSQL 18 cluster (migrations 0001-0005, `vector(768)` replaced by `real[]`, vector extension omitted): passed. Not run against pgvector. Not committed (not its own git repo, see above).
## Tasks 1.7 and 1.8, review-c fixes
- `JobService.run` now wraps everything after the claim (handler lookup, process_item, commit_item, finish): any error records FAILED at the cursor. Unknown job type no longer strands a job in RUNNING.
- Abandoned RUNNING jobs: a RUNNING job whose `updated_at` is older than `stale_after` (default 30 min, must exceed the Cloud Tasks dispatch deadline and Cloud Run request timeout; limit documented in `jobs.py`) is reclaimed by a Cloud Tasks retry (`claim`) and accepted by `resume` (`requeue`). Both repositories take a `stale_before` argument. Behaviour change: resume's 409 message now says "FAILED or abandoned RUNNING".
- Enqueue failure: `submit` and `resume` mark the job FAILED (failed_item 0 / cursor) and re-raise, so resume can retry.
- Issue 4 (crash between handler write and commit_item): still at-least-once for that one item; handlers must be idempotent. New test shows a failing `commit_item` repeats only that item on resume. Each task that registers a handler must add its own idempotency test.
- New tests: commit_item failure, unknown job type, stale RUNNING reclaim and resume, 4-thread double run, enqueue failure in submit and resume, `CloudTasksJobQueue` with a fake `google.cloud.tasks_v2` (no real API). Postgres: concurrent claim by 5 threads yields one winner, stale threshold behaviour.
- Verification: `uv run pytest -q` in backend: 77 passed, 3 skipped (database tests need TEST_DATABASE_URL). Property 26 still 100 examples. `tests/integration/test_jobs_db.py` (2 tests, incl. new claim test) passed on a temporary PostgreSQL 18 cluster (migrations 0001-0005, `vector(768)` replaced by `real[]`, vector extension and HNSW omitted); not run against pgvector. Not committed: the enclosing git repo is /Users/jasb5857 (home), as in earlier loops.
