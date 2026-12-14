import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { drafts, matrix } from '../api'
import { ApiError } from '../api/client'
import type { ComplianceStatus } from '../api/types'
import { ErrorBanner } from '../components/ErrorBanner'
import { saveBlob } from '../components/saveBlob'
import { useLoad } from '../components/useAsync'

export const COMPLIANCE: ComplianceStatus[] = ['COMPLIANT', 'PARTIAL', 'NON_COMPLIANT', 'NOT_ASSESSED']

export function Matrix() {
  const { projectId = '' } = useParams()
  const navigate = useNavigate()
  const m = useLoad(() => matrix.get(projectId), [projectId])
  const dash = useLoad(() => matrix.dashboard(projectId), [projectId])
  const [error, setError] = useState<unknown>()
  const [draftId, setDraftId] = useState('')
  const [message, setMessage] = useState<string>()

  const setStatus = async (rid: string, status: string) => {
    try { setError(undefined); await matrix.setStatus(projectId, rid, status); await Promise.all([m.reload(), dash.reload()]) } catch (e) { setError(e) }
  }
  const exportXlsx = async () => {
    try { setError(undefined); saveBlob(await matrix.xlsx(projectId), 'compliance-matrix.xlsx') } catch (e) { setError(e) }
  }
  const generate = async (rid: string) => {
    try {
      setError(undefined); setMessage(undefined)
      const d = await drafts.generate(rid, 'formal', 'standard')
      navigate(`/drafts/${d.id}`)
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setMessage('A draft already exists for this requirement. Open it by id below.')
      else setError(e)
    }
  }
  const count = dash.data?.non_compliant_mandatory_count ?? m.data?.non_compliant_mandatory_count

  return (
    <section>
      <h1>Compliance matrix</h1>
      <p><Link to={`/projects/${projectId}`}>Back to project</Link> · <Link to={`/projects/${projectId}/proposal`}>Proposal</Link></p>
      <ErrorBanner error={error ?? m.error ?? dash.error} />
      <div className="dashboard" aria-label="Dashboard">
        <p>Requirements: <strong>{dash.data?.requirements_total ?? m.data?.rows.length ?? '…'}</strong></p>
        <p>Mandatory non-compliant: <strong data-testid="nc-count">{count ?? '…'}</strong></p>
      </div>
      <button onClick={exportXlsx}>Export XLSX</button>
      {message && <p role="status">{message}</p>}
      <form aria-label="Open draft" onSubmit={(e) => { e.preventDefault(); if (draftId.trim()) navigate(`/drafts/${draftId.trim()}`) }}>
        <label>Draft id <input value={draftId} onChange={(e) => setDraftId(e.target.value)} /></label>
        <button type="submit">Open draft</button>
      </form>
      <table>
        <thead><tr><th>Requirement</th><th>Type</th><th>Mandatory</th><th>Status</th><th>Suggested</th><th>Response</th><th /></tr></thead>
        <tbody>
          {(m.data?.rows ?? []).map((r) => (
            <tr key={r.requirement_id}>
              <td>{r.requirement_text}</td>
              <td>{r.type}</td>
              <td>{r.mandatory ? 'Yes' : 'No'}</td>
              <td>
                <select aria-label={`Status of ${r.requirement_text}`} value={r.compliance_status} onChange={(e) => setStatus(r.requirement_id, e.target.value)}>
                  {COMPLIANCE.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
              </td>
              <td>{r.suggested_compliance}</td>
              <td>{r.response_status || 'No draft'}</td>
              <td><button onClick={() => generate(r.requirement_id)}>Generate draft</button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}
