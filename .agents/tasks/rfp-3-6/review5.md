# Review 5: tasks 5.1-5.8 (commit 0f13012)

Verdict: APPROVED. No blockers.

Evidence checked (from the diff and source; suites not re-run):
- 5.1 `RequirementExtractor`: schema-validated JSON, one repair retry, second failure flags the section `extraction_failed` (migration 0007) and saves nothing. `detect_mandatory` lets mandatory keywords win and sets `needs_review` on disagreement. Each Requirement carries section id and character span.
- 5.4 Edit, add, merge, split and delete routes require EDIT_REQUIREMENTS and project membership. Each writes an audit entry after the repository save. Every Requirement is returned with `original_text`. `merge_extracted` keeps every `user_edited` row. Re-extraction is queued as a job with a 409 when no file is parsed. The parse job queues extraction through `on_parsed`.
- 5.7 Summary: all six requested item groups (Q&A and submission deadlines are separate keys). Missing items are stored as `NOT_FOUND` and the API returns `found=false`. Each found item must carry a valid section reference. Edits go to `edited_value`, and `save_generated` never overwrites an edited item in the in-memory or SQL repository.
- Properties 4, 5, 6, 7, 8 exist with the "Feature: rfp-analysis-proposal-platform, Property N" comment. The Hypothesis profile in `tests/conftest.py` sets `max_examples=100`.
- All 5.x checkboxes are ticked in tasks.md. Task 6 is untouched.
- The commit message records 158 passed and 7 skipped. It also records the DB integration tests passing on a temporary PostgreSQL. A secret-pattern grep found nothing.

No reachable correctness, security or data failure was found.
