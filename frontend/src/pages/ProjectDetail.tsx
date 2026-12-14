import { useState, type ChangeEvent } from 'react'
import { Link, useParams } from 'react-router-dom'
import { projects } from '../api'
import { ApiError } from '../api/client'
import type { ProjectFile, Section } from '../api/types'
import { ErrorBanner } from '../components/ErrorBanner'
import { JobProgress } from '../components/JobProgress'
import { useLoad } from '../components/useAsync'
import { useAuth } from '../auth/AuthContext'
import { can } from '../auth/permissions'
import { rememberProject } from './ProjectList'

export const MAX_UPLOAD_BYTES = 50 * 1024 * 1024
export const ACCEPTED = ['.pdf', '.docx', '.xlsx']

function uploadMessage(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 413) return `File too large: ${e.message}`
    if (e.status === 415) return `Unsupported file type: ${e.message}`
    if (e.status === 422) return `Upload failed: ${e.message}`
    return e.message
  }
  return e instanceof Error ? e.message : 'Upload failed'
}

function OutlineTree({ sections }: { sections: Section[] }) {
  return (
    <ul>
      {sections.map((s) => (
        <li key={s.id}>
          {s.title} <small>({s.page_or_sheet})</small>
          {s.extraction_failed && <span className="warn"> Requirement extraction failed for this section</span>}
          {s.children.length > 0 && <OutlineTree sections={s.children} />}
        </li>
      ))}
    </ul>
  )
}

function FileRow({ file, onChange }: { file: ProjectFile; onChange: () => void }) {
  const active = file.parse_status === 'PENDING' || file.parse_status === 'PARSING'
  return (
    <li>
      <strong>{file.name}</strong> <span data-testid="parse-status">{file.parse_status}</span>
      {file.parse_status === 'FAILED' && file.failure_reason && <span className="error"> Failed: {file.failure_reason}</span>}
      {file.unreadable_pages.length > 0 && (
        <span className="warn"> Unreadable pages: {file.unreadable_pages.join(', ')}</span>
      )}
      {file.parse_job_id && (active || file.parse_status === 'FAILED') && (
        <div>
          <JobProgress jobId={file.parse_job_id} onChange={(j) => {
            const done = j.status === 'COMPLETED' || j.status === 'FAILED'
            if (done && active) onChange()
          }} />
        </div>
      )}
    </li>
  )
}

export function ProjectDetail() {
  const { projectId = '' } = useParams()
  const auth = useAuth()
  const project = useLoad(() => projects.get(projectId).then((p) => { rememberProject(p); return p }), [projectId])
  const files = useLoad(() => projects.files(projectId), [projectId])
  const outline = useLoad(() => projects.outline(projectId), [projectId])
  const [uploadError, setUploadError] = useState<string>()
  const [busy, setBusy] = useState(false)
  const canUpload = auth.status === 'ready' && can(auth.user.role, 'UPLOAD_RFP')

  const refresh = () => { void files.reload(); void outline.reload() }

  const onFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    if (!f) return
    setUploadError(undefined)
    const ext = f.name.slice(f.name.lastIndexOf('.')).toLowerCase()
    if (!ACCEPTED.includes(ext)) {
      setUploadError(`Unsupported file type ${ext || '(none)'}. Accepted: PDF, DOCX, XLSX.`)
      return
    }
    if (f.size > MAX_UPLOAD_BYTES) {
      setUploadError('File too large. The limit is 50 MB.')
      return
    }
    setBusy(true)
    try {
      await projects.uploadFile(projectId, f)
    } catch (err) {
      setUploadError(uploadMessage(err))
    } finally {
      setBusy(false)
      refresh()
    }
  }

  return (
    <section>
      <ErrorBanner error={project.error} />
      <h1>{project.data?.name ?? 'Project'}</h1>
      {project.data && <p>Customer: {project.data.customer_name}</p>}
      <p>
        <Link to={`/projects/${projectId}/requirements`}>Requirements</Link>{' | '}
        <Link to={`/projects/${projectId}/summary`}>RFP summary</Link>{' | '}
        <Link to={`/projects/${projectId}/matrix`}>Compliance matrix</Link>{' | '}
        <Link to={`/projects/${projectId}/proposal`}>Proposal</Link>
      </p>
      <h2>RFP files</h2>
      {canUpload && (
        <label>Upload RFP file (PDF, DOCX or XLSX)
          <input type="file" accept={ACCEPTED.join(',')} onChange={onFile} disabled={busy} />
        </label>
      )}
      {uploadError && <p role="alert" className="error">{uploadError}</p>}
      <ErrorBanner error={files.error} />
      <ul>{files.data?.map((f) => <FileRow key={f.id} file={f} onChange={refresh} />)}</ul>
      {files.data?.length === 0 && <p>No files uploaded yet.</p>}
      <h2>Section outline</h2>
      <ErrorBanner error={outline.error} />
      {outline.data?.map((o) => (
        <div key={o.file_id}>
          <h3>{o.name}</h3>
          {o.parse_status === 'FAILED' ? (
            <p className="error">Parsing failed: {o.failure_reason}</p>
          ) : o.sections.length === 0 ? (
            <p>No sections yet ({o.parse_status}).</p>
          ) : (
            <OutlineTree sections={o.sections} />
          )}
        </div>
      ))}
    </section>
  )
}
