import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { renderApp } from '../test/utils'

const doc = (over = {}) => ({ id: 'd1', name: 'Case.pdf', category: 'case_study', industry: null, technology: null, owner: null,
  effective_date: null, status: 'ACTIVE', version: 1, failure_reason: null, ...over })

async function pickFile(name = 'Case.pdf') {
  await userEvent.upload(await screen.findByLabelText(/Document file/), new File(['x'], name))
}

describe('KB admin', () => {
  it('shows a duplicate notice', async () => {
    renderApp('/knowledge/admin', 'ADMIN', {
      'GET /kb/documents': { body: [doc()] },
      'POST /kb/documents': { status: 200, body: { duplicate: true, document: doc(), unreadable_pages: [] } },
    })
    await pickFile()
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }))
    expect(await screen.findByRole('status')).toHaveTextContent(/Duplicate.*already in the knowledge base/)
  })

  it('sends category and metadata with the upload', async () => {
    const { calls } = renderApp('/knowledge/admin', 'ADMIN', {
      'GET /kb/documents': { body: [] },
      'POST /kb/documents': { status: 201, body: { duplicate: false, document: doc(), unreadable_pages: [] } },
    })
    await pickFile()
    await userEvent.selectOptions(screen.getByLabelText('Category', { selector: 'form select' }), 'pricing_guideline')
    await userEvent.type(screen.getByLabelText('Industry'), 'Retail')
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Ingested')
    const form = calls.find((c) => c.method === 'POST')!.init!.body as FormData
    expect(form.get('category')).toBe('pricing_guideline')
    expect(form.get('industry')).toBe('Retail')
  })

  it('shows the failure reason when ingestion fails', async () => {
    renderApp('/knowledge/admin', 'ADMIN', {
      'GET /kb/documents': { body: [doc({ id: 'd2', name: 'Bad.pdf', status: 'FAILED', failure_reason: 'File is corrupt' })] },
      'POST /kb/documents': { status: 422, body: { detail: 'Password protected', failure_reason: 'Password protected' } },
    })
    expect(await screen.findByText(/Failure reason: File is corrupt/)).toBeInTheDocument()
    await pickFile('Bad.pdf')
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Ingestion failed: Password protected')
  })

  it('changes a document status', async () => {
    const { calls } = renderApp('/knowledge/admin', 'ADMIN', {
      'GET /kb/documents': { body: [doc()] },
      'PATCH /kb/documents/d1/status': { body: doc({ status: 'EXPIRED' }) },
    })
    await userEvent.selectOptions(await screen.findByLabelText('Status of Case.pdf'), 'EXPIRED')
    await screen.findByLabelText('Status of Case.pdf')
    expect(JSON.parse(calls.find((c) => c.method === 'PATCH')!.init!.body as string)).toEqual({ status: 'EXPIRED' })
  })

  it('filters documents by status', async () => {
    renderApp('/knowledge/admin', 'ADMIN', {
      'GET /kb/documents': { body: [doc(), doc({ id: 'd3', name: 'Old.pdf', status: 'DEPRECATED' })] },
    })
    await screen.findByText('Old.pdf')
    await userEvent.selectOptions(screen.getByLabelText('Status', { selector: 'fieldset select' }), 'DEPRECATED')
    const table = screen.getByRole('table')
    expect(within(table).queryByText('Case.pdf')).not.toBeInTheDocument()
    expect(within(table).getByText('Old.pdf')).toBeInTheDocument()
  })
})

describe('KB search', () => {
  it('shows "No relevant knowledge found." when nothing matches', async () => {
    renderApp('/knowledge/search', 'CONSULTANT', {
      'POST /retrieve': { body: { passages: [], message: 'No relevant knowledge found.', notice: null } },
    })
    await userEvent.type(await screen.findByLabelText('Query'), 'quantum')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('No relevant knowledge found.')).toBeInTheDocument()
  })

  it('lists passages with scores and sends filters', async () => {
    const { calls } = renderApp('/knowledge/search', 'CONSULTANT', {
      'POST /retrieve': { body: { passages: [{ passage_id: 'p', document_id: 'd', document_name: 'Doc A', category: 'case_study', location: 'p.3', score: 0.8123, text: 'Passage body' }], message: null, notice: 'Only 1 passage' } },
    })
    await userEvent.type(await screen.findByLabelText('Query'), 'cloud')
    await userEvent.selectOptions(screen.getByLabelText('Category'), 'case_study')
    await userEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('Passage body')).toBeInTheDocument()
    expect(screen.getByText(/score 0.81/)).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Only 1 passage')
    expect(JSON.parse(calls.find((c) => c.method === 'POST' && c.path === '/retrieve')!.init!.body as string)).toEqual({ query: 'cloud', category: 'case_study' })
  })
})
