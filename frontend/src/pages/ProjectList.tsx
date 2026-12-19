import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { projects } from '../api'
import { ErrorBanner } from '../components/ErrorBanner'
import { useAuth } from '../auth/AuthContext'
import { can } from '../auth/permissions'
import { useLoad } from '../components/useAsync'

export function ProjectList() {
  const auth = useAuth()
  const nav = useNavigate()
  const [name, setName] = useState('')
  const [customer, setCustomer] = useState('')
  const [openId, setOpenId] = useState('')
  const [error, setError] = useState<unknown>()
  const canCreate = auth.status === 'ready' && can(auth.user.role, 'CREATE_PROJECT')
  const list = useLoad(() => projects.list(), [])

  const create = async (e: FormEvent) => {
    e.preventDefault()
    try {
      const p = await projects.create(name, customer)
      nav(`/projects/${p.id}`)
    } catch (err) {
      setError(err)
    }
  }
  const open = async (e: FormEvent) => {
    e.preventDefault()
    try {
      const p = await projects.get(openId.trim())
      nav(`/projects/${p.id}`)
    } catch (err) {
      setError(err)
    }
  }
  return (
    <section>
      <h1>Projects</h1>
      <ErrorBanner error={error} />
      <ErrorBanner error={list.error} />
      {list.loading ? <p>Loading projects…</p> : (list.data ?? []).length === 0 ? <p>No projects yet.</p> : (
        <ul aria-label="Projects">
          {(list.data ?? []).map((p) => (
            <li key={p.id}><Link to={`/projects/${p.id}`}>{p.name}</Link> – {p.customer_name}</li>
          ))}
        </ul>
      )}
      {canCreate && (
        <form onSubmit={create} aria-label="Create project">
          <h2>New project</h2>
          <label>Project name <input value={name} onChange={(e) => setName(e.target.value)} required /></label>
          <label>Customer name <input value={customer} onChange={(e) => setCustomer(e.target.value)} required /></label>
          <button type="submit">Create project</button>
        </form>
      )}
      <form onSubmit={open} aria-label="Open project">
        <h2>Open by id</h2>
        <label>Project id <input value={openId} onChange={(e) => setOpenId(e.target.value)} required /></label>
        <button type="submit">Open</button>
      </form>
    </section>
  )
}
