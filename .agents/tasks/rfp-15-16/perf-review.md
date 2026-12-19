# Locust smoke performance tests for Requirement 14 (task 15.3)

Commit 6d659f1 adds `backend/tests/perf` (a Locust file, a 100-page DOCX parse script, a README and a requirements file). It also adds a results note and ticks task 15.3. It is labelled smoke-level and local in the commit message, the README, the locustfile docstring and the results note. All providers are fakes. The reported numbers are consistent with each other and no secret or project id is present.

Watch for: the draft figure excludes the LLM (confirmed, disclosed in the results caveats), so it says nothing about the real 30 s budget. The parse figure covers a synthetic DOCX only (confirmed, disclosed).

**Verdict**: APPROVED

## High-level view

The tests exercise the real FastAPI app through the e2e server with a recorded LLM, deterministic embeddings and a temporary PostgreSQL 18 with pgvector. They check 25 concurrent users, retrieval p95 under 3 s, draft p95 under 30 s, and a generated 100-page DOCX parsed under 180 s. The documents state clearly that this does not prove production performance.

The checkbox for 15.3 is ticked and the only change in the tasks file is that line. Locust is installed in a throwaway venv, so it is not added to the runtime dependencies.

<details>
<summary>Issues (3)</summary>

1. **Silent skip when requirement creation fails** (possible, minor) — in `draft`, a non-201 from "add requirement" returns without marking failure on a catch_response. The failure is still counted in the Locust totals, so the exit code is unaffected. Optional: use catch_response there too for clearer reporting.
2. **Draft limit check depends on a named entry** (confirmed, minor) — `_check_targets` fails the run if the "draft" entry has no requests. This is the intended fail-closed behavior, but a run shorter than a few seconds will report failure. Mention it in the README if short runs are expected.
3. **Draft figure is not LLM-inclusive** (confirmed, informational) — the real 30 s target needs a run against the deployed service with real Vertex AI. This is already stated in the caveats, so add a follow-up task only if the team wants it tracked.

</details>

<details>
<summary>Details</summary>

## Labelling and fake providers

The smoke-level, local-only labelling is stated in the commit message, the README, the locustfile docstring and the first paragraph of `perf-results.md`. The caveats list the fake LLM, the 2-document knowledge base, the synthetic DOCX (page breaks, no OCR or Document AI) and the shared machine. No Google Cloud call is made.

## Numbers

The request totals reconcile exactly: 1105 retrieve + 291 draft + 291 add-requirement + 25 project creations = 1712, matching the stated total. The p95 values (37 ms and 84 ms) and the parse time (1.94 s) match the commit message, and all are far below their limits. They were not re-run, as requested.

## Secrets and project id

A search of `backend/tests/perf` and the results file found no project id, no `coen-` prefix and no key or credential material. The only auth value is `e2e-consultant`, a local test header value that is labelled as not a credential. The commit author is jasbir84. The temporary database URL uses localhost with no password.

</details>

<details>
<summary>File map</summary>

- `backend/tests/perf/locustfile.py`: 25-user retrieve and draft mix with p95 gate and exit code
- `backend/tests/perf/parse_100_pages.py`: generates a 100-page DOCX, times the parse, 180 s limit
- `backend/tests/perf/README.md`: run steps and the smoke-level disclaimer
- `backend/tests/perf/requirements.txt`: Locust, httpx, python-docx for a throwaway venv
- `.agents/tasks/rfp-15-16/perf-results.md`: results and caveats
- `.kiro/specs/rfp-analysis-proposal-platform/tasks.md`: 15.3 ticked

Full diff: `git show 6d659f1`.

</details>
