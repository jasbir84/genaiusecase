# Review B (pass 2): frontend 14.4-14.6, commits 0a96d49, 354e0c3, 80026d9

Evidence: 80026d9 records tsc -b and vite build OK, vitest 10 files / 57 tests passed, backend unit 300 passed 1 skipped. Not re-run.

Prior blockers resolved:
1. ProposalExport.tsx now renders standard_content, responses[] and matrix rows. Types are extended and a test was added in MatrixExport.test.tsx.
2. Backend MatrixRow gains an additive draft_id (compliance.py, covered in test_proposal.py). Stored proposal rows rebuild via `MatrixRow(**r)` with a default, so older rows still load. Matrix.tsx links to /drafts/:id, the manual id form is gone, and a 409 reloads the matrix.
3. The comment input now clears only on success.

Unchanged checks still hold: 14.4-14.6 and 14 ticked, 15 and 16 untouched; no node_modules, dist, .env or project id tracked; API usage matches the backend.

No blockers.
