import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { renderApp } from '../test/utils'

const entry = { id: 1, ts: '2025-01-01T00:00:00Z', actor_id: null, action: 'draft.approve', target_type: 'draft', target_id: 'd1', details: { why: 'x' } }
const report = { helpful_rate: null, rated_count: 0, unedited_approval_rate: 0.5, approved_count: 2,
  confidence_distribution: { HIGH: 2, LOW: 0 }, confidence_rates: { HIGH: 1, LOW: null }, draft_count: 2 }

describe('Admin-only screens', () => {
  it.each([['/audit', 'CONSULTANT'], ['/audit', 'REVIEWER'], ['/quality', 'CONSULTANT'], ['/quality', 'REVIEWER']] as const)(
    '%s is blocked for %s', async (path, role) => {
      const { calls } = renderApp(path, role)
      expect(await screen.findByText('No access')).toBeInTheDocument()
      expect(calls.some((c) => c.path.startsWith('/audit') || c.path.startsWith('/quality'))).toBe(false)
      expect(screen.queryByRole('link', { name: 'Audit log' })).not.toBeInTheDocument()
    })

  it('shows audit and quality links to Administrators', async () => {
    renderApp('/', 'ADMIN')
    expect(await screen.findByRole('link', { name: 'Audit log' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Quality report' })).toBeInTheDocument()
  })

  it('sends audit filters as query parameters with timezone-aware dates', async () => {
    const { calls } = renderApp('/audit', 'ADMIN', { 'GET /audit': { body: [entry] } })
    expect(await screen.findByText('draft.approve')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Action'), 'draft.approve')
    await userEvent.type(screen.getByLabelText('User id'), 'u-1')
    await userEvent.type(screen.getByLabelText('From'), '2025-01-01T10:00')
    await userEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
    await waitFor(() => expect(calls.filter((c) => c.path.startsWith('/audit')).length).toBe(2))
    const q = new URLSearchParams(calls.filter((c) => c.path.startsWith('/audit')).pop()!.path.split('?')[1])
    expect(q.get('action')).toBe('draft.approve')
    expect(q.get('user')).toBe('u-1')
    expect(q.get('start')).toMatch(/Z$/)
    expect(q.get('limit')).toBe('50')
    await userEvent.click(screen.getByRole('button', { name: 'Details' }))
    expect(screen.getByText(/"why": "x"/)).toBeInTheDocument()
  })

  it('shows n/a for null rates and the confidence distribution', async () => {
    renderApp('/quality', 'ADMIN', { 'GET /quality': { body: report } })
    const dd = await screen.findByText(/n\/a \(0 rated\)/)
    expect(dd).toBeInTheDocument()
    expect(screen.getByText('50.0% (2 approved)')).toBeInTheDocument()
    expect(screen.getByRole('table', { name: 'Confidence distribution' })).toHaveTextContent('LOW0n/a')
  })

  it('runs an evaluation', async () => {
    const { calls } = renderApp('/quality', 'ADMIN', {
      'GET /quality': { body: report },
      'POST /quality/evaluations': { body: { retrieval_hit_rate: 1, answer_similarity: null, item_count: 1, answered_count: 0, items: [] } },
    })
    await userEvent.type(await screen.findByLabelText('Requirement text 1'), 'Q')
    await userEvent.type(screen.getByLabelText('Reference answer 1'), 'A')
    await userEvent.type(screen.getByLabelText('Source passage id 1'), '00000000-0000-0000-0000-000000000001')
    await userEvent.click(screen.getByRole('button', { name: 'Run evaluation' }))
    expect(await screen.findByLabelText('Evaluation result')).toHaveTextContent('Retrieval hit rate100.0%')
    expect(JSON.parse(calls.find((c) => c.path === '/quality/evaluations')!.init!.body as string).items).toHaveLength(1)
  })
})
