import { createHmac } from 'node:crypto'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { expect, test, type Browser, type Page } from '@playwright/test'
import { btn, link, picture } from './helpers'
import type * as T from '../contract/types'
// Against a real server, never the mock. CORREL8_LIVE is its address, CORREL8_LIVE_PEOPLE a file with the accounts:
// { lead, second, amber, green, viewer: { email, password, otpauth } }, made with `correl8 create-user`.
// lead is an administrator and second a reviewer, both cleared for everything. amber and green are analysts with the
// clearance they are named after and no restricted section. viewer is a viewer at AMBER.
const live = process.env.CORREL8_LIVE
test.skip(!live, 'CORREL8_LIVE names no server')
test.describe.configure({ mode: 'serial', timeout: 150_000 })
test.use({ baseURL: live, actionTimeout: 15_000 })
type Person = { email: string; password: string; otpauth: string }
type Who = 'lead' | 'second' | 'amber' | 'green' | 'viewer'
const people: Record<Who, Person> = live
  ? JSON.parse(readFileSync(process.env.CORREL8_LIVE_PEOPLE!, 'utf8'))
  : ({} as Record<Who, Person>)
const chosen = 'Seven quiet harbours 42'
const run = Date.now().toString(36).slice(-5)
const words = ['tarn', 'sorrel', 'kestrel', 'umber', 'larch', 'dunlin', 'quarry', 'fescue'].sort(
  () => Math.random() - 0.5,
)
const actor = words[0] + '_' + run,
  // Unlike any name before it, or the server asks whether it is the same group.
  group = Array.from({ length: 12 }, () => String.fromCharCode(97 + Math.random() * 26)).join(''),
  mail = actor + '@mail.example.test',
  jabber = actor + '@jabber.example.test'
let actorUrl = '',
  groupUrl = '',
  versionUrl = ''

// A code works once, so each is from a later step than the one before it, also when the last run was a moment ago.
const used = process.env.CORREL8_LIVE_PEOPLE + '.used'
const last = new Map<string, number>(live && existsSync(used) ? JSON.parse(readFileSync(used, 'utf8')) : [])
async function code(otpauth: string) {
  const step = Math.max(Math.floor(Date.now() / 30000), (last.get(otpauth) ?? 0) + 1)
  const early = (step - 1) * 30000 - Date.now()
  if (early > 0) await new Promise((done) => setTimeout(done, early + 500))
  last.set(otpauth, step)
  writeFileSync(used, JSON.stringify([...last]))
  const bits = [...new URL(otpauth).searchParams.get('secret')!]
    .map((c) => 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(c).toString(2).padStart(5, '0'))
    .join('')
  const counter = Buffer.alloc(8)
  counter.writeBigUInt64BE(BigInt(step))
  const digest = createHmac('sha1', Buffer.from(bits.match(/.{8}/g)!.map((b) => parseInt(b, 2))))
    .update(counter)
    .digest()
  const at = digest[19] & 15
  return String((digest.readUInt32BE(at) & 0x7fffffff) % 1_000_000).padStart(6, '0')
}
const pages = new Map<Who, Page>()
const wrong: string[] = []
async function signIn(browser: Browser, who: Who) {
  const ready = pages.get(who)
  if (ready) return ready
  const p = await browser.newPage({ baseURL: live, viewport: { width: 1440, height: 960 } })
  p.on('pageerror', (e) => wrong.push(who + ': ' + e.message))
  p.on('console', (m) => {
    if (m.type() === 'error' && !/status of (400|401|403|404|409)/.test(m.text()))
      wrong.push(who + ': ' + m.text())
  })
  p.on('response', (r) => {
    if (r.status() >= 500) wrong.push(who + ': ' + r.status() + ' ' + r.request().method() + ' ' + r.url())
  })
  const person = people[who]
  for (const password of [person.password, chosen]) {
    await p.goto('/sign-in')
    await p.getByLabel('Email').fill(person.email)
    await p.getByLabel('Password').fill(password)
    await p.getByLabel('Code', { exact: true }).fill(await code(person.otpauth))
    await btn(p, 'Sign in').click()
    await expect(p.getByRole('alert').or(p.locator('h1:not(:text("Sign in"))'))).toBeVisible()
    if (await p.getByRole('alert').count()) continue
    if (await p.getByLabel('New password', { exact: true }).count()) {
      await p.getByLabel('New password', { exact: true }).fill(chosen)
      await btn(p, 'Change password').click()
    }
    break
  }
  await expect(p.locator('h1')).toHaveText('Home')
  pages.set(who, p)
  return p
}
// A question for a fresh code comes only when the last one is older than 15 minutes.
async function confirmed(p: Page, who: Who, until: () => Promise<unknown>) {
  const field = p.getByLabel('Six-digit code')
  const asked = await Promise.race([
    field.waitFor({ timeout: 8000 }).then(
      () => true,
      () => false,
    ),
    until().then(
      () => false,
      () => false,
    ),
  ])
  if (asked) {
    await field.fill(await code(people[who].otpauth))
    await btn(p, 'Confirm').click()
  }
  await until()
}
const get = async <X>(p: Page, path: string): Promise<X> => (await p.request.get('/api/v1' + path)).json()
const id = (url: string) => url.split('/').pop()!.split('?')[0]
const dialog = (p: Page) => p.getByRole('dialog').last()

