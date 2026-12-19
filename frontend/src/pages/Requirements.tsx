import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { requirements, users } from '../api'
import type { Requirement, RequirementType } from '../api/types'
import { ErrorBanner } from '../components/ErrorBanner'
import { useLoad } from '../components/useAsync'
import { useAuth } from '../auth/AuthContext'
import { can } from '../auth/permissions'

export const TYPES: RequirementType[] = ['functional', 'non_functional', 'compliance', 'commercial', 'submission_instruction']

export function SourceLink({ source, projectId }: { source: Requirement['source'] | null; projectId: string }) {
  if (!source || !source.section_id) return <span className="muted">Not found in RFP</span>
  return (
    <Link to={`/projects/${projectId}#section-${source.section_id}`}>
      {source.section_title ?? 'Section'} ({source.source_file}, {source.page_or_sheet})
    </Link>
  )
}

export function Requirements() {
  const { projectId = '' } = useParams()
  const auth = useAuth()
  const [assigneeFilter, setAssigneeFilter] = useState('')
  const list = useLoad(() => requirements.list(projectId, assigneeFilter.trim() || undefined), [projectId, assigneeFilter])
  // Names for the assignee fields. A failed lookup only means ids are shown instead.
  const people = useLoad(() => users.list().catch(() => []), [])
  const nameOf = (id: string) => people.data?.find((u) => u.id === id)?.name ?? id
  const [typeFilter, setTypeFilter] = useState('')
  const [mandatoryFilter, setMandatoryFilter] = useState('')
  const [reviewOnly, setReviewOnly] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const [editing, setEditing] = useState<string>()
  const [draftText, setDraftText] = useState('')
  const [splitting, setSplitting] = useState<string>()
  const [splitText, setSplitText] = useState('')
  const [newText, setNewText] = useState('')
  const [newType, setNewType] = useState<RequirementType>('functional')
  const [newMandatory, setNewMandatory] = useState(true)
  const [assigning, setAssigning] = useState<Record<string, string>>({})
  const [active, setActive] = useState<string>()
  const [error, setError] = useState<unknown>()
  const canEdit = auth.status === 'ready' && can(auth.user.role, 'EDIT_REQUIREMENTS')
  const myId = auth.status === 'ready' ? auth.user.id : ''

  const shown = useMemo(
    () => (list.data ?? []).filter((r) =>
      (!typeFilter || r.type === typeFilter) &&
      (!mandatoryFilter || String(r.mandatory) === mandatoryFilter) &&
      (!reviewOnly || r.needs_review)),
    [list.data, typeFilter, mandatoryFilter, reviewOnly],
  )
  const current = shown.find((r) => r.id === active) ?? shown[0]

  const act = async (fn: () => Promise<unknown>) => {
    try {
      setError(undefined)
      await fn()
      setSelected([])
      await list.reload()
    } catch (e) {
      setError(e)
    }
  }

  return (
    <section>
      <h1>Requirements</h1>
      <p><Link to={`/projects/${projectId}`}>Back to project</Link></p>
      <ErrorBanner error={error ?? list.error} />
      <fieldset>
        <legend>Filters</legend>
        <label>Type
          <select value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
            <option value="">All</option>
            {TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </label>
        <label>Mandatory
          <select value={mandatoryFilter} onChange={(e) => setMandatoryFilter(e.target.value)}>
            <option value="">All</option>
            <option value="true">Mandatory</option>
            <option value="false">Optional</option>
          </select>
        </label>
        <label><input type="checkbox" checked={reviewOnly} onChange={(e) => setReviewOnly(e.target.checked)} /> Needs review only</label>
        <label>Assignee id <input list="assignee-options" value={assigneeFilter} onChange={(e) => setAssigneeFilter(e.target.value)} /></label>
        {myId && <button type="button" onClick={() => setAssigneeFilter(myId)}>Assigned to me</button>}
      </fieldset>
      <datalist id="assignee-options">
        {(people.data ?? []).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
      </datalist>
      {canEdit && (
        <p>
          <button disabled={selected.length < 2} onClick={() => act(() => requirements.merge(projectId, selected))}>
            Merge selected
          </button>{' '}
          <button onClick={() => act(() => requirements.reextract(projectId))}>Re-extract</button>
        </p>
      )}
      <div className="two-pane">
        <ul aria-label="Requirements">
          {shown.map((r) => (
            <li key={r.id} data-testid="requirement">
              {canEdit && (
                <input type="checkbox" aria-label={`Select ${r.text}`} checked={selected.includes(r.id)}
                  onChange={(e) => setSelected(e.target.checked ? [...selected, r.id] : selected.filter((x) => x !== r.id))} />
              )}
              {editing === r.id ? (
                <>
                  <textarea aria-label="Requirement text" value={draftText} onChange={(e) => setDraftText(e.target.value)} />
                  <button onClick={() => act(async () => { await requirements.update(projectId, r.id, { text: draftText }); setEditing(undefined) })}>Save</button>
                  <button onClick={() => setEditing(undefined)}>Cancel</button>
                </>
              ) : (
                <button className="link" onClick={() => setActive(r.id)}>{r.text}</button>
              )}
              <div>
                <small>{r.type} · {r.mandatory ? 'Mandatory' : 'Optional'}</small>
                {r.user_edited && <small> · edited</small>}
                {r.needs_review && <span className="warn"> Needs review</span>}
                {r.assignee_id && <small> · assignee {nameOf(r.assignee_id)}</small>}
              </div>
              {canEdit && (
                <div>
                  <button onClick={() => { setEditing(r.id); setDraftText(r.text) }}>Edit</button>
                  <button onClick={() => act(() => requirements.update(projectId, r.id, { mandatory: !r.mandatory }))}>
                    Make {r.mandatory ? 'optional' : 'mandatory'}
                  </button>
                  <select aria-label="Type" value={r.type} onChange={(e) => act(() => requirements.update(projectId, r.id, { type: e.target.value as RequirementType }))}>
                    {TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
                  </select>
                  <button onClick={() => { setSplitting(r.id); setSplitText('') }}>Split</button>
                  <button onClick={() => act(() => requirements.remove(projectId, r.id))}>Delete</button>
                  <label>Assignee id
                    <input list="assignee-options" value={assigning[r.id] ?? ''} onChange={(e) => setAssigning({ ...assigning, [r.id]: e.target.value })} />
                  </label>
                  <button onClick={() => setAssigning({ ...assigning, [r.id]: myId })}>Me</button>
                  <button onClick={() => act(() => requirements.assign(projectId, r.id, (assigning[r.id] ?? '').trim() || null))}>Assign</button>
                </div>
              )}
              {splitting === r.id && (
                <div>
                  <label>Parts (one per line)
                    <textarea value={splitText} onChange={(e) => setSplitText(e.target.value)} />
                  </label>
                  <button onClick={() => act(async () => {
                    await requirements.split(projectId, r.id, splitText.split('\n').map((s) => s.trim()).filter(Boolean))
                    setSplitting(undefined)
                  })}>Confirm split</button>
                </div>
              )}
            </li>
          ))}
        </ul>
        <aside aria-label="Original RFP text">
          <h2>Original RFP text</h2>
          {current ? (
            <>
              <blockquote>{current.original_text || 'Not found in RFP'}</blockquote>
              <p>Source: <SourceLink source={current.source} projectId={projectId} /></p>
            </>
          ) : <p>No requirement selected.</p>}
        </aside>
      </div>
      {shown.length === 0 && !list.loading && <p>No requirements match.</p>}
      {canEdit && (
        <form onSubmit={(e) => { e.preventDefault(); void act(async () => { await requirements.create(projectId, { text: newText, type: newType, mandatory: newMandatory }); setNewText('') }) }} aria-label="Add requirement">
          <h2>Add requirement</h2>
          <label>Text <textarea value={newText} onChange={(e) => setNewText(e.target.value)} required /></label>
          <select aria-label="New type" value={newType} onChange={(e) => setNewType(e.target.value as RequirementType)}>
            {TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
          <label><input type="checkbox" checked={newMandatory} onChange={(e) => setNewMandatory(e.target.checked)} /> Mandatory</label>
          <button type="submit">Add</button>
        </form>
      )}
    </section>
  )
}
