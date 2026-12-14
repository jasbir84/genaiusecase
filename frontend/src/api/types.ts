export type Role = 'CONSULTANT' | 'REVIEWER' | 'ADMIN'
export interface Me { id: string; email: string; name: string; role: Role }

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
