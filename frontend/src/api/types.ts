export type Role = 'CONSULTANT' | 'REVIEWER' | 'ADMIN'
export interface Me { id: string; email: string; name: string; role: Role }

/** Email and role are returned to Administrators only. */
export interface UserSummary { id: string; name: string; email?: string; role?: Role }
export interface Project { id: string; name: string; customer_name: string; created_by: string; created_at: string | null }
export type ParseStatus = 'PENDING' | 'PARSING' | 'PARSED' | 'FAILED'
export interface ProjectFile {
  id: string; name: string; format: string; size_bytes: number
  parse_status: ParseStatus | string; failure_reason: string | null
  parse_job_id: string | null; unreadable_pages: number[]
}
export interface Section {
  id: string; title: string; page_or_sheet: string; order: number
  source_file: string; extraction_failed: boolean; children: Section[]
}
export interface FileOutline {
  file_id: string; name: string; parse_status: string; failure_reason: string | null
  unreadable_pages: number[]; sections: Section[]
}
export interface Job {
  id: string; type: string; status: string; progress: number; total: number
  error: string | null; failed_item: number | null; project_id: string | null
}

export type RequirementType = 'functional' | 'non_functional' | 'compliance' | 'commercial' | 'submission_instruction'
export interface Source { section_id: string | null; section_title: string | null; source_file: string | null; page_or_sheet: string | null }
export interface Requirement {
  id: string; project_id: string; text: string; type: RequirementType; mandatory: boolean
  user_edited: boolean; needs_review: boolean; assignee_id: string | null
  compliance_status: string; source: Source; original_text: string
}
export interface RequirementIn { text: string; type: RequirementType; mandatory: boolean }
export interface SummaryItem {
  key: string; generated_value: string; edited_value: string | null; value: string
  found: boolean; source: Source | null
}

export type DocCategory = 'past_proposal' | 'solution_document' | 'case_study' | 'product_datasheet' | 'security_compliance' | 'pricing_guideline'
export type DocStatus = 'ACTIVE' | 'EXPIRED' | 'DEPRECATED' | 'FAILED'
export interface KbDocument {
  id: string; name: string; category: DocCategory; industry: string | null; technology: string | null
  owner: string | null; effective_date: string | null; status: DocStatus; version: number; failure_reason: string | null
}
export interface IngestResult { duplicate: boolean; document: KbDocument; unreadable_pages: number[] }
export interface Passage {
  passage_id: string; document_id: string; document_name: string; category: DocCategory
  location: string; score: number; text: string
}
export interface RetrieveResult { passages: Passage[]; message: string | null; notice: string | null }

// --- Drafts and review (14.4) ---
export type Tone = 'formal' | 'technical' | 'persuasive'
export type Length = 'short' | 'standard' | 'detailed'
export type Confidence = 'HIGH' | 'MEDIUM' | 'LOW'
export interface Draft {
  id: string; requirement_id: string; status: string; text: string; confidence: Confidence | null
  suggested_compliance: string; unsupported_claims: string[]; citation_passage_ids: string[]
  needs_review: boolean; can_retry: boolean
}
export interface CitationRef { id: string; passage_id: string; document_id: string | null }
export interface Comment { id: string; author_id: string; author_name: string | null; text: string; created_at: string }
export interface DraftDetail extends Draft {
  current_version_id: string | null; citations: CitationRef[]; comments: Comment[]; stale_citation: boolean
}
export interface DraftVersion { id: string; text: string; author_id: string | null; created_at: string; model_id: string | null }
export interface CitationDetail {
  id: string; draft_id: string; passage_id: string; passage_text: string | null; passage_location: string | null
  source_document: { id: string; name: string; status: string } | null
  effective_date: string | null; stale_citation: boolean; message: string | null
}

// --- Matrix, dashboard, proposal (14.5) ---
export type ComplianceStatus = 'COMPLIANT' | 'PARTIAL' | 'NON_COMPLIANT' | 'NOT_ASSESSED'
export interface MatrixRow {
  requirement_id: string; requirement_text: string; type: string; mandatory: boolean
  compliance_status: ComplianceStatus | string; suggested_compliance: string; response_status: string; response: string; draft_id: string
}
export interface Matrix { rows: MatrixRow[]; non_compliant_mandatory_count: number }
export interface Dashboard { requirements_total: number; non_compliant_mandatory_count: number }
export interface Template { id: string; name: string; section_order: string[]; style_ref: string | null; standard_content: Record<string, string> }
export interface ProposalResponse { requirement_id: string; requirement: string; text: string }
export interface ProposalSection {
  key: string; title: string; note?: string; text?: string; standard_content?: string
  responses?: ProposalResponse[]; rows?: MatrixRow[]
}
export interface Proposal { id: string; project_id: string; template_id: string | null; sections: ProposalSection[]; pending_requirement_ids: string[] }
export interface PendingItem { requirement_id: string; text: string }

// --- Audit and quality (14.6) ---
export interface AuditEntry {
  id: number; ts: string; actor_id: string | null; action: string
  target_type: string | null; target_id: string | null; details: Record<string, unknown>
}
export interface QualityReport {
  helpful_rate: number | null; rated_count: number; unedited_approval_rate: number | null; approved_count: number
  confidence_distribution: Record<string, number>; confidence_rates: Record<string, number | null>; draft_count: number
}
export interface EvalItemInput { requirement_text: string; reference_answer: string; source_passage_id: string }
export interface EvalItemResult {
  index: number; retrieved_passage_ids: string[]; hit: boolean; answer: string | null; similarity: number | null; model_id: string | null
}
export interface EvaluationReport {
  retrieval_hit_rate: number; answer_similarity: number | null; item_count: number; answered_count: number; items: EvalItemResult[]
}
