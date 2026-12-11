# Design Document

## Overview

The Platform is a web application with a Python backend that turns an uploaded RFP into a reviewed proposal draft. The flow has five stages: parse the RFP, extract Requirements, retrieve organizational knowledge, generate cited Draft_Responses with an LLM, and assemble approved responses into a DOCX or PDF proposal.

### Key Decisions

| Decision | Choice | Reason |
|---|---|---|
| Backend language and framework | Python 3.12, FastAPI | Strong document-processing and LLM ecosystem; async support for long-running jobs. |
| Frontend | React with TypeScript | Split-view review screens (RFP text, requirement, draft, citations) are interactive. |
| Cloud platform | Google Cloud | Chosen by the user. |
| Compute | Cloud Run: one service for the API and one worker service for background jobs | Serverless containers, scale to zero, no cluster to manage. |
| Primary datastore | Cloud SQL for PostgreSQL 16 with the pgvector extension | One store for relational data, full-text search, and vector search. Keeps the SQL-based design and the property tests unchanged. |
| File storage | Cloud Storage buckets with customer-managed encryption keys (Cloud KMS) | Holds original files and exports, encrypted at rest (Req 12.6). |
| Retrieval | Hybrid: pgvector similarity plus Postgres full-text, merged with reciprocal rank fusion | Technical RFPs contain exact terms (product names, standards) that pure vector search misses. |
| LLM access | `LLMProvider` interface with a Vertex AI Gemini adapter (default) | Vertex AI does not use customer data to train models, which supports Req 12.7. The interface still allows a mock in tests. Model identifier is configuration. |
| Embeddings | `EmbeddingProvider` interface with a Vertex AI text embedding adapter | Same reason. |
| Long-running work | Cloud Tasks pushes jobs to the worker Cloud Run service. A `jobs` table holds status | Parsing, ingestion, and batch generation exceed request timeouts (Req 14.4, 14.5). Cloud Tasks gives retries and rate limits without running Redis. |
| Grounding | The model receives only retrieved Passages and must cite them by ID. A post-generation validator removes or flags claims that cite unknown IDs | Enforces Req 7.2 and 7.3 in code instead of relying on the prompt alone. |
| Authentication | Identity-Aware Proxy in front of the web app, or Identity Platform with OpenID Connect, federated to the organization's identity provider | Avoids storing passwords. Roles come from the Platform's user table. |
| Document parsing | Document AI (Layout Parser and OCR processors) for PDF and scanned files, with `python-docx`, `openpyxl`, and `python-pptx` for Office formats | Managed OCR and layout detection replace self-hosted Tesseract. Office formats need no cloud service. |
| Secrets and observability | Secret Manager, Cloud Logging, Cloud Monitoring | Secrets stay out of code. Logs and metrics support the Req 14 targets. |
| Network and access | Private IP for Cloud SQL through a Serverless VPC connector, least-privilege service accounts per Cloud Run service | Limits blast radius. |
| Delivery | Artifact Registry, Cloud Build, Terraform for infrastructure | Repeatable deploys. |

### Google Cloud Mapping to Components

| Component | Google Cloud service |
|---|---|
| Web UI (React) | Cloud Run, or Cloud Storage with Cloud CDN for static hosting |
| API and workers | Cloud Run |
| RFP_Parser, Knowledge_Ingestor | Document AI plus Python libraries, running in the worker |
| Requirement_Extractor, Response_Generator | Vertex AI Gemini |
| Knowledge_Base, relational data, Audit_Log | Cloud SQL for PostgreSQL with pgvector |
| Original files, exports | Cloud Storage |
| Job queue | Cloud Tasks |
| Access_Control | Identity-Aware Proxy or Identity Platform |
| Encryption | Cloud KMS keys, TLS everywhere |

Vertex AI Search and Vertex AI RAG Engine were considered as managed retrieval. They are not used because the design needs SQL-level filters, per-user access scoping, document-status exclusion, and deterministic behavior that the property tests check. They remain an option behind the `Retriever` interface.

