import { del, download, get, patch, post, put, upload } from './client'
import type {
  FileOutline, IngestResult, Job, KbDocument, Me, Project, ProjectFile, Requirement,
  RequirementIn, RetrieveResult, SummaryItem, DocCategory, Draft, DraftDetail, DraftVersion, CitationDetail,
  Comment, UserSummary, Tone, Length, Matrix, Dashboard, Template, Proposal, AuditEntry, QualityReport, EvalItemInput, EvaluationReport,
} from './types'

export const me = () => get<Me>('/me')

export const jobs = {
  get: (id: string) => get<Job>(`/jobs/${id}`),
  resume: (id: string) => post<Job>(`/jobs/${id}/resume`),
}

export const users = {
  list: () => get<UserSummary[]>('/users'),
}
export const projects = {
  list: () => get<Project[]>('/projects'),
  create: (name: string, customer_name: string) => post<Project>('/projects', { name, customer_name }),
  get: (id: string) => get<Project>(`/projects/${id}`),
  files: (id: string) => get<ProjectFile[]>(`/projects/${id}/files`),
  outline: (id: string) => get<FileOutline[]>(`/projects/${id}/outline`),
  uploadFile: (id: string, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return upload<ProjectFile>('POST', `/projects/${id}/files`, form).then((r) => r.data)
  },
}

const rq = (p: string) => `/projects/${p}/requirements`
export const requirements = {
  list: (p: string, assigneeId?: string) => get<Requirement[]>(rq(p) + (assigneeId ? `?assignee_id=${encodeURIComponent(assigneeId)}` : '')),
  create: (p: string, body: RequirementIn) => post<Requirement>(rq(p), body),
  update: (p: string, id: string, body: Partial<RequirementIn>) => patch<Requirement>(`${rq(p)}/${id}`, body),
  remove: (p: string, id: string) => del(`${rq(p)}/${id}`),
  merge: (p: string, ids: string[], text?: string) => post<Requirement>(`${rq(p)}/merge`, { ids, ...(text ? { text } : {}) }),
  split: (p: string, id: string, parts: string[]) => post<Requirement[]>(`${rq(p)}/${id}/split`, { parts }),
  assign: (p: string, id: string, assignee_id: string | null) => put<Requirement>(`${rq(p)}/${id}/assignee`, { assignee_id }),
  reextract: (p: string) => post<unknown>(`${rq(p)}/reextract`),
}

export const summary = {
  get: (p: string) => get<SummaryItem[]>(`/projects/${p}/summary`),
  update: (p: string, items: Record<string, string | null>) => patch<SummaryItem[]>(`/projects/${p}/summary`, { items }),
}

export const kb = {
  list: () => get<KbDocument[]>('/kb/documents'),
  upload: (file: File, meta: { category: DocCategory; industry?: string; technology?: string; owner?: string; effective_date?: string }) => {
    const form = new FormData()
    form.append('file', file)
    for (const [k, v] of Object.entries(meta)) if (v) form.append(k, v)
    return upload<IngestResult>('POST', '/kb/documents', form).then((r) => r.data)
  },
  remove: (id: string) => del(`/kb/documents/${id}`),
  setStatus: (id: string, status: string) => patch<KbDocument>(`/kb/documents/${id}/status`, { status }),
}

export const retrieval = {
  search: (body: { query: string; category?: DocCategory; industry?: string; technology?: string; k?: number }) =>
    post<RetrieveResult>('/retrieve', body),
}

export const drafts = {
  generate: (requirementId: string, tone: Tone, length: Length) => post<Draft>(`/requirements/${requirementId}/draft`, { tone, length }),
  batch: (projectId: string, tone: Tone, length: Length) => post<{ job_id: string; status: string; total: number }>(`/projects/${projectId}/drafts/batch`, { tone, length }),
  get: (id: string) => get<DraftDetail>(`/drafts/${id}`),
  versions: (id: string) => get<DraftVersion[]>(`/drafts/${id}/versions`),
  edit: (id: string, text: string, expected_version_id: string) => patch<DraftDetail>(`/drafts/${id}`, { text, expected_version_id }),
  restore: (id: string, version_id: string, expected_version_id: string) => post<DraftDetail>(`/drafts/${id}/restore`, { version_id, expected_version_id }),
  submit: (id: string, expected_version_id?: string) => post<DraftDetail>(`/drafts/${id}/submit`, { expected_version_id }),
  approve: (id: string, expected_version_id?: string) => post<DraftDetail>(`/drafts/${id}/approve`, { expected_version_id }),
  reject: (id: string, expected_version_id?: string) => post<DraftDetail>(`/drafts/${id}/reject`, { expected_version_id }),
  refine: (id: string, instruction: string, tone: Tone, length: Length) => post<Draft>(`/drafts/${id}/refine`, { instruction, tone, length }),
  comment: (id: string, text: string) => post<Comment>(`/drafts/${id}/comments`, { text }),
  removeCitation: (id: string, citationId: string) => del<DraftDetail>(`/drafts/${id}/citations/${citationId}`),
  citation: (citationId: string) => get<CitationDetail>(`/citations/${citationId}`),
  rate: (id: string, rating: 'helpful' | 'not_helpful') => post<{ draft_id: string; rating: string }>(`/drafts/${id}/rating`, { rating }),
}
export const matrix = {
  get: (p: string) => get<Matrix>(`/projects/${p}/matrix`),
  dashboard: (p: string) => get<Dashboard>(`/projects/${p}/dashboard`),
  setStatus: (p: string, rid: string, status: string) => put<Matrix>(`/projects/${p}/requirements/${rid}/compliance`, { status }),
  xlsx: (p: string) => download(`/projects/${p}/matrix.xlsx`),
}
export const proposals = {
  templates: () => get<Template[]>('/templates'),
  assemble: (p: string, template_id?: string) => post<Proposal>(`/projects/${p}/proposal`, template_id ? { template_id } : {}),
  get: (id: string) => get<Proposal>(`/proposals/${id}`),
  executiveSummary: (id: string) => post<Proposal>(`/proposals/${id}/executive-summary`),
  export: (id: string, format: 'docx' | 'pdf', confirm_pending: boolean) => download(`/proposals/${id}/export`, { method: 'POST', body: { format, confirm_pending } }),
}
export interface AuditQuery { user?: string; action?: string; project?: string; start?: string; end?: string; limit?: number; offset?: number }
export const audit = {
  query: (q: AuditQuery) => {
    const sp = new URLSearchParams()
    for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== '') sp.set(k, String(v))
    return get<AuditEntry[]>(`/audit?${sp.toString()}`)
  },
}
export const quality = {
  report: () => get<QualityReport>('/quality'),
  evaluate: (items: EvalItemInput[]) => post<EvaluationReport>('/quality/evaluations', { items }),
}
