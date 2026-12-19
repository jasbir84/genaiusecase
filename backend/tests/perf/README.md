# Performance smoke tests (task 15.3, Requirement 14)

**Smoke level, local only.** These tests run against the real FastAPI app with fake providers
(recorded LLM, deterministic embeddings, local disk storage, in-process job queue, one local
PostgreSQL). The fake LLM answers instantly, so the numbers measure the application and database
path only. They do **not** prove production performance (real Vertex AI latency, Cloud Run
scaling, Cloud SQL sizing and network are not exercised).

Targets: parse of a 100-page RFP < 3 min (14.1), retrieval < 3 s (14.2), one draft < 30 s (14.3),
at 25 concurrent users (14.6).

## Run

```
# 1. Backend on a temporary PostgreSQL with pgvector (port 54340 here), from backend/
TEST_DATABASE_URL=postgresql://postgres@localhost:54340/rfp_perf E2E_BACKEND_PORT=8010 \
  python -m tests.e2e_server
# 2. Throwaway virtualenv for Locust
python3 -m venv /tmp/perf-venv && /tmp/perf-venv/bin/pip install -r tests/perf/requirements.txt
# 3. 25 users, headless, 60 s
/tmp/perf-venv/bin/locust -f tests/perf/locustfile.py --headless -u 25 -r 5 -t 60s \
  --host http://127.0.0.1:8010 --csv /tmp/perf
# 4. 100-page parse
/tmp/perf-venv/bin/python tests/perf/parse_100_pages.py http://127.0.0.1:8010
```

The Locust run exits non-zero if a request fails or a p95 exceeds its target (retrieval 3 s,
draft 30 s). Authentication uses the local test token `e2e-consultant` (not a credential).
