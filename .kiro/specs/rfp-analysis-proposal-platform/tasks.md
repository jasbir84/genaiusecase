# Implementation Plan: Intelligent RFP Analysis & Proposal Automation Platform

## Overview

The plan builds the Python backend first, in dependency order: foundation, upload and parsing, requirement extraction, knowledge ingestion and retrieval, response generation, review, compliance matrix and proposal export, and quality reporting. It then adds the React frontend and end-to-end verification. Tasks marked with `*` are optional tests that can be skipped for a faster first version. Property tests use `hypothesis` with at least 100 examples, and LLM and embedding providers are replaced by deterministic fakes.

## Tasks

- [x] 1. Set up foundation: project skeleton, providers, access control, audit, jobs
  - [x] 1.1 Create the Python project skeleton and database schema
    - Create the FastAPI app, configuration loading, layered package structure (api, services, infrastructure), and test setup with `pytest` and `hypothesis`
    - Write PostgreSQL migrations (with pgvector, HNSW and GIN indexes) for all tables and enumerations in the design
    - Add Terraform for the Google Cloud resources: Cloud Run services, Cloud SQL with private IP, Cloud Storage buckets, Cloud KMS keys, Cloud Tasks queue, Secret Manager, service accounts, and Artifact Registry, plus a Cloud Build pipeline
    - _Requirements: 1.1, 5.1, 12.6_
  - [x] 1.2 Implement `LLMProvider` and `EmbeddingProvider` interfaces
    - Define the interfaces, a deterministic fake for each, and Vertex AI adapters (Gemini and text embeddings) configured by environment variables
    - Add retry with exponential backoff (up to 3 attempts) for rate-limit and timeout errors
    - _Requirements: 7.8, 12.7_
  - [x] 1.3 Implement Access_Control
    - Add OIDC token verification, user and role mapping, `require_role`, and `require_project_member` dependencies
    - Enforce the permission table and return HTTP 403 on denial
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.8_
  - [x]* 1.4 Write property test for the role permission matrix
    - **Property 24: Role permission matrix is enforced**
    - **Validates: Requirements 12.2, 12.3, 12.5**
  - [x] 1.5 Implement AuditService and the audit query endpoint
    - Write to an append-only `audit_log` table, with a database role that has only `INSERT` and `SELECT`
    - Record denied actions and support filters by user, action, project, and date range
    - _Requirements: 12.8, 13.1, 13.3, 13.4_
  - [x]* 1.6 Write property test for audit filtering
    - **Property 25: Audit filtering is exact**
    - **Validates: Requirements 13.3**
  - [x] 1.7 Implement the Cloud Tasks job queue, worker endpoint, and `jobs` table
    - Support job status, progress, per-item commit, failure recording, and resume from the failed item
    - _Requirements: 14.4, 14.5_
  - [x]* 1.8 Write property test for job failure and resume
    - **Property 26: Failed jobs keep completed work and resume without repetition**
    - **Validates: Requirements 14.5**

- [x] 2. Checkpoint: foundation (includes Google Cloud infrastructure from task 1.1)
  - Ensure all tests pass, ask the user if questions arise.

- [x] 3. Implement projects and RFP upload
  - [x] 3.1 Implement the Cloud Storage client and project creation API
    - Store and fetch files in KMS-encrypted buckets, create projects with unique identifiers, and manage project members
    - _Requirements: 1.1, 12.5, 12.6_
  - [x]* 3.2 Write property test for project creation
    - **Property 2: Created projects are retrievable and have unique identifiers**
    - **Validates: Requirements 1.1**
  - [x] 3.3 Implement upload validation and the upload endpoint
    - Detect format by magic bytes, enforce the 50 MB limit, map `UnsupportedFormat`, `FileTooLarge`, `EncryptedFile`, and `CorruptFile` to user-facing messages, and enqueue a parse job
    - Allow additional files to be added to an existing project
    - _Requirements: 1.2, 1.3, 1.4, 1.5, 1.6_
  - [x]* 3.4 Write property test for upload validation
    - **Property 1: Upload validation accepts exactly the allowed files**
    - **Validates: Requirements 1.3, 1.4**

- [ ] 4. Implement RFP parsing
  - [ ] 4.1 Implement format handlers and OCR fallback
    - Add a Document AI handler for PDF (layout and OCR) and DOCX and XLSX handlers that extract text, headings, lists, and tables
    - Record unreadable pages instead of failing the whole file
    - _Requirements: 2.1, 2.4_
  - [ ] 4.2 Implement the section outline builder and the parse job
    - Build the `Section` tree with source file and page or sheet location, store it, expose job status and the outline endpoint
    - _Requirements: 2.2, 2.3, 2.5, 2.6_
  - [ ]* 4.3 Write property test for outline order and locations
    - **Property 3: Parsed outline preserves order and records locations**
    - **Validates: Requirements 2.2, 2.3**

