import { useState, type FormEvent } from 'react'
import { audit } from '../api'
import type { AuditQuery } from '../api'
import type { AuditEntry } from '../api/types'
import { ErrorBanner } from '../components/ErrorBanner'
import { useLoad } from '../components/useAsync'

const PAGE = 50
// datetime-local has no zone; the backend needs a timezone-aware value, so send it as UTC ISO.
const toIso = (v: string) => (v ? new Date(v).toISOString() : '')

export function AuditLog() {
  const [f, setF] = useState({ user: '', action: '', project: '', start: '', end: '' })
  const [query, setQuery] = useState<AuditQuery>({})
  const [offset, setOffset] = useState(0)
  const [open, setOpen] = useState<number>()
  const rows = useLoad<AuditEntry[]>(() => audit.query({ ...query, limit: PAGE, offset }), [query, offset])
  const submit = (e: FormEvent) => {
    e.preventDefault()
    setOffset(0)
    setQuery({ user: f.user.trim(), action: f.action.trim(), project: f.project.trim(), start: toIso(f.start), end: toIso(f.end) })
  }
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value })
  return (
    <section>
      <h1>Audit log</h1>
      <form onSubmit={submit} aria-label="Audit filters">
        <label>User id <input value={f.user} onChange={set('user')} /></label>
        <label>Action <input value={f.action} onChange={set('action')} /></label>
        <label>Project id <input value={f.project} onChange={set('project')} /></label>
        <label>From <input type="datetime-local" value={f.start} onChange={set('start')} /></label>
        <label>To <input type="datetime-local" value={f.end} onChange={set('end')} /></label>
        <button type="submit">Apply filters</button>
      </form>
      <ErrorBanner error={rows.error} />
      <table>
        <thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Target</th><th /></tr></thead>
        <tbody>
          {(rows.data ?? []).map((r) => (
            <tr key={r.id}>
              <td>{r.ts}</td><td>{r.actor_id ?? 'system'}</td><td>{r.action}</td>
              <td>{[r.target_type, r.target_id].filter(Boolean).join(' ')}</td>
              <td>
                <button onClick={() => setOpen(open === r.id ? undefined : r.id)}>Details</button>
                {open === r.id && <pre>{JSON.stringify(r.details, null, 2)}</pre>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {rows.data?.length === 0 && !rows.loading && <p>No audit entries.</p>}
      <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</button>
      <button disabled={(rows.data?.length ?? 0) < PAGE} onClick={() => setOffset(offset + PAGE)}>Next</button>
    </section>
  )
}
