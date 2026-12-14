import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { can } from './auth/permissions'
import { renderApp } from './test/utils'

describe('permissions', () => {
  it('matches the design.md table', () => {
    expect(can('CONSULTANT', 'APPROVE_DRAFT')).toBe(false)
    expect(can('REVIEWER', 'APPROVE_DRAFT')).toBe(true)
    expect(can('REVIEWER', 'VIEW_AUDIT_LOG')).toBe(false)
    expect(can('ADMIN', 'MANAGE_KNOWLEDGE_BASE')).toBe(true)
    expect(can(undefined, 'CREATE_PROJECT')).toBe(false)
  })
})

describe('app shell', () => {
  it('shows admin-only links to administrators', async () => {
    renderApp('/', 'ADMIN')
    expect(await screen.findByRole('link', { name: 'Knowledge base admin' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Audit log' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Quality report' })).toBeInTheDocument()
  })

  it('hides admin-only links from consultants and blocks the KB admin route', async () => {
    renderApp('/knowledge/admin', 'CONSULTANT')
    expect(await screen.findByText('No access')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Knowledge base admin' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Audit log' })).not.toBeInTheDocument()
  })

  it('shows an access denied page on 401 and has no login form', async () => {
    renderApp('/', null)
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument()
    expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument()
  })

  it('sends no credentials header in tests (IAP identity only)', async () => {
    const { calls } = renderApp('/', 'REVIEWER')
    await screen.findByText(/Test User/)
    const h = (calls[0].init?.headers ?? {}) as Record<string, string>
    expect(h.Authorization).toBeUndefined()
  })
})
