# Quality feedback and reporting (task 13)

Adds draft ratings, a normalized edit distance recorded on every edit and restore, a quality report (helpful rate, unedited approval rate, confidence distribution), and a synchronous evaluation run reporting retrieval hit rate and answer similarity. New routes: `POST /drafts/{id}/rating`, `GET /quality`, `POST /quality/evaluations`. Properties 27 and 28 are covered by Hypothesis tests. The coder recorded 319 passed, 1 skipped (LibreOffice) against pgvector; I did not re-run the suites.

Watch for: the evaluation run has no job and runs up to 25 LLM calls inside one request (possible, a latency risk with a real model). Edit distance is measured against the previous version, not the generated text (a design choice the coder flagged for confirmation).

**Verdict**: APPROVED

## High-level view

Edit distance is a token-level Levenshtein over words and whitespace, divided by the larger token count. It is computed in `ReviewService` for each edit and restore. Very large texts fall back to block comparison, which is bounded but not an exact metric.

The report is computed at request time from raw per-draft records, so it equals the aggregates by construction. Rates are null when the denominator is zero.

The evaluation run reuses the retriever, so the requirement 6.6 access check still applies. It stores nothing except an `EVALUATION_RUN` audit entry with passage ids and model id.

<details>
<summary>Issues (3)</summary>

1. **Inline evaluation run** — up to 25 sequential LLM and embedding calls in one request (possible). Move to a job if latency is a problem with a real model.
2. **Edit-distance baseline** — measured against the previous version, so a draft edited and then restored may count as edited. Confirm this matches requirement 15.2 intent.
3. **Block fallback above 4M token pairs** — distance is no longer an exact Levenshtein there. Acceptable, but the bound property is only tested on small inputs.

</details>

<details>
<summary>Details</summary>

## Spec conformance

Tasks 13.1 to 13.4 map to the service, repository and API code. Ratings are saved with the draft (15.1). Edit distance is stored per version (15.2). The report gives the three metrics (15.3). The evaluation reports hit rate and similarity (15.4). Generation audit entries (13.2) are met by the existing `DRAFT_GENERATED` entries and the per-item entry in `EVALUATION_RUN`. Evaluation requirements have no Requirement ID, as the coder noted in gaps.md.

## Process checks

The spec diff touches only tasks.md, and only the checkboxes for 13 and 13.1 to 13.4. requirements.md and design.md are unchanged. Tasks 14 and later remain unticked and no frontend code was added. The Property 27 and 28 tests carry the `Feature: rfp-analysis-proposal-platform, Property N: <title>` comment. The global Hypothesis profile in conftest sets max_examples=100, and the new tests do not lower it. A scan of the added lines found no GCP project id or secret. `access_control.py` (the 6.6 hook) is not in the diff.

## Test coverage

Not tested live: a real embedding model for similarity, and the evaluation run's latency with a real LLM. Block fallback is checked by monkeypatching the cell limit.

</details>

<details>
<summary>File map</summary>

Files: `services/quality.py` (new logic), `api/quality.py` (routes), `repositories.py` (set_rating, quality_records), `drafts.py` (QualityRecord), `review.py` (records distance), `main.py` (wiring), `tests/unit/test_quality.py`, `tests/integration/test_drafts_db.py`, `tasks.md` (checkboxes), `gaps.md` (notes). Full diff: `git show c5b4cef`.

</details>
