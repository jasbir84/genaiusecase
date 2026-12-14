import { render } from '@testing-library/react'
import { vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { App } from '../App'
import { AuthProvider } from '../auth/AuthContext'
import type { Me, Role } from '../api/types'

export type Handler = { status?: number; body?: unknown } | ((req: { url: string; init?: RequestInit }) => { status?: number; body?: unknown })
export type Routes = Record<string, Handler>

export const user = (role: Role): Me => ({ id: '00000000-0000-0000-0000-000000000001', email: 'u@example.com', name: 'Test User', role })

/** Stubs global fetch. Keys are "METHOD /path" (path without the /api base, query included). */
export function mockFetch(routes: Routes) {
  const calls: { method: string; path: string; init?: RequestInit }[] = []
  const fn = vi.fn(async (url: string, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase()
    const path = url.replace(/^\/api/, '')
    calls.push({ method, path, init })
    const h = routes[`${method} ${path}`] ?? routes[`${method} ${path.split('?')[0]}`]
    if (!h) return new Response(JSON.stringify({ detail: `unmocked ${method} ${path}` }), { status: 404 })
    const r = typeof h === 'function' ? h({ url: path, init }) : h
    const status = r.status ?? 200
    return new Response(status === 204 ? null : JSON.stringify(r.body ?? {}), { status, headers: { 'Content-Type': 'application/json' } })
  })
  vi.stubGlobal('fetch', fn)
  return { calls, fn }
}

export function renderApp(path: string, role: Role | null, routes: Routes = {}) {
  const m = mockFetch({
    'GET /me': role ? { body: user(role) } : { status: 401, body: { detail: 'Authentication required' } },
    ...routes,
  })
  const utils = render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider><App /></AuthProvider>
    </MemoryRouter>,
  )
  return { ...m, ...utils }
}
