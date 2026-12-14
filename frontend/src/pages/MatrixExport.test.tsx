import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { renderApp } from '../test/utils'

const row = (over = {}) => ({ requirement_id: 'r1', requirement_text: 'Must support SSO', type: 'functional', mandatory: true,
  compliance_status: 'NON_COMPLIANT', suggested_compliance: 'COMPLIANT', response_status: '', response: '', draft_id: '', ...over })
const matrix = (rows = [row()], n = 1) => ({ rows, non_compliant_mandatory_count: n })
const proposal = { id: 'pr1', project_id: 'p1', template_id: null, pending_requirement_ids: ['r1'],
  sections: [{ key: 'executive_summary', title: 'Executive summary', note: '', text: 'Summary text' }] }

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => 'blob:x')
  URL.revokeObjectURL = vi.fn()
  HTMLAnchorElement.prototype.click = vi.fn()
})

describe('Compliance matrix and dashboard', () => {
  it('shows the mandatory non-compliant count and suggested compliance', async () => {
    renderApp('/projects/p1/matrix', 'CONSULTANT', {
      'GET /projects/p1/matrix': { body: matrix([row(), row({ requirement_id: 'r2', requirement_text: 'Other', mandatory: false })], 1) },
      'GET /projects/p1/dashboard': { body: { requirements_total: 2, non_compliant_mandatory_count: 1 } },
    })
    await waitFor(() => expect(screen.getByTestId('nc-count')).toHaveTextContent('1'))
    expect(screen.getByText('Must support SSO')).toBeInTheDocument()
    expect(screen.getAllByText('COMPLIANT').length).toBeGreaterThan(0)
  })

  it('edits compliance status and refreshes the count', async () => {
    let count = 1
    const { calls } = renderApp('/projects/p1/matrix', 'CONSULTANT', {
      'GET /projects/p1/matrix': () => ({ body: matrix([row({ compliance_status: count ? 'NON_COMPLIANT' : 'COMPLIANT' })], count) }),
      'GET /projects/p1/dashboard': () => ({ body: { requirements_total: 1, non_compliant_mandatory_count: count } }),
      'PUT /projects/p1/requirements/r1/compliance': () => { count = 0; return { body: matrix([row({ compliance_status: 'COMPLIANT' })], 0) } },
    })
    await userEvent.selectOptions(await screen.findByLabelText('Status of Must support SSO'), 'COMPLIANT')
    await waitFor(() => expect(screen.getByTestId('nc-count')).toHaveTextContent('0'))
    expect(JSON.parse(calls.find((c) => c.method === 'PUT')!.init!.body as string)).toEqual({ status: 'COMPLIANT' })
  })

  it('downloads the XLSX', async () => {
    const { calls } = renderApp('/projects/p1/matrix', 'CONSULTANT', {
      'GET /projects/p1/matrix': { body: matrix() },
      'GET /projects/p1/dashboard': { body: { requirements_total: 1, non_compliant_mandatory_count: 1 } },
      'GET /projects/p1/matrix.xlsx': { body: {} },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Export XLSX' }))
    await waitFor(() => expect(calls.some((c) => c.path === '/projects/p1/matrix.xlsx')).toBe(true))
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled())
  })
})

describe('Matrix draft links', () => {
  it('links rows that have a draft and offers generate otherwise', async () => {
    renderApp('/projects/p1/matrix', 'CONSULTANT', {
      'GET /projects/p1/matrix': { body: matrix([row({ draft_id: 'd9', response_status: 'DRAFT' }), row({ requirement_id: 'r2', requirement_text: 'Other' })]) },
      'GET /projects/p1/dashboard': { body: { requirements_total: 2, non_compliant_mandatory_count: 1 } },
    })
    const link = await screen.findByRole('link', { name: 'Open draft' })
    expect(link).toHaveAttribute('href', '/drafts/d9')
    expect(screen.getAllByRole('button', { name: 'Generate draft' })).toHaveLength(1)
  })
})
describe('Proposal assembly content', () => {
  it('shows responses, matrix rows and standard content', async () => {
    const full = { ...proposal, sections: [
      { key: 'customer_need', title: 'Customer need', note: '', text: 'Need text', standard_content: 'Boilerplate here' },
      { key: 'responses', title: 'Responses', note: '', text: '', standard_content: '', responses: [{ requirement_id: 'r1', requirement: 'Must support SSO', text: 'We support SAML.' }] },
      { key: 'compliance_matrix', title: 'Matrix', note: '', text: '', standard_content: '', rows: [row()] },
    ] }
    renderApp('/projects/p1/proposal', 'CONSULTANT', {
      'GET /templates': { body: [] },
      'POST /projects/p1/proposal': { status: 201, body: full },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Assemble proposal' }))
    expect(await screen.findByText('We support SAML.')).toBeInTheDocument()
    expect(screen.getByText('Boilerplate here')).toBeInTheDocument()
    expect(screen.getByText('Must support SSO', { selector: 'td' })).toBeInTheDocument()
    expect(screen.getByText('NON_COMPLIANT')).toBeInTheDocument()
  })
})
describe('Proposal export', () => {
  const pending = { status: 409, body: { detail: { message: 'pending', requires_confirmation: true, pending: [{ requirement_id: 'r1', text: 'Must support SSO' }] } } }

  async function assemble() {
    await userEvent.click(await screen.findByRole('button', { name: 'Assemble proposal' }))
    await screen.findByText('Summary text')
  }

  it('warns about pending requirements before DOCX export and exports only after confirming', async () => {
    let n = 0
    const { calls } = renderApp('/projects/p1/proposal', 'CONSULTANT', {
      'GET /templates': { body: [] },
      'POST /projects/p1/proposal': { status: 201, body: proposal },
      'POST /proposals/pr1/export': () => (n++ === 0 ? pending : { body: {} }),
    })
    await assemble()
    await userEvent.click(screen.getByRole('button', { name: 'Export DOCX' }))
    const dialog = await screen.findByRole('alertdialog')
    expect(dialog).toHaveTextContent('Must support SSO')
    expect(URL.createObjectURL).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Export anyway' }))
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Exported DOCX'))
    const bodies = calls.filter((c) => c.path === '/proposals/pr1/export').map((c) => JSON.parse(c.init!.body as string))
    expect(bodies).toEqual([{ format: 'docx', confirm_pending: false }, { format: 'docx', confirm_pending: true }])
  })

  it('shows the same warning for PDF and lets the user cancel', async () => {
    renderApp('/projects/p1/proposal', 'CONSULTANT', {
      'GET /templates': { body: [] },
      'POST /projects/p1/proposal': { status: 201, body: proposal },
      'POST /proposals/pr1/export': pending,
    })
    await assemble()
    await userEvent.click(screen.getByRole('button', { name: 'Export PDF' }))
    await screen.findByRole('alertdialog')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('exports directly when nothing is pending', async () => {
    renderApp('/projects/p1/proposal', 'CONSULTANT', {
      'GET /templates': { body: [] },
      'POST /projects/p1/proposal': { status: 201, body: { ...proposal, pending_requirement_ids: [] } },
      'POST /proposals/pr1/export': { body: {} },
    })
    await assemble()
    await userEvent.click(screen.getByRole('button', { name: 'Export PDF' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Exported PDF')
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })
})
