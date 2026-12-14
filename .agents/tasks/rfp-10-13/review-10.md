# Response generation: generator, confidence scoring, batch job, refine

Task 10 (10.1 to 10.6) adds `ResponseGenerator` with citation validation, `score_confidence`, a resumable `generate_batch` job, versioned refinement, a Postgres draft repository with migration 0008 (one draft per requirement), and three routes. The single commit is `tasks 10: response generation (10.1-10.6)`. The coder recorded 257 passed, 0 skipped against a temporary pgvector cluster, with Properties 13, 14 and 15 at 100 examples. Suites were not re-run.

Watch for: nothing blocking. Minor notes in the Issues list.

**Verdict**: APPROVED

## High-level view

Generation retrieves Passages through the existing access-checked retriever, asks the LLM for JSON with per-claim passage ids, drops ids that were not retrieved, and strips claims left without a valid id into `unsupported_claims`. Empty retrieval returns the fixed no-knowledge draft without an LLM call. Invalid output gets one repair retry, then the draft is saved as FAILED, and calling generate again retries it in place.

Batch generation snapshots the Requirements without any draft when queued and each item is idempotent, so resume after a crash adds nothing duplicate. Refinement appends a version and leaves the draft unchanged on LLM failure.

Spec hygiene is clean. The only change under `.kiro/specs` is the tasks.md checkboxes (7 lines), and requirements.md and design.md are untouched. The requirement 6.6 access check (`access_control.py`, `retrieval.py`) has no diff in this commit.

<details>
<summary>Issues (3)</summary>

1. **Retry of FAILED drafts is manual only (possible, informational)** — batch skips FAILED drafts by design (7.6, 7.8); the retry is the per-requirement POST. No action needed unless a batch retry is wanted.
2. **Claim removal is exact-string (likely, minor)** — `_remove` uses `answer.replace(claim)`; if the LLM paraphrases a claim, the unsupported text stays in the answer while being listed as unsupported. The prompt requires word-for-word claims, which mitigates it. Consider flagging `needs_review` in that case.
3. **Generated drafts have no retry cap beyond one repair** — acceptable per the design; no action.

</details>

<details>
<summary>Details</summary>

## Conformance checks

Property tests 13 (two tests), 14 and 15 each carry the `# Feature: rfp-analysis-proposal-platform, Property N: <title>` comment with the spec title. `backend/tests/conftest.py` registers the default Hypothesis profile with `max_examples=100`, and the tests do not override it, so they run 100 examples. Checkboxes 10, 10.1 to 10.6 (including the optional ones) are ticked.

## Secrets and project id

The added diff contains no GCP project id, key or password. The project id appears only in `infra/terraform/terraform.tfvars`, which is gitignored (`*.tfvars`) and untracked. Only `terraform.tfvars.example` is tracked.

## Validation and failure modes

Confidence rule (HIGH needs 3 scores at or above `HIGH_SCORE` and no unsupported claims; MEDIUM needs one score at or above `MEDIUM_SCORE` and at most one unsupported claim) is monotonic by construction, and Property 14 tests adding a passage, raising a score and removing an unsupported claim. Provider errors fail closed to a FAILED draft with an audit event. Refinement errors raise `GenerationFailed` (502) and leave the draft unchanged. Prompt text treats requirement, passages and draft as data, which addresses injection from retrieved content.

## Files not needing separate discussion

The routes check project membership and the `GENERATE_DRAFT` action. The job handler is registered in `job_wiring.py` and `main.py` builds the generator lazily.

</details>

<details>
<summary>File map</summary>

tasks.md (checkboxes), api/drafts.py (routes), infrastructure/repositories.py (draft repo), main.py and job_wiring.py (wiring), services/drafts.py (models), generate_job.py (batch handler), response_generator.py (core), migration 0008, test_drafts_db.py, test_response_generation.py. Full diff: `git show d95c8c1`.

</details>
