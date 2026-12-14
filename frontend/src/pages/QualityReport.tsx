import { useState, type FormEvent } from 'react'
import { quality } from '../api'
import type { EvalItemInput, EvaluationReport } from '../api/types'
import { ErrorBanner } from '../components/ErrorBanner'
import { useLoad } from '../components/useAsync'

const pct = (v: number | null | undefined) => (v === null || v === undefined ? 'n/a' : `${(v * 100).toFixed(1)}%`)
const MAX_ITEMS = 25
const blank = (): EvalItemInput => ({ requirement_text: '', reference_answer: '', source_passage_id: '' })

export function QualityReport() {
  const report = useLoad(() => quality.report(), [])
  const [items, setItems] = useState<EvalItemInput[]>([blank()])
  const [result, setResult] = useState<EvaluationReport>()
  const [error, setError] = useState<unknown>()
  const r = report.data
  const update = (i: number, k: keyof EvalItemInput, v: string) => setItems(items.map((it, j) => (j === i ? { ...it, [k]: v } : it)))
  const run = async (e: FormEvent) => {
    e.preventDefault()
    try { setError(undefined); setResult(await quality.evaluate(items)) } catch (err) { setError(err) }
  }
  return (
    <section>
      <h1>Quality report</h1>
      <ErrorBanner error={report.error} />
      {r && (
        <dl>
          <dt>Helpful rate</dt><dd>{pct(r.helpful_rate)} ({r.rated_count} rated)</dd>
          <dt>Unedited approval rate</dt><dd>{pct(r.unedited_approval_rate)} ({r.approved_count} approved)</dd>
          <dt>Drafts</dt><dd>{r.draft_count}</dd>
        </dl>
      )}
      {r && (
        <table aria-label="Confidence distribution">
          <thead><tr><th>Confidence</th><th>Drafts</th><th>Rate</th></tr></thead>
          <tbody>
            {Object.entries(r.confidence_distribution).map(([k, n]) => (
              <tr key={k}><td>{k}</td><td>{n}</td><td>{pct(r.confidence_rates[k])}</td></tr>
            ))}
          </tbody>
        </table>
      )}
      <h2>Evaluation</h2>
      <ErrorBanner error={error} />
      <form onSubmit={run} aria-label="Evaluation">
        {items.map((it, i) => (
          <fieldset key={i}>
            <legend>Item {i + 1}</legend>
            <label>Requirement text {i + 1} <input value={it.requirement_text} onChange={(e) => update(i, 'requirement_text', e.target.value)} /></label>
            <label>Reference answer {i + 1} <input value={it.reference_answer} onChange={(e) => update(i, 'reference_answer', e.target.value)} /></label>
            <label>Source passage id {i + 1} <input value={it.source_passage_id} onChange={(e) => update(i, 'source_passage_id', e.target.value)} /></label>
            {items.length > 1 && <button type="button" onClick={() => setItems(items.filter((_, j) => j !== i))}>Remove item {i + 1}</button>}
          </fieldset>
        ))}
        <button type="button" disabled={items.length >= MAX_ITEMS} onClick={() => setItems([...items, blank()])}>Add item</button>
        <button type="submit">Run evaluation</button>
      </form>
      {result && (
        <dl aria-label="Evaluation result">
          <dt>Retrieval hit rate</dt><dd>{pct(result.retrieval_hit_rate)}</dd>
          <dt>Answer similarity</dt><dd>{result.answer_similarity === null ? 'n/a' : result.answer_similarity.toFixed(3)}</dd>
          <dt>Answered</dt><dd>{result.answered_count} of {result.item_count}</dd>
        </dl>
      )}
    </section>
  )
}