Assumptions carried from the requirements: internal users only, English content, file-based knowledge ingestion, no external repository integrations in this version.

## Architecture

```mermaid
flowchart LR
  UI[React Web UI] --> API[FastAPI Backend]
  API --> AC[Access_Control]
  API --> PG[(PostgreSQL + pgvector)]
  API --> OBJ[(Object Storage)]
  API --> Q[[Job Queue]]
  Q --> W[Workers]
  W --> RP[RFP_Parser]
  W --> RE[Requirement_Extractor]
  W --> KI[Knowledge_Ingestor]
  W --> RG[Response_Generator]
  W --> PA[Proposal_Assembler]
  RG --> RT[Retriever]
  RT --> PG
  KI --> PG
  RE --> LLM[LLMProvider]
  RG --> LLM
  KI --> EMB[EmbeddingProvider]
  RT --> EMB
  API --> AUD[Audit_Log]
  AUD --> PG
```

### Main Flow: from upload to response

```mermaid
sequenceDiagram
  participant C as Consultant
  participant API
  participant W as Worker
  participant R as Retriever
  participant L as LLMProvider
  C->>API: Upload RFP
  API->>W: enqueue parse job
  W->>W: parse, outline, extract Requirements
  C->>API: Generate Draft_Response(requirement)
  API->>W: enqueue generation job
  W->>R: retrieve(requirement, user)
  R-->>W: ranked Passages
  W->>L: prompt(requirement, Passages)
  L-->>W: answer with passage IDs
  W->>W: validate Citations, score Confidence_Indicator
  W-->>API: save Draft_Response, audit entry
  API-->>C: draft with Citations
```

### Layering

- **API layer**: HTTP routes, request validation, role checks, and job submission. Contains no business logic.
- **Service layer**: One module per component (parser, extractor, ingestor, retriever, generator, assembler). Each is plain Python with injected dependencies, so it can be tested without a network.
- **Infrastructure layer**: Database repositories, object storage client, queue client, and LLM and embedding adapters.

## Components and Interfaces

### Access_Control (Req 12)

- OIDC login. Each request carries a bearer token that is verified and mapped to a `User` with one `Role`.
- `require_role(*roles)` dependency guards routes. A denied call returns HTTP 403 and writes an `ACCESS_DENIED` Audit_Log entry (12.8).
- `require_project_member(project_id)` enforces project membership when a project has a member list (12.5).
- Permission table:

| Action | Consultant | Reviewer | Administrator |
|---|---|---|---|
| Create project, upload RFP, edit Requirements, generate and edit drafts | Yes | Yes | Yes |
| Comment on drafts | Yes | Yes | Yes |
| Approve or reject drafts | No | Yes | Yes |
| Manage Knowledge_Base, templates, users, view Audit_Log and quality report | No | No | Yes |

### RFP_Parser (Req 1, 2)

```python
class RFPParser(Protocol):
    def parse(self, file: StoredFile) -> ParsedDocument: ...
```

- Selects a format handler by file type (magic bytes, not only extension).
- PDF files are sent to Document AI for layout and OCR. Pages with no extractable text are handled by the OCR processor (2.4).
- Builds a `Section` tree from heading styles (DOCX), font-size and numbering heuristics (PDF), or sheet and header rows (XLSX). Each `Section` keeps `source_file`, `page_or_sheet`, and `order` (2.2, 2.3).
- Raises `UnsupportedFormat`, `FileTooLarge`, `EncryptedFile`, or `CorruptFile`. The upload route maps these to the user-facing messages in 1.3 to 1.5.

### Requirement_Extractor (Req 3, 4)

```python
class RequirementExtractor(Protocol):
    def extract(self, doc: ParsedDocument, existing: list[Requirement]) -> list[Requirement]: ...
    def summarize(self, doc: ParsedDocument) -> RFPSummary: ...
```

