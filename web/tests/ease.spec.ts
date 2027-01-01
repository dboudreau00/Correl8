import { AxeBuilder } from '@axe-core/playwright'
import { expect, test, type Locator, type Page } from '@playwright/test'
import { btn, find, link, login, open, picture } from './helpers'
import type * as T from '../contract/types'
type Sent = { name: string; type: string; data: string }
const intake = (p: Page) => p.getByRole('dialog', { name: 'Add evidence' })
const kinds = (p: Page) => intake(p).getByRole('combobox', { name: 'Kind' })
const words = (name: string, type: string, text: string): Sent => ({
  name,
  type,
  data: Buffer.from(text).toString('base64'),
})
const shot = (name: string, width: number, height: number, shade: number): Sent => {
  const f = picture(name, width, height, shade)
  return { name, type: f.mimeType, data: f.buffer.toString('base64') }
}
const transfer = (p: Page, files: Sent[]) =>
  p.evaluateHandle((list) => {
    const d = new DataTransfer()
    for (const f of list)
      d.items.add(
        new File([Uint8Array.from(atob(f.data), (c) => c.charCodeAt(0))], f.name, { type: f.type }),
      )
    return d
  }, files)
const drop = async (p: Page, where: Locator, files: Sent[]) =>
  where.dispatchEvent('drop', { dataTransfer: await transfer(p, files) })
const paste = (p: Page, text: string) =>
  p.locator('h1').evaluate((el, text) => {
    const d = new DataTransfer()
    d.setData('text', text)
    el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: d, bubbles: true, cancelable: true }))
  }, text)
async function send(p: Page, path: string, data: unknown) {
  const token = (await p.context().cookies()).find((c) => c.name === '__Host-c8-csrf')!.value
  const r = await p.request.post('/api/v1' + path, { headers: { 'X-CSRF-Token': token }, data })
  expect(r.ok()).toBe(true)
  return r.json()
}
// A profile of its own, so that no other test finds what this one leaves.
async function fresh(p: Page, name: string, tab = 'overview') {
  await send(p, '/profiles', {
    kind: 'INDIVIDUAL',
    display_name: name,
    subject_basis: 'Invented for a test',
    classification: 'AMBER',
    aliases: [],
    identifiers: [],
  })
  const url = await open(p, name, tab)
  return { url, id: url.split('/').pop()! }
}
const page = async (p: Page, id: string): Promise<T.ProfilePage> =>
  (await p.request.get('/api/v1/profiles/' + id)).json()

