# Access_Control, AuditService and audit query endpoint (tasks 1.3 to 1.6)

Adds role and project-membership checks as FastAPI dependencies, an `AuditService` over an append-only `audit_log`, an admin-only `GET /audit` endpoint with user, action, project and date-range filters, and Properties 24 and 25 as hypothesis tests. The permission table in `services/access_control.py` matches design.md cell for cell, and the Property 24 test checks it against an independent copy of that table. Denied calls return 403 and write an `ACCESS_DENIED` entry. The application database role has INSERT and SELECT on `audit_log`, and triggers reject UPDATE, DELETE and TRUNCATE for every role. Both property tests carry the required comment and run 100 examples through the conftest profile. design.md and requirements.md predate the coder's files by modification time (design.md 10:02, backend files from 10:06), consistent with the notes' "unchanged" claim. They sit in an untracked `.kiro/` directory, so a git diff could not confirm it.

Watch for: naive datetimes in `start`/`end` break the date filter (likely); a project whose member list becomes empty is open to everyone (confirmed, already flagged by the coder); Property 25 never exercises the SQL filter (confirmed).

**Verdict**: APPROVED

## High-level view

Authorization is split into pure rules (`is_permitted`, `can_access_project`) and thin FastAPI dependencies that call them and write the denial record. Collaborators hang off `app.state` and are replaced with in-memory fakes in tests. Denial is fail-closed: if the audit insert fails, the request returns 500 and nothing is allowed through.

The audit log has no project column, so the project filter reads `details->>'project_id'`. The filter works, but it is a convention rather than a schema constraint, and Property 25 verifies it only against the in-memory implementation.

The token verifier is the one piece with no automated coverage, because no identity provider exists yet. It refuses to build with placeholder config, which fails closed.

<details>
<summary>Issues (4)</summary>

1. **Naive datetime filter values** (likely) — `start`/`end` are documented as timezone-aware but not validated. Reject naive values with 422, or coerce them to UTC.
2. **Empty member list reopens a project** (confirmed) — a project with zero `project_members` rows is open to all authenticated users, so removing the last member widens access. Property 24 encodes this. Get a product decision, or add an explicit "restricted" flag when member management lands.
3. **Property 25 covers only the in-memory path** (confirmed) — the SQL WHERE clauses are checked only by the skipped integration test and the coder's manual run. Run `test_audit_db.py` in CI against pgvector.
4. **Grants not asserted by an automated test** (likely) — `test_audit_db.py` connects with `TEST_DATABASE_URL`, which is probably the owner role, so the INSERT/SELECT-only grant is not checked and only the trigger is. Add a test that connects as `rfp_app`.

</details>

<details>
<summary>Details</summary>

## Date-range filter and timezone handling

`GET /audit` takes `start` and `end` as `datetime` query values. The description says "timezone-aware" but nothing enforces it. With a naive value, the in-memory comparison `entry.ts >= f.start` raises `TypeError`, which becomes a 500. Against PostgreSQL a naive value is interpreted in the session time zone, so a range could silently shift. Property 25 uses only aware datetimes, so neither case is tested.

## Project filter stored in the details JSON

`AuditService.record(project_id=...)` writes `details["project_id"]`, and both the in-memory matcher and the SQL query read that key. The design gives no project column, so this is a reasonable reading. Two consequences: the filter is an unindexed JSON lookup that will scan as the log grows, and a caller who passes `details={"project_id": ...}` directly gets filtered the same way as one who uses the parameter. The Property 25 test mirrors the matcher's logic rather than going through SQL, so a SQL typo in the project clause would pass the property.

```
record(project_id) -> details.project_id -> filter: matches() [in-memory, property-tested]
                                                  | details->>'project_id' = %s [Postgres, not property-tested]
```

## Membership rule when the member list is empty

`can_access_project` treats "no rows in `project_members`" as "no member list". This is the only storage-level reading available, and the coder documented it. The risk is that a restricted project silently becomes open when its last member is removed.

## Audit grants and append-only enforcement

Migration 0004 grants `rfp_app` only SELECT and INSERT on `audit_log` and adds triggers that block UPDATE, DELETE and TRUNCATE even for the owner. This is a two-layer design and meets the task text. The automated integration test checks the trigger. It does not check the grant, which the coder verified once by hand as `rfp_app`.

## Token verification

`GoogleOIDCTokenVerifier` checks signature, audience, issuer and an email claim, and `build_token_verifier` refuses placeholder issuer/audience. A valid token for an email with no `users` row gets 403 plus an audit entry with a null actor; that entry stores the token's email, which is attacker-influenced only to the extent of holding a valid signed token. The verifier itself has no test.

## Test coverage

Covered: every cell of the permission table, 401 for missing or bad tokens, 403 with an audit entry for denials (including project denial with the project id), admin-only `/audit`, and filter exactness with ordering and no duplicates, at 100 examples each.

Not tested: naive datetime input, `limit`/`offset` pagination behaviour, the real OIDC verifier, and the Postgres filter path under hypothesis.

</details>

<details>
<summary>File map</summary>

- `backend/app/services/access_control.py`: roles, actions, permission table, project access rule
- `backend/app/services/audit.py`: AuditService, filter, matcher
- `backend/app/api/deps.py`: auth, `require_role`, `require_action`, `require_project_member`
- `backend/app/api/audit.py`: admin-only `GET /audit`
- `backend/app/infrastructure/oidc.py`: token verifier interface, fake, Google verifier
- `backend/app/infrastructure/repositories.py`: in-memory and Postgres user, project, audit repositories
- `backend/app/main.py`: app wiring with lazy collaborators
- `backend/tests/unit/test_access_control.py`: Property 24 and example tests
- `backend/tests/unit/test_audit_filtering.py`: Property 25
- `backend/tests/integration/test_audit_db.py`: Postgres audit test (skipped without a database)
- `backend/tests/conftest.py`: 100-example hypothesis profile

Full diff: not available, the workspace is not its own git repository.

</details>
