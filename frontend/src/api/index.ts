import { del, get, patch, post, put, upload } from './client'
import type {
  FileOutline, IngestResult, Job, KbDocument, Me, Project, ProjectFile, Requirement,
  RequirementIn, RetrieveResult, SummaryItem, DocCategory,
} from './types'

export const me = () => get<Me>('/me')

export const jobs = {
  get: (id: string) => get<Job>(`/jobs/${id}`),
  resume: (id: string) => post<Job>(`/jobs/${id}/resume`),
}

export const projects = {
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
