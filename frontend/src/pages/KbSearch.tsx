import { useState, type FormEvent } from 'react'
import { retrieval } from '../api'
import type { DocCategory, RetrieveResult } from '../api/types'
import { ErrorBanner } from '../components/ErrorBanner'
import { CATEGORIES } from './KbAdmin'

export function KbSearch() {
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('')
  const [industry, setIndustry] = useState('')
  const [technology, setTechnology] = useState('')
  const [result, setResult] = useState<RetrieveResult>()
  const [error, setError] = useState<unknown>()

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    try {
      setError(undefined)
      setResult(await retrieval.search({
        query,
        ...(category ? { category: category as DocCategory } : {}),
        ...(industry ? { industry } : {}),
        ...(technology ? { technology } : {}),
      }))
    } catch (err) {
      setError(err)
    }
  }

  return (
    <section>
      <h1>Knowledge search</h1>
      <form onSubmit={submit} aria-label="Search knowledge">
        <label>Query <input value={query} onChange={(e) => setQuery(e.target.value)} required /></label>
        <label>Category
          <select value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">All</option>
            {CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
        <label>Industry <input value={industry} onChange={(e) => setIndustry(e.target.value)} /></label>
        <label>Technology <input value={technology} onChange={(e) => setTechnology(e.target.value)} /></label>
        <button type="submit">Search</button>
      </form>
      <ErrorBanner error={error} />
      {result?.notice && <p role="status" className="notice">{result.notice}</p>}
      {result && result.passages.length === 0 && <p>{result.message ?? 'No relevant knowledge found.'}</p>}
      <ul>
        {result?.passages.map((p) => (
          <li key={p.passage_id}>
            <strong>{p.document_name}</strong> <small>{p.category} · {p.location} · score {p.score.toFixed(2)}</small>
            <p>{p.text}</p>
          </li>
        ))}
      </ul>
    </section>
  )
}