- Processes the document section by section. For each section the LLM returns structured JSON (text, type, mandatory flag, source span). Output is validated against a JSON schema. A failed validation triggers one retry, then the section is marked `extraction_failed` and reported.
- Mandatory detection combines LLM judgment with a keyword rule set (`shall`, `must`, `required` versus `should`, `may`, `optional`). When they disagree, the stricter value (mandatory) wins and the Requirement is marked for review.
- Re-extraction merges by source span. Requirements where `user_edited = true` are never overwritten or removed (3.7).
- `summarize` produces the objective, scope, technology expectations, deadlines, evaluation criteria, and contract terms. Missing items are set to `NOT_FOUND`, which the UI shows as "Not found in RFP" (4.3). Each item stores a source section reference (4.4). A user edit is stored in `edited_value`, and the generated value is retained (4.5).

### Knowledge_Ingestor (Req 5)

```python
class KnowledgeIngestor(Protocol):
    def ingest(self, file: StoredFile, category: DocCategory, meta: DocMeta) -> KnowledgeDocument: ...
    def replace_version(self, doc_id: UUID, file: StoredFile) -> KnowledgeDocument: ...
    def delete(self, doc_id: UUID) -> None: ...
```

- Computes a SHA-256 of the file content. If a document with the same hash exists, ingestion is skipped and the existing document is returned with a `duplicate` notice (5.5).
- Chunking: split by section, then by paragraphs into Passages of about 300 to 500 tokens with a 50-token overlap. Each Passage stores its location.
- `replace_version` writes the new Passages and removes the old ones in one transaction (5.7). `delete` removes the document and its Passages in one transaction (5.6).
- A document status of `ACTIVE`, `EXPIRED`, or `DEPRECATED` is stored on the document. Retrieval filters on `ACTIVE` (5.8).
- Ingestion failures set status `FAILED` with a reason (5.4).

### Retriever (Req 6)

```python
class Retriever(Protocol):
    def retrieve(self, query: str, user: User, filters: RetrievalFilters, k: int = 10) -> list[ScoredPassage]: ...
```

- Runs vector search and full-text search, each limited by `filters` and by the user's access scope, then merges with reciprocal rank fusion and truncates to `k` (6.1, 6.6).
- Filters (category, industry, technology) are applied as SQL `WHERE` conditions before ranking, and combine with AND (6.3).
- Results below `RELEVANCE_THRESHOLD` (configuration) are dropped. An empty result is a normal response that the UI shows as "no relevant knowledge found" (6.5).
- Each `ScoredPassage` carries document name, category, location, and score (6.2).
- For a Requirement, the query is the Requirement text. A free-text query uses the same path (6.4).

### Response_Generator (Req 7, 8, 10.3)

```python
class ResponseGenerator(Protocol):
    def generate(self, req: Requirement, opts: GenOptions) -> DraftResponse: ...
    def refine(self, draft: DraftResponse, instruction: str) -> DraftResponse: ...
    def generate_batch(self, project_id: UUID, opts: GenOptions) -> JobId: ...
    def executive_summary(self, project_id: UUID) -> str: ...
```

- Steps for `generate`: retrieve Passages; build the prompt; call the LLM; parse structured output `{answer, claims[{text, passage_ids}], suggested_compliance}`; validate; score confidence; save.
- Validation removes any `passage_id` that was not in the retrieved set. A claim about capability, experience, or product with no valid `passage_id` is removed from the answer and listed in `unsupported_claims` (7.2).
- If no Passages are retrieved, the generator skips the LLM call and returns a fixed "no supporting knowledge found" draft with confidence Low and compliance suggestion `NOT_ASSESSED` (7.3).
- Confidence rule (deterministic, configurable): High if at least 3 Passages at or above `HIGH_SCORE` and no unsupported claims; Medium if at least 1 Passage at or above `MEDIUM_SCORE` and at most one unsupported claim; otherwise Low (7.4).
- `GenOptions` holds tone and length (7.5). `refine` creates a new version and keeps the old one (7.7). `generate_batch` skips Requirements that already have a draft (7.6).
- LLM errors and timeouts set the draft status to `FAILED` and keep a retry action (7.8). Calls use exponential backoff for rate-limit errors, up to 3 attempts.
- `executive_summary` uses the RFP summary and Approved drafts only (11.7).

