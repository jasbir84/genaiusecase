import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { renderApp } from '../test/utils'

const P = '/projects/p1/summary'
const item = (key: string, over = {}) => ({ key, generated_value: 'gen', edited_value: null, value: 'gen', found: true,
  source: { section_id: 's1', section_title: 'Intro', source_file: 'rfp.pdf', page_or_sheet: 'p.1' }, ...over })

describe('rfp summary', () => {
  it('labels items missing from the RFP as "Not found in RFP"', async () => {
    renderApp(P, 'CONSULTANT', { 'GET /projects/p1/summary': { body: [item('objective'), item('contract_terms', { found: false, value: '', generated_value: '', source: null })] } })
    const missing = await screen.findByRole('article', { name: 'Contract terms' })
    expect(within(missing).getByText('Not found in RFP')).toBeInTheDocument()
    const found = screen.getByRole('article', { name: 'Objective' })
    expect(within(found).queryByText('Not found in RFP')).not.toBeInTheDocument()
    expect(within(found).getByRole('link', { name: /Intro/ })).toBeInTheDocument()
  })

  it('saves an edit and reverts it with null', async () => {
    let edited: string | null = null
    const { calls } = renderApp(P, 'CONSULTANT', {
      'GET /projects/p1/summary': () => ({ body: [item('objective', edited ? { edited_value: edited, value: edited } : {})] }),
      'PATCH /projects/p1/summary': ({ init }) => { edited = (JSON.parse(init!.body as string).items.objective as string | null); return { body: [] } },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit Objective' }))
    const box = screen.getByLabelText('Edit objective')
    await userEvent.clear(box)
    await userEvent.type(box, 'Mine')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Mine')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Revert to generated' }))
    await screen.findByText('gen')
    const bodies = calls.filter((c) => c.method === 'PATCH').map((c) => JSON.parse(c.init!.body as string))
    expect(bodies).toEqual([{ items: { objective: 'Mine' } }, { items: { objective: null } }])
  })
})
