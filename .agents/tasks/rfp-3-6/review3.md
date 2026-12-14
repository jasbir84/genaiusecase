# Review 3: tasks 3.1-3.4 (commit 6969b4c)

Verdict: APPROVED. No blockers.

Evidence
- Req 1.1/1.6: `POST /projects` stores name and customer with a unique UUID, and further uploads attach to the same project (`services/projects.py`, `api/projects.py`).
- Req 1.2: the upload stores the object through `ObjectStore` and records the `rfp_files` row. It enqueues a `parse` job whose handler is a placeholder that fails visibly. Real parsing belongs to task 4, and gaps.md records this.
- Req 1.3/1.4: unsupported format returns 415 with the supported list. Oversize returns 413 with the 50 MB limit. Neither is stored nor recorded. The read is capped at 50 MB + 1 byte.
- Req 1.5: encrypted or corrupt files are saved as a FAILED record with the reason and return 422. Nothing is stored or enqueued.
- Access: the upload route needs UPLOAD_RFP and project membership. Member changes are limited to the creator or an admin, and denials are audited.
- Tests: Cloud Storage uses an in-memory fake and a fake GCS client. Properties 1 and 2 (tasks 3.2 and 3.4) are present. The commit message records 98 passed, 5 skipped, and a DB integration pass on a temporary PostgreSQL. I did not re-run them.
- tasks.md 3, 3.1-3.4 are ticked. A pattern scan of tracked files found no committed secrets.

Non-blocking notes (documented in gaps.md, outside the 3.1-3.4 requirements): the PDF heuristics are coarse, the extra member routes are additions, and a stored object can be orphaned if the DB insert fails.