### Review workflow (Req 8, 9)

- Draft status machine: `DRAFT -> IN_REVIEW -> APPROVED | REJECTED`. Editing an `APPROVED` draft returns it to `DRAFT` (9.5). `REJECTED` drafts can be edited, which returns them to `DRAFT`.
- Every edit creates a `DraftVersion` row with author and timestamp (9.1). Restore creates a new version copied from an earlier one (9.6).
- Comments are stored per draft (9.3). Assignment is a nullable `assignee_id` on the Requirement with a list filter (9.7).
- Citation view resolves a `Citation` to its Passage and source document, and returns the document effective date (8.1, 8.2). A draft whose Citation points to a deleted or non-ACTIVE document gets a `stale_citation` warning computed at read time (8.3). Removing a Citation sets `needs_review = true` (8.4).

### Compliance matrix (Req 10)

- A row exists for each Requirement. Default status is `NOT_ASSESSED` (10.2). Generation writes a suggested status, which a user can accept or change. Every change is audited (10.4).
- Export builds an XLSX with `openpyxl` (10.5).
- Dashboard counts mandatory Requirements whose status is not `COMPLIANT` (10.6).

### Proposal_Assembler (Req 11)

```python
class ProposalAssembler(Protocol):
    def assemble(self, project_id: UUID, template: Template | None) -> ProposalDraft: ...
    def export(self, proposal: ProposalDraft, fmt: Literal["docx", "pdf"]) -> StoredFile: ...
```

- `assemble` creates sections in this order unless a template overrides it: executive summary, understanding of the customer need, proposed solution, responses to Requirements, Compliance_Matrix (11.1, 11.3).
- Only `APPROVED` drafts are included. Other Requirements are listed in a `pending` collection (11.2).
- `export` renders DOCX with `python-docx`. PDF is produced by converting the DOCX with LibreOffice in headless mode (11.4, 11.5).
- If `pending` is not empty, the export endpoint first returns the pending list with a confirmation requirement. The export proceeds only when the client re-sends with `confirm_pending=true` (11.6).

### Audit_Log (Req 13)

- `AuditService.record(actor, action, target, details)` writes to an append-only `audit_log` table. The application database role has `INSERT` and `SELECT` only on that table (13.4).
- Generation entries include the Requirement ID, Passage IDs, and model identifier (13.2).
- The query endpoint supports filters by user, action, project, and date range (13.3).

### Quality feedback (Req 15)

- `POST /drafts/{id}/rating` stores helpful or not helpful (15.1).
- On each edit, the system stores a normalized edit distance between the previous and new text (15.2).
- The quality report aggregates helpful rate, share of drafts approved with zero edits, and Confidence_Indicator counts (15.3).
- The evaluation run takes a set of Requirements with reference answers, generates drafts, and reports retrieval hit rate (reference source Passage appears in the top 10) and answer similarity to the reference using embedding cosine similarity (15.4).

### REST API summary

