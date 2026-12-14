# Review workflow and citations (task 11)

Commit 0fb3d1b adds draft versions with restore, a status machine, optimistic locking (409 with `latest_version_id`), comments, approval audit, a citation detail view with a read-time stale warning, `needs_review` on citation removal, and requirement assignment with an assignee filter. Migration 0009 lets citations outlive their passage. Property tests 16-19 are in `backend/tests/unit/test_review.py`. The coder recorded `uv run pytest -q`: 276 passed, 0 skipped, 0 failed. I did not re-run it.

Watch for: three product decisions recorded in `gaps.md` (edit of an IN_REVIEW draft, approve clearing `needs_review`, citations without a Passage foreign key). All are documented and none is blocking.

**Verdict**: APPROVED

## High-level view

The work follows design.md. Optimistic locking compares the expected current version id, and no version column was added. Every edit, restore, and refine appends a `DraftVersion`.

Citations had to outlive their Passage, otherwise the "document deleted" warning (8.3, Property 18) could never show. Migration 0009 drops the `citations.passage_id` foreign key and adds `document_id`. This is a deliberate trade-off: referential integrity is lost, and the citation view copes with a missing Passage.

The requirement 6.6 hook `can_access_document` is untouched. `access_control.py` is not in the commit. The review service calls it through an injectable callable and hides the passage text when it denies access.

<details>
<summary>Issues (3)</summary>

1. **Edit during IN_REVIEW keeps status (confirmed, non-blocking)** — design.md does not list this case. The product owner should confirm that an edit should not return the draft to DRAFT. The approve call's expected version id already prevents approving unseen text.
2. **Approve clears `needs_review` (confirmed, non-blocking)** — not in the spec. Confirm the product intent.
3. **Replaced document version leaves a dangling citation (confirmed, non-blocking)** — the warning stays off because the document is ACTIVE, and the view reports the passage as unavailable. Consider a follow-up if this should count as stale.

</details>

<details>
<summary>Details</summary>

## Spec conformance

requirements.md and design.md are unchanged in the commit. The tasks.md diff changes only checkboxes: 11 and 11.1-11.6 are ticked, including the optional 11.2, 11.3, 11.5 and 11.6. Extra routes beyond the REST table are listed in `gaps.md`.

## Property tests

Properties 16, 17, 18 and 19 each carry the exact `# Feature: rfp-analysis-proposal-platform, Property N: <title>` comment, and the titles match tasks.md. `conftest.py` registers and loads a Hypothesis profile with `max_examples=100`. No test overrides it, so each property runs 100 examples. The commit message also states 100 examples.

## Secrets and project id

A search of the added backend lines for the project id, key blocks, and token patterns found nothing. The docs and migration contain none.

## Not tested

Concurrent writers on a real database. The 409 path is covered at the unit and API level, and one integration test was added in `test_drafts_db.py`.

</details>

<details>
<summary>File map</summary>

Full diff: `git show 0fb3d1b`.

- `backend/app/services/review.py`: review service (versions, transitions, comments, citations)
- `backend/app/api/review.py`: review routes
- `backend/app/infrastructure/repositories.py`: repository support for the new operations
- `backend/app/services/drafts.py`, `knowledge.py`, `requirements.py`, `api/requirements.py`: assignment, assignee filter, `get_passage`
- `backend/app/main.py`: wiring
- `backend/migrations/0009_citation_document.sql`: citations outlive passages
- `backend/tests/unit/test_review.py`, `integration/test_drafts_db.py`: tests
- `tasks.md`: checkboxes
- `.agents/tasks/rfp-10-13/gaps.md`: recorded decisions

</details>
