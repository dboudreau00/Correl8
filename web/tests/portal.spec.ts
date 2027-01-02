import { expect, test, type Page } from '@playwright/test'
import { btn, find, login, open } from './helpers'
import type * as T from '../contract/types'
const page = async (p: Page, name: string): Promise<T.ProfilePage> =>
  (await p.request.get('/api/v1/profiles/' + (await find(p, name)).split('/').pop())).json()

test('a speaker keeps what was said about them', async ({ page: p }) => {
  await login(p)
  await open(p, 'bit_forge')
  const chat = (await page(p, 'bit_forge')).items.find((i) => i.kind === 'CHAT')!
  await p.goto((await find(p, 'bit_forge')) + '?item=' + chat.id)
  const known = p.getByLabel('Who is bit_forge'),
    other = p.getByLabel('Who is tin_echo')
  await expect(known.locator('option:checked')).toHaveText('bit_forge')
  await expect(other.locator('option:checked')).toHaveText('Not said yet')
  await other.selectOption('none')
  await expect(other).toBeEnabled()
  await expect(other.locator('option:checked')).toHaveText('Not a subject')
  await known.selectOption('other')
  await p.getByLabel('Profile for bit_forge').selectOption({ label: 'bit_lathe' })
  await expect(known.locator('option:checked')).toHaveText('bit_lathe')
  await p.reload()
  await expect(known.locator('option:checked')).toHaveText('bit_lathe')
  await expect(other.locator('option:checked')).toHaveText('Not a subject')
  // Back to where it was, for the tests that follow.
  await known.selectOption({ label: 'bit_forge' })
  await expect(known.locator('option:checked')).toHaveText('bit_forge')
})
test('what is missing comes first, and the panel leaves the page in view', async ({ page: p }) => {
  await login(p)
  await open(p, 'quartz.8')
  await p.getByRole('button', { name: /To complete/ }).click()
  const panel = p.locator('footer.complete')
  expect((await panel.boundingBox())!.height).toBeLessThan(960 / 2)
  await expect(panel.locator('.gate').first()).toContainText('No claim rests on sealed evidence')
  await expect(panel.locator('.gate', { hasText: '✓' })).toHaveCount(0)
  await expect(panel.locator('.gatesdone')).toContainText('✓')
  await expect(panel.locator('.gate', { hasText: 'Second reviewer' }).getByRole('button')).toHaveCount(1)
  await panel
    .locator('.gate', { hasText: 'Typing signature' })
    .getByText('Not assessed, because...')
    .click()
  await p.getByLabel('Why was it not assessed?').fill('Only three short messages')
  await btn(p, 'Mark not assessed').click()
  await expect(panel.locator('.gatesdone')).toContainText('Typing signature: not assessed')
  await btn(p, 'Writing').click()
  await expect(p.locator('.skipped')).toContainText('Only three short messages')
})
test('a session that ends keeps the page, what was typed, and the request', async ({ page: p }) => {
  await login(p)
  const url = await open(p, 'noon_shift')
  await btn(p, 'Edit').first().click()
  await p.getByLabel('Summary').fill('Typed before the session ended')
  await p.context().clearCookies()
  await btn(p, 'Save summary').click()
  const again = p.getByRole('dialog', { name: 'Your session ended' })
  await expect(again.getByLabel('Email')).toHaveValue('admin@example.test')
  await again.getByLabel('Password').fill('DEMO ONLY')
  await again.getByLabel('Code', { exact: true }).fill('111111')
  await btn(again, 'Sign in').click()
  await expect(p.getByRole('dialog')).toHaveCount(0)
  await expect(p.getByText('Typed before the session ended')).toBeVisible()
  expect(p.url()).toContain(url)
  await p.reload()
  await expect(p.getByText('Typed before the session ended')).toBeVisible()
})
test('closing the code question leaves the form and says why nothing happened', async ({ page: p }) => {
  await login(p)
  await p.route('**/api/v1/users', (route) =>
    route.request().method() === 'POST'
      ? route.fulfill({
          status: 403,
          json: {
            error: { code: 'confirm', message: 'Enter a new authenticator code to continue.', reasons: [] },
          },
        })
      : route.continue(),
  )
  await p.goto('/users')
  await btn(p, 'Add user').click()
  await p.getByLabel('Name', { exact: true }).fill('Fern Hollow')
  await p.getByLabel('Email').fill('fern@example.test')
  await p.getByRole('dialog').getByRole('button', { name: 'Add user' }).click()
  await expect(p.getByLabel('Six-digit code')).toBeFocused()
  await p.keyboard.press('Escape')
  await expect(p.getByRole('alert')).toContainText('Enter a new authenticator code')
  await expect(p.getByLabel('Name', { exact: true })).toHaveValue('Fern Hollow')
})
test('reading is polled until it ends, and a failure ends it too', async ({ page: p }) => {
  await login(p)
  await open(p, 'glass_finch')
  // Waiting is not opening: only the state of the reading is asked for, which the ledger does not record.
  const item = /\/api\/v1\/items\/[0-9a-f-]{36}\/processing$/
  let asked = 0
  p.on('request', (r) => {
    if (r.method() === 'GET' && item.test(r.url())) asked++
  })
  await p
    .getByLabel('Browse files')
    .setInputFiles({ name: 'first.txt', mimeType: 'text/plain', buffer: Buffer.from('One') })
  await btn(p, 'Add possible').click()
  await expect(p.locator('.tray .item')).toContainText('Reading...')
  await expect(p.locator('.tray .item')).not.toContainText('Reading...')
  await expect(p.getByText('first.txt finished reading')).toBeVisible()
  const settled = asked
  await p.waitForTimeout(4500)
  expect(asked).toBe(settled)
  await p.route(item, (route) =>
    route.fulfill({ status: 500, json: { error: { code: 'server', message: 'No answer.', reasons: [] } } }),
  )
  await p
    .getByLabel('Browse files')
    .setInputFiles({ name: 'second.txt', mimeType: 'text/plain', buffer: Buffer.from('Two') })
  await btn(p, 'Add possible').click()
  await expect(p.getByText('No answer.')).toBeVisible()
  const failed = asked
  await p.waitForTimeout(4500)
  expect(asked).toBe(failed)
})
test('several files go in together, and a refused one does not send the others twice', async ({
  page: p,
}) => {
  await login(p)
  await open(p, 'frost_line')
  const file = (name: string) => ({ name, mimeType: 'text/plain', buffer: Buffer.from(name) })
  await p.getByLabel('Browse files').setInputFiles([file('a.txt')])
  await btn(p, 'Add possible').click()
  await expect(p.locator('.tray .item')).toHaveCount(1)
  await p.getByLabel('Browse files').setInputFiles([file('b.txt'), file('a.txt'), file('c.txt')])
  await btn(p, 'Add 3 possibles').click()
  await expect(p.getByRole('alert')).toContainText('Already on this profile')
  await expect(p.getByRole('dialog').locator('li')).toHaveCount(1)
  await expect(p.getByRole('dialog').getByRole('status')).toHaveText('2 saved, 1 left')
  await p.keyboard.press('Escape')
  await expect(p.locator('.tray .item')).toHaveCount(3)
})
test('the lists ask once, and typing asks once', async ({ page: p }) => {
  await login(p)
  const asked: string[] = []
  p.on('request', (r) => {
    if (r.url().includes('/api/v1/')) asked.push(new URL(r.url()).pathname.slice(8))
  })
  for (const path of ['/reports', '/evidence?tab=all', '/actors']) {
    asked.length = 0
    await p.goto(path)
    await expect(p.locator('main .panel').first()).toBeVisible()
    await p.waitForTimeout(400)
    expect(asked.length, path + ' ' + asked.join(' ')).toBeLessThan(7)
    expect(asked.filter((x) => /^profiles\/./.test(x))).toEqual([])
  }
  asked.length = 0
  await p.getByLabel('Search actors').pressSequentially('bit_forge', { delay: 30 })
  await expect(p.locator('tbody tr')).toHaveCount(1)
  await p.waitForTimeout(400)
  expect(asked.filter((x) => x === 'profiles')).toHaveLength(1)
})
test('filters name what they are set to', async ({ page: p }) => {
  await login(p)
  await p.goto('/actors')
  await btn(p, 'Filters').click()
  await p.getByLabel('Owner').selectOption({ label: 'Ari Reed' })
  await p.getByLabel('Group', { exact: true }).selectOption({ label: 'Paper Orbit' })
  await p.getByLabel('Motivation').selectOption({ label: 'Personal gain' })
  await btn(p, 'Apply filters').click()
  for (const text of ['Owner: Ari Reed', 'Group: Paper Orbit', 'Motivation: Personal gain'])
    await expect(p.locator('.chips')).toContainText(text)
  await btn(p, 'Filters').click()
  await expect(p.getByLabel('Owner').locator('option:checked')).toHaveText('Ari Reed')
})
test('editing a profile keeps its owner and its hidden characters', async ({ page: p }) => {
  await login(p)
  await open(p, 'тихий_порт')
  await btn(p, 'Edit profile').click()
  await expect(p.getByLabel('Owner').locator('option:checked')).toHaveText('Ari Reed')
  await p.keyboard.press('Escape')
  await p.goto(await find(p, 'left\u202eright\u0001'))
  await btn(p, 'Edit profile').click()
  await expect(p.getByLabel('Name', { exact: true })).toHaveValue('left⟦\u2060U+202E⟧right⟦\u2060U+0001⟧')
  await p.getByLabel('Roles').fill('Courier, Driver')
  await btn(p, 'Save profile').click()
  await expect(p.getByRole('dialog')).toHaveCount(0)
  const now = await page(p, 'left\u202eright\u0001')
  expect(now.profile.roles).toEqual(['Courier', 'Driver'])
})
test('an identifier nobody can place asks what it is', async ({ page: p }) => {
  await login(p)
  await p.goto('/actors?new=actor')
  await p.getByLabel('Name', { exact: true }).fill('reed_marker')
  await p.getByLabel(/Why is this a subject/).fill('Named in the spring roster')
  await p.getByLabel('Identifiers', { exact: true }).fill('reed@example.test\n771234')
  await btn(p, 'Create actor').click()
  await expect(p.getByRole('alert')).toContainText('Say what kind of identifier')
  await p.getByLabel('Type of 771234').selectOption({ label: 'ICQ number' })
  await btn(p, 'Create actor').click()
  await expect(p.locator('h1')).toHaveText('reed_marker')
  const made = await page(p, 'reed_marker')
  expect(made.accounts.map((x) => x.type).sort()).toEqual(['EMAIL', 'ICQ'])
})
test('a tie reads from either end, and only where it can', async ({ page: p }) => {
  await login(p)
  await open(p, 'Quiet Relay', 'groups')
  await btn(p, 'Add tie').click()
  const tie = p.locator('select[name=tie]')
  await expect(tie.locator('option', { hasText: 'Quiet Relay is a member of' })).toHaveCount(0)
  await tie.selectOption({ label: 'Quiet Relay has member' })
  await p.getByLabel('Name', { exact: true }).fill('pale_otter')
  await p.getByLabel('Role').fill('courier')
  await p.getByRole('dialog').getByRole('button', { name: 'Add tie' }).click()
  await expect(p.locator('.panel', { hasText: 'Roster' }).last()).toContainText('pale_otter')
})
test('withdrawing and merging say what they do', async ({ page: p }) => {
  await login(p)
  await open(p, 'bit_forge')
  const claim = p.locator('.claim', { hasText: 'Region' })
  await claim.getByRole('button', { name: /Ungraded/ }).click()
  await btn(p, 'Withdraw').click()
  const ask = p.getByRole('dialog', { name: 'Withdraw Region' })
  await expect(ask).toContainText('leaves the profile for good')
  await p.keyboard.press('Escape')
  await p.keyboard.press('Escape')
  const [a, b] = await Promise.all(['bit_forge', 'bit_lathe'].map((n) => page(p, n)))
  await p.goto('/compare?a=' + a.profile.id + '&b=' + b.profile.id)
  await btn(p, 'Merge').click()
  await expect(p.getByRole('dialog')).toContainText('A merge can be undone')
})
test('an address is never a link, wherever it shows', async ({ page: p }) => {
  await login(p)
  await open(p, 'zero_socket')
  await btn(p, 'Add evidence').first().click()
  await p.getByRole('dialog').getByRole('button', { name: 'Link' }).click()
  await p.getByLabel('Address').fill('https://board.example/thread/9')
  await p.getByLabel('Note').fill('See https://board.example/thread/9 again')
  await btn(p, 'Add possible').click()
  await expect(p.locator('.tray .item')).toContainText('hxxps://board[.]example/thread/9')
  await btn(p, 'Timeline').click()
  await expect(p.locator('.entry')).toContainText('hxxps://board[.]example')
  await expect(p.locator('main')).not.toContainText('https://')
  await expect(p.locator('a[href^="http"]')).toHaveCount(0)
})
test('nothing breaks the content policy', async ({ page: p }) => {
  const broken: string[] = []
  p.on('console', (m) => {
    if (m.type() === 'error') broken.push(m.text())
  })
  p.on('pageerror', (e) => broken.push(e.message))
  await login(p)
  const actor = await find(p, 'bit_forge'),
    image = (await page(p, 'bit_forge')).items.find((i) => i.kind === 'IMAGE')!
  for (const path of [
    '/',
    '/actors',
    '/events',
    '/evidence',
    '/reports',
    '/users',
    '/activity',
    '/settings',
    actor + '?item=' + image.id,
    ...['timeline', 'accounts', 'groups', 'writing', 'behaviour', 'ideology', 'attribution', 'history'].map(
      (t) => actor + '?tab=' + t,
    ),
  ]) {
    await p.goto(path)
    await expect(p.locator('main .panel').first()).toBeVisible()
  }
  await p.goto('/users')
  await btn(p, 'Edit').first().click()
  await btn(p, 'Reset credentials').click()
  await p
    .getByRole('dialog', { name: /^Reset/ })
    .getByRole('button', { name: 'Reset credentials' })
    .click()
  const code = p.getByAltText('Setup QR code')
  await expect(code).toBeVisible()
  expect(await code.evaluate((i: HTMLImageElement) => i.naturalWidth)).toBeGreaterThan(0)
  expect(broken).toEqual([])
})
