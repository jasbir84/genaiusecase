import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { me as fetchMe } from '../api'
import { ApiError } from '../api/client'
import type { Me } from '../api/types'

type AuthState =
  | { status: 'loading' }
  | { status: 'denied'; message: string }
  | { status: 'error'; message: string }
  | { status: 'ready'; user: Me }

const Ctx = createContext<AuthState>({ status: 'loading' })
export const useAuth = () => useContext(Ctx)

/** Loads the IAP-authenticated user from the backend. There is no login form. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({ status: 'loading' })
  useEffect(() => {
    fetchMe().then(
      (user) => setState({ status: 'ready', user }),
      (e: unknown) => {
        if (e instanceof ApiError && (e.status === 401 || e.status === 403)) {
          setState({ status: 'denied', message: e.message })
        } else {
          setState({ status: 'error', message: e instanceof Error ? e.message : 'Could not reach the server' })
        }
      },
    )
  }, [])
  return <Ctx.Provider value={state}>{children}</Ctx.Provider>
}