| Method and path | Purpose | Requirements |
|---|---|---|
| `POST /projects` | Create project | 1.1 |
| `POST /projects/{id}/files` | Upload RFP file, start parse job | 1.2 to 1.6, 2 |
| `GET /projects/{id}/outline` | Section outline | 2.6 |
| `GET/POST/PATCH/DELETE /projects/{id}/requirements` | Manage Requirements | 3 |
| `POST /projects/{id}/requirements/reextract` | Re-extraction | 3.7 |
| `GET/PATCH /projects/{id}/summary` | RFP summary | 4 |
| `POST /kb/documents`, `PUT /kb/documents/{id}`, `DELETE /kb/documents/{id}` | Knowledge management | 5 |
| `POST /retrieve` | Retrieval | 6 |
| `POST /requirements/{id}/draft`, `POST /projects/{id}/drafts/batch` | Generate | 7 |
| `GET /citations/{id}` | Citation detail | 8 |
| `PATCH /drafts/{id}`, `POST /drafts/{id}/comments`, `POST /drafts/{id}/approve` | Review | 9 |
| `GET /projects/{id}/matrix`, `GET /projects/{id}/matrix.xlsx` | Compliance matrix | 10 |
| `POST /projects/{id}/proposal`, `POST /proposals/{id}/export` | Assemble and export | 11 |
| `GET /audit` | Audit query | 13 |
| `GET /jobs/{id}` | Job status and progress | 2.5, 14.4, 14.5 |
| `POST /drafts/{id}/rating`, `GET /quality`, `POST /quality/evaluations` | Quality | 15 |

## Data Models

```mermaid
erDiagram
  USER ||--o{ PROJECT_MEMBER : joins
  PROJECT ||--o{ PROJECT_MEMBER : has
  PROJECT ||--o{ RFP_FILE : contains
  RFP_FILE ||--o{ SECTION : parsed_into
  PROJECT ||--o{ REQUIREMENT : has
  SECTION ||--o{ REQUIREMENT : source_of
  REQUIREMENT ||--o{ DRAFT_RESPONSE : answered_by
  DRAFT_RESPONSE ||--o{ DRAFT_VERSION : versions
  DRAFT_RESPONSE ||--o{ CITATION : cites
  DRAFT_RESPONSE ||--o{ COMMENT : has
  PASSAGE ||--o{ CITATION : referenced_by
  KNOWLEDGE_DOCUMENT ||--o{ PASSAGE : split_into
  PROJECT ||--o{ PROPOSAL_DRAFT : produces
  PROJECT ||--o{ JOB : runs
```

Key tables and fields:

| Table | Fields |
|---|---|
| `users` | id, email, name, role (`CONSULTANT`, `REVIEWER`, `ADMIN`) |
| `projects` | id, name, customer_name, created_by, created_at |
| `project_members` | project_id, user_id |
| `rfp_files` | id, project_id, name, storage_key, format, size_bytes, parse_status, failure_reason |
| `sections` | id, file_id, parent_id, title, text, page_or_sheet, order |
| `requirements` | id, project_id, section_id, text, type, mandatory, source_span, assignee_id, user_edited, compliance_status, needs_review |
| `rfp_summary_items` | id, project_id, key, generated_value, edited_value, source_section_id |
| `knowledge_documents` | id, name, category, industry, technology, owner, effective_date, status, content_hash, version, failure_reason |
| `passages` | id, document_id, text, location, embedding (vector), tsv (tsvector) |
| `draft_responses` | id, requirement_id, status, current_version_id, confidence, suggested_compliance, unsupported_claims, needs_review, rating |
| `draft_versions` | id, draft_id, text, author_id, created_at, model_id, edit_distance |
| `citations` | id, draft_id, passage_id |
| `comments` | id, draft_id, author_id, text, created_at |
| `proposal_drafts` | id, project_id, template_id, sections (JSON), pending_requirement_ids, created_at |
| `templates` | id, name, section_order (JSON), style_ref, standard_content (JSON) |
| `jobs` | id, type, status, progress, total, error, created_by |
| `audit_log` | id, ts, actor_id, action, target_type, target_id, details (JSON) |

Enumerations: `RequirementType = functional | non_functional | compliance | commercial | submission_instruction`; `ComplianceStatus = COMPLIANT | PARTIAL | NON_COMPLIANT | NOT_ASSESSED`; `DraftStatus = DRAFT | IN_REVIEW | APPROVED | REJECTED | FAILED`; `Confidence = HIGH | MEDIUM | LOW`; `DocCategory = past_proposal | solution_document | case_study | product_datasheet | security_compliance | pricing_guideline`.

Passages inherit access scope from their document. Indexes: HNSW on `passages.embedding`, GIN on `passages.tsv`, B-tree on `knowledge_documents(status, category, industry, technology)`.

