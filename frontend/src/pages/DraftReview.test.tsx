import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { renderApp } from '../test/utils'

const draft = (over = {}) => ({
  id: 'd1', requirement_id: 'r1', status: 'IN_REVIEW', text: 'We support SSO.', confidence: 'HIGH', suggested_compliance: 'COMPLIANT',
  unsupported_claims: [], citation_passage_ids: ['p1'], needs_review: false, can_retry: false, current_version_id: 'v2',
  citations: [{ id: 'c1', passage_id: 'p1', document_id: 'doc1' }], comments: [], stale_citation: false, ...over,
})
const citation = (over = {}) => ({ id: 'c1', draft_id: 'd1', passage_id: 'p1', passage_text: 'SSO via SAML is supported.', passage_location: 'p.4',
  source_document: { id: 'doc1', name: 'Security.pdf', status: 'ACTIVE' }, effective_date: '2024-05-01', stale_citation: false, message: null, ...over })
const versions = [
  { id: 'v2', text: 'We support SSO.', author_id: 'u', created_at: '2025-01-02T00:00:00Z', model_id: null },
  { id: 'v1', text: 'Original text', author_id: 'u', created_at: '2025-01-01T00:00:00Z', model_id: 'm' },
]
const base = (d = draft(), c = citation()) => ({
  'GET /drafts/d1': { body: d }, 'GET /drafts/d1/versions': { body: versions }, 'GET /citations/c1': { body: c },
})

describe('Draft review', () => {
  it('shows the confidence indicator and the citation passage with its effective date', async () => {
    renderApp('/drafts/d1', 'REVIEWER', base())
    expect(await screen.findByLabelText('Confidence')).toHaveTextContent('Confidence: HIGH')
    expect(await screen.findByText('SSO via SAML is supported.')).toBeInTheDocument()
    expect(screen.getByText('Security.pdf')).toBeInTheDocument()
    expect(screen.getByText(/Effective date: 2024-05-01/)).toBeInTheDocument()
  })

  it('shows stale and needs-review warnings', async () => {
    renderApp('/drafts/d1', 'REVIEWER', base(draft({ stale_citation: true, needs_review: true }), citation({ stale_citation: true })))
    expect((await screen.findAllByText(/Stale citation/)).length).toBeGreaterThan(0)
    expect(screen.getByText(/Needs review: this draft changed/)).toBeInTheDocument()
  })

  it('restores an earlier version using the current version as the lock', async () => {
    const { calls } = renderApp('/drafts/d1', 'CONSULTANT', {
      ...base(),
      'POST /drafts/d1/restore': { body: draft({ text: 'Original text', current_version_id: 'v3' }) },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Restore version v1' }))
    const call = calls.find((c) => c.path === '/drafts/d1/restore')!
    expect(JSON.parse(call.init!.body as string)).toEqual({ version_id: 'v1', expected_version_id: 'v2' })
  })

  it('shows a conflict prompt on 409 and reloads', async () => {
    renderApp('/drafts/d1', 'CONSULTANT', {
      ...base(),
      'PATCH /drafts/d1': { status: 409, body: { detail: 'Draft changed', latest_version_id: 'v9' } },
    })
    const box = await screen.findByLabelText('Draft text')
    await userEvent.type(box, ' more')
    await userEvent.click(screen.getByRole('button', { name: 'Save edit' }))
    expect(await screen.findByText(/changed by someone else/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reload latest version' })).toBeInTheDocument()
  })

  it('posts a comment and sends a rating', async () => {
    const { calls } = renderApp('/drafts/d1', 'CONSULTANT', {
      ...base(),
      'POST /drafts/d1/comments': { status: 201, body: { id: 'k', author_id: 'u', author_name: 'A', text: 'Looks good', created_at: '2025-01-03T00:00:00Z' } },
      'POST /drafts/d1/rating': { body: { draft_id: 'd1', rating: 'helpful' } },
    })
    await userEvent.type(await screen.findByLabelText('Comment'), 'Looks good')
    await userEvent.click(screen.getByRole('button', { name: 'Add comment' }))
    await userEvent.click(screen.getByRole('button', { name: 'Helpful' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Rating saved: helpful')
    expect(JSON.parse(calls.find((c) => c.path === '/drafts/d1/comments')!.init!.body as string)).toEqual({ text: 'Looks good' })
    expect(JSON.parse(calls.find((c) => c.path === '/drafts/d1/rating')!.init!.body as string)).toEqual({ rating: 'helpful' })
  })

  it('hides approve and reject for Consultants but shows them to Reviewers', async () => {
    const { unmount } = renderApp('/drafts/d1', 'CONSULTANT', base())
    await screen.findByLabelText('Confidence')
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
    unmount()
    renderApp('/drafts/d1', 'REVIEWER', base())
    expect(await screen.findByRole('button', { name: 'Approve' })).toBeInTheDocument()
  })

  it('approves with the expected version id', async () => {
    const { calls } = renderApp('/drafts/d1', 'REVIEWER', {
      ...base(), 'POST /drafts/d1/approve': { body: draft({ status: 'APPROVED' }) },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    expect(JSON.parse(calls.find((c) => c.path === '/drafts/d1/approve')!.init!.body as string)).toEqual({ expected_version_id: 'v2' })
  })
})
