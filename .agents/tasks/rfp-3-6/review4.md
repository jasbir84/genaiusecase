# Review 4: tasks 4.1-4.3 (commit bb5210b)

Verdict: APPROVED. No blockers.

Evidence:
- 4.1 (Req 2.1, 2.4): `rfp_parser.py` has PDF, DOCX and XLSX handlers. The PDF handler runs a layout pass, sends empty pages to OCR, and records pages that stay empty or whose OCR call fails in `unreadable_pages`. The rest of the file still parses. `NoReadableContent` is raised only when no blocks remain. `DocumentAIPdfExtractor` and `FakePdfExtractor` sit behind the `PdfExtractor` protocol.
- 4.2 (Req 2.2, 2.3, 2.5, 2.6): `build_outline` returns sections in pre-order with a stack-based parent. Each section has `order`, `source_file` and `page_or_sheet`. `RfpParseHandler` moves status PENDING, PARSING, then PARSED or FAILED. It stores the failure reason and re-raises so the job is FAILED and resumable. `replace_for_file` deletes and inserts in one transaction, so a repeated run leaves one outline. Parents are inserted before children, which satisfies the self-referencing FK. `GET /projects/{id}/outline` uses the `Member` guard and returns the tree with parse status. The wiring in main.py and worker.py replaces the placeholder handler. Migration 0006 adds `unreadable_pages`. The existing grants in 0004 cover table-level UPDATE and DELETE, so the new column needs no further grant.
- 4.3: Property 3 test exists with the required tag and runs 100 examples.
- tasks.md ticks 4, 4.1, 4.2 and 4.3. The new config values are `REPLACE_WITH_*` placeholders, and `LazyPdfExtractor` refuses to run with them. I found no secrets in the diff.
- Recorded verification (commit message): 121 passed, 6 skipped. The skips are DB tests that need TEST_DATABASE_URL. The Postgres section repository, migration 0006 and live Document AI were not run, and the commit message says so. gaps.md records the page limits.