test.afterAll(async () => {
  for (const p of pages.values()) await p.close()
})
test.afterEach(() => {
  expect(wrong.splice(0)).toEqual([])
})

test('sign in, with the wrong code, the first password, and the right ones', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  const q = await browser.newPage({ baseURL: live })
  await q.goto('/actors')
  await expect(q).toHaveURL(/sign-in/)
  await q.getByLabel('Email').fill('nobody@example.test')
  await q.getByLabel('Password').fill('not the password')
  await q.getByLabel('Code', { exact: true }).fill('000000')
  await btn(q, 'Sign in').click()
  await expect(q.getByRole('alert')).toContainText('did not match an account')
  await expect(q.getByLabel('Email')).toHaveValue('nobody@example.test')
  await q.close()
  await p.goto('/settings')
  await expect(p.getByText('This one')).toBeVisible()
})
test('files wait for the declarations', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto('/settings?tab=declarations')
  await expect(p.locator('main .panel')).toHaveCount(3)
  for (let n = 0; n < 3; n++) {
    const panel = p.locator('main .panel').nth(n)
    if (!(await panel.locator('textarea').count())) continue
    await panel.locator('textarea').fill('Invented data about invented people.')
    await panel.getByRole('button', { name: /^Declare/ }).click()
    await confirmed(p, 'lead', () => expect(panel).toContainText('Invented data'))
  }
  expect((await get<T.Meta>(p, '/meta')).files_accepted).toBe(true)
})
test('create an actor and a group, and meet the duplicate warning', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await btn(p, 'New').click()
  await btn(p, 'Actor').click()
  await p.getByLabel('Name', { exact: true }).fill(actor)
  await p.getByLabel(/Why is this a subject/).fill('Sells access in an invented forum')
  await p.getByLabel('Aliases').fill(words[3] + '_' + run + ', ' + words[4] + '_' + run)
  await p
    .getByLabel('Identifiers', { exact: true })
    .fill(jabber + '\n48123' + Date.now().toString().slice(-4))
  // Typed here and found nowhere, so it is no evidence.
  await p.getByLabel('Keep this text as evidence').uncheck()
  await btn(p, 'Create actor').click()
  await expect(p.getByRole('alert')).toContainText('Say what kind of identifier')
  await p.getByLabel(/^Type of/).selectOption({ label: 'ICQ number' })
  await btn(p, 'Create actor').click()
  await expect(p.locator('h1')).toHaveText(actor)
  actorUrl = new URL(p.url()).pathname
  await expect(p.locator('.profilehead')).toContainText(words[3] + '_' + run)

  await btn(p, 'New').click()
  await btn(p, 'Actor').click()
  await p.getByLabel('Name', { exact: true }).fill(actor)
  await expect(p.getByText('Similar profiles')).toBeVisible()
  await p.getByLabel(/Why is this a subject/).fill('The same name once more')
  await btn(p, 'Create actor').click()
  await expect(p.getByRole('alert')).toBeVisible()
  await expect(dialog(p).getByRole('link', { name: actor }).first()).toBeVisible()
  await expect(p.getByLabel(/Why is this a subject/)).toHaveValue('The same name once more')
  await expect(btn(p, 'Create anyway')).toBeVisible()
  await p.keyboard.press('Escape')

  await btn(p, 'New').click()
  await btn(p, 'Group').click()
  await p.getByLabel('Name', { exact: true }).fill(group)
  await p.getByLabel(/Why is this a subject/).fill('An invented crew for this test')
  await btn(p, 'Create group').click()
  await expect(p.locator('h1')).toHaveText(group)
  groupUrl = new URL(p.url()).pathname
})
test('drop a file, watch it being read, and link it', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto(actorUrl)
  const transfer = await p.evaluateHandle(
    ([text]) => {
      const d = new DataTransfer()
      d.items.add(new File([text], 'receipt.txt', { type: 'text/plain' }))
      return d
    },
    ['Contact ' + jabber + ' for the lot. Write to ' + mail],
  )
  await p.locator('.tray').dispatchEvent('drop', { dataTransfer: transfer })
  await btn(p, 'Add possible').click()
  const card = p.locator('.tray .item')
  await expect(card).toContainText('receipt.txt')
  await expect(card).not.toContainText('Reading...', { timeout: 30_000 })
  await expect(card).toContainText('Contact ' + jabber)
  await link(p, 'receipt.txt').click()
  const drawer = p.getByRole('dialog', { name: 'receipt.txt' })
  await expect(drawer).toContainText('Is this about ' + actor + '? ○○○ Not judged')
  await drawer
    .locator('.line', { hasText: 'Email address' })
    .getByRole('button', { name: 'Add to ' + actor })
    .click()
  await expect(drawer.locator('.line', { hasText: 'Email address' })).toContainText('On this profile')
  await btn(drawer, 'Check the file').click()
  await expect(drawer).toContainText('The file matches its hash')
  await btn(drawer, 'Link').click()
  await p.getByLabel('Is this about ' + actor + '?').selectOption('HIGH')
  await p.getByLabel('Why?').fill('It holds the contact address')
  await dialog(p).getByRole('button', { name: 'Link' }).click()
  await expect(drawer).toContainText('●●● High')
  await p.keyboard.press('Escape')
  await expect(p.getByText('No possibles waiting')).toBeVisible()
})
test('support a claim, grade it, and be refused above the ceiling', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto(actorUrl)
  await p.getByLabel('Label', { exact: true }).fill('Role')
  await p.getByLabel('Value', { exact: true }).fill('Sells access to networks')
  await p.getByLabel('Value', { exact: true }).press('Enter')
  const claim = p.locator('.claim')
  await expect(claim).toContainText('Nothing supports this yet')
  await claim.getByRole('button', { name: /Ungraded/ }).click()
  await expect(dialog(p)).toContainText('Cannot be graded yet')
  await expect(btn(p, 'Save grade')).toBeDisabled()
  await p.keyboard.press('Escape')
  await btn(p, 'Add support').click()
  await btn(p, 'Attach evidence').click()
  await expect(claim).not.toContainText('Nothing supports this yet')
  await claim.getByRole('button', { name: /Ungraded/ }).click()
  await expect(dialog(p)).toContainText('None of its support is sealed.')
  await expect(p.locator('option[value=HIGH]')).toBeDisabled()
  await p.getByLabel('Is this true?').selectOption('MODERATE')
  await p.getByLabel('Reliability of the source').selectOption('B')
  await p.getByLabel('Credibility of the information').selectOption('2')
  await p.getByLabel('Basis').selectOption('DIRECT_OBSERVATION')
  await p.getByLabel('Reason', { exact: true }).fill('The offer is in the file')
  await btn(p, 'Save grade').click()
  await expect(claim.locator('.between .confidence').first()).toContainText('Moderate')
  // The option is off on the screen. The server refuses it too, and says why.
  const a = await get<T.ProfilePage>(p, '/profiles/' + id(actorUrl))
  const token = (await p.context().cookies()).find((c) => c.name === '__Host-c8-csrf')!.value
  const refused = await p.request.post('/api/v1/claims/' + a.claims[0].id + '/grade', {
    headers: { 'X-CSRF-Token': token },
    data: {
      confidence: 'HIGH',
      reliability: 'B',
      credibility: '2',
      basis: 'DIRECT_OBSERVATION',
      rationale: 'Trying it',
    },
  })
  expect(refused.status()).toBe(409)
  expect((await refused.json()).error.reasons).toContain('None of its support is sealed.')
})
test('a chat is read, its speakers are named, and a picture shows', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto(actorUrl)
  const start = Date.UTC(2026, 9, 5, 19) / 1000
  const chat = {
    name: 'market talk (invented)',
    type: 'private_group',
    messages: Array.from({ length: 240 }, (_, n) => ({
      id: n + 1,
      type: 'message',
      date_unixtime: String(start + n * 7200),
      from: n % 2 ? 'grey_heron' : actor,
      from_id: n % 2 ? 'user700000902' : 'user700000901',
      text: n === 12 ? '<img src=x onerror=alert(1)> https://board.example.test/lot' : 'message ' + (n + 1),
      ...(n ? { reply_to_message_id: n } : {}),
    })),
  }
  await p.getByLabel('Browse files').setInputFiles({
    name: 'talk.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(chat)),
  })
  await p.locator('select[name=kind]').selectOption('CHAT')
  await p.locator('select[name=provenance_class]').selectOption('OPEN_GROUP')
  await btn(p, 'Add possible').click()
  await expect(p.locator('.tray .item')).not.toContainText('Reading...', { timeout: 30_000 })
  await link(p, 'talk.json').click()
  const drawer = p.getByRole('dialog', { name: 'talk.json' })
  await expect(drawer.locator('.speaker')).toHaveCount(2)
  const who = drawer.getByLabel('Who is ' + actor)
  await expect(who.locator('option:checked')).toHaveText('Not said yet')
  await who.selectOption({ label: actor })
  await expect(who).toBeEnabled()
  await expect(who.locator('option:checked')).toHaveText(actor)
  await drawer.getByLabel('Who is grey_heron').selectOption('none')
  await expect(drawer.getByLabel('Who is grey_heron').locator('option:checked')).toHaveText('Not a subject')
  await expect(drawer).toContainText('<img src=x onerror=alert(1)>')
  await expect(p.locator('a[href^="http"], img[src="x"]')).toHaveCount(0)
  await expect(drawer).toContainText('1 to 100 of 240')
  await drawer.getByLabel('Jump to date').fill('2026-10-20')
  await expect(drawer.locator('.messages blockquote').first()).toContainText('20 Oct 2026')
  await p.keyboard.press('Escape')

  const picture = Buffer.from(
    'iVBORw0KGgoAAAANSUhEUgAAAAoAAAAKCAIAAAACUFjqAAAAEklEQVR42mNk+M+ABzDhkxyVxg8ADjMBE3ZQ0RkAAAAASUVORK5CYII=',
    'base64',
  )
  await p
    .getByLabel('Browse files')
    .setInputFiles({ name: 'desk.png', mimeType: 'image/png', buffer: picture })
  await btn(p, 'Add possible').click()
  const card = p.locator('.tray .item', { hasText: 'desk.png' })
  await expect(card).toBeVisible()
  await expect(card).not.toContainText('Reading...', { timeout: 30_000 })
})
test('branding goes in together, is linked once read, and its kind can change', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto(groupUrl + '?tab=branding')
  await expect(p.getByText('No pictures yet')).toBeVisible()
  const shade = 20 + Math.floor(Math.random() * 180)
  await p
    .getByLabel('Browse pictures')
    .setInputFiles([picture('face.png', 120, 120, shade), picture('header.png', 600, 120, shade + 1)])
  await expect(p.getByRole('dialog').getByRole('combobox', { name: 'Kind' }).nth(0)).toHaveValue('AVATAR')
  await expect(p.getByRole('dialog').getByRole('combobox', { name: 'Kind' }).nth(1)).toHaveValue('BANNER')
  await p.getByLabel('Linked', { exact: true }).check()
  await p.getByLabel('How sure are you?').selectOption('MODERATE')
  await p.getByLabel('Why?').fill('Both are on the page of the crew')
  await btn(p, 'Add 2 pictures').click()
  await expect(p.getByRole('dialog')).toHaveCount(0, { timeout: 60_000 })
  await expect(btn(p, 'Branding 2')).toBeVisible()
  const face = p.locator('.of-avatar .asset')
  await expect(face).toContainText('Linked')
  await expect
    .poll(() => face.locator('img').first().evaluate((i: HTMLImageElement) => i.naturalWidth))
    .toBeGreaterThan(0)
  await btn(p, 'face').click()
  await btn(dialog(p), 'Change branding').click()
  await p.getByLabel('What does it show?').selectOption('LOGO')
  await btn(p, 'Save').click()
  await expect(p.getByRole('dialog')).toHaveCount(1)
  await p.keyboard.press('Escape')
  await expect(p.locator('.of-logo .asset')).toContainText('face')
})
test('a dump keeps what matches, and a link stays text', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto(actorUrl)
  const rows = ['uid;email;jabber', '7;' + mail + ';' + jabber, '8;somebody.else@mail.example.test;']
  await p.getByLabel('Browse files').setInputFiles({
    name: 'members.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(rows.join('\n') + '\n'),
  })
  await p.locator('select[name=kind]').selectOption('DUMP')
  await p.locator('select[name=provenance_class]').selectOption('LEAKED')
  await btn(p, 'Add possible').click()
  const card = p.locator('.tray .item', { hasText: 'Dump' }).filter({ hasNotText: 'Dump match' })
  await expect(card).toBeVisible()
  await expect(card).not.toContainText('Reading...', { timeout: 30_000 })
  await card.getByRole('link', { name: 'members.csv' }).click()
  await expect(dialog(p)).toContainText('3 rows read, 1 kept')
  await expect(dialog(p)).toContainText('Searched for')
  await expect(dialog(p)).not.toContainText('somebody.else')
  await btn(dialog(p).locator('> div > .row .controls').first(), 'Seal').click()
  await expect(dialog(p)).toContainText('Nobody, administrators included')
  await expect(dialog(p)).toContainText("other people's data included")
  await p.keyboard.press('Escape')
  await p.keyboard.press('Escape')
  await btn(p, '+ Add evidence').click()
  await btn(dialog(p), 'Link').click()
  await p.getByLabel('Address').fill('http://board.example.test/thread/8')
  await p.getByLabel('Title').fill('Sale thread')
  await btn(p, 'Add possible').click()
  await link(p, 'Sale thread').click()
  await expect(dialog(p)).toContainText('hxxp://board[.]example[.]test/thread/8')
  await expect(p.locator('a[href^="http"]')).toHaveCount(0)
})
test('seal an item, for good', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto(actorUrl + '?tab=evidence')
  await btn(p.locator('.workspacebody > div .item', { hasText: 'receipt.txt' }), 'Seal').click()
  await expect(dialog(p)).toContainText('can undo a seal or shorten the lock')
  await p.getByLabel('Why?').fill('The offer itself')
  await dialog(p).getByRole('button', { name: 'Seal' }).click()
  await expect(p.getByRole('dialog')).toHaveCount(0)
  await link(p, 'receipt.txt').click()
  await expect(dialog(p)).toContainText('Sealed, locked until')
  await expect(btn(dialog(p), 'Edit')).toHaveCount(0)
  await p.keyboard.press('Escape')
})
test('say why sections were not assessed, and review the accounts', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto(actorUrl + '?tab=accounts')
  await btn(p, 'Mark accounts as reviewed').click()
  await expect(p.getByText(/^Reviewed /)).toBeVisible()
  await p.getByRole('button', { name: /To complete/ }).click()
  const panel = p.locator('footer.complete')
  for (const [n, name] of [
    'Groups',
    'Typing signature',
    'Behaviour',
    'Ideology and motivation',
  ].entries()) {
    await btn(panel.locator('.gate', { hasText: name }), 'Not assessed, because...').click()
    await p.getByLabel('Why was it not assessed?').fill('Too little material so far')
    await btn(p, 'Mark not assessed').click()
    await expect(panel.locator('.gatesdone')).toContainText(name + ': not assessed')
    expect(n).toBeLessThan(4)
  }
  await expect(panel).toContainText('Ready to submit')
  await btn(p, 'Behaviour').click()
  await expect(p.locator('.skipped')).toContainText('Too little material so far')
})
test('weigh two hypotheses, submit, have somebody else approve, and download', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto(actorUrl + '?tab=attribution')
  for (const statement of ['One person runs the account', 'Two people share the account']) {
    await btn(p, 'Add hypothesis').click()
    await p.getByLabel('Statement').fill(statement)
    await dialog(p).getByRole('button', { name: 'Add hypothesis' }).click()
    await expect(p.locator('.matrix')).toContainText(statement)
  }
  await p.getByLabel('Two people share the account · receipt.txt').selectOption('INCONSISTENT')
  await expect(p.locator('.matrix th', { hasText: 'Two people' })).toContainText('1 inconsistent')
  await btn(p, 'Submit').click()
  await p.getByLabel('Purpose').selectOption('ATTRIBUTION')
  await expect(dialog(p)).toContainText('Second reviewer')
  await btn(p, 'Submit for review').click()
  await expect(p.locator('h1')).toHaveText(/^Version/)
  versionUrl = new URL(p.url()).pathname
  await expect(p.getByText(/You can self-review after|somebody else has to review/)).toBeVisible()

  const r = await signIn(browser, 'second')
  await r.goto('/reports?tab=review')
  await r
    .locator('.line', { hasText: actor })
    .getByRole('link', { name: /^Version/ })
    .click()
  await expect(r.getByText('Sells access to networks').first()).toBeVisible()
  await btn(r, 'Approve').click()
  await r.getByLabel('Note').fill('Both explanations were weighed')
  await dialog(r).getByRole('button', { name: 'Approve' }).click()
  await confirmed(r, 'second', () => expect(r.getByText('Both explanations were weighed')).toBeVisible())

  await p.goto(versionUrl)
  await expect(p.getByText('Complete', { exact: true })).toBeVisible()
  await btn(p, 'Report').click()
  await expect(p.getByLabel('Attribution report')).toBeChecked()
  await btn(p, 'Create report').click()
  await expect(p.locator('.line', { hasText: '-attribution.pdf' })).toBeVisible({ timeout: 60_000 })
  const [file] = await Promise.all([
    p.waitForEvent('download'),
    p.locator('.line', { hasText: '-attribution.pdf' }).getByRole('link', { name: 'Download' }).click(),
  ])
  const bytes = Buffer.concat(await (await file.createReadStream()).toArray())
  expect(bytes.subarray(0, 5).toString()).toBe('%PDF-')
})
test('import a group map, with every party and tie decided', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto(groupUrl + '?tab=groups')
  await btn(p, 'Import').click()
  const plain = words[5] + '_' + run,
    made = words[6] + '_' + run
  await p
    .locator('textarea[name=text]')
    .fill(`name,role,jabber\n${actor},seller,${jabber}\n${plain},courier,\n${made},developer,`)
  await btn(p, 'Review import').click()
  await expect(p.locator('h1')).toHaveText('Import review')
  await expect(p.getByLabel('Decision for ' + actor)).toHaveValue('MATCH')
  await expect(p.getByLabel('Decision for ' + plain)).toHaveValue('NAME_ONLY')
  await p.getByLabel('Decision for ' + made).selectOption('NEW')
  await expect(btn(p, 'Apply')).toBeDisabled()
  await btn(p, 'Save for later').click()
  await expect(p.getByText('Saved', { exact: true })).toBeVisible()
  await p.reload()
  await expect(p.getByLabel('Decision for ' + made)).toHaveValue('NEW')
  await btn(p, 'Accept all ties').click()
  await p.getByRole('button', { name: /^Create 1 profile,/ }).click()
  await expect(p.locator('h1')).toHaveText(group)
  const roster = p.locator('.panel', { hasText: 'Roster' }).last()
  for (const name of [actor, plain, made]) await expect(roster).toContainText(name)
  await expect(p.locator('.graph .node')).toHaveCount(4)
  await btn(p, 'Add tie').click()
  await p.locator('select[name=tie]').selectOption({ label: group + ' is a rival of' })
  await p.getByLabel('Name', { exact: true }).fill('Hollow Reed ' + run)
  await dialog(p).getByRole('button', { name: 'Add tie' }).click()
  await expect(p.locator('.panel', { hasText: 'Rivals' }).last()).toContainText('Hollow Reed')
})
test('paste identifiers into the search field', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto('/')
  await p.keyboard.press('Control+k')
  const field = p.getByRole('combobox', { name: 'Search' })
  const fresh = 'pale.' + run + '@mail.example.test'
  await field.evaluate(
    (el, text) => {
      const d = new DataTransfer()
      d.setData('text', text)
      el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: d, bubbles: true, cancelable: true }))
    },
    jabber.toUpperCase() + '\n' + fresh,
  )
  const hits = p.locator('#hits')
  await expect(hits.getByTitle(jabber)).toBeVisible()
  await expect(hits).toContainText(actor)
  await expect(hits.locator('.hitid', { hasText: fresh })).toContainText('Not on any profile')
  await hits.getByRole('option', { name: 'Create actor' }).click()
  await expect(p.getByRole('textbox', { name: 'Identifiers' })).toHaveValue(fresh)
  await p.keyboard.press('Escape')
  await expect(p.getByRole('dialog')).toHaveCount(0)
  await field.fill(actor)
  await expect(hits.getByRole('option', { name: actor }).first()).toBeVisible()
  await p.keyboard.press('ArrowDown')
  await p.keyboard.press('Enter')
  await expect(p.locator('h1')).toHaveText(actor)
})
test('an event with a profile and a plain name', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto('/events?new=event')
  await p.getByLabel('Title').fill('A buyer complains ' + run)
  await p.locator('select[name=kind]').selectOption('DISPUTE')
  await p.locator('input[name=starts_on]').fill('2026-10-01')
  await p.locator('select[name=precision]').selectOption('MONTH')
  await p.getByLabel('Profile of participant 1').selectOption({ label: actor })
  await p.getByLabel('Part', { exact: true }).fill('accused')
  await btn(p, 'Add participant').click()
  await p.getByLabel('Name', { exact: true }).fill('an unnamed buyer')
  await p
    .locator('.picklist label', { hasText: 'receipt.txt' })
    .filter({ hasText: actor })
    .getByRole('checkbox')
    .check()
  await btn(p, 'Create event').click()
  await expect(p.locator('h1')).toHaveText('A buyer complains ' + run)
  await expect(p.locator('main')).toContainText('October 2026')
  await expect(p.locator('main')).toContainText('an unnamed buyer')
  await btn(p, 'Grade').click()
  await p.getByLabel('Is this true?').selectOption('LOW')
  await p.getByLabel('Reliability of the source').selectOption('C')
  await p.getByLabel('Credibility of the information').selectOption('3')
  await p.getByLabel('Reason', { exact: true }).fill('One side of the story')
  await btn(p, 'Save grade').click()
  await expect(p.locator('main')).toContainText('C3, possibly true')
  await p.goto(actorUrl + '?tab=timeline')
  await expect(p.locator('.entry', { hasText: 'A buyer complains' })).toBeVisible()
})
test('somebody with less clearance sees less, and is told only what they may know', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto(actorUrl + '?tab=evidence')
  await link(p, 'Sale thread').first().click()
  await btn(dialog(p), 'Edit').click()
  await p.locator('dialog select[name=classification]').selectOption('RED')
  await btn(p, 'Save item').click()
  await expect(p.getByRole('dialog', { name: 'Sale thread' }).locator('.tlp.RED')).toBeVisible()
  const secret = new URL(p.url()).searchParams.get('item')!

  const a = await signIn(browser, 'amber')
  await a.goto(actorUrl + '?tab=evidence')
  await expect(a.locator('h1')).toHaveText(actor)
  await expect(a.getByText('receipt.txt').first()).toBeVisible()
  await expect(a.getByText('Sale thread')).toHaveCount(0)
  await a.goto(actorUrl + '?item=' + secret)
  await expect(a.getByRole('dialog').getByRole('alert')).toContainText(
    'does not exist, or you cannot open it',
  )
  for (const tab of ['behaviour', 'ideology']) {
    await a.goto(actorUrl + '?tab=' + tab)
    await expect(a.getByText('Locked', { exact: true })).toBeVisible()
  }
  await a.goto('/users')
  await expect(a.getByRole('alert')).toContainText('not yours to open')

  const g = await signIn(browser, 'green')
  await g.goto(actorUrl)
  await expect(g.getByRole('alert')).toContainText('does not exist, or you cannot open it')
  await g.goto('/search?q=' + actor)
  await expect(g.getByText('No results')).toBeVisible()

  const v = await signIn(browser, 'viewer')
  await v.goto(actorUrl)
  await expect(v.locator('h1')).toHaveText(actor)
  await expect(v.locator('.controls, .drop, .claim form, .profileactions button')).toHaveCount(0)
  await expect(btn(v, 'New')).toHaveCount(0)
})
test('a session that is ended elsewhere asks again and keeps the work', async ({ browser }) => {
  const a = await signIn(browser, 'amber')
  await a.goto(actorUrl)
  await btn(a, 'Edit').first().click()
  await a.getByLabel('Summary').fill('Typed before the session ended')
  await a.context().clearCookies()
  await btn(a, 'Save summary').click()
  const again = a.getByRole('dialog', { name: 'Your session ended' })
  await again.getByLabel('Password').fill(chosen)
  await again.getByLabel('Code', { exact: true }).fill(await code(people.amber.otpauth))
  await btn(again, 'Sign in').click()
  await expect(a.getByText('Typed before the session ended')).toBeVisible()
  await expect(a.getByRole('dialog')).toHaveCount(0)
})
test('the ledger checks out, and an account is made and shown once', async ({ browser }) => {
  const p = await signIn(browser, 'lead')
  await p.goto('/activity')
  await btn(p, 'Check integrity').click()
  await expect(p.getByRole('status')).toContainText('The ledger is intact', { timeout: 60_000 })
  await p.getByLabel('Action').selectOption({ label: 'Item sealed' })
  await btn(p, 'Apply').click()
  await expect(p.locator('tbody tr').first()).toContainText('Item sealed')
  await p.goto('/users')
  await btn(p, 'Add user').click()
  // A name is one person's, so each run has its own.
  await p.getByLabel('Name', { exact: true }).fill('Fern Hollow ' + run)
  await p.getByLabel('Email').fill('fern.' + run + '@example.test')
  await dialog(p).getByRole('button', { name: 'Add user' }).click()
  await confirmed(p, 'lead', () => expect(p.getByText('This will not be shown again')).toBeVisible())
  const qr = p.getByAltText('Setup QR code')
  expect(await qr.evaluate((i: HTMLImageElement) => i.naturalWidth)).toBeGreaterThan(0)
  await p.keyboard.press('Escape')
  await expect(p.getByText('fern.' + run)).toBeVisible()
  for (const tab of ['policy', 'health', 'calibration']) {
    await p.goto('/settings?tab=' + tab)
    await expect(p.locator('main .panel').first()).toBeVisible()
    await expect(p.getByRole('alert')).toHaveCount(0)
  }
})