- [ ] 5. Implement requirement extraction and RFP summary
  - [ ] 5.1 Implement the Requirement_Extractor
    - Extract section by section with schema-validated JSON output, one repair retry, keyword-based mandatory detection where the stricter value wins, and source references
    - _Requirements: 3.1, 3.2, 3.3, 3.4_
  - [ ]* 5.2 Write property test for well-formed Requirements
    - **Property 4: Extracted Requirements are well-formed**
    - **Validates: Requirements 3.2, 3.4**
  - [ ]* 5.3 Write property test for mandatory detection
    - **Property 5: Mandatory detection follows the keyword rules**
    - **Validates: Requirements 3.3**
  - [ ] 5.4 Implement Requirement management and re-extraction
    - Add endpoints to edit, add, merge, split, and delete Requirements with audit entries, and merge re-extraction results without touching user-edited Requirements
    - Return original RFP text with each Requirement
    - _Requirements: 3.5, 3.6, 3.7_
  - [ ]* 5.5 Write property test for re-extraction
    - **Property 6: Re-extraction never changes user-edited Requirements**
    - **Validates: Requirements 3.7**
  - [ ]* 5.6 Write property test for audited edits
    - **Property 7: Edits are saved and audited**
    - **Validates: Requirements 3.6, 13.1**
  - [ ] 5.7 Implement the RFP summary
    - Generate objective, scope, technology expectations, deadlines, evaluation criteria, and contract terms with source links, set missing items to `NOT_FOUND`, and keep generated values when a user edits
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5_
  - [ ]* 5.8 Write property test for summary items
    - **Property 8: Summary items are complete and keep generated values**
    - **Validates: Requirements 4.3, 4.4, 4.5**

- [ ] 6. Checkpoint: RFP analysis
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 7. Implement knowledge base ingestion
  - [ ] 7.1 Implement the Knowledge_Ingestor
    - Extract text from PDF, DOCX, PPTX, XLSX, and Markdown, chunk into Passages of about 300 to 500 tokens with 50-token overlap, embed and index them
    - Require a category, store optional metadata, skip duplicates by SHA-256 hash, and record failure reasons
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5_
  - [ ]* 7.2 Write property test for idempotent ingestion
    - **Property 9: Ingesting identical content is idempotent**
    - **Validates: Requirements 5.3, 5.5**
  - [ ] 7.3 Implement version replacement, deletion, and document status
    - Replace and delete in single transactions, support `ACTIVE`, `EXPIRED`, and `DEPRECATED` status, and expose Administrator-only endpoints
    - _Requirements: 5.6, 5.7, 5.8_
  - [ ]* 7.4 Write property test for replacement and deletion
    - **Property 10: Version replacement and deletion leave no stale Passages**
    - **Validates: Requirements 5.6, 5.7**

- [ ] 8. Implement knowledge retrieval
  - [ ] 8.1 Implement the Retriever
    - Run vector and full-text search with SQL filters for category, industry, technology, document status, and user access, merge with reciprocal rank fusion, apply the relevance threshold, and return up to 10 results with required fields
    - Fall back to full-text only when embeddings are unavailable
    - Add the free-text query endpoint
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 5.8_
  - [ ]* 8.2 Write property test for retrieval results
    - **Property 11: Retrieval results are bounded, ordered, complete, and filtered**
    - **Validates: Requirements 6.1, 6.2, 6.3**
  - [ ]* 8.3 Write property test for status and access filtering
    - **Property 12: Retrieval respects document status and user access**
    - **Validates: Requirements 5.8, 6.6**

- [ ] 9. Checkpoint: knowledge base and retrieval
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 10. Implement response generation
  - [ ] 10.1 Implement the Response_Generator core
    - Build the prompt from the Requirement and Passages, parse structured output, remove invalid Passage IDs, move unsupported claims to `unsupported_claims`, and return the fixed "no supporting knowledge" draft without an LLM call when no Passages are retrieved
    - Apply tone and length options and suggest a compliance status
    - _Requirements: 7.1, 7.2, 7.3, 7.5, 10.3_
  - [ ]* 10.2 Write property test for citation validation
    - **Property 13: Generated drafts contain only validated citations**
    - **Validates: Requirements 7.2**
  - [ ] 10.3 Implement the confidence scoring function
    - Use configurable `HIGH_SCORE` and `MEDIUM_SCORE` thresholds and the unsupported-claim count
    - _Requirements: 7.4_
  - [ ]* 10.4 Write property test for confidence scoring
    - **Property 14: Confidence scoring is total and monotonic**
    - **Validates: Requirements 7.4**
  - [ ] 10.5 Implement batch generation, refinement, and failure handling
    - Generate only for Requirements without drafts as a resumable job, create a new version on refinement, and mark drafts `FAILED` with a retry action on LLM errors
    - _Requirements: 7.6, 7.7, 7.8, 14.4, 14.5_
  - [ ]* 10.6 Write property test for batch generation
    - **Property 15: Batch generation fills only the gaps**
    - **Validates: Requirements 7.6**

