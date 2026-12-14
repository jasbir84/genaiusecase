import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { summary } from '../api'
import { ErrorBanner } from '../components/ErrorBanner'
import { useLoad } from '../components/useAsync'
import { SourceLink } from './Requirements'

export const SUMMARY_LABELS: Record<string, string> = {
  objective: 'Objective', scope: 'Scope', technology_expectations: 'Technology expectations',
  submission_deadlines: 'Submission deadlines', qa_deadlines: 'Q&A deadlines',
  evaluation_criteria: 'Evaluation criteria', contract_terms: 'Contract terms',
}

export function RfpSummary() {
  const { projectId = '' } = useParams()
  const list = useLoad(() => summary.get(projectId), [projectId])
  const [editing, setEditing] = useState<string>()
  const [text, setText] = useState('')
  const [error, setError] = useState<unknown>()

  const save = async (key: string, value: string | null) => {
    try {
      setError(undefined)
      await summary.update(projectId, { [key]: value })
      setEditing(undefined)
      await list.reload()
    } catch (e) {
      setError(e)
    }
  }

  return (
    <section>
      <h1>RFP summary</h1>
      <p><Link to={`/projects/${projectId}`}>Back to project</Link></p>
      <ErrorBanner error={error ?? list.error} />
      {list.data?.map((item) => (
        <article key={item.key} aria-label={SUMMARY_LABELS[item.key] ?? item.key}>
          <h2>{SUMMARY_LABELS[item.key] ?? item.key}</h2>
          {!item.found && item.edited_value === null ? (
            <p className="muted">Not found in RFP</p>
          ) : (
            <p>{item.value}</p>
          )}
          {item.edited_value !== null && <small>Edited</small>}
          {item.found && <p>Source: <SourceLink source={item.source} projectId={projectId} /></p>}
          {editing === item.key ? (
            <>
              <textarea aria-label={`Edit ${item.key}`} value={text} onChange={(e) => setText(e.target.value)} />
              <button onClick={() => save(item.key, text)}>Save</button>
              <button onClick={() => setEditing(undefined)}>Cancel</button>
            </>
          ) : (
            <>
              <button onClick={() => { setEditing(item.key); setText(item.value) }}>Edit {SUMMARY_LABELS[item.key] ?? item.key}</button>
              {item.edited_value !== null && <button onClick={() => save(item.key, null)}>Revert to generated</button>}
            </>
          )}
        </article>
      ))}
    </section>
  )
}
