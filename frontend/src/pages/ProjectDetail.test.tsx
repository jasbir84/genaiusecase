import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { renderApp } from '../test/utils'

const P = '/projects/11111111-1111-1111-1111-111111111111'
const project = { id: '11111111-1111-1111-1111-111111111111', name: 'Acme RFP', customer_name: 'Acme', created_by: 'u', created_at: null }
const file = (over = {}) => ({ id: 'f1', name: 'rfp.pdf', format: 'pdf', size_bytes: 10, parse_status: 'PARSED', failure_reason: null, parse_job_id: null, unreadable_pages: [], ...over })

const base = (files: unknown[] = [], outline: unknown[] = []) => ({
  [`GET ${P}`]: { body: project },
  [`GET ${P}/files`]: { body: files },
  [`GET ${P}/outline`]: { body: outline },
})

describe('project detail', () => {
  it('shows parse status, failure reason and unreadable pages', async () => {
    renderApp(P, 'CONSULTANT', base([
      file({ parse_status: 'FAILED', failure_reason: 'File is encrypted' }),
      file({ id: 'f2', name: 'scan.pdf', unreadable_pages: [3, 7] }),
    ]))
    expect(await screen.findByText(/File is encrypted/)).toBeInTheDocument()
    expect(screen.getByText(/Unreadable pages: 3, 7/)).toBeInTheDocument()
    expect(screen.getByText('FAILED')).toBeInTheDocument()
  })

  it('shows job progress while parsing', async () => {
    renderApp(P, 'CONSULTANT', {
      ...base([file({ parse_status: 'PARSING', parse_job_id: 'j1' })]),
      'GET /jobs/j1': { body: { id: 'j1', type: 'parse', status: 'RUNNING', progress: 3, total: 10, error: null, failed_item: null, project_id: null } },
    })
    expect(await screen.findByText(/3\/10 \(30%\) RUNNING/)).toBeInTheDocument()
  })

  it('renders the section outline with extraction failures', async () => {
    renderApp(P, 'CONSULTANT', base([file()], [{
      file_id: 'f1', name: 'rfp.pdf', parse_status: 'PARSED', failure_reason: null, unreadable_pages: [],
      sections: [{ id: 's1', title: 'Scope', page_or_sheet: 'p.1', order: 1, source_file: 'rfp.pdf', extraction_failed: true,
        children: [{ id: 's2', title: 'Hosting', page_or_sheet: 'p.2', order: 2, source_file: 'rfp.pdf', extraction_failed: false, children: [] }] }],
    }]))
    expect(await screen.findByText('Hosting')).toBeInTheDocument()
    expect(screen.getByText(/Requirement extraction failed/)).toBeInTheDocument()
  })

  it.each([
    [413, 'File exceeds 50 MB', /File too large: File exceeds 50 MB/],
    [415, 'Unsupported format', /Unsupported file type: Unsupported format/],
    [422, 'File is password protected', /Upload failed: File is password protected/],
  ])('shows the server reason for upload error %i', async (status, detail, expected) => {
    renderApp(P, 'CONSULTANT', { ...base(), [`POST ${P}/files`]: { status, body: { detail } } })
    const input = await screen.findByLabelText(/Upload RFP file/)
    await userEvent.upload(input, new File(['x'], 'rfp.pdf', { type: 'application/pdf' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(expected)
  })

  it('rejects a file over 50 MB before upload', async () => {
    const { calls } = renderApp(P, 'CONSULTANT', base())
    const input = await screen.findByLabelText(/Upload RFP file/)
    const big = new File(['x'], 'big.pdf', { type: 'application/pdf' })
    Object.defineProperty(big, 'size', { value: 51 * 1024 * 1024 })
    await userEvent.upload(input, big)
    expect(await screen.findByRole('alert')).toHaveTextContent(/The limit is 50 MB/)
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
  })
  it('rejects an unsupported extension before upload', async () => {
    const { calls } = renderApp(P, 'CONSULTANT', base())
    const input = await screen.findByLabelText(/Upload RFP file/)
    await userEvent.upload(input, new File(['x'], 'notes.txt'), { applyAccept: false })
    expect(await screen.findByRole('alert')).toHaveTextContent(/Unsupported file type/)
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(false))
  })
})
