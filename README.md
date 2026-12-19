# Intelligent RFP Analysis & Proposal Automation Platform

Backend for a platform that analyses customer RFPs, retrieves organisational knowledge and drafts cited proposal responses. Target cloud: Google Cloud. Specification: `.kiro/specs/rfp-analysis-proposal-platform/`.

## Run the tests

Requires [uv](https://docs.astral.sh/uv/) (it fetches Python 3.12 and the dependencies). From the repository root:

```sh
uv run --project backend pytest backend
```

Tests run offline with fake LLM and embedding providers. The database tests (`backend/tests/integration/*_db.py`: schema, migrations, HNSW and GIN indexes, projects, knowledge base, retrieval) are skipped unless `TEST_DATABASE_URL` points at a disposable PostgreSQL 16+ database with the pgvector extension installed:

```sh
TEST_DATABASE_URL=postgresql://localhost/rfp_test uv run --project backend pytest backend
```

### Run the database tests
The database tests need PostgreSQL 16+ with pgvector. On macOS with Homebrew (`postgresql@18` and `pgvector`), this creates a throwaway cluster on port 54329, runs every test, then stops and deletes it:
```sh
B=/opt/homebrew/opt/postgresql@18/bin; PORT=54329; D=$(mktemp -d)
trap '$B/pg_ctl -D "$D/data" stop -m fast >/dev/null 2>&1; rm -rf "$D"' EXIT
$B/initdb -D "$D/data" -U postgres --auth=trust >/dev/null
$B/pg_ctl -D "$D/data" -o "-p $PORT -k $D -c listen_addresses=localhost" -l "$D/log" -w start
$B/createdb -h localhost -p $PORT -U postgres rfp_test
TEST_DATABASE_URL=postgresql://postgres@localhost:$PORT/rfp_test uv run --project backend pytest backend
```
### Knowledge base and retrieval routes
- `POST /kb/documents`, `GET /kb/documents`, `GET|PUT|DELETE /kb/documents/{id}`, `PATCH /kb/documents/{id}/status`: Administrator only. Formats: PDF, DOCX, PPTX, XLSX, Markdown (PPTX needs `python-pptx`, a backend dependency).
- `POST /retrieve`: any signed-in user. Body `{query, category?, industry?, technology?, k?}` (k 1 to 10). Returns passages with document name, category, location and a score from 0 to 1, or `message` "No relevant knowledge found." when empty. `notice` is set when only full-text search ran because embeddings were unavailable.
### List routes
- `GET /projects`: projects the caller may open (Administrators: all).
- `GET /users`: `id` and `name` for any signed-in user; Administrators also get `email` and `role`.
## Layout

| Path | Content |
|---|---|
| `backend/app/api` | HTTP routes only |
| `backend/app/services` | One module per component (added in later tasks). Knowledge base: `knowledge.py` (ingestor, chunking), `knowledge_parser.py` (PPTX and Markdown), `retriever.py` (vector + full-text search, rank fusion) |
| `backend/app/infrastructure` | Database migration runner, LLM and embedding providers, Cloud Storage client (`object_store.py`), job queue |
| `backend/migrations` | Ordered SQL migrations (pgvector, HNSW and GIN indexes, `audit_log` grants) |
| `infra/terraform` | Google Cloud resources |
| `cloudbuild.yaml` | Test, build, push, migrate, deploy |

## Configuration

Settings come from environment variables (or `backend/.env`). Nothing is chosen yet for the Google Cloud project, region or identity provider, so these default to `REPLACE_WITH_...` placeholders and the Vertex AI adapters refuse to start until real values are set.

| Variable | Meaning | Default |
|---|---|---|
| `GCP_PROJECT_ID`, `GCP_REGION` | Google Cloud project and region | placeholders |
| `OIDC_ISSUER`, `OIDC_AUDIENCE` | Identity provider (IAP or Identity Platform) | placeholders |
| `LLM_PROVIDER`, `EMBEDDING_PROVIDER` | `fake` or `vertex` | `fake` |
| `LLM_MODEL_ID`, `EMBEDDING_MODEL_ID`, `EMBEDDING_DIMENSIONS` | Vertex AI models; dimension must match `vector(768)` in the schema | `gemini-2.5-flash`, `text-embedding-005`, `768` |
| `DATABASE_URL` or `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | PostgreSQL connection | local `rfp_app` |
| `GCS_RFP_BUCKET`, `GCS_KMS_KEY_NAME` | Bucket for original RFP files; optional KMS key pinned on each write (the bucket already defaults to the CMEK) | placeholder, unset |
| `DOCAI_LOCATION`, `DOCAI_LAYOUT_PROCESSOR_ID`, `DOCAI_OCR_PROCESSOR_ID` | Document AI multi-region and the Layout Parser and OCR processors used for PDFs | `eu`, placeholders |
| `CORS_ALLOWED_ORIGINS` | Comma-separated browser origins allowed cross-origin (no `*`). Empty means same-origin only | empty |
| `PROVIDER_MAX_ATTEMPTS`, `PROVIDER_BACKOFF_BASE_SECONDS` | Retry for rate-limit and timeout errors | `3`, `1.0` |

## Run everything locally
No Google Cloud call is made by any of these. Placeholders (`REPLACE_WITH_GCP_PROJECT_ID`) stay in files; real values belong in environment variables or the git-ignored `terraform.tfvars`.
| What | Command |
|---|---|
| Backend unit and integration tests | `uv run --project backend pytest backend` (add `TEST_DATABASE_URL` for the database tests, see "Run the database tests"; run the integration files serially) |
| Database | Throwaway PostgreSQL 18 + pgvector cluster from the script above. Delete it afterwards (`pg_ctl stop`, `rm -rf` the directory) |
| Frontend | In `frontend/`: `npm ci`, `npm run build`, `npx vitest run` |
| Playwright flows | In `frontend/`: `npx playwright install chromium`, then `TEST_DATABASE_URL=postgresql://postgres@localhost:$PORT/rfp_e2e npm run test:e2e` (starts the e2e backend and Vite itself) |
| Locust smoke (Requirement 14) | See `backend/tests/perf/README.md`: start `python -m tests.e2e_server` from `backend/` on a temporary database, then run Locust in a throwaway virtualenv (25 users, 60 s). Smoke level only, with fake providers |
| Secret scan | Search the tree and history for the project id and key patterns, using the id from your own shell variable: `P=<your project id>; git grep -il "$P" $(git rev-list --all)` and `git log --all -p \| grep -nE 'AKIA[0-9A-Z]{16}\|BEGIN [A-Z ]*PRIVATE KEY\|AIza[0-9A-Za-z_-]{35}\|ghp_[A-Za-z0-9]{30,}'`. Both must print nothing. The pre-commit hook blocks the project id and secrets |
## Infrastructure

`infra/terraform` defines Cloud Run (API, worker, migration job), Cloud SQL for PostgreSQL 16 with private IP only, CMEK-encrypted Cloud Storage buckets, Cloud KMS keys, a Cloud Tasks queue, Secret Manager secrets, per-service service accounts, and Artifact Registry. Copy `terraform.tfvars.example` to `terraform.tfvars`, fill in the values and review `terraform plan` before any apply. Nothing has been applied.
### Run the end-to-end flows
Playwright drives a real browser against the local backend (fake providers, test IAP header). Create the throwaway PostgreSQL cluster as above (database `rfp_e2e`), then from `frontend/`:
```sh
npm ci && npx playwright install chromium
TEST_DATABASE_URL=postgresql://postgres@localhost:$PORT/rfp_e2e npm run test:e2e
```
