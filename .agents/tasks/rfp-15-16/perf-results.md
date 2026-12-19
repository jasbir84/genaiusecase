# Task 15.3: Locust performance smoke results (Requirement 14)

**Smoke-level local run. It does not prove production performance.** The backend ran on a laptop
(macOS, Apple Silicon) with fake providers: recorded LLM (answers instantly), deterministic
embeddings, local disk storage, in-process job queue, one temporary PostgreSQL 18 + pgvector
(Homebrew, port 54340, deleted afterwards). Real Vertex AI latency, Cloud Run scaling, Cloud SQL
sizing, network and OCR are not exercised. No Google Cloud call was made.

## Setup
- Files: `backend/tests/perf/{locustfile.py, parse_100_pages.py, requirements.txt, README.md}`.
- Locust 2.48.0 in a throwaway virtualenv (`/tmp/perf-venv`), not a project or system dependency.
- Server: `python -m tests.e2e_server` (single uvicorn process), knowledge base seeded with 2 fixture documents.
- Locust: 25 users, spawn rate 5/s, 60 s, headless. Mix: retrieve (weight 4), add requirement + generate one draft (weight 1). Each draft is a new Requirement.
- Pass criteria in the locustfile: no failed request, p95 of retrieval < 3 s, p95 of draft < 30 s (exit code 1 otherwise).

## Results

| Target | Requirement | Measured (local, fake providers) | Limit | Result |
|---|---|---|---|---|
| Parse of a generated 100-page DOCX | 14.1 | 1.94 s (1.72 s in an earlier run); status PARSED, 41 KB, 100 page breaks | 180 s | pass |
| Retrieval at 25 users | 14.2, 14.6 | 1105 requests, 0 failures, median 25 ms, p95 37 ms, max 95 ms | 3 s | pass |
| One draft at 25 users | 14.3, 14.6 | 291 requests, 0 failures, median 59 ms, p95 84 ms, max 156 ms | 30 s | pass |

Whole run: 1712 requests, 0 failures, about 28.7 requests/s. Locust exit code 0.

## Caveats
- The draft figure excludes the LLM call (a recorded fake), so it only bounds retrieval, prompt building, validation and database work. The real 30 s budget is dominated by Vertex AI latency and must be measured against the deployed service with real providers.
- The "100-page" document is a generated DOCX with 100 page breaks and synthetic text. A DOCX has no stored page count and the parser reads paragraphs, so this checks parser and database throughput on that volume, not PDF/OCR of scanned pages (Document AI).
- The knowledge base held 2 small documents. Retrieval time with a production-size corpus (pgvector index behaviour) is not covered.
- First run exposed a test-data mistake only: draft requests returned 500 because the recorded LLM has answers only for fixture requirement texts. The test now uses the recorded phrase. No product code changed.
- The Locust process and the server shared one machine, which lowers the headroom.
