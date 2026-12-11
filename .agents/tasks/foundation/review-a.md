# Foundation: project skeleton, schema, Terraform, and LLM/embedding providers (tasks 1.1, 1.2)

Adds the FastAPI skeleton with layered packages and settings, four SQL migrations covering every design table and enum (pgvector, HNSW, GIN, B-tree filter index, append-only `audit_log` for the app role), Terraform and a Cloud Build pipeline for the Google Cloud footprint, and the `LLMProvider`/`EmbeddingProvider` interfaces with deterministic fakes, Vertex AI adapters, and a 3-attempt exponential-backoff retry for rate-limit and timeout errors. Project ID, region and OIDC settings are placeholders and nothing was applied or deployed. Both tasks meet their task text. The remaining gaps are bootstrap and hardening items for later tasks, plus the fact that the pgvector/HNSW SQL never ran against a real server.

Watch for: (1) HNSW index and `vector(768)` were never executed against a real pgvector server; the DB test is skipped by default (confirmed, per notes.md). (2) First `terraform apply` cannot create the Cloud Run services because the `latest` image does not exist yet (likely). (3) `requirements.md` and `design.md` are untracked, so "unchanged" cannot be proven by diff (confirmed); their mtimes (Dec 10 21:06 and Dec 11 10:02) predate the first coder-written file (10:06:57), and design.md matches the code.

**Verdict**: APPROVED

## High-level view

The schema follows design.md table for table. Ambiguities (reserved word `order`, a fourth `FAILED` document status, no access-scope column) were resolved conservatively and recorded in notes.md. `audit_log` is protected twice: the app role gets only INSERT and SELECT, and triggers reject UPDATE, DELETE and TRUNCATE for every role. Terraform creates only the migration DB user, so the `rfp_app` role stays a plain login role and cannot inherit `cloudsqlsuperuser` rights that would bypass the grants.

The providers use Protocol interfaces with a single retry helper shared by both Vertex adapters. Only 429 and timeout-class errors are retried, other errors propagate at once, and the third failure propagates the last error. Placeholder config is refused at adapter construction rather than failing on the first call.

Infrastructure is private-IP Cloud SQL with CMEK, CMEK buckets with public access prevention, per-service service accounts, and secrets in Secret Manager. The remaining gaps concern first-apply ordering, the unauthenticated-by-design API ingress, and container hardening.

<details>
<summary>Issues (6)</summary>

1. **pgvector SQL unexecuted** (confirmed) — run `TEST_DATABASE_URL=... pytest` against a pgvector-enabled Postgres 16 before task 2 checkpoint; the HNSW index and `vector(768)` have never run.
2. **First-apply image bootstrap** (likely) — `cloud_run.tf` points services and the migrate job at `backend:latest`, which does not exist on a fresh Artifact Registry. Document a two-phase apply (registry first, push image, then the rest) or use a placeholder image.
3. **Unique hash index scope** (possible) — `knowledge_documents_active_hash_idx` is unique over all statuses except FAILED, so EXPIRED and DEPRECATED documents also block re-upload of identical content. It is not in design.md; confirm that is intended for Req 5.5 or restrict to `status = 'ACTIVE'`.
4. **No default privileges for rfp_app** (possible) — migration 0004 grants only on tables that exist then. Later migrations that add tables must repeat the grants, or add `ALTER DEFAULT PRIVILEGES`, or the app will get permission errors.
5. **Cloud SQL service identity ordering** (possible) — `google_project_service_identity.sql` has no `depends_on` on `google_project_service.enabled`, so it may race with enabling `sqladmin.googleapis.com` on a new project.
6. **Container runs as root** (confirmed) — `backend/Dockerfile` has no `USER` and ignores `uv.lock`. Add a non-root user and a locked install before deployment.

</details>

<details>
<summary>Details</summary>

## Append-only audit_log and the rfp_app role

Migration 0004 revokes everything on `audit_log` from `rfp_app`, grants SELECT and INSERT plus sequence usage, and adds row-level and statement-level triggers that raise on UPDATE, DELETE and TRUNCATE. The triggers apply to the owner too, which closes the gap that Cloud SQL API-created users are `cloudsqlsuperuser` members. The role is created by SQL and its password is set by the migration job from Secret Manager. The unit test checks the SQL text and the DB test (skipped without pgvector) checks the effective privileges, so the grants have only been executed on the temporary PostgreSQL 18 cluster described in notes.md.

Grants are an explicit table list. Any table added by a later migration is invisible to `rfp_app` until that migration grants it (Issues 4).

## Retrieval schema and what was not executed

`passages` has `vector(768)`, a generated `tsvector` column, an HNSW cosine index and a GIN index. The coder ran migrations on a PostgreSQL 18 cluster with the vector column replaced by `real[]` and the HNSW index and extension removed. The pgvector-specific statements are therefore unverified, though they are standard syntax. The 768 dimension is tied to `text-embedding-005` and `EMBEDDING_DIMENSIONS`; a mismatch is caught in the Vertex adapter's shape check, not at startup.

`knowledge_documents_active_hash_idx` enforces duplicate detection in the database (Req 5.5) but applies to every non-FAILED status, which is broader than design.md says (Issues 3).

## Retry and error translation in the Vertex adapters

`call_with_retry` sleeps `base * 2**n` between attempts with no jitter, which is acceptable for a single-worker use case but could cause synchronized retries when a batch job hits a quota. Error translation keys on HTTP code 429 for rate limits and on 408/504, `TimeoutError`, or known class names for timeouts. A 503 or `RESOURCE_EXHAUSTED` without a numeric 429 code is not retried; that matches the task text (rate-limit and timeout only). Tests cover retry success, exhaustion after three attempts, no retry for client errors, batching, wrong embedding dimension, and placeholder refusal. The `google-genai` calls themselves are exercised only through fake clients, never against Vertex.

## Infrastructure bootstrap and exposure

The Cloud Run services and migration job reference `backend:latest` in a registry that Terraform creates in the same apply, so a first apply fails until an image is pushed (Issues 2). The API service has `INGRESS_TRAFFIC_ALL` with no invoker binding, so nobody can call it until IAP or an equivalent is configured; the worker accepts only the Cloud Tasks service account. Generated DB passwords also live in Terraform state, which `secrets.tf` flags. `cloudbuild.yaml` runs tests, builds, pushes, runs the migration job with `--wait`.

The Dockerfile installs the project with `uv pip install` and no `USER` (Issues 6). The coder could not build it or the pipeline (no Docker); `terraform validate` passed.

## Delivery state

The workspace is inside the home-directory git repository, so nothing was committed. The work exists only as untracked files until the owner decides where to commit it.

</details>

<details>
<summary>File map</summary>

- `backend/app/{main,config}.py`, `app/api/health.py`: FastAPI app, env-based settings with placeholders
- `backend/app/infrastructure/providers/{base,fakes,retry,vertex}.py`: interfaces, deterministic fakes, retry, Vertex adapters
- `backend/app/infrastructure/migrate.py`: ordered SQL migration runner and `rfp_app` password setter
- `backend/migrations/0001-0004*.sql`: enums, tables, indexes, roles and audit grants
- `backend/tests/**`: provider, config, migration-text tests and a skipped DB test
- `backend/{Dockerfile,pyproject.toml,uv.lock}`: packaging
- `infra/terraform/*.tf`: Cloud Run, Cloud SQL, KMS, Storage, Tasks, Secrets, IAM, Artifact Registry, Cloud Build trigger
- `cloudbuild.yaml`, `README.md`: pipeline and documentation

Full diff: working tree under `/Users/jasb5857/genaiusecase` (untracked).

</details>
