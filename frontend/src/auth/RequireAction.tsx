import type { ReactNode } from 'react'
import { useAuth } from './AuthContext'
import { can, type Action } from './permissions'

export function RequireAction({ action, children }: { action: Action; children: ReactNode }) {
  const auth = useAuth()
  if (auth.status !== 'ready' || !can(auth.user.role, action)) {
    return <div role="alert"><h2>No access</h2><p>Your role does not allow this screen.</p></div>
  }
  return <>{children}</>
}