## Error Handling

| Situation | Handling |
|---|---|
| Unsupported format, oversize file (50 MB), encrypted or corrupt file | Reject with a specific error code and message. Parse status set to `FAILED` with reason where a file was stored (1.3 to 1.5). |
| OCR fails on a page | Page is recorded as `unreadable`. The rest of the file is parsed, and the UI lists unreadable pages. |
| LLM returns invalid JSON | One retry with a repair prompt. If it still fails, the section or draft is marked failed and can be retried (3, 7.8). |
| LLM timeout, rate limit, or outage | Backoff and up to 3 attempts, then `FAILED` state with retry action (7.8). |
| Embedding service outage during retrieval | Fall back to full-text search only, and show a notice that results may be less complete. |
| Ingestion fails | Document status `FAILED` with reason (5.4). |
| Job fails partway | Completed items are committed per item. The job records the failed item and can resume from it (14.5). |
| Permission denied | HTTP 403 and Audit_Log entry (12.8). |
| Export with pending Requirements | Pending list returned. Export needs explicit confirmation (11.6). |
| Concurrent edits to one draft | Optimistic locking on `draft_versions` using the expected current version ID. A conflict returns HTTP 409 with the latest version. |

Security measures not tied to one component: TLS for all traffic, server-side encryption for object storage and database volumes (12.6), no use of LLM provider features that retain or train on submitted data, enforced by choosing provider terms and settings that disable training (12.7), secrets in a secret manager and not in code, and parameterized SQL only.

## Testing Strategy

The system uses a mix of property-based tests, example-based unit tests, integration tests, and a small set of evaluation runs for LLM quality.

- **Property-based tests** (Python `hypothesis`, at least 100 examples each) cover deterministic logic: parsing round trips, filtering, confidence scoring, citation validation, state machines, version history, matrix generation, and assembly rules. LLM and embedding providers are replaced by deterministic fakes.
- **Example-based unit tests** cover specific messages, format rejection, template application, and role permissions.
- **Integration tests** run against a real PostgreSQL with pgvector and the Cloud Storage emulator or a test bucket. Document AI and Vertex AI are called through recorded fixtures, with a small number of live runs in a test project. They cover upload to parse, ingestion to retrieval, and export to DOCX/PDF. LLM calls use recorded fixtures.
- **Smoke tests** verify configuration: KMS encryption on buckets and Cloud SQL, audit table permissions, service account roles, and that Vertex AI data-caching and logging options that retain prompts are disabled.
- **Performance tests** (Locust) check Req 14 targets: 100-page parse under 3 minutes, retrieval under 3 seconds, one draft under 30 seconds, with 25 concurrent users.
- **LLM quality evaluation** uses the evaluation feature of Req 15.4 on a curated set of past RFP requirements. These runs are tracked as metrics and are not pass or fail unit tests, because LLM output is not deterministic.
- **UI tests**: component tests for the review screens and a few end-to-end Playwright flows. Rendering is not covered by property tests.

## Correctness Properties

A property is a statement that holds for all valid inputs. Each property below maps to one `hypothesis` test with at least 100 examples, run against in-memory or test-database implementations with fake `LLMProvider` and `EmbeddingProvider`. Criteria classified as example, edge case, integration, or smoke are covered by the testing strategy above and are not repeated here. Requirements 3.1, 4.1, 4.2 and the quality of generated text are covered by the evaluation runs of Req 15.4, because LLM output is not deterministic.

### Property 1: Upload validation accepts exactly the allowed files

*For any* file with a given format and size, the upload validator accepts the file if and only if the format is PDF, DOCX, or XLSX and the size is at most 50 MB.

**Validates: Requirements 1.3, 1.4**

### Property 2: Created projects are retrievable and have unique identifiers

*For any* sequence of project creations with names and customer names, every stored project can be read back with the same name and customer name, and no two projects share an identifier.

**Validates: Requirements 1.1**

