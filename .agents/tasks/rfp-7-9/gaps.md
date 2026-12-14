## Tasks 7 to 9
| Gap | Effect | Handling |
|---|---|---|
| No access-scope column; "Passages inherit access scope" (Req 5, 6.6) | `can_access_document(user)` returns True for every signed-in user, so Property 12's access half cannot fail on the real rule. Test with an injected denying `access` callable only. | **Needs a product decision**: who may read which document (per project, per category, per role)? Needs a scope column and migration. The Retriever calls `access(user)` once per query; a per-document scope needs the call moved into the loop. |
| `document_status` has FAILED beside ACTIVE/EXPIRED/DEPRECATED | Retrieval filters ACTIVE only. | Handled. |
| `vector(768)` fixed | The embedding provider must return 768-d. | Handled. |
| pgvector/HNSW/GIN never run before | Earlier DB tests used `real[]`. | Run on a temporary PostgreSQL 18 + pgvector 1.0.0 cluster: 227 passed, 0 skipped. |
| Document AI online page limit; blank PDF page = unreadable | KB PDFs over the limit fail extraction. | Failure recorded (5.4). Not fixed. |
| `unreadable_pages` has no KB column | Returned in the ingest API response only. | Reported. |
| DOCX page numbers approximate | Passage locations. | Accepted. |
| `validate_upload` heuristics; no zip-bomb protection (PDF, PPTX) | KB upload acceptance. | Reused unchanged. Not fixed. |
| Audit written after save | An audit failure leaves a saved change and a 500. | Same pattern as earlier tasks. |
| Departure: ingestion is synchronous in the API request (design says worker) | Large files hold the request. | Reported. |
| Departure: original files are not stored in Cloud Storage | No re-download of the source. | Reported. |
| Departure: RRF score normalized to [0,1]; `RELEVANCE_THRESHOLD` default 0.0 | Design gives no scale; nothing is dropped by default. | Reported. |
| `hnsw.iterative_scan` needs pgvector 0.8+ | On older servers filtered queries can return fewer than 50 candidates. | A warning is logged when the setting is unavailable. |
