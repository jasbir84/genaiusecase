import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { renderApp } from '../test/utils'

describe('project list', () => {
  it('creates a project and opens it', async () => {
    const created = { id: 'p1', name: 'Acme', customer_name: 'Acme Corp', created_by: 'u', created_at: null }
    const { calls } = renderApp('/', 'CONSULTANT', {
      'GET /projects': { body: [] },
      'POST /projects': { status: 201, body: created },
      'GET /projects/p1': { body: created },
      'GET /projects/p1/files': { body: [] },
      'GET /projects/p1/outline': { body: [] },
    })
    await userEvent.type(await screen.findByLabelText('Project name'), 'Acme')
    await userEvent.type(screen.getByLabelText('Customer name'), 'Acme Corp')
    await userEvent.click(screen.getByRole('button', { name: 'Create project' }))
    expect(await screen.findByRole('heading', { name: 'Acme' })).toBeInTheDocument()
    expect(JSON.parse(calls.find((c) => c.method === 'POST')!.init!.body as string)).toEqual({ name: 'Acme', customer_name: 'Acme Corp' })
  })
  it('lists the projects returned by the server', async () => {
    const p = (id: string, name: string) => ({ id, name, customer_name: `${name} Corp`, created_by: 'u', created_at: null })
    renderApp('/', 'CONSULTANT', { 'GET /projects': { body: [p('p1', 'Alpha'), p('p2', 'Beta')] } })
    expect(await screen.findByRole('link', { name: 'Alpha' })).toHaveAttribute('href', '/projects/p1')
    expect(screen.getByRole('link', { name: 'Beta' })).toBeInTheDocument()
  })
})
