# Knowledge retrieval, retrieval endpoint and checkpoint (tasks 8.1-8.3, 9)

Commits 867e58a and 02696f9 add a `Retriever` that merges pgvector and full-text candidates by reciprocal rank fusion, a `POST /retrieve` route open to every signed-in user, `can_access_document`, Properties 11 and 12, and a DB test on real HNSW and GIN indexes. They tick 8, 8.1-8.3 and 9 in tasks.md, document the throwaway PostgreSQL 18 + pgvector cluster commands in the README, and fix the three findings from the earlier pass (gaps record, vacuous access test, silent `hnsw.iterative_scan` failure). The coder's recorded result is 227 passed and 0 skipped on a real pgvector cluster, and 211 passed and 16 skipped without a database (skip reason: `TEST_DATABASE_URL` not set).

Watch for: `.agents/tasks/rfp-7-9/gaps.md` now exists but is untracked, so it is not in any commit and will not be pushed (confirmed). The access check runs once per query, not per document as its docstring says (confirmed, no behavioral effect today).

**Verdict**: APPROVED

## High-level view

Retrieval runs the vector query and the `to_tsquery` query on ACTIVE documents with category, industry and technology filters applied in SQL, then fuses the two lists with RRF (k=60, top 50 each). The score is normalized to [0,1] and the relevance threshold applies to it. If the embedder raises `ProviderError`, only full-text runs and the response carries a notice.

Access is one hook, `can_access_document(user)`, which returns True for any signed-in user because the design defines no access scope. This is recorded in gaps.md as a product decision. Property 12 now also covers a denying rule through an injected callable, so the access half is no longer vacuous.

The checkpoint is supported by the recorded DB run. The last commit changed one logging call after that run, and the commit message says so.

<details>
<summary>Issues (3)</summary>

1. **gaps.md untracked** — commit `.agents/tasks/rfp-7-9/gaps.md` (and the plan) so the gap record is pushed, as earlier tasks did for `rfp-3-6/gaps.md`. Non-blocking.
2. **Access check granularity** — `can_access_document` docstring says "once per document"; the Retriever calls `access(user)` once per query. Fix the docstring or move the call into the loop when a scope column is added. gaps.md already notes this.
3. **Vacuous assertion in Property 12** — `assert can_access_document(user)` inside the result loop is always true. The injected denying callable covers the real behavior, so this is cosmetic.

</details>

<details>
<summary>Details</summary>

## Access hook granularity

The plan (decision 11) says the Retriever calls the access function per document so a future scope column has one place to change. The code calls `self.access(user)` once at the top of `retrieve_with_notice` and returns an empty result when it is False. A per-document scope would need the call moved inside the result loop (and the SQL filter, for candidates to fill the top 50). The gaps table states this limit, but the docstring in `access_control.py` still claims per-document use (confirmed). Because the rule is constant True, no result differs.

## Gap record is outside version control

The gap table covers the plan's list: no access-scope column, FAILED status, `vector(768)`, first real pgvector run, Document AI limits, unreadable pages, DOCX page numbers, upload heuristics and zip-bomb, audit after save, and the three design departures (synchronous ingestion, no stored originals, normalized RRF score). `git status` shows the whole `rfp-7-9` directory as untracked, and the commit file list omits it (confirmed). The push step will not publish it.

## Fallback and error handling

`ProviderError` from the embedder falls back to full-text only with a notice. Other exceptions propagate as 500. The `SET LOCAL hnsw.iterative_scan` failure on pgvector older than 0.8 is now logged as a warning and the query continues, so filtered queries may return fewer than 50 candidates there. This is recorded in gaps.md.

## Tests

Property 11 and Property 12 carry the exact `Feature: rfp-analysis-proposal-platform, Property N: <title>` comment and run `max_examples=100`. Unit tests cover RRF arithmetic, thresholds, blank query, fallback, AND-combined filters, status changes, the k clamp and the endpoint (all roles, empty message, validation, notice). The DB test checks real HNSW and GIN paths for filters, EXPIRED exclusion and fallback.

Not tested: a per-document access rule (none exists), the FTS query against words with punctuation or stemming differences between the in-memory fake and PostgreSQL `english` configuration (the DB test covers one case), and retrieval with a non-768-d embedding in the Postgres path.

</details>

<details>
<summary>File map</summary>

- `.kiro/specs/rfp-analysis-proposal-platform/tasks.md`: ticks 8, 8.1-8.3, 9 only; requirements.md and design.md untouched; task 10 unchanged.
- `README.md`: DB-test cluster commands with trap cleanup, `/kb` and `/retrieve` routes, layout row.
- `backend/app/services/retriever.py`: Retriever, RRF, fallback.
- `backend/app/api/retrieval.py`: `POST /retrieve`.
- `backend/app/services/access_control.py`: `can_access_document`.
- `backend/app/services/knowledge.py`: `CandidateFilters`, `query_words`, repository protocol methods.
- `backend/app/infrastructure/repositories.py`: in-memory and Postgres candidate queries, warning log.
- `backend/app/main.py`: wires retriever and router.
- `backend/tests/unit/test_knowledge_retrieval.py`, `backend/tests/integration/test_knowledge_db.py`: tests.

Full diff: `git -C /Users/jasb5857/genaiusecase diff 62f7c6f 02696f9`.

</details>