- [ ] 11. Implement review workflow and citations
  - [ ] 11.1 Implement versions, status machine, comments, and assignment
    - Save each edit as a `DraftVersion` with author and timestamp, support restore, enforce allowed status transitions and approval roles, use optimistic locking (HTTP 409 on conflict), add comments, and add assignees with an assignee filter
    - Record approvals in the Audit_Log
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7_
  - [ ]* 11.2 Write property test for version history
    - **Property 16: Draft history is append-only and restorable**
    - **Validates: Requirements 7.7, 9.1, 9.6**
  - [ ]* 11.3 Write property test for status transitions
    - **Property 17: Draft status transitions follow the allowed table**
    - **Validates: Requirements 9.4, 9.5, 12.4**
  - [ ] 11.4 Implement the citation detail endpoint and stale-citation warning
    - Return the cited Passage, source document link, and effective date, compute the stale warning at read time, and set `needs_review` when a Citation is removed
    - _Requirements: 8.1, 8.2, 8.3, 8.4_
  - [ ]* 11.5 Write property test for the stale-citation warning
    - **Property 18: Stale citation warning matches document state**
    - **Validates: Requirements 8.3**
  - [ ]* 11.6 Write property test for the assignee filter
    - **Property 19: Assignee filter returns exactly the matching Requirements**
    - **Validates: Requirements 9.7**

- [ ] 12. Implement compliance matrix and proposal assembly
  - [ ] 12.1 Implement the Compliance_Matrix and dashboard count
    - Create one row per Requirement with default `NOT_ASSESSED`, allow audited status changes, and count mandatory Requirements that are not `COMPLIANT`
    - _Requirements: 10.1, 10.2, 10.4, 10.6_
  - [ ]* 12.2 Write property test for the matrix
    - **Property 20: Compliance matrix mirrors the Requirements**
    - **Validates: Requirements 10.1, 10.2, 10.6**
  - [ ] 12.3 Implement the XLSX matrix export
    - Use `openpyxl` and a reader for round-trip verification
    - _Requirements: 10.5_
  - [ ]* 12.4 Write property test for the matrix export round trip
    - **Property 21: Matrix export round trip**
    - **Validates: Requirements 10.5**
  - [ ] 12.5 Implement the Proposal_Assembler and templates
    - Build the required sections, include only `APPROVED` drafts, list the rest as pending, and apply an Administrator-configured template's order, styles, and standard content
    - _Requirements: 11.1, 11.2, 11.3_
  - [ ]* 12.6 Write property test for approved-only assembly
    - **Property 22: Proposal includes exactly the approved responses**
    - **Validates: Requirements 11.1, 11.2**
  - [ ]* 12.7 Write property test for template ordering
    - **Property 23: Template section order is applied**
    - **Validates: Requirements 11.3**
  - [ ] 12.8 Implement proposal export and executive summary generation
    - Export DOCX with `python-docx` and PDF through headless LibreOffice, require `confirm_pending=true` when pending Requirements exist, and generate the executive summary from the RFP summary and approved drafts only
    - Record exports in the Audit_Log
    - _Requirements: 11.4, 11.5, 11.6, 11.7, 13.1_

- [ ] 13. Implement quality feedback and reporting
  - [ ] 13.1 Implement ratings and edit-distance recording
    - Save helpful or not helpful ratings, and store the normalized edit distance on each edit
    - _Requirements: 15.1, 15.2_
  - [ ]* 13.2 Write property test for edit distance
    - **Property 27: Edit distance is a bounded metric**
    - **Validates: Requirements 15.2**
  - [ ] 13.3 Implement the quality report and evaluation run
    - Report helpful rate, unedited approval rate, and confidence distribution, and run evaluation sets reporting retrieval hit rate and answer similarity
    - Add generation audit entries with Requirement ID, Passage IDs, and model identifier
    - _Requirements: 13.2, 15.3, 15.4_
  - [ ]* 13.4 Write property test for the quality report
    - **Property 28: Quality report equals aggregates over raw data**
    - **Validates: Requirements 15.3**

