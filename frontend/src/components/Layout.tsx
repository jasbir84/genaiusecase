import { Link, Outlet } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { can } from '../auth/permissions'

export function Layout() {
  const auth = useAuth()
  if (auth.status === 'loading') return <p>Loading…</p>
  if (auth.status === 'denied') {
    return (
      <main role="alert">
        <h1>Access denied</h1>
        <p>Sign in through your organisation account, or ask an administrator for access.</p>
        <p>{auth.message}</p>
      </main>
    )
  }
  if (auth.status === 'error') return <main role="alert"><h1>Something went wrong</h1><p>{auth.message}</p></main>
  const { user } = auth
  return (
    <div className="app">
      <header>
        <strong>RFP Platform</strong>
        <nav aria-label="Main">
          <Link to="/">Projects</Link>
          <Link to="/knowledge/search">Knowledge search</Link>
          {can(user.role, 'MANAGE_KNOWLEDGE_BASE') && <Link to="/knowledge/admin">Knowledge base admin</Link>}
          {can(user.role, 'VIEW_AUDIT_LOG') && <Link to="/audit">Audit log</Link>}
          {can(user.role, 'VIEW_QUALITY_REPORT') && <Link to="/quality">Quality report</Link>}
        </nav>
        <span className="user">{user.name} ({user.role})</span>
      </header>
      <main><Outlet /></main>
    </div>
  )
}
