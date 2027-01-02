import { AxeBuilder } from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'
import { btn, find, login, open } from './helpers'
import type * as T from '../contract/types'
const shelf = (p: Page) => p.locator('.shelf')
const outline = (p: Page) => p.getByRole('region', { name: 'Outline' })
const order = (p: Page) => p.getByRole('list', { name: 'Chosen appendices' })
const reader = (p: Page) => p.getByRole('dialog')
const add = (p: Page, title: string) => btn(shelf(p), title).click()
async function builder(p: Page, user = 'admin') {
  await login(p, user)
  const url = await open(p, 'ridge_ferry', 'reports')
  await p.getByRole('link', { name: 'Custom report' }).click()
  await expect(p.getByRole('heading', { name: 'Custom report' })).toBeVisible()
  await expect(shelf(p)).toBeVisible()
  return url
}
const accessible = async (p: Page) => {
  const { violations } = await new AxeBuilder({ page: p })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
    .analyze()
  expect(violations.map((v) => v.id + ' ' + v.nodes[0].target)).toEqual([])
}
test('a report is put together, made and downloaded', async ({ page: p }) => {
  await p.emulateMedia({ reducedMotion: 'reduce' })
  await builder(p)
  const make = btn(p, 'Make report')
  for (const on of ['Summary', 'Key judgements', 'What is not known'])
    await expect(p.getByLabel(on, { exact: true })).toBeChecked()
  for (const box of await p.getByRole('group', { name: 'Extra' }).getByRole('checkbox').all())
    await expect(box).not.toBeChecked()
  await expect(p.getByLabel('Typing signature')).toBeDisabled()
  await expect(p.getByText('The typing signature has not been run.')).toBeVisible()
  await expect(outline(p)).toContainText(
    'PDF, TLP:AMBER, 10 parts, 0 appendices. It is locked for 5 years.',
  )
  await p.getByLabel('Title').fill('  ')
  await expect(make).toBeDisabled()
  await btn(p, 'Write a title').click()
  await expect(p.getByLabel('Title')).toBeFocused()
  await p.getByLabel('Title').fill('Night crossings')
  await p.getByLabel('Who is it for?').fill('Partner desk')
  await p.getByLabel('Introduction').fill('Written for the spring review.')
  await p.getByLabel('Capability').uncheck()
  await p.getByLabel('Behaviour', { exact: true }).check()
  await expect(make).toBeDisabled()
  await btn(p, 'Say why behaviour is included').click()
  await expect(p.getByLabel('Why include behaviour?')).toBeFocused()
  await p.keyboard.type('The partner asked about payment habits')
  await add(p, 'Support advert')
  await expect(outline(p)).toContainText('TLP:AMBER+STRICT, 10 parts, 1 appendix')
  await add(p, 'Crossing rules')
  await p.getByLabel('Note for appendix B').fill('The first rule matters')
  for (const theme of ['light', 'dark']) {
    await p.evaluate((t) => (document.documentElement.dataset.theme = t), theme)
    await accessible(p)
  }
  // A refusal keeps everything that was chosen.
  await p.route(
    '**/reports/custom',
    (route) =>
      route.fulfill({
        status: 409,
        json: {
          error: {
            code: 'conflict',
            message: 'The version is out of date.',
            reasons: ['A source was ruled out.'],
          },
        },
      }),
    { times: 1 },
  )
  await make.click()
  await expect(outline(p).getByRole('alert')).toContainText('A source was ruled out.')
  await expect(p.getByLabel('Title')).toHaveValue('Night crossings')
  await expect(order(p).getByRole('listitem')).toHaveCount(2)
  const sent = p.waitForRequest('**/reports/custom')
  await make.click()
  const body: T.CustomReport = (await sent).postDataJSON()
  expect(body).toMatchObject({
    title: 'Night crossings',
    recipient: 'Partner desk',
    reason: 'The partner asked about payment habits',
  })
  expect(body.parts).toContain('BEHAVIOUR')
  expect(body.parts).not.toContain('CAPABILITY')
  expect(body.appendices.map((x) => [x.note, x.chat])).toEqual([
    ['', null],
    ['The first rule matters', null],
  ])
  await expect(p.getByText('Report made')).toBeVisible()
  await expect(outline(p)).toContainText('Locked until')
  const download = p.waitForEvent('download')
  await p.getByRole('link', { name: 'Download' }).click()
  const text = Buffer.concat(await (await (await download).createReadStream()).toArray()).toString()
  expect(text).toContain('Night crossings')
  expect(text).toMatch(/Left out: .*Capability/)
  // Made, so nothing is lost by leaving.
  await p.getByRole('link', { name: 'All reports' }).click()
  await expect(p.getByText('demo-v1-custom.pdf').first()).toBeVisible()
  await expect(p.locator('.report-row').filter({ hasText: 'demo-v1-custom.pdf' }).first()).toContainText(
    'Custom report',
  )
})
test('the evidence is searched, filtered, added with one click and put in order', async ({ page: p }) => {
  await builder(p)
  await expect(shelf(p)).not.toContainText('Not theirs')
  await expect(shelf(p).locator('.choices.pictures img')).toHaveCount(5)
  await expect(shelf(p)).toContainText('hxxps://board[.]example/thread/19')
  await btn(p, 'Used by a claim').click()
  await expect(shelf(p).getByRole('listitem')).toHaveCount(4)
  await p.getByLabel('Search evidence').fill('no such thing')
  await expect(shelf(p)).toContainText('No results')
  await btn(p, 'Clear filters').click()
  await btn(p, 'Dump matches 2').click()
  await expect(shelf(p).getByRole('listitem')).toHaveCount(2)
  await add(p, 'Row 41')
  await btn(p, 'All 13').click()
  for (const title of ['Ferry mark', 'Crossing rules', 'Channel picture']) await add(p, title)
  await expect(btn(shelf(p), 'Ferry mark')).toHaveAttribute('aria-pressed', 'true')
  const titles = order(p).locator('.item-title')
  await expect(titles).toHaveText(['Row 41', 'Ferry mark', 'Crossing rules', 'Channel picture'])
  await add(p, 'Channel picture')
  await expect(titles).toHaveText(['Row 41', 'Ferry mark', 'Crossing rules'])
  // By keyboard: the button keeps the focus, and hands it on where it ends.
  await btn(p, 'Up, Crossing rules').focus()
  await p.keyboard.press('Enter')
  await expect(titles).toHaveText(['Row 41', 'Crossing rules', 'Ferry mark'])
  await expect(btn(p, 'Up, Crossing rules')).toBeFocused()
  await p.keyboard.press('Enter')
  await expect(titles).toHaveText(['Crossing rules', 'Row 41', 'Ferry mark'])
  await expect(btn(p, 'Down, Crossing rules')).toBeFocused()
  await expect(p.getByText('Crossing rules is now appendix A')).toBeAttached()
  await expect(outline(p).locator('.lettered li').first()).toContainText('Crossing rules')
  // By dragging.
  const grips = order(p).locator('.grip')
  await grips.first().scrollIntoViewIfNeeded()
  const from = (await grips.first().boundingBox())!,
    to = (await order(p).getByRole('listitem').last().boundingBox())!
  await p.mouse.move(from.x + 5, from.y + 10)
  await p.mouse.down()
  await p.mouse.move(from.x + 8, from.y + 30, { steps: 4 })
  await p.mouse.move(to.x + 40, to.y + to.height - 4, { steps: 12 })
  await p.mouse.up()
  await expect(titles).toHaveText(['Row 41', 'Ferry mark', 'Crossing rules'])
  // The title opens the evidence without leaving the report.
  await order(p).getByRole('link', { name: 'Ferry mark', exact: true }).click()
  await expect(p.getByRole('dialog', { name: 'Ferry mark' })).toBeVisible()
  await p.keyboard.press('Escape')
  await expect(titles).toHaveCount(3)
})
test('a chat is taken whole, in part, or by speaker, within the limit', async ({ page: p }) => {
  await builder(p)
  await add(p, 'Keepers channel')
  const count = reader(p).getByRole('status'),
    use = btn(p, 'Add to the report'),
    rows = reader(p).getByRole('option')
  await expect(count).toHaveText('640 of 640 messages chosen. At most 500.')
  await expect(use).toBeDisabled()
  await accessible(p)
  await reader(p).getByLabel('ridge_ferry').uncheck()
  await expect(count).toContainText(/^251 of 640/)
  await reader(p).getByLabel('ridge_ferry').check()
  // A range, the last one clicked first.
  await rows.nth(9).click()
  await expect(reader(p)).toContainText('Now choose the last message')
  await rows.nth(0).focus()
  await p.keyboard.press('ArrowDown')
  await p.keyboard.press('Enter')
  await expect(count).toContainText(/^9 of 640/)
  await expect(rows.nth(0)).toHaveAttribute('aria-selected', 'false')
  await expect(rows.nth(9)).toHaveAttribute('aria-selected', 'true')
  await reader(p).getByLabel('keeper_two').uncheck()
  await expect(count).toContainText(/^7 of 640/)
  // Someone who is not a subject has no name here until it is asked for with a reason.
  await expect(reader(p)).not.toContainText('passer_by')
  await expect(rows.nth(4)).toContainText('Speaker 3')
  await p.getByLabel('Show their names').check()
  await expect(rows.nth(4)).toContainText('passer_by')
  await expect(use).toBeDisabled()
  await p.getByLabel('Why include the names?').fill('They confirmed the payment')
  await use.click()
  await expect(order(p)).toContainText('7 messages of 640, all names shown')
  await expect(p.getByLabel('Why include the names?')).toHaveValue('They confirmed the payment')
  const sent = p.waitForRequest('**/reports/custom')
  await btn(p, 'Make report').click()
  const body: T.CustomReport = (await sent).postDataJSON()
  expect(body.reason).toBe('They confirmed the payment')
  expect(body.appendices[0].chat).toEqual({
    from_seq: 2,
    to_seq: 10,
    speakers: ['p0', 'p2'],
    show_incidental: true,
  })
  await expect(p.getByText('Report made')).toBeVisible()
  // Opened again, it is as it was left. Further on, by page and by date.
  await btn(p, 'Choose messages, Keepers channel').click()
  await expect(count).toContainText(/^7 of 640/)
  await btn(reader(p), 'Everything').click()
  await btn(reader(p), 'Next').click()
  await expect(reader(p)).toContainText('101 to 200 of 640')
  const day = new Date(Date.now() - 14 * 86400000).toISOString().slice(0, 10)
  await reader(p).getByLabel('Jump to date').fill(day)
  await expect(reader(p).locator('[role=option]:focus')).toBeVisible()
  const at = await reader(p).locator('[role=option]:focus small').textContent()
  expect(new Date(at!.replace(' UTC', 'Z')).toISOString().slice(0, 10)).toBe(day)
  await p.keyboard.press('Escape')
  await expect(order(p)).toContainText('7 messages of 640')
})
test('leaving with unsaved choices asks, by link, by search and by Back', async ({ page: p }) => {
  const url = await builder(p)
  const here = p.url(),
    asks = p.getByRole('dialog', { name: 'Leave without a report?' })
  await add(p, 'Ferry mark')
  await p.getByRole('link', { name: 'Events' }).click()
  await btn(asks, 'Stay').click()
  await expect(p).toHaveURL(here)
  await p.goBack()
  await expect(asks).toBeVisible()
  await expect(p).toHaveURL(here)
  await p.keyboard.press('Escape')
  await expect(order(p)).toContainText('Ferry mark')
  await p.getByRole('combobox', { name: 'Search' }).fill('bit_forge')
  await expect(p.getByRole('listbox')).toBeVisible()
  await p.keyboard.press('ArrowDown')
  await p.keyboard.press('Enter')
  await expect(asks).toBeVisible()
  await btn(asks, 'Stay').click()
  await expect(order(p)).toContainText('Ferry mark')
  await p.goBack()
  await btn(asks, 'Leave').click()
  await expect(p).toHaveURL(url + '?tab=reports')
  // With nothing chosen there is nothing to ask.
  await p.getByRole('link', { name: 'Custom report' }).click()
  await expect(shelf(p)).toBeVisible()
  await p.getByRole('link', { name: 'Events' }).click()
  await expect(p.getByRole('heading', { name: 'Events' })).toBeVisible()
})
test('a choice is saved, applied, shared and deleted', async ({ page: p }) => {
  await builder(p)
  await expect(p.getByRole('button', { name: 'Delete Partner brief' })).toHaveCount(0)
  await btn(p, 'Partner brief').click()
  await expect(p.getByText('Partner brief applied. 4 appendices added.')).toBeVisible()
  await expect(p.getByLabel('Timeline')).not.toBeChecked()
  await expect(p.getByLabel('Who is it for?')).toHaveValue('Partner desk')
  await p.getByLabel('Behaviour', { exact: true }).check()
  await btn(p, 'Save this choice').click()
  await reader(p).getByLabel('Name').fill('Habits')
  // What was written for one report is kept, and shared only when that is ticked as well.
  await expect(reader(p)).toContainText('Partner desk')
  await expect(reader(p).getByLabel('Keep this too')).toBeChecked()
  await reader(p).getByLabel('Share with everyone').check()
  await expect(reader(p).getByLabel('Everyone may read this too')).not.toBeChecked()
  await accessible(p)
  const sent = p.waitForRequest('**/report-templates')
  await btn(reader(p), 'Save').click()
  expect((await sent).postDataJSON()).toMatchObject({ shared: true, share_words: false, recipient: '' })
  await expect(reader(p)).toHaveCount(0)
  await p.getByLabel('Behaviour', { exact: true }).uncheck()
  await btn(p, 'Habits').click()
  // The part comes back. The reason for it never does.
  await expect(p.getByLabel('Behaviour', { exact: true })).toBeChecked()
  await expect(btn(p, 'Make report')).toBeDisabled()
  const other = await p.context().browser()!.newPage()
  await builder(other, 'reviewer')
  await expect(btn(other, 'Habits')).toBeVisible()
  await expect(btn(other, 'Delete Habits')).toHaveCount(0)
  await other.close()
  await btn(p, 'Save this choice').click()
  await reader(p).getByLabel('Name').fill('For partners')
  await reader(p).getByLabel('Share with everyone').check()
  await reader(p).getByLabel('Everyone may read this too').check()
  const meant = p.waitForRequest('**/report-templates')
  await btn(reader(p), 'Save').click()
  expect((await meant).postDataJSON()).toMatchObject({ share_words: true, recipient: 'Partner desk' })
  await expect(btn(p, 'For partners')).toBeVisible()
  await btn(p, 'Delete Habits').click()
  await btn(reader(p), 'Delete').click()
  await expect(btn(p, 'Habits')).toHaveCount(0)
  await expect(order(p).getByRole('listitem')).toHaveCount(4)
})
test('without a finished version it is a working copy, and says so', async ({ page: p }) => {
  await p.route('**/api/v1/meta', async (route) => {
    const r = await route.fetch(),
      meta = await r.json()
    await route.fulfill({ response: r, json: { ...meta, policy: { ...meta.policy, report_days: 1825 } } })
  })
  await login(p)
  await open(p, 'noon_shift', 'reports')
  await btn(p, 'Custom report').click()
  await expect(reader(p)).toContainText('every page is watermarked')
  await btn(p, 'Use a working copy').click()
  await expect(p).toHaveURL(/\/versions\/[^/]+\/report$/)
  await expect(p.getByText('A working copy. Every page is watermarked.')).toBeVisible()
  await expect(p.getByText('No accepted evidence in this version')).toBeVisible()
  await expect(p.getByLabel('Behaviour', { exact: true })).toBeDisabled()
  await expect(outline(p)).toContainText('It is locked for 5 years.')
  // The Report button has the standard ones and this one. A finished profile has it in its header and in its bar.
  await open(p, 'ridge_ferry')
  await btn(p.locator('.profilehead'), 'Report').click()
  await expect(reader(p).getByText('Which reports?')).toBeVisible()
  await expect(reader(p).getByRole('link', { name: 'Custom report' })).toHaveAttribute(
    'href',
    /\/versions\/.+\/report$/,
  )
  // A version that waits for its review is not one to report from.
  const waiting: T.ProfilePage = await (
    await p.request.get('/api/v1/profiles/' + (await find(p, 'тихий_порт')).split('/').pop())
  ).json()
  await p.goto('/versions/' + waiting.versions.at(-1)!.id + '/report')
  await expect(p.getByText('This version is not finished.')).toBeVisible()
})
test('on a phone the outline is a bar that opens', async ({ page: p }) => {
  await p.setViewportSize({ width: 390, height: 844 })
  await builder(p)
  await expect(outline(p).getByText('Always in it')).toBeHidden()
  await outline(p)
    .getByRole('button', { name: /10 parts, 0 appendices/ })
    .click()
  await expect(outline(p).getByText('Always in it')).toBeVisible()
  await accessible(p)
  expect(await p.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0)
  await login(p, 'viewer')
  await open(p, 'ridge_ferry', 'reports')
  await expect(p.getByText('Custom report', { exact: true }).and(p.locator('a, button'))).toHaveCount(0)
})
