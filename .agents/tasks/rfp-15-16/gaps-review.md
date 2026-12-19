# GET /projects, GET /users and env-driven CORS, with frontend use

Adds `GET /projects` (caller-accessible: all for an Administrator, otherwise projects with no member list or with the caller as member) and `GET /users` (`id` and `name` for any signed-in user, plus `email` and `role` for Administrators). It adds `CORS_ALLOWED_ORIGINS`, empty by default, which refuses `*`. The project list screen now reads `/projects` instead of browser-stored recent projects, and Requirements shows assignee names. The larger local-run gaps are reported in `gaps.md` and not fixed.

Watch for: `GET /users` exposes every user's display name to every signed-in role (confirmed, disclosed by the coder as a product decision). The "Matrix has no draft_id" gap in `gaps.md` is stale (confirmed, below).

**Verdict**: APPROVED

## High-level view

The project listing reuses the existing access rule (`can_access_project`) in memory and mirrors it in a SQL query for Postgres, so the two repositories agree. Both are covered by a unit test and a Postgres integration test.

The user list is the minimum needed for assignee selection. Non-admins get only `id` and `name`, and the response model drops null fields, so email and role are not leaked. The Requirements screen falls back to raw ids if the lookup fails.

CORS is off unless origins are listed. The origins are explicit, credentials are not shared, and a wildcard raises a configuration error at app creation (fail-closed). No requirement 6.6 behavior was invented, and no project id or secret appears in the diff (grep for the project id returned nothing). The only local-run fix is `.gitignore` hardening (`.env.*`, `dist`, and similar), and the real blockers (no dev verifier, object store, queue, or admin seed) are documented rather than built.

<details>
<summary>Issues (3)</summary>

1. **Stale gap entry (confirmed)**: `gaps.md` lists "Matrix still has no draft_id" as not fixed, but commit 80026d9 added `draft_id` to `MatrixRow` and linked rows to `/drafts/:id`. Remove or correct that line.
2. **Name visibility to all roles (confirmed)**: `GET /users` returns all users' names to Consultants and Reviewers. The coder flagged it for product confirmation. Confirm, or restrict to Administrators and drop the assignee names for others.
3. **Leftover test assertion (confirmed)**: `test_list_projects_returns_only_accessible_projects` ends with `assert open_p.id  # created above`, which asserts nothing. Remove it.

</details>

<details>
<summary>Details</summary>

### Assignee lookup exposes names to every role

`list_users` in `me.py` returns the whole user table to any authenticated caller. The reduced shape for non-admins is enforced and tested (`set(u) == {"id", "name"}`). This is the minimum the task allows for assignee selection, but it is a cross-project disclosure of staff names, and the assignee datalist feeds on it. The failure mode is graceful: a failed `/users` call yields `[]` and ids are shown.

### CORS gating

`create_app` reads `cors_origins` before adding the middleware. Origins are trimmed and trailing slashes are removed. Tests cover default-off, allowed and rejected origins, no credentials header, and wildcard refusal. Methods and headers are limited to what the API uses.

### Stale gap in gaps.md

The Matrix `draft_id` item predates the fix in the previous commit and now misleads whoever reads the gap list.

</details>

<details>
<summary>File map</summary>

- `backend/app/api/me.py`: `/users` route and `UserSummary`.
- `backend/app/api/projects.py`, `services/projects.py`, `infrastructure/repositories.py`: `list_projects` and `list_users` in the in-memory and Postgres repositories.
- `backend/app/config.py`, `main.py`: CORS setting and middleware.
- `backend/tests/unit/test_lists_and_cors.py`, `integration/test_projects_db.py`: new tests.
- `frontend/src/api/*`, `pages/ProjectList.tsx`, `Requirements.tsx`, `ProjectDetail.tsx` and their tests: list usage, with the localStorage recent-projects code removed.
- `.gitignore`, `README.md`, `.agents/tasks/rfp-15-16/gaps.md`: ignore rules, docs and gap report.

Full diff: `git show 66c6500`.

</details>