test('a mixed drop anywhere is sorted by kind, changed where wrong, and added in one go', async ({
  page: p,
}) => {
  await login(p)
  const { id } = await fresh(p, 'mixed_drop')
  await drop(p, p.getByRole('heading', { name: 'Summary' }), [
    shot('shop.png', 300, 200, 11),
    shot('header.png', 900, 200, 12),
    words('result.json', 'application/json', '{"name":"talk","messages":[{"from":"reed","text":"Hello"}]}'),
    words('members.zip', 'application/zip', 'not really'),
    words('notes.txt', 'text/plain', 'Plain notes'),
    words('wrong.txt', 'text/plain', 'Not wanted'),
  ])
  for (const [n, kind] of ['IMAGE', 'IMAGE', 'CHAT', 'DUMP', 'FILE', 'FILE'].entries())
    await expect(kinds(p).nth(n)).toHaveValue(kind)
  await btn(intake(p), 'Remove wrong.txt').click()
  // Branding is offered where the picture is, with the kind its shape suggests.
  await btn(intake(p), 'Add to branding').nth(1).click()
  await expect(kinds(p).nth(1)).toHaveValue('BANNER')
  await intake(p).getByLabel('Where it was found').fill('https://board.example.test/thread/7')
  // A chat is not taken in before somebody says on what footing it was obtained.
  await btn(p, 'Add 5 possibles').click()
  await expect(intake(p)).toBeVisible()
  await intake(p).getByLabel('Origin').first().selectOption('OPEN_GROUP')
  await btn(intake(p), 'Same origin for the others').click()
  await btn(p, 'Add 5 possibles').click()
  await expect(intake(p)).toHaveCount(0)
  await expect(p.locator('.tray .item')).toHaveCount(5)
  const { items } = await page(p, id)
  expect(items.map((i) => i.kind).sort()).toEqual(['CHAT', 'DUMP', 'FILE', 'IMAGE', 'IMAGE'])
  expect(items.every((i) => i.state === 'POSSIBLE')).toBe(true)
  expect(items.find((i) => i.title === 'header.png')!.branding).toBe('BANNER')
  expect(items.every((i) => i.source_url === 'https://board.example.test/thread/7')).toBe(true)
  // The address is offered again, and never filled in.
  await btn(p, '+ Add evidence').click()
  await btn(intake(p), 'Text').click()
  await expect(intake(p).getByLabel('Where it was found')).toHaveValue('')
  await btn(intake(p), 'https://board.example.test/thread/7').click()
  await intake(p).getByRole('textbox', { name: 'Text' }).fill('Selling twelve seats\nAsk for the rest')
  await btn(p, 'Add possible').click()
  await expect(link(p.locator('.tray'), 'Selling twelve seats')).toBeVisible()
})
test('from Home the profile is asked first, and a near miss never loses the page', async ({ page: p }) => {
  await login(p)
  await fresh(p, 'asked_first')
  await p.goto('/')
  const prevented = await p.locator('header').evaluate(
    (el, d) => {
      const e = new DragEvent('drop', { dataTransfer: d as DataTransfer, bubbles: true, cancelable: true })
      el.dispatchEvent(e)
      return e.defaultPrevented
    },
    await transfer(p, [words('seen.txt', 'text/plain', 'Seen on the board')]),
  )
  expect(prevented).toBe(true)
  await btn(p, 'Add possible').click()
  await expect(intake(p)).toBeVisible()
  await intake(p).getByLabel('Which actor or group?').selectOption({ label: 'asked_first' })
  await btn(p, 'Add possible').click()
  const said = p.locator('.notice', { hasText: '1 added to asked_first' })
  await btn(said, 'Open').click()
  await expect(p.locator('h1')).toHaveText('asked_first')
  await expect(p).toHaveTitle('asked_first, Correl8')
  // New offers it on every page, and a new actor can be made on the way.
  await p.goto('/events')
  await btn(p, 'New').click()
  await btn(p, 'Evidence').click()
  await btn(intake(p), 'Link').click()
  await intake(p).getByLabel('Address').fill('hxxps://shop[.]example[.]test/a')
  await expect(intake(p).getByLabel('Address')).toHaveValue('https://shop.example.test/a')
  await btn(intake(p), 'New actor').click()
  const made = p.getByRole('dialog', { name: 'New actor' })
  await made.getByLabel('Name', { exact: true }).fill('made_on_the_way')
  await made.getByLabel(/Why is this a subject/).fill('Runs the shop in the link')
  await btn(made, 'Create actor').click()
  await expect(intake(p).getByLabel('Which actor or group?').locator('option:checked')).toHaveText(
    'made_on_the_way',
  )
  await btn(p, 'Add possible').click()
  await expect(p.locator('.notice')).toContainText('1 added to made_on_the_way')
  await expect(p).toHaveURL(/\/events$/)
})
test('one bad row stops nothing, and a duplicate leads to what is there', async ({ page: p }) => {
  await login(p)
  const { id } = await fresh(p, 'one_bad_row')
  const body = p.locator('h1')
  await drop(p, body, [words('first.txt', 'text/plain', 'The first one')])
  await btn(p, 'Add possible').click()
  await expect(p.locator('.tray .item')).toHaveCount(1)
  await p.route('**/items/upload', async (route) =>
    route.request().postDataBuffer()!.includes('broken.txt')
      ? route.fulfill({
          status: 503,
          json: { error: { code: 'server', message: 'The file storage is away.', reasons: [] } },
        })
      : route.continue(),
  )
  await drop(p, body, [
    words('a.txt', 'text/plain', 'A'),
    words('again.txt', 'text/plain', 'The first one'),
    words('broken.txt', 'text/plain', 'B'),
    words('c.txt', 'text/plain', 'C'),
  ])
  await btn(p, 'Add 4 possibles').click()
  await expect(intake(p).getByRole('status')).toHaveText('2 saved, 2 left')
  await expect(intake(p).getByRole('alert')).toHaveCount(2)
  expect((await page(p, id)).items).toHaveLength(3)
  // Closing by mistake loses nothing.
  await p.keyboard.press('Escape')
  await btn(p, 'Bring back').click()
  await expect(intake(p).getByLabel('Title')).toHaveCount(2)
  await btn(intake(p), 'Remove broken.txt').click()
  await expect(btn(intake(p), 'Done')).toBeVisible()
  await link(intake(p), 'first.txt').click()
  await expect(p.getByRole('dialog', { name: 'first.txt' })).toBeVisible()
  await p.keyboard.press('Escape')
  await btn(intake(p), 'Done').click()
  await expect(p.getByRole('dialog')).toHaveCount(0)
})
test('five links go in together, and the same one is not added twice unasked', async ({ page: p }) => {
  await login(p)
  const { id } = await fresh(p, 'five_links')
  const five = [1, 2, 3, 4, 5].map((n) => 'https://board.example.test/thread/' + n)
  await paste(p, five.join('\n'))
  await expect(intake(p).getByLabel('Address')).toHaveCount(5)
  await btn(p, 'Add 5 possibles').click()
  await expect(p.locator('.tray .item')).toHaveCount(5)
  await expect(p.locator('main')).not.toContainText('https://')
  await paste(p, five[2])
  await btn(p, 'Add possible').click()
  await expect(intake(p).getByRole('alert')).toContainText('Already on this profile')
  await intake(p).getByLabel('Add it again').check()
  await btn(p, 'Add possible').click()
  await expect(p.locator('.tray .item')).toHaveCount(6)
  expect((await page(p, id)).items.every((i) => i.kind === 'LINK')).toBe(true)
})
test('a drop on a claim asks the two questions, then links and attaches', async ({ page: p }) => {
  await login(p)
  const { id } = await fresh(p, 'claim_drop')
  await p.getByLabel('Label', { exact: true }).fill('Reach')
  await p.getByLabel('Value', { exact: true }).fill('Sells panel access')
  await btn(p, 'Add claim').click()
  const claim = p.locator('.claim')
  await expect(claim).toContainText('Nothing supports this yet')
  await drop(p, claim, [shot('proof.png', 300, 180, 33)])
  const ask = p.getByRole('dialog', { name: 'Evidence for Reach' })
  await expect(ask).toContainText('Is this about claim_drop?')
  // Nothing is chosen for the person, and nothing goes without an answer.
  await expect(ask.getByLabel('How sure are you?')).toHaveValue('')
  await btn(ask, 'Accept and attach').click()
  await expect(ask).toBeVisible()
  expect((await page(p, id)).items).toHaveLength(0)
  await ask.getByLabel('How sure are you?').selectOption('MODERATE')
  await ask.getByLabel('Why?').fill('Posted by the account itself')
  await btn(ask, 'Accept and attach').click()
  await expect(ask).toHaveCount(0)
  await expect(claim).toContainText('Rests on')
  await expect(link(claim, 'proof.png')).toBeVisible()
  const now = await page(p, id)
  expect(now.items[0]).toMatchObject({
    state: 'LINKED',
    relevance: 'MODERATE',
    relevance_reason: 'Posted by the account itself',
  })
  expect(now.claims[0].items[0]).toMatchObject({ id: now.items[0].id, role: 'SUPPORTS' })
  expect(now.claims[0].confidence).toBeNull()
  await expect(btn(claim, 'Grade')).toBeVisible()
  // A possible is accepted from the claim too, with its text in view and the last reason a click away.
  await paste(p, 'A second post about the panel')
  await btn(p, 'Add possible').click()
  await btn(claim, 'Add support').click()
  await ask.getByRole('checkbox', { name: /A second post/ }).check()
  await expect(ask.getByLabel('Is this about claim_drop?')).toHaveValue('')
  await ask.getByLabel('Is this about claim_drop?').selectOption('LOW')
  await btn(ask, 'Posted by the account itself').click()
  await expect(ask.getByLabel('Why?')).toHaveValue('Posted by the account itself')
  await btn(ask, 'Accept and attach').click()
  await expect(ask).toHaveCount(0)
  expect((await page(p, id)).claims[0].items).toHaveLength(2)
})
test('evidence on the wrong profile moves, and has to be judged again', async ({ page: p }) => {
  await login(p)
  const wrong = await fresh(p, 'wrong_home'),
    right = await fresh(p, 'right_home')
  const item: T.ItemCard = await send(p, '/profiles/' + wrong.id + '/items/text', {
    body: 'Forum post 1001',
  })
  await send(p, '/items/' + item.id + '/state', {
    state: 'LINKED',
    relevance: 'HIGH',
    reason: 'Same handle',
  })
  await p.goto(wrong.url + '?item=' + item.id)
  await btn(p, 'Move to another profile').click()
  const ask = p.getByRole('dialog', { name: 'Move to another profile' })
  await expect(ask).toContainText('It has to be judged again there.')
  await ask.getByLabel('Which profile?').selectOption({ label: 'right_home' })
  await ask.getByLabel('Why?').fill('Another seller of that name')
  await btn(ask, 'Move').click()
  await expect(ask).toHaveCount(0)
  await expect(p.getByRole('dialog')).toContainText('Is this about right_home? ○○○ Not judged')
  expect((await page(p, wrong.id)).items).toEqual([])
  expect((await page(p, right.id)).items[0]).toMatchObject({
    id: item.id,
    kind: 'TEXT',
    title: 'Forum post 1001',
    state: 'POSSIBLE',
    relevance: null,
  })
})
test('an archive kept as a file asks before it is locked, and is sealed once that is accepted', async ({
  page: p,
}) => {
  await login(p)
  const { id } = await fresh(p, 'kept_archive')
  await drop(p, p.locator('h1'), [words('members.zip', 'application/zip', 'PK')])
  await kinds(p).selectOption('FILE')
  await btn(p, 'Add possible').click()
  await p.locator('.tray').getByRole('button', { name: 'Seal' }).click()
  const ask = p.getByRole('dialog')
  await ask.getByRole('combobox').selectOption('HIGH')
  await ask.getByLabel('Why?').fill('Taken from their own site')
  await expect(ask.getByRole('checkbox')).toHaveCount(0)
  await btn(ask, 'Seal').click()
  await expect(ask).toContainText('other people')
  expect((await page(p, id)).items[0].state).toBe('POSSIBLE')
  await ask.getByRole('checkbox').check()
  await btn(ask, 'Seal').click()
  await expect(ask).toHaveCount(0)
  expect((await page(p, id)).items[0].state).toBe('SEALED')
})
test('a file taken in as the wrong kind is read again as the right one', async ({ page: p }) => {
  await login(p)
  const { id } = await fresh(p, 'wrong_kind')
  await drop(p, p.locator('h1'), [
    shot('page.png', 300, 200, 55),
    words('talk.json', 'application/json', '{"messages":[{"from":"gull_x","text":"On offer"}]}'),
  ])
  await kinds(p).nth(0).selectOption('FILE')
  await kinds(p).nth(1).selectOption('FILE')
  await btn(p, 'Add 2 possibles').click()
  await expect(p.locator('.tray .item')).toHaveCount(2)
  await expect(p.locator('.tray')).not.toContainText('Reading...')
  await link(p, 'page.png').click()
  const drawer = p.getByRole('dialog', { name: 'page.png' })
  await expect(drawer.locator('.photo')).toHaveCount(0)
  await btn(drawer, 'Read this as an image').click()
  await expect(drawer.locator('.photo')).toBeVisible()
  await p.keyboard.press('Escape')
  await link(p, 'talk.json').click()
  const talk = p.getByRole('dialog', { name: 'talk.json' })
  await btn(talk, 'Edit').click()
  const edit = p.getByRole('dialog', { name: 'Edit item' })
  await edit.getByLabel('Kind').selectOption('CHAT')
  await expect(edit).toContainText('The file is read again.')
  await edit.getByLabel('Origin').selectOption('PARTY')
  await btn(edit, 'Save item').click()
  await expect(talk.getByLabel('Who is gull_x')).toBeVisible()
  expect((await page(p, id)).items.map((i) => i.kind).sort()).toEqual(['CHAT', 'IMAGE'])
  // A speaker nobody has profiled becomes an actor without leaving the chat.
  await talk.getByLabel('Who is gull_x').selectOption('new')
  const made = p.getByRole('dialog', { name: 'New actor' })
  await expect(made.getByLabel('Name', { exact: true })).toHaveValue('gull_x')
  await expect(made.getByLabel(/Why is this a subject/)).toHaveValue('')
  await made.getByLabel(/Why is this a subject/).fill('Offers goods in this chat')
  await btn(made, 'Create actor').click()
  await expect(talk.getByLabel('Who is gull_x').locator('option:checked')).toHaveText('gull_x')
})
test('queue keys in quick succession never touch the item just judged', async ({ page: p }) => {
  await login(p)
  const { id } = await fresh(p, 'quick_keys')
  for (const n of [1, 2, 3, 4])
    await send(p, '/profiles/' + id + '/items/text', { body: 'Queue post ' + n })
  // The list answers slowly, as over a real line.
  await p.route('**/api/v1/items?*', async (route) => {
    await new Promise((done) => setTimeout(done, 700))
    await route.continue()
  })
  await p.goto('/evidence?profile_id=' + id)
  await expect(p.locator('.keys')).toContainText('rule out')
  const first = p.locator('.queue.selected')
  await expect(first).toContainText('Queue post 1')
  const ask = p.getByRole('dialog')
  await p.keyboard.press('l')
  await expect(ask).toContainText('Queue post 1')
  await ask.getByLabel('Is this about quick_keys?').selectOption('LOW')
  await ask.getByLabel('Why?').fill('Named in it')
  await p.keyboard.press('Enter')
  await expect(ask).toHaveCount(0)
  await p.keyboard.press('s')
  await expect(ask).toContainText('Queue post 2')
  await expect(ask).not.toContainText('Queue post 1')
  // No earlier reason is offered for a seal.
  await expect(ask.getByRole('group', { name: 'Used before' })).toHaveCount(0)
  await p.keyboard.press('Escape')
  await p.keyboard.press('r')
  await expect(ask).toContainText('Queue post 2')
  await ask.getByLabel('Why?').fill('Somebody else')
  await p.keyboard.press('Enter')
  await expect(ask).toHaveCount(0)
  await p.keyboard.press('l')
  await expect(ask).toContainText('Queue post 3')
  await expect(ask.getByLabel('Is this about quick_keys?')).toHaveValue('')
  await btn(ask, 'Named in it').click()
  await expect(ask.getByLabel('Why?')).toHaveValue('Named in it')
  await p.keyboard.press('Escape')
  const states = async () =>
    Object.fromEntries((await page(p, id)).items.map((i) => [i.title.slice(-1), i.state]))
  expect(await states()).toEqual({ 1: 'LINKED', 2: 'RULED_OUT', 3: 'POSSIBLE', 4: 'POSSIBLE' })
  // The wrong key is taken back where it is noticed.
  await btn(p.locator('.notice', { hasText: 'Ruled out: Queue post 2' }), 'Change').click()
  await ask.getByLabel('Why?').fill('Pressed by mistake')
  await btn(ask, 'Back to possible').click()
  await expect(ask).toHaveCount(0)
  expect((await states())[2]).toBe('POSSIBLE')
  await expect(p.locator('.queue')).toHaveCount(3)
  // In the drawer the next one comes up by itself.
  await p.keyboard.press('j')
  await p.keyboard.press('k')
  await p.keyboard.press('Enter')
  const drawer = p.locator('dialog.drawer')
  await expect(drawer).toContainText('1 of 3')
  await expect(drawer).toContainText('Not judged')
  const now = await drawer.locator('h2').first().textContent()
  await p.keyboard.press('r')
  await p.getByLabel('Why?').fill('Somebody else')
  await p.keyboard.press('Enter')
  await expect(drawer).toContainText('1 of 2')
  await expect(drawer.locator('h2').first()).not.toHaveText(now!)
})
test('a requirement leads to its place, and Back leaves the profile in one step', async ({ page: p }) => {
  await login(p)
  const { url, id } = await fresh(p, 'next_step')
  const item: T.ItemCard = await send(p, '/profiles/' + id + '/items/text', { body: 'The one to seal' })
  await send(p, '/profiles/' + id + '/items/text', { body: 'Another possible' })
  await send(p, '/items/' + item.id + '/state', { state: 'LINKED', relevance: 'LOW', reason: 'Named' })
  await p.goto('/actors')
  await p.getByRole('combobox', { name: 'Search' }).click()
  await p.keyboard.type('next_step')
  await p.keyboard.press('Enter')
  await expect(p).toHaveURL(new RegExp(url + '$'))
  await btn(p, 'Sealed evidence').click()
  const list = p.locator('.workspacebody > .stack').first()
  await expect(list.locator('.item')).toHaveCount(1)
  await expect(btn(list, 'Seal')).toBeFocused()
  await btn(p, 'Accounts reviewed').click()
  await expect(btn(p, 'Mark accounts as reviewed')).toBeFocused()
  for (const title of ['The one to seal', 'Another possible']) {
    await p
      .locator('.profilehead')
      .getByRole('button', { name: /^Evidence/ })
      .click()
    await link(p, title).first().click()
    await expect(p.getByRole('dialog')).toBeVisible()
    await p.keyboard.press('Escape')
    await expect(p.getByRole('dialog')).toHaveCount(0)
  }
  await p.goBack()
  await expect(p).toHaveURL(/\/actors$/)
  // What was open a moment ago is one key away, and a title opens in a new tab.
  await p.keyboard.press('Control+k')
  await expect(p.getByRole('option', { name: /next_step/ })).toBeVisible()
  await p.goto(await find(p, 'next_step'))
  await expect(link(p.locator('.tray'), 'Another possible')).toHaveAttribute('href', /\?item=/)
})
test('a name on a roster is joined to its profile, and a plain list is read as one', async ({
  page: p,
}) => {
  await login(p)
  await fresh(p, 'late_arrival')
  await open(p, 'Cinder Club', 'groups')
  await btn(p, 'Import').click()
  await p.getByLabel('Text', { exact: true }).fill('late_arriva1 - courier\npale_rook - driver')
  await btn(p, 'Review import').click()
  await expect(p.getByRole('alert')).toContainText('No names were found')
  await btn(p, 'Read it as a staff list').click()
  await expect(p.getByLabel('Decision for pale_rook')).toHaveValue('NAME_ONLY')
  await btn(p, 'Accept all ties').click()
  await btn(p, 'Create 0 profiles, match 0, add 2 ties').click()
  const row = p.locator('.line', { hasText: 'late_arriva1' }).last()
  await btn(row, 'Connect to a profile').click()
  await p.getByRole('dialog').getByLabel('Profile', { exact: true }).selectOption({ label: 'late_arrival' })
  await btn(p, 'Connect').click()
  await expect(p.getByRole('dialog')).toHaveCount(0)
  await expect(link(p.locator('.panel', { hasText: 'Roster' }).last(), 'late_arrival')).toBeVisible()
  // An alert about two holders leads to the two of them, and following it is reading it.
  await p.getByRole('button', { name: /^Alerts/ }).click()
  const alert = p.locator('.alert', { hasText: 'is held by' })
  await expect(alert).toContainText('Unread')
  await link(alert, 'Compare').click()
  await expect(p.locator('.compare')).toBeVisible()
  await p.getByRole('button', { name: /^Alerts/ }).click()
  await expect(alert).not.toContainText('Unread')
})
test('the new dialogs hold at both widths, in both themes', async ({ page: p }) => {
  const broken: string[] = []
  p.on('console', (m) => {
    if (m.type() === 'error') broken.push(m.text())
  })
  await p.emulateMedia({ reducedMotion: 'reduce' })
  await login(p)
  const { url, id } = await fresh(p, 'both_themes')
  const claim: T.Claim = await send(p, '/profiles/' + id + '/claims', {
    section: 'OVERVIEW',
    label: 'Reach',
    value: 'Sells access',
  })
  expect(claim.confidence).toBeNull()
  await send(p, '/profiles/' + id + '/items/text', { body: 'Something to judge' })
  const check = async (what: string) => {
    for (const theme of ['light', 'dark']) {
      await p.evaluate((t) => {
        document.documentElement.dataset.theme = t
      }, theme)
      const found = await new AxeBuilder({ page: p })
        .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
        .analyze()
      for (const v of found.violations)
        broken.push([what, theme, v.id, v.nodes[0].target, v.nodes[0].failureSummary].join(' '))
    }
    const over = await p.evaluate(() =>
      [document.documentElement, ...document.querySelectorAll('dialog[open]')].map(
        (e) => e.scrollWidth - e.clientWidth,
      ),
    )
    if (over.some((n) => n > 0)) broken.push(what + ' is too wide')
  }
  for (const width of [1440, 390]) {
    await p.setViewportSize({ width, height: 860 })
    await p.goto(url)
    await expect(p.locator('.claim')).toBeVisible()
    await drop(p, p.locator('h1'), [
      shot('one.png', 200, 200, 70 + (width % 7)),
      words('talk.json', 'application/json', '{"messages":[]}'),
    ])
    await expect(kinds(p).nth(1)).toHaveValue('CHAT')
    await p.getByLabel('Linked', { exact: true }).check()
    await check('intake ' + width)
    await p.goto(url)
    await btn(p, 'Add support').click()
    await p.getByRole('checkbox', { name: /Something to judge/ }).check()
    await check('support ' + width)
    await p.goto('/evidence?profile_id=' + id)
    await expect(p.locator('.queue')).toBeVisible()
    await check('queue ' + width)
    await p.keyboard.press('l')
    await expect(p.getByRole('dialog')).toContainText('Something to judge')
    await check('decide ' + width)
    await p.keyboard.press('Escape')
    await p.keyboard.press('o')
    await expect(p.locator('dialog.drawer')).toContainText('Not judged')
    await check('drawer ' + width)
    // From an open item, the search is still one key away.
    await p.keyboard.press('Control+k')
    await expect(p.getByRole('dialog')).toHaveCount(0)
    await expect(p.getByRole('combobox', { name: 'Search' })).toBeFocused()
  }
  expect(broken).toEqual([])
})
