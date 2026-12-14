import { useMemo, useState, type FormEvent } from 'react'
import { kb } from '../api'
import { ApiError } from '../api/client'
import type { DocCategory, DocStatus } from '../api/types'
import { ErrorBanner } from '../components/ErrorBanner'
import { useLoad } from '../components/useAsync'

export const CATEGORIES: DocCategory[] = ['past_proposal', 'solution_document', 'case_study', 'product_datasheet', 'security_compliance', 'pricing_guideline']
export const STATUSES: DocStatus[] = ['ACTIVE', 'EXPIRED', 'DEPRECATED', 'FAILED']

export function KbAdmin() {
  const docs = useLoad(() => kb.list(), [])
  const [file, setFile] = useState<File>()
  const [category, setCategory] = useState<DocCategory>('past_proposal')
  const [industry, setIndustry] = useState('')
  const [technology, setTechnology] = useState('')
  const [owner, setOwner] = useState('')
  const [effective, setEffective] = useState('')
  const [notice, setNotice] = useState<string>()
  const [failure, setFailure] = useState<string>()
  const [error, setError] = useState<unknown>()
  const [catFilter, setCatFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('')

  const shown = useMemo(
    () => (docs.data ?? []).filter((d) => (!catFilter || d.category === catFilter) && (!statusFilter || d.status === statusFilter)),
    [docs.data, catFilter, statusFilter],
  )

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!file) return
    setNotice(undefined); setFailure(undefined); setError(undefined)
    try {
      const r = await kb.upload(file, { category, industry, technology, owner, effective_date: effective })
      if (r.duplicate) setNotice(`Duplicate: "${r.document.name}" is already in the knowledge base. It was not added again.`)
      else if (r.unreadable_pages.length > 0) setNotice(`Ingested. Unreadable pages: ${r.unreadable_pages.join(', ')}`)
      else setNotice(`Ingested "${r.document.name}".`)
      await docs.reload()
    } catch (err) {
      if (err instanceof ApiError && err.status === 422) {
        setFailure(`Ingestion failed: ${(err.body?.failure_reason as string | undefined) ?? err.message}`)
        await docs.reload()
      } else setError(err)
    }
  }

  const act = async (fn: () => Promise<unknown>) => {
    try { setError(undefined); await fn(); await docs.reload() } catch (e) { setError(e) }
  }

  return (
    <section>
      <h1>Knowledge base admin</h1>
      <ErrorBanner error={error ?? docs.error} />
      <form onSubmit={submit} aria-label="Upload knowledge document">
        <label>Document file <input type="file" onChange={(e) => setFile(e.target.files?.[0])} /></label>
        <label>Category
          <select value={category} onChange={(e) => setCategory(e.target.value as DocCategory)}>
            {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
        <label>Industry <input value={industry} onChange={(e) => setIndustry(e.target.value)} /></label>
        <label>Technology <input value={technology} onChange={(e) => setTechnology(e.target.value)} /></label>
        <label>Owner <input value={owner} onChange={(e) => setOwner(e.target.value)} /></label>
        <label>Effective date <input type="date" value={effective} onChange={(e) => setEffective(e.target.value)} /></label>
        <button type="submit">Upload</button>
      </form>
      {notice && <p role="status" className="notice">{notice}</p>}
      {failure && <p role="alert" className="error">{failure}</p>}
      <fieldset>
        <legend>Filters</legend>
        <label>Category
          <select value={catFilter} onChange={(e) => setCatFilter(e.target.value)}>
            <option value="">All</option>
            {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
        <label>Status
          <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">All</option>
            {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
      </fieldset>
      <table>
        <thead><tr><th>Name</th><th>Category</th><th>Industry</th><th>Technology</th><th>Owner</th><th>Effective</th><th>Version</th><th>Status</th><th /></tr></thead>
        <tbody>
          {shown.map((d) => (
            <tr key={d.id}>
              <td>{d.name}{d.failure_reason && <div className="error">Failure reason: {d.failure_reason}</div>}</td>
              <td>{d.category}</td><td>{d.industry}</td><td>{d.technology}</td><td>{d.owner}</td>
              <td>{d.effective_date}</td><td>{d.version}</td>
              <td>
                <select aria-label={`Status of ${d.name}`} value={d.status} onChange={(e) => act(() => kb.setStatus(d.id, e.target.value))}>
                  {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
              </td>
              <td><button onClick={() => act(() => kb.remove(d.id))}>Delete</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      {shown.length === 0 && !docs.loading && <p>No documents.</p>}
    </section>
  )
}
