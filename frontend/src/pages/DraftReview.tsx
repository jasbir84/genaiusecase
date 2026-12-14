import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { drafts } from '../api'
import { ApiError } from '../api/client'
import type { CitationDetail, Confidence, DraftDetail, DraftVersion, Length, Tone } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { can } from '../auth/permissions'
import { ErrorBanner } from '../components/ErrorBanner'
import { useLoad } from '../components/useAsync'

export function ConfidenceIndicator({ value }: { value: Confidence | null }) {
  return <span className={`confidence confidence-${(value ?? 'none').toLowerCase()}`} aria-label="Confidence">Confidence: {value ?? 'Not scored'}</span>
}

function CitationItem({ draftId, id, canEdit, onRemove }: { draftId: string; id: string; canEdit: boolean; onRemove: () => void }) {
  const c = useLoad<CitationDetail>(() => drafts.citation(id), [id])
  void draftId
  if (c.error) return <li><ErrorBanner error={c.error} /></li>
  if (!c.data) return <li>Loading citation…</li>
  const d = c.data
  return (
    <li className="citation">
      <strong>{d.source_document?.name ?? 'Source document deleted'}</strong>
      {d.source_document && <span> ({d.source_document.status})</span>}
      {d.passage_location && <span> · {d.passage_location}</span>}
      <div>Effective date: {d.effective_date ?? 'unknown'}</div>
      <blockquote>{d.passage_text ?? d.message ?? 'Passage unavailable'}</blockquote>
      {d.stale_citation && <p role="alert" className="warning">Stale citation: the source document is no longer active.</p>}
      {canEdit && <button onClick={onRemove}>Remove citation</button>}
    </li>
  )
}