### Property 3: Parsed outline preserves order and records locations

*For any* generated document with a sequence of headings and body text, the section outline lists the headings in the same order as the source, and every section has a non-empty source file and page or sheet location.

**Validates: Requirements 2.2, 2.3**

### Property 4: Extracted Requirements are well-formed

*For any* accepted extractor output, every Requirement has a type from the defined set, a mandatory flag, and a reference to its source section. Output that fails this schema is not saved.

**Validates: Requirements 3.2, 3.4**

### Property 5: Mandatory detection follows the keyword rules

*For any* requirement text, if the text contains a mandatory keyword (`shall`, `must`, `required`) the Requirement is flagged mandatory, even when the LLM judgment says optional.

**Validates: Requirements 3.3**

### Property 6: Re-extraction never changes user-edited Requirements

*For any* set of existing Requirements, including user-edited ones, and *for any* extractor output, the set of user-edited Requirements after re-extraction is identical to the set before.

**Validates: Requirements 3.7**

### Property 7: Edits are saved and audited

*For any* edit, add, merge, split, or delete operation on Requirements, the resulting state reflects the operation and the Audit_Log contains an entry for the operation with the acting user.

**Validates: Requirements 3.6, 13.1**

### Property 8: Summary items are complete and keep generated values

*For any* summary result, each required item is either `NOT_FOUND` or has a source section reference, and after a user edit both the edited value and the original generated value are retained.

**Validates: Requirements 4.3, 4.4, 4.5**

### Property 9: Ingesting identical content is idempotent

*For any* document content, ingesting it two or more times results in exactly one Knowledge_Base document, and the stored metadata equals the metadata provided on the first ingestion.

**Validates: Requirements 5.3, 5.5**

### Property 10: Version replacement and deletion leave no stale Passages

*For any* document with Passages, after `replace_version` the Passages of the document are exactly those of the new version, and after `delete` no Passage of the document remains in the Knowledge_Base or in any retrieval result.

**Validates: Requirements 5.6, 5.7**

### Property 11: Retrieval results are bounded, ordered, complete, and filtered

*For any* corpus, query, and set of filters, the Retriever returns at most 10 Passages, in non-increasing relevance score order, every result includes source document name, category, location, and score, and every result matches all applied filters.

**Validates: Requirements 6.1, 6.2, 6.3**

### Property 12: Retrieval respects document status and user access

*For any* corpus with documents in `ACTIVE`, `EXPIRED`, and `DEPRECATED` status and *for any* user, no result comes from a non-`ACTIVE` document or from a document the user is not authorized to access.

**Validates: Requirements 5.8, 6.6**

### Property 13: Generated drafts contain only validated citations

*For any* retrieved Passage set and *for any* LLM output, including output that cites unknown Passage IDs, every Citation in the final Draft_Response refers to a Passage in the retrieved set, and every remaining claim about organizational capabilities, experience, or products has at least one such Citation.

**Validates: Requirements 7.2**

### Property 14: Confidence scoring is total and monotonic

*For any* list of Passage scores and count of unsupported claims, the Confidence_Indicator is exactly one of High, Medium, or Low, and adding a Passage with a higher score or removing an unsupported claim never lowers the Confidence_Indicator.

**Validates: Requirements 7.4**

### Property 15: Batch generation fills only the gaps

*For any* set of Requirements where some already have Draft_Responses, batch generation creates a Draft_Response for each Requirement without one, and leaves all existing Draft_Responses unchanged.

**Validates: Requirements 7.6**

### Property 16: Draft history is append-only and restorable

*For any* sequence of edits, refinements, and restores on a Draft_Response, the version list only grows, each version has an author and timestamp, earlier versions are never modified, and after restoring version *n* the current text equals the text of version *n*.

**Validates: Requirements 7.7, 9.1, 9.6**

### Property 17: Draft status transitions follow the allowed table

*For any* sequence of operations on a Draft_Response, every resulting status change is an allowed transition, editing an `APPROVED` Draft_Response always results in `DRAFT`, and the status after approval is `APPROVED` only when the acting user has the Reviewer or Administrator role.

