import { test, expect } from '@playwright/test'
import { login, btn, open } from './helpers'
import type * as T from '../contract/types'
test('sign in, paste identifiers and create despite a duplicate', async ({ page: p }) => {
  await login(p)
  await p.keyboard.press('Control+k')
  await p.getByRole('combobox', { name: 'Search' }).evaluate((el) => {
    const d = new DataTransfer()
    d.setData('text', 'LOOM.07@example.test\n@demo__new')
    el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: d, bubbles: true, cancelable: true }))
  })
  await expect(p.locator('#hits')).toContainText('loom.07@example.test')
  await expect(p.locator('#hits')).toContainText('bit_lathe')
  await expect(p.locator('#hits')).toContainText('Not on any profile')
  await p.getByRole('option', { name: 'Create actor' }).click()
  await expect(p.getByLabel('Identifiers')).toHaveValue('@demo__new')
  await p.getByLabel('Name', { exact: true }).fill('bit_lathe')
  await p.getByLabel(/Why is this a subject/).fill('Named by two independent sources')
  await expect(p.getByText('Similar profiles')).toBeVisible()
  await btn(p, 'Create actor').click()
  await expect(p.getByRole('alert')).toContainText('already exist')
  await btn(p, 'Create anyway').click()
  await expect(p.locator('h1')).toHaveText('bit_lathe')
  await expect(p.locator('main')).toContainText('@demo__new')
})
test('drop, link, support, grade, refuse above cap, assess, freeze, review and download', async ({
  page: p,
  browser,
}) => {
  await login(p)
  const url = await open(p, 'moss_byte')
  const transfer = await p.evaluateHandle(() => {
    const d = new DataTransfer()
    d.items.add(new File(['DEMO FILE'], 'receipt.txt', { type: 'text/plain' }))
    return d
  })
  await p.locator('.tray').dispatchEvent('drop', { dataTransfer: transfer })
  await btn(p, 'Add possible').click()
  await btn(p, 'Link').click()
  await p.getByLabel('Is this about moss_byte?').selectOption('HIGH')
  await p.getByLabel('Why?').fill('Two corresponding aliases')
  await p.getByRole('dialog').getByRole('button', { name: 'Link' }).click()
  await expect(p.getByText('No possibles waiting')).toBeVisible()
  await p.getByLabel('Label', { exact: true }).fill('Contact')
  await p.getByLabel('Value', { exact: true }).fill('Roster operator')
  await p.getByLabel('Value', { exact: true }).press('Enter')
  await btn(p, 'Add support').click()
  await btn(p, 'Attach evidence').click()
  await expect(p.getByText('Nothing supports this yet')).toHaveCount(0)
  await p.locator('.claim .between button').click()
  await expect(p.locator('option[value=HIGH]')).toBeDisabled()
  await expect(p.getByRole('dialog')).toContainText('unsealed')
  await p.getByLabel('Is this true?').selectOption('MODERATE')
  await p.getByLabel('Reliability of the source').selectOption('B')
  await p.getByLabel('Credibility of the information').selectOption('2')
  await p.getByLabel('Basis').selectOption('DIRECT_OBSERVATION')
  await p.getByLabel('Reason', { exact: true }).fill('Original roster observed')
  await btn(p, 'Save grade').click()
  await expect(p.locator('.claim .between button .confidence')).toContainText('Moderate')
  const profile: T.ProfilePage = await (
    await p.request.get('/api/v1/profiles/' + url.split('/').pop())
  ).json()
  const token = (await p.context().cookies()).find((c) => c.name === '__Host-c8-csrf')!.value
  const response = await p.request.post('/api/v1/claims/' + profile.claims[0].id + '/grade', {
    headers: { 'X-CSRF-Token': token },
    data: {
      confidence: 'HIGH',
      rationale: 'Demo check',
      reliability: 'B',
      credibility: '2',
      basis: 'DIRECT_OBSERVATION',
    },
  })
  expect(response.status()).toBe(409)
  expect((await response.json()).error.reasons).toContain('All support is unsealed.')
  await p.getByRole('button', { name: /To complete/ }).click()
  await btn(p, 'Not assessed, because...').first().click()
  await p.getByLabel('Why was it not assessed?').fill('No text available')
  await btn(p, 'Mark not assessed').click()
  await expect(p.locator('footer .gatesdone')).toContainText('✓ Groups')
  await p.getByRole('button', { name: /To complete/ }).click()
  await btn(p, 'Submit').click()
  const without = p.getByLabel('Submit without this, because...')
  await expect(without).toHaveCount(2)
  for (const one of await without.all()) await one.fill('Authorized exception for demo')
  // What was not assessed is asked for at once. A requirement that is not met takes one step more.
  await p.getByText('Submit although it is missing, because...').click()
  await p.getByRole('dialog').getByLabel('Why', { exact: true }).fill('Authorized exception for demo')
  await btn(p, 'Submit for review').click()
  await expect(p.locator('h1')).toHaveText('Version 1')
  await expect(p.getByText('An independent reviewer is required.')).toBeVisible()
  const patch = await p.request.patch('/api/v1/profiles/' + profile.profile.id, {
    headers: { 'X-CSRF-Token': token },
    data: { summary: 'Updated after submission' },
  })
  expect(patch.ok()).toBeTruthy()
  const live = await p.request.post('/api/v1/profiles/' + profile.profile.id + '/claims', {
    headers: { 'X-CSRF-Token': token },
    data: { section: 'OVERVIEW', label: 'Later observation', value: 'Live profile only' },
  })
  expect(live.ok()).toBeTruthy()
  const r = await browser.newPage()
  await login(r, 'reviewer')
  await r.goto(p.url())
  await expect(r.getByText('Roster operator').first()).toBeVisible()
  await expect(r.getByText('Live profile only')).toHaveCount(0)
  await btn(r, 'Approve').click()
  await r.getByLabel('Note', { exact: true }).fill('Reviewed original')
  await r.getByRole('dialog').getByRole('button', { name: 'Approve' }).click()
  await btn(r, 'Report').click()
  await expect(r.getByLabel('Actor profile')).toBeChecked()
  await btn(r, 'Create report').click()
  const download = r.waitForEvent('download')
  await r.getByRole('link', { name: 'Download' }).first().click()
  const file = await download
  expect(file.suggestedFilename()).toBe('demo-v1.txt')
  expect(await file.failure()).toBeNull()
  const contents = await (await file.createReadStream()).toArray()
  const report = Buffer.concat(contents).toString()
  expect(report).toContain('Authorized exception for demo')
  expect(report).toContain('Roster operator')
  expect(report).not.toContain('Live profile only')
  await r.close()
})
test('import group map with safe defaults and explicit ties', async ({ page: p }) => {
  await login(p)
  await open(p, 'Tin Prism', 'groups')
  await btn(p, 'Import').click()
  await p
    .getByLabel('Text', { exact: true })
    .fill('bit_forge,operator,loom.07@example.test\nnew_demo,affiliate')
  await btn(p, 'Review import').click()
  await expect(p.getByLabel('Decision for bit_forge')).toHaveValue('MATCH')
  await expect(p.getByLabel('Decision for new_demo')).toHaveValue('NAME_ONLY')
  await expect(btn(p, 'Apply')).toBeDisabled()
  await btn(p, 'Accept all ties').click()
  await btn(p, 'Create 0 profiles, match 1, add 2 ties').click()
  await expect(p.locator('main')).toContainText('new_demo')
})