- [ ] 14. Implement the React frontend
  - [ ] 14.1 Build the app shell, login, project list, upload, and outline screens
    - Show parse status and progress, upload errors, and the section outline
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 2.5, 2.6, 14.4_
  - [ ] 14.2 Build the Requirements and RFP summary screens
    - Show requirements beside original RFP text, support edit, merge, split, assign, filter, and show "Not found in RFP" items with source links
    - _Requirements: 3.5, 3.6, 4.3, 4.4, 4.5, 9.7_
  - [ ] 14.3 Build the knowledge base admin and retrieval search screens
    - Add upload with category and metadata, failure reasons, duplicate notices, status changes, filters, and the "no relevant knowledge found" message
    - _Requirements: 5.2, 5.3, 5.4, 5.5, 6.3, 6.5_
  - [ ] 14.4 Build the draft review screen
    - Show draft, Confidence_Indicator, Citations with passage and effective date, stale and needs-review warnings, version history and restore, comments, approval, and ratings
    - _Requirements: 7.4, 8.1, 8.2, 8.3, 8.4, 9.2, 9.3, 9.4, 9.6, 15.1_
  - [ ] 14.5 Build the compliance matrix, dashboard, and proposal export screens
    - Show the mandatory non-compliant count, matrix editing and XLSX export, proposal assembly, and the pending-Requirements warning before DOCX or PDF export
    - _Requirements: 10.4, 10.5, 10.6, 11.4, 11.5, 11.6_
  - [ ] 14.6 Build the audit log and quality report screens
    - Add audit filters and the quality report, restricted to Administrators
    - _Requirements: 13.3, 15.3_

- [ ] 15. Verify end to end
  - [ ] 15.1 Write integration tests against PostgreSQL with pgvector and local object storage
    - Cover upload to parse and extraction, ingestion to retrieval, generation to approval, and assembly to DOCX and PDF export using recorded LLM fixtures
    - Cover examples for authentication, ingestion rules, OCR, and the edge cases for empty retrieval, no supporting Passages, LLM failure and retry, and blocked export with pending Requirements
    - _Requirements: 1.2, 2.1, 2.4, 5.1, 6.5, 7.1, 7.3, 7.8, 11.4, 11.5, 11.6, 12.1_
  - [ ]* 15.2 Write Playwright end-to-end flows for the main user journey
    - _Requirements: 14.4_
  - [ ]* 15.3 Write Locust performance tests for the Req 14 targets
    - Check 100-page parse under 3 minutes, retrieval under 3 seconds, one draft under 30 seconds, with 25 concurrent users
    - _Requirements: 14.1, 14.2, 14.3, 14.6_

- [ ] 16. Final checkpoint
  - Ensure all tests pass, ask the user if questions arise.

## Task Dependency Graph

```json
{
"waves": [
  { "id": 0, "tasks": ["1.1"] },
  { "id": 1, "tasks": ["1.2", "1.3", "1.5", "1.7"] },
  { "id": 2, "tasks": ["1.4", "1.6", "1.8", "3.1"] },
  { "id": 3, "tasks": ["2", "3.2", "3.3", "4.1", "7.1"] },
  { "id": 4, "tasks": ["3.4", "4.2", "7.2", "7.3", "8.1"] },
  { "id": 5, "tasks": ["4.3", "5.1", "7.4", "8.2", "8.3"] },
  { "id": 6, "tasks": ["5.2", "5.3", "5.4", "5.7", "9", "10.1"] },
  { "id": 7, "tasks": ["5.5", "5.6", "5.8", "6", "10.2", "10.3", "11.1", "12.1"] },
  { "id": 8, "tasks": ["10.4", "10.5", "11.2", "11.3", "11.4", "12.2", "12.3", "12.5", "13.1"] },
  { "id": 9, "tasks": ["10.6", "11.5", "11.6", "12.4", "12.6", "12.7", "12.8", "13.2", "13.3"] },
  { "id": 10, "tasks": ["13.4", "14.1", "14.2", "14.3", "14.4", "14.5", "14.6"] },
  { "id": 11, "tasks": ["15.1"] },
  { "id": 12, "tasks": ["15.2", "15.3"] },
  { "id": 13, "tasks": ["16"] }
]
}
```

## Notes

- Tasks marked with `*` are optional and can be skipped for a faster first version.
- Each property test references one design property and the requirements it validates.
- LLM output quality (Requirements 3.1, 4.1, 4.2) is checked with the evaluation runs from task 13.3, not with unit tests.
- Checkpoints (tasks 2, 6, 9, and 16) pause for the user to confirm that tests pass before the next stage starts.