export function DraftReview() {
  const { draftId = '' } = useParams()
  const auth = useAuth()
  const role = auth.status === 'ready' ? auth.user.role : undefined
  const draft = useLoad<DraftDetail>(() => drafts.get(draftId), [draftId])
  const [versions, setVersions] = useState<DraftVersion[]>([])
  const [text, setText] = useState('')
  const [comment, setComment] = useState('')
  const [instruction, setInstruction] = useState('')
  const [tone, setTone] = useState<Tone>('formal')
  const [length, setLength] = useState<Length>('standard')
  const [error, setError] = useState<unknown>()
  const [conflict, setConflict] = useState(false)
  const [rated, setRated] = useState<string>()
  const d = draft.data

  const loadVersions = () => drafts.versions(draftId).then(setVersions, setError)
  useEffect(() => { void loadVersions() }, [draftId]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (d) setText(d.text) }, [d?.text, d?.current_version_id]) // eslint-disable-line react-hooks/exhaustive-deps

  const apply = async (fn: () => Promise<unknown>): Promise<boolean> => {
    setError(undefined); setConflict(false)
    try {
      await fn()
      await draft.reload()
      await loadVersions()
      return true
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) { setConflict(true); setError(undefined) } else setError(e)
      return false
    }
  }
  if (draft.error && !d) return <ErrorBanner error={draft.error} />
  if (!d) return <p>Loading…</p>
  const vid = d.current_version_id ?? undefined
  const canApprove = can(role, 'APPROVE_DRAFT')
  const canReject = can(role, 'REJECT_DRAFT')
  const canEdit = can(role, 'EDIT_DRAFT')
  const canComment = can(role, 'COMMENT_DRAFT')

  return (
    <section>
      <h1>Draft review</h1>
      <p>Status: <strong>{d.status}</strong> · <ConfidenceIndicator value={d.confidence} /> · Suggested compliance: {d.suggested_compliance}</p>
      <ErrorBanner error={error} />
      {conflict && (
        <div role="alert" className="warning">
          This draft was changed by someone else. Your edit was not saved.
          <button onClick={() => { setConflict(false); void draft.reload() }}>Reload latest version</button>
        </div>
      )}
      {d.stale_citation && <p role="alert" className="warning">Stale citation: a cited document was deleted or is no longer active.</p>}
      {d.needs_review && <p role="alert" className="warning">Needs review: this draft changed after it was generated.</p>}
      {d.status === 'FAILED' && d.can_retry && <p role="alert" className="error">Generation failed. Retry from the compliance matrix.</p>}
      {d.unsupported_claims.length > 0 && (
        <div className="warning">
          <h3>Unsupported claims</h3>
          <ul>{d.unsupported_claims.map((c) => <li key={c}>{c}</li>)}</ul>
        </div>
      )}
      <label>Draft text
        <textarea value={text} rows={10} disabled={!canEdit} onChange={(e) => setText(e.target.value)} />
      </label>
      {canEdit && vid && <button disabled={text === d.text || !text.trim()} onClick={() => apply(() => drafts.edit(draftId, text, vid))}>Save edit</button>}
      <div>
        {canEdit && d.status === 'DRAFT' && <button onClick={() => apply(() => drafts.submit(draftId, vid))}>Submit for review</button>}
        {canApprove && <button onClick={() => apply(() => drafts.approve(draftId, vid))}>Approve</button>}
        {canReject && <button onClick={() => apply(() => drafts.reject(draftId, vid))}>Reject</button>}
      </div>

      {canEdit && (
        <form aria-label="Refine draft" onSubmit={(e) => { e.preventDefault(); void apply(() => drafts.refine(draftId, instruction, tone, length)) }}>
          <label>Refinement instruction <input value={instruction} onChange={(e) => setInstruction(e.target.value)} /></label>
          <label>Tone
            <select value={tone} onChange={(e) => setTone(e.target.value as Tone)}>
              {(['formal', 'technical', 'persuasive'] as Tone[]).map((t) => <option key={t}>{t}</option>)}
            </select>
          </label>
          <label>Length
            <select value={length} onChange={(e) => setLength(e.target.value as Length)}>
              {(['short', 'standard', 'detailed'] as Length[]).map((t) => <option key={t}>{t}</option>)}
            </select>
          </label>
          <button type="submit" disabled={!instruction.trim()}>Refine</button>
        </form>
      )}

      <h2>Citations</h2>
      {d.citations.length === 0 ? <p>No citations.</p> : (
        <ul>{d.citations.map((c) => (
          <CitationItem key={c.id} draftId={draftId} id={c.id} canEdit={canEdit} onRemove={() => apply(() => drafts.removeCitation(draftId, c.id))} />
        ))}</ul>
      )}

      <h2>Version history</h2>
      <ul>
        {versions.map((v) => (
          <li key={v.id}>
            {new Date(v.created_at).toLocaleString()} {v.id === d.current_version_id && <em>(current)</em>}
            <div className="version-text">{v.text}</div>
            {canEdit && vid && v.id !== d.current_version_id && (
              <button aria-label={`Restore version ${v.id}`} onClick={() => apply(() => drafts.restore(draftId, v.id, vid))}>Restore</button>
            )}
          </li>
        ))}
      </ul>

      <h2>Comments</h2>
      <ul>{d.comments.map((c) => <li key={c.id}><strong>{c.author_name ?? c.author_id}</strong>: {c.text}</li>)}</ul>
      {canComment && (
        <form aria-label="Add comment" onSubmit={(e) => { e.preventDefault(); void apply(() => drafts.comment(draftId, comment)).then((ok) => { if (ok) setComment('') }) }}>
          <label>Comment <input value={comment} onChange={(e) => setComment(e.target.value)} /></label>
          <button type="submit" disabled={!comment.trim()}>Add comment</button>
        </form>
      )}

      <h2>Rate this draft</h2>
      {(['helpful', 'not_helpful'] as const).map((r) => (
        <button key={r} onClick={() => apply(() => drafts.rate(draftId, r).then(() => setRated(r)))}>{r === 'helpful' ? 'Helpful' : 'Not helpful'}</button>
      ))}
      {rated && <p role="status">Rating saved: {rated === 'helpful' ? 'helpful' : 'not helpful'}.</p>}
    </section>
  )
}
