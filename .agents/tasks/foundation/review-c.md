# Job queue, worker endpoint, and resumable jobs (tasks 1.7, 1.8)

Jobs run through Cloud Tasks into an `app.worker:app` endpoint. Each item is committed by advancing a cursor (`next_item`, `progress`). A failure records `failed_item` and `error`, and `POST /jobs/{id}/resume` restarts at the cursor. Property 26 is tested with 100 examples. This pass re-checked the fixes for the earlier review-c findings (stranded RUNNING jobs, enqueue failure, deadline, untested paths) against the code and the coder's recorded results in notes.md. I did not re-run the suites.

Watch for: handlers must be idempotent, because a crash between a handler's write and `commit_item` repeats that item (confirmed, documented). The stale-RUNNING window (30 min) must stay above the Cloud Tasks and Cloud Run timeouts (likely, documented, not enforced). `CloudTasksJobQueue` and the real OIDC verifier have only been tested against fakes.

**Verdict**: APPROVED

## High-level view

The design says completed items are committed per item and the job can resume from the failed item (14.5). This is implemented as a cursor on the `jobs` row (migration 0005 adds `payload`, `next_item`, `failed_item`, `updated_at`). Every status change is a single conditional UPDATE, so duplicate Cloud Tasks deliveries and concurrent workers cannot run a job twice.

All errors after the claim, including unknown job types and cursor update failures, now record FAILED at the cursor. Abandoned RUNNING jobs become reclaimable or resumable after a staleness window. Enqueue failures mark the job FAILED so resume can retry.

The worker accepts only the `rfp-tasks` service account's OIDC token. Failed jobs return HTTP 200 so Cloud Tasks does not retry blindly. No job handlers are registered yet.

<details>
<summary>Issues (4)</summary>

1. **At-least-once on crash between handler write and cursor advance** (confirmed, documented) — each task that registers a handler must add an idempotency test. Property 26's exactly-once claim holds only for handlers that return or raise.
2. **Stale window is a convention** (likely) — `stale_after` (30 min) must exceed the Cloud Tasks dispatch deadline and Cloud Run request timeout. Nothing checks this against the Terraform values, and a legitimately slow item longer than the window could be double-run. Verify when handlers are added.
3. **Cloud path untested against real services** (confirmed) — `CloudTasksJobQueue` (fake `tasks_v2` only), `GoogleOIDCTokenVerifier`, and the pgvector schema have not been run for real. Cover these in the task 2 checkpoint or at deploy.
4. **Spec files could not be diffed** (possible) — `.kiro` is untracked in the enclosing home-directory repo. requirements.md (Dec 10) and design.md (Dec 11 10:02) have modification times earlier than the job code (10:23), and nothing suggests edits. The coder reports them unchanged.

</details>

<details>
<summary>Details</summary>

## Cursor-based resume and the stranded-job fixes

`JobService.run` claims the job, then wraps handler lookup, `process_item`, `commit_item`, and `finish` in one try block. Any exception records FAILED with `failed_item` set to the current index. Resume requeues (FAILED, or RUNNING past the stale window) and the next run starts at `next_item`. Property 26 asserts, for random n and multiple failure points, that `done == range(k)` at each failure, that the resumed run's first attempt is k, and that the final result is each item exactly once, in order. It runs under the conftest profile of 100 examples and carries the required "Feature: rfp-analysis-proposal-platform, Property 26: ..." comment. Additional tests cover commit_item failure, unknown type, stale reclaim, 4-thread double run, and enqueue failure in submit and resume. Postgres claim concurrency (5 threads, one winner) passed on a temporary cluster per notes.

The crash window is the residual risk. The idempotency requirement is documented in the module docstring, but nothing in the handler protocol enforces it.

## Worker authentication and job visibility

The worker rejects missing or invalid tokens with 401 and other callers with 403, checked against `tasks_service_account_email` with `WORKER_URL` as audience. Status and resume reuse the project member-list rule (creator, ADMIN, or an open project). design.md has no job permission rule, so this follows 12.5 and is noted in notes.md. The service account email is still a placeholder setting, so the 403 check only works once Terraform output is wired in.

</details>

<details>
<summary>File map</summary>

- `backend/app/services/jobs.py`: Job model, JobService, in-memory repository
- `backend/app/api/jobs.py`: GET /jobs/{id}, POST /jobs/{id}/resume
- `backend/app/worker.py`: worker app and POST /tasks/run with OIDC check
- `backend/app/infrastructure/job_queue.py`: FakeJobQueue and CloudTasksJobQueue
- `backend/app/infrastructure/repositories.py`: PostgresJobRepository
- `backend/migrations/0005_job_resume.sql`: payload, next_item, failed_item, updated_at
- `backend/tests/unit/test_jobs.py`, `backend/tests/integration/test_jobs_db.py`: Property 26 and job tests

Full diff: the project is not a standalone git repo, so there is no diff to point to.

</details>
