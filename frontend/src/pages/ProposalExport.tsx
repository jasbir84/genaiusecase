import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { proposals } from '../api'
import { ApiError } from '../api/client'
import type { PendingItem, Proposal } from '../api/types'
import { ErrorBanner } from '../components/ErrorBanner'
import { saveBlob } from '../components/saveBlob'
import { useLoad } from '../components/useAsync'

export function ProposalExport() {
  const { projectId = '' } = useParams()
  const templates = useLoad(() => proposals.templates(), [])
  const [templateId, setTemplateId] = useState('')
  const [proposal, setProposal] = useState<Proposal>()
  const [error, setError] = useState<unknown>()
  const [pending, setPending] = useState<{ format: 'docx' | 'pdf'; items: PendingItem[] }>()
  const [done, setDone] = useState<string>()

  const run = async (fn: () => Promise<void>) => {
    try { setError(undefined); setDone(undefined); await fn() } catch (e) { setError(e) }
  }
  const assemble = () => run(async () => { setProposal(await proposals.assemble(projectId, templateId || undefined)); setPending(undefined) })
  const summary = () => run(async () => { if (proposal) setProposal(await proposals.executiveSummary(proposal.id)) })
  const doExport = (format: 'docx' | 'pdf', confirm: boolean) => run(async () => {
    if (!proposal) return
    try {
      saveBlob(await proposals.export(proposal.id, format, confirm), `proposal.${format}`)
      setPending(undefined); setDone(`Exported ${format.toUpperCase()}.`)
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && (e.detail as { requires_confirmation?: boolean } | null)?.requires_confirmation) {
        setPending({ format, items: (e.detail as { pending: PendingItem[] }).pending })
      } else throw e
    }
  })

  return (
    <section>
      <h1>Proposal</h1>
      <p><Link to={`/projects/${projectId}/matrix`}>Compliance matrix</Link></p>
      <ErrorBanner error={error ?? templates.error} />
      <label>Template
        <select value={templateId} onChange={(e) => setTemplateId(e.target.value)}>
          <option value="">Default</option>
          {(templates.data ?? []).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
        </select>
      </label>
      <button onClick={assemble}>Assemble proposal</button>
      {proposal && (
        <>
          {proposal.sections.map((s) => (
            <article key={s.key}>
              <h2>{s.title}</h2>
              {s.note && <p className="notice">{s.note}</p>}
              {s.text && <p>{s.text}</p>}
              {s.standard_content && <p className="standard-content">{s.standard_content}</p>}
              {s.responses && (s.responses.length === 0 ? <p>No approved responses.</p> : (
                <ul>{s.responses.map((r) => <li key={r.requirement_id}><strong>{r.requirement}</strong><p>{r.text}</p></li>)}</ul>
              ))}
              {s.rows && (
                <table>
                  <thead><tr><th>Requirement</th><th>Mandatory</th><th>Status</th></tr></thead>
                  <tbody>{s.rows.map((r) => <tr key={r.requirement_id}><td>{r.requirement_text}</td><td>{r.mandatory ? 'Yes' : 'No'}</td><td>{r.compliance_status}</td></tr>)}</tbody>
                </table>
              )}
            </article>
          ))}
          <button onClick={summary}>Regenerate executive summary</button>
          <div>
            <button onClick={() => doExport('docx', false)}>Export DOCX</button>
            <button onClick={() => doExport('pdf', false)}>Export PDF</button>
          </div>
        </>
      )}
      {done && <p role="status">{done}</p>}
      {pending && (
        <div role="alertdialog" aria-label="Pending requirements" className="warning">
          <p>{pending.items.length} requirement(s) have no approved response. Export anyway?</p>
          <ul>{pending.items.map((p) => <li key={p.requirement_id}>{p.text}</li>)}</ul>
          <button onClick={() => doExport(pending.format, true)}>Export anyway</button>
          <button onClick={() => setPending(undefined)}>Cancel</button>
        </div>
      )}
    </section>
  )
}
