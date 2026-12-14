# Review A: task 14.1-14.3 (second pass)

Prior blocker (upload limit 100 MB vs Requirement 1.4's 50 MB) is fixed in b5ee48b: `MAX_UPLOAD_BYTES = 50 * 1024 * 1024`, message says 50 MB, oversize test added. Recorded evidence: `npm run build` ok, `npm test` 34 passed (commit messages); backend pytest 300 passed in the earlier commit.

Checks:
- API client paths match backend routes (projects, files, outline, requirements incl. merge/split/assignee/reextract, summary, kb documents, retrieve, jobs, /me). No project list route exists on the backend, and the UI handles that with open-by-id plus recent projects in localStorage (ids and names only).
- Permission table in `permissions.ts` matches design.md. The backend remains the enforcement point.
- Auth uses `/me` and relies on the IAP header the proxy adds. No credentials are stored. The dev bearer token is read only when `import.meta.env.DEV` is true and comes from an uncommitted env var.
- The backend `/me` and IAP-header changes are covered by tests and are needed for the UI role.
- Tasks 14.1-14.3 are ticked and 14.4-14.6 are not. No node_modules, dist, .env or project id found in tracked frontend files.

No blockers.
