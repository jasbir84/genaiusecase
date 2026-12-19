import { readFileSync } from 'node:fs'
import { expect, test, type Browser, type Page } from '@playwright/test'

// Local test IAP setup: the backend verifies X-Goog-IAP-JWT-Assertion; these literal tokens are
// mapped to seeded users by backend/tests/e2e_server.py. They are not credentials.
const ARTIFACT_DIR = process.env.E2E_ARTIFACT_DIR ?? 'e2e/.generated'
const RFP = `${ARTIFACT_DIR}/rfp.docx`

async function signedInAs(browser: Browser, token: string): Promise<Page> {
  const ctx = await browser.newContext({
    extraHTTPHeaders: { 'X-Goog-IAP-JWT-Assertion': token },
    acceptDownloads: true,
  })
  return ctx.newPage()
}

test('main journey: project, RFP, requirements, approved draft, proposal export', async ({ browser }) => {
  const consultant = await signedInAs(browser, 'e2e-consultant')
  const reviewer = await signedInAs(browser, 'e2e-reviewer')

  // Create a project.
  await consultant.goto('/')
  await expect(consultant.getByText('(CONSULTANT)')).toBeVisible()
  const create = consultant.getByRole('form', { name: 'Create project' })
  await create.getByLabel('Project name').fill('Acme RFP')
  await create.getByLabel('Customer name').fill('Acme')
  await create.getByRole('button', { name: 'Create project' }).click()
  await expect(consultant.getByRole('heading', { name: 'Acme RFP' })).toBeVisible()
  const projectId = new URL(consultant.url()).pathname.split('/').pop()!

  // Upload the RFP. Parsing and extraction run as background jobs.
  await consultant.getByLabel(/Upload RFP file/).setInputFiles(RFP)
  // The file list does not return the parse job id, so the page does not poll a PENDING file
  // (see e2e-results.md). A user reloads, and so does this test.
  await expect(async () => {
    await consultant.reload()
    await expect(consultant.getByTestId('parse-status')).toHaveText('PARSED', { timeout: 1_000 })
  }).toPass({ timeout: 30_000, intervals: [500, 1_000] })
  await expect(consultant.getByRole('listitem').filter({ hasText: /^Hosting/ }).first()).toBeVisible()

  // View the extracted requirements.
  await consultant.getByRole('link', { name: 'Requirements', exact: true }).click()
  const list = consultant.getByRole('list', { name: 'Requirements' })
  await expect(list.getByTestId('requirement')).toHaveCount(3, { timeout: 30_000 })
  await expect(list).toContainText('ISO 27001 certified hosting')
  await expect(list).toContainText('encrypt all customer data at rest')
  await expect(list).toContainText('24/7 telephone support')

  // Generate a draft for the hosting requirement from the compliance matrix.
  await consultant.goto(`/projects/${projectId}/matrix`)
  const hostingRow = consultant.getByRole('row').filter({ hasText: 'ISO 27001 certified hosting' })
  await hostingRow.getByRole('button', { name: 'Generate draft' }).click()
  await expect(consultant.getByRole('heading', { name: 'Draft review' })).toBeVisible()
  await expect(consultant.getByText('Status:')).toContainText('DRAFT')
  await expect(consultant.getByLabel('Draft text')).not.toHaveValue('')
  await expect(consultant.getByRole('heading', { name: 'Citations' })).toBeVisible()
  await expect(consultant.locator('li.citation').first()).toContainText('kb_hosting')
  await consultant.getByRole('button', { name: 'Submit for review' }).click()
  await expect(consultant.getByText('Status:')).toContainText('IN_REVIEW')
  const draftPath = new URL(consultant.url()).pathname

  // A different user, the reviewer, approves it.
  await reviewer.goto(draftPath)
  await expect(reviewer.getByText('(REVIEWER)')).toBeVisible()
  await reviewer.getByRole('button', { name: 'Approve' }).click()
  await expect(reviewer.getByText('Status:')).toContainText('APPROVED')

  // Assemble the proposal. Only the approved response appears.
  await consultant.goto(`/projects/${projectId}/proposal`)
  await consultant.getByRole('button', { name: 'Assemble proposal' }).click()
  await expect(consultant.getByRole('button', { name: 'Export DOCX' })).toBeVisible()
  await expect(consultant.locator('article').filter({ hasText: 'ISO 27001 certified hosting' }).first()).toBeVisible()

  // Two mandatory/optional requirements still have no approved response: export asks first.
  await consultant.getByRole('button', { name: 'Export DOCX' }).click()
  const dialog = consultant.getByRole('alertdialog', { name: 'Pending requirements' })
  await expect(dialog).toContainText('2 requirement(s) have no approved response')
  const download = consultant.waitForEvent('download')
  await dialog.getByRole('button', { name: 'Export anyway' }).click()
  const file = await download
  expect(file.suggestedFilename()).toBe('proposal.docx')
  const bytes = readFileSync(await file.path())
  expect(bytes.subarray(0, 4).toString('latin1')).toBe('PK\u0003\u0004') // a DOCX is a zip
  await expect(consultant.getByRole('status')).toHaveText('Exported DOCX.')
})

test('a user without an account is shown access denied', async ({ browser }) => {
  const page = await signedInAs(browser, 'not-a-known-token')
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Access denied' })).toBeVisible()
})
