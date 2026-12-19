import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { renderApp, user } from '../test/utils'

const P = '/projects/p1'
const src = { section_id: 's1', section_title: 'Scope', source_file: 'rfp.pdf', page_or_sheet: 'p.4' }
const req = (id: string, over = {}) => ({
  id, project_id: 'p1', text: `Req ${id}`, type: 'functional', mandatory: true, user_edited: false, needs_review: false,
  assignee_id: null, compliance_status: 'NOT_ASSESSED', source: src, original_text: `Original ${id}`, ...over,
})

describe('requirements', () => {
  it('shows each requirement beside its original RFP text with a source link', async () => {
    renderApp(`${P}/requirements`, 'CONSULTANT', { [`GET ${P}/requirements`]: { body: [req('a'), req('b', { needs_review: true })] } })
    expect(await screen.findByText('Original a')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Scope \(rfp.pdf, p.4\)/ })).toBeInTheDocument()
    expect(screen.getByText('Needs review')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Req b' }))
    expect(screen.getByText('Original b')).toBeInTheDocument()
  })

  it('filters by type, mandatory and needs-review', async () => {
    renderApp(`${P}/requirements`, 'CONSULTANT', {
      [`GET ${P}/requirements`]: { body: [req('a'), req('b', { type: 'compliance' }), req('c', { mandatory: false }), req('d', { needs_review: true })] },
    })
    await screen.findByText('Original a')
    await userEvent.selectOptions(screen.getByLabelText('Type', { selector: 'fieldset select' }), 'compliance')
    expect(screen.getAllByTestId('requirement')).toHaveLength(1)
    await userEvent.selectOptions(screen.getByLabelText('Type', { selector: 'fieldset select' }), '')
    await userEvent.selectOptions(screen.getByLabelText('Mandatory', { selector: 'fieldset select' }), 'false')
    expect(screen.getAllByTestId('requirement')).toHaveLength(1)
    await userEvent.selectOptions(screen.getByLabelText('Mandatory', { selector: 'fieldset select' }), '')
    await userEvent.click(screen.getByLabelText('Needs review only'))
    expect(screen.getAllByTestId('requirement')).toHaveLength(1)
  })

  it('filters by assignee through the query parameter', async () => {
    const { calls } = renderApp(`${P}/requirements`, 'CONSULTANT', { [`GET ${P}/requirements`]: { body: [req('a')] } })
    await screen.findByText('Original a')
    await userEvent.click(screen.getByRole('button', { name: 'Assigned to me' }))
    await screen.findByText('Original a')
    expect(calls.some((c) => c.path === `${P}/requirements?assignee_id=${user('CONSULTANT').id}`)).toBe(true)
  })

  it('shows the assignee name from the user list', async () => {
    renderApp(`${P}/requirements`, 'CONSULTANT', {
      [`GET ${P}/requirements`]: { body: [req('a', { assignee_id: 'u9' })] },
      'GET /users': { body: [{ id: 'u9', name: 'Ada Lovelace' }] },
    })
    expect(await screen.findByText(/assignee Ada Lovelace/)).toBeInTheDocument()
  })
  it('edits a requirement', async () => {
    const { calls } = renderApp(`${P}/requirements`, 'CONSULTANT', {
      [`GET ${P}/requirements`]: { body: [req('a')] },
      [`PATCH ${P}/requirements/a`]: { body: req('a', { text: 'New text' }) },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    const box = screen.getByLabelText('Requirement text')
    await userEvent.clear(box)
    await userEvent.type(box, 'New text')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText('Original a')
    expect(JSON.parse(calls.find((c) => c.method === 'PATCH')!.init!.body as string)).toEqual({ text: 'New text' })
  })

  it('merges selected requirements', async () => {
    const { calls } = renderApp(`${P}/requirements`, 'CONSULTANT', {
      [`GET ${P}/requirements`]: { body: [req('a'), req('b')] },
      [`POST ${P}/requirements/merge`]: { body: req('m') },
    })
    await userEvent.click(await screen.findByLabelText('Select Req a'))
    expect(screen.getByRole('button', { name: 'Merge selected' })).toBeDisabled()
    await userEvent.click(screen.getByLabelText('Select Req b'))
    await userEvent.click(screen.getByRole('button', { name: 'Merge selected' }))
    await screen.findByText('Original a')
    expect(JSON.parse(calls.find((c) => c.path.endsWith('/merge'))!.init!.body as string)).toEqual({ ids: ['a', 'b'] })
  })

  it('splits a requirement into parts', async () => {
    const { calls } = renderApp(`${P}/requirements`, 'CONSULTANT', {
      [`GET ${P}/requirements`]: { body: [req('a')] },
      [`POST ${P}/requirements/a/split`]: { body: [req('x'), req('y')] },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Split' }))
    await userEvent.type(screen.getByLabelText(/Parts/), 'first{enter}second')
    await userEvent.click(screen.getByRole('button', { name: 'Confirm split' }))
    await screen.findByText('Original a')
    expect(JSON.parse(calls.find((c) => c.path.endsWith('/split'))!.init!.body as string)).toEqual({ parts: ['first', 'second'] })
  })

  it('assigns a requirement to me', async () => {
    const { calls } = renderApp(`${P}/requirements`, 'CONSULTANT', {
      [`GET ${P}/requirements`]: { body: [req('a')] },
      [`PUT ${P}/requirements/a/assignee`]: { body: req('a') },
    })
    const item = await screen.findByTestId('requirement')
    await userEvent.click(within(item).getByRole('button', { name: 'Me' }))
    await userEvent.click(within(item).getByRole('button', { name: 'Assign' }))
    await screen.findByText('Original a')
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.init!.body as string)).toEqual({ assignee_id: user('CONSULTANT').id })
  })

  it('deletes a requirement', async () => {
    const { calls } = renderApp(`${P}/requirements`, 'CONSULTANT', {
      [`GET ${P}/requirements`]: { body: [req('a')] },
      [`DELETE ${P}/requirements/a`]: { status: 204 },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    await screen.findByText('Original a')
    expect(calls.some((c) => c.method === 'DELETE')).toBe(true)
  })
})