**Validates: Requirements 9.4, 9.5, 12.4**

### Property 18: Stale citation warning matches document state

*For any* Draft_Response and corpus state, the stale-citation warning is present if and only if at least one Citation refers to a deleted document or a document that is not `ACTIVE`.

**Validates: Requirements 8.3**

### Property 19: Assignee filter returns exactly the matching Requirements

*For any* set of Requirements with assignees and *for any* selected assignee, the filtered list contains exactly the Requirements assigned to that user.

**Validates: Requirements 9.7**

### Property 20: Compliance matrix mirrors the Requirements

*For any* set of Requirements, the Compliance_Matrix has exactly one row per Requirement, each new row has status `NOT_ASSESSED`, and the dashboard count of non-compliant mandatory Requirements equals the number of mandatory Requirements whose status is not `COMPLIANT`.

**Validates: Requirements 10.1, 10.2, 10.6**

### Property 21: Matrix export round trip

*For any* Compliance_Matrix, exporting it to XLSX and reading the file back produces rows equal to the original rows.

**Validates: Requirements 10.5**

### Property 22: Proposal includes exactly the approved responses

*For any* mix of Draft_Response statuses in a project, the assembled Proposal_Draft contains the Draft_Responses with status `APPROVED` and no others, and `pending` contains exactly the remaining Requirements. The Proposal_Draft also contains the sections executive summary, customer need, proposed solution, responses, and Compliance_Matrix.

**Validates: Requirements 11.1, 11.2**

### Property 23: Template section order is applied

*For any* template with a section order, the assembled Proposal_Draft lists its sections in the template's order.

**Validates: Requirements 11.3**

### Property 24: Role permission matrix is enforced

*For any* role and *for any* action in the permission table, the Access_Control permits the action if and only if the table allows it for that role. For any project with a member list, a user can access the project if and only if the user is a member or an Administrator.

**Validates: Requirements 12.2, 12.3, 12.5**

### Property 25: Audit filtering is exact

*For any* set of Audit_Log entries and *for any* combination of user, action, project, and date range filters, the result contains exactly the entries that match every applied filter.

**Validates: Requirements 13.3**

### Property 26: Failed jobs keep completed work and resume without repetition

*For any* job over *n* items that fails at item *k*, the results of items before *k* are retained, and resuming the job processes only items from *k* onward, so that each item is processed to completion exactly once.

**Validates: Requirements 14.5**

### Property 27: Edit distance is a bounded metric

*For any* two texts, the recorded normalized edit distance is between 0 and 1, equals 0 if and only if the texts are identical, and is the same when the texts are swapped.

**Validates: Requirements 15.2**

### Property 28: Quality report equals aggregates over raw data

*For any* set of ratings, approvals, edits, and Confidence_Indicator values, the quality report's helpful rate, unedited approval rate, and confidence distribution equal the values computed directly from the raw records.

**Validates: Requirements 15.3**

## Requirement Coverage Notes

Criteria not covered by a property are covered as follows:

- **Example and integration tests**: 1.2, 1.5, 1.6, 2.1, 2.4, 5.1, 5.2, 5.4, 6.4, 7.1, 7.5, 8.4, 9.3, 10.3, 10.4, 11.4, 11.5, 11.7, 12.1, 12.8, 13.1, 13.2, 15.1, 15.4.
- **Edge-case tests**: 6.5 (empty retrieval), 7.3 (no supporting Passages skips the LLM), 7.8 (LLM failure and retry), 11.6 (export blocked until pending Requirements are confirmed).
- **UI and component tests**: 2.5, 2.6, 3.5, 8.1, 8.2, 9.2, 14.4.
- **Performance tests**: 14.1, 14.2, 14.3, 14.6.
- **Smoke and configuration checks**: 12.6, 12.7, 13.4.
- **Evaluation runs**: 3.1, 4.1, 4.2.
