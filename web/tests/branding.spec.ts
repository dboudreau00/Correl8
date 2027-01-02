import { AxeBuilder } from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'
import { btn, find, link, login, open, picture } from './helpers'
import type * as T from '../contract/types'
const dialog = (p: Page) => p.getByRole('dialog', { name: 'Add branding' })
const kinds = (p: Page) => dialog(p).getByRole('combobox', { name: 'Kind' })
// A profile of its own, so that no other test finds what this one leaves.
async function fresh(p: Page, name: string, tab = 'branding') {
  const token = (await p.context().cookies()).find((c) => c.name === '__Host-c8-csrf')!.value
  const made = await p.request.post('/api/v1/profiles', {
    headers: { 'X-CSRF-Token': token },
    data: {
      kind: 'GROUP',
      display_name: name,
      subject_basis: 'Invented for a test',
      classification: 'AMBER',
      aliases: [],
      identifiers: [],
    },
  })
  expect(made.ok()).toBe(true)
  return open(p, name, tab)
}
const assets = async (p: Page, url: string): Promise<T.BrandAsset[]> =>
  (await (await p.request.get('/api/v1/profiles/' + url.split('/').pop() + '/branding')).json()).assets
async function paste(p: Page, file: ReturnType<typeof picture>, where = 'body') {
  await p
    .locator(where)
    .first()
    .evaluate(
      (el, [name, data]) => {
        const d = new DataTransfer(),
          bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0))
        d.items.add(new File([bytes], name, { type: 'image/png' }))
        el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: d, bubbles: true, cancelable: true }))
      },
      [file.name, file.buffer.toString('base64')],
    )
}
test('the gallery is ordered by kind, filtered, and opens a picture', async ({ page: p }) => {
  await login(p)
  await open(p, 'North Loom')
  const card = p.locator('.panel', { has: p.getByRole('heading', { name: 'Branding' }) })
  await expect(card.locator('.newest button')).toHaveCount(6)
  await card.getByRole('link', { name: 'View' }).click()
  await expect(p.locator('.profilehead .tabs button').nth(1)).toHaveText('Branding 8')
  const heads = p.locator('.panel:has(.gallery) h2')
  await expect(heads).toHaveText(['Logo', 'Avatar', 'Banner', 'Thread design', 'Advertisement', 'Site'])
  const advert = p.locator('.of-advert .asset')
  await expect(advert).toContainText('TLP:RED')
  await expect(p.locator('.of-banner .asset')).not.toContainText('TLP')
  // The place of each picture is known before the picture is there.
  for (const img of await p.locator('.gallery .plate img').all()) {
    await expect(img).toHaveAttribute('loading', 'lazy')
    await expect(img).toHaveAttribute('width', /^\d+$/)
    await expect(img).toHaveAttribute('height', /^\d+$/)
  }
  const shape = await p
    .locator('.of-banner .plate img')
    .evaluate((i: HTMLImageElement) => i.clientWidth / i.clientHeight)
  expect(shape).toBeCloseTo(1400 / 320, 1)
  await btn(p, 'Thread design 1').click()
  await expect(heads).toHaveText(['Thread design'])
  await btn(p, 'All 8').click()
  await btn(p, 'Landing page').focus()
  await p.keyboard.press('Enter')
  const drawer = p.getByRole('dialog', { name: 'Landing page' })
  await expect(drawer).toContainText('Linked')
  await btn(drawer, 'Change branding').click()
  await p.getByLabel('What does it show?').selectOption('OTHER')
  await btn(p, 'Save').click()
  await expect(p.getByRole('dialog')).toHaveCount(1)
  await p.keyboard.press('Escape')
  await expect(heads.last()).toHaveText('Other')
  // A sealed picture can still be sorted.
  await btn(p, 'Loom mark, sand on night').click()
  await expect(btn(p.getByRole('dialog'), 'Use as profile picture')).toBeVisible()
  await btn(p, 'Change branding').click()
  await btn(p, 'Save').click()
  await expect(p.getByRole('alert')).toHaveCount(0)
})
test('several go in at once, and what failed stays for another try', async ({ page: p }) => {
  await login(p)
  const url = await fresh(p, 'Salt Ferry')
  await expect(p.getByText('No pictures yet')).toBeVisible()
  let sent = 0
  await p.route('**/items/upload', async (route) => {
    sent++
    if (sent === 2)
      return route.fulfill({
        status: 503,
        json: { error: { code: 'server', message: 'The file storage is away.', reasons: [] } },
      })
    return route.continue()
  })
  const files = [
    picture('face.png', 200, 200, 10),
    picture('header.png', 900, 200, 20),
    picture('sale.png', 200, 700, 30),
    picture('mark.png', 320, 200, 40),
  ]
  const transfer = await p.evaluateHandle(
    (list) => {
      const d = new DataTransfer()
      for (const [name, data] of list)
        d.items.add(
          new File([Uint8Array.from(atob(data), (c) => c.charCodeAt(0))], name, { type: 'image/png' }),
        )
      d.items.add(new File(['words'], 'notes.txt', { type: 'text/plain' }))
      return d
    },
    files.map((f) => [f.name, f.buffer.toString('base64')]),
  )
  await p.locator('h1').dispatchEvent('drop', { dataTransfer: transfer })
  await expect(dialog(p).getByRole('alert')).toContainText('notes.txt')
  for (const [n, kind] of ['AVATAR', 'BANNER', 'THREAD', 'LOGO'].entries())
    await expect(kinds(p).nth(n)).toHaveValue(kind)
  await expect(dialog(p).getByLabel('Title').first()).toHaveValue('face')
  await dialog(p).getByLabel('Title').nth(1).fill('Winter header')
  await btn(dialog(p), 'Add a date').nth(1).click()
  await dialog(p).getByLabel('Date of the material').fill('2026-11-05')
  await p.getByLabel('Linked', { exact: true }).check()
  await p.getByLabel('How sure are you?').selectOption('HIGH')
  await p.getByLabel('Why?').fill('Used by the same account')
  await btn(p, 'Add 4 pictures').click()
  await expect(dialog(p).getByRole('status')).toHaveText('3 saved, 1 left')
  await expect(dialog(p).getByRole('alert')).toContainText('The file storage is away.')
  await expect(dialog(p).getByLabel('Title')).toHaveValue('Winter header')
  await btn(p, 'Add 1 picture').click()
  await expect(dialog(p)).toHaveCount(0)
  expect(sent).toBe(5)
  await expect(btn(p, 'Branding 4')).toBeVisible()
  const saved = await assets(p, url)
  expect(saved.map((i) => i.state)).toEqual(Array(4).fill('LINKED'))
  expect(saved.every((i) => i.relevance === 'HIGH')).toBe(true)
  expect(saved.find((i) => i.branding === 'BANNER')).toMatchObject({
    title: 'Winter header',
    occurred_at: '2026-11-05T12:00:00Z',
  })
  await expect(p.locator('.of-banner')).toContainText('5 Nov 2026')
})
test('a picture that cannot be read is kept as a possible, and read again on another try', async ({
  page: p,
}) => {
  await login(p)
  const url = await fresh(p, 'Torn Sail')
  await p
    .getByLabel('Browse pictures')
    .setInputFiles([{ name: 'torn.png', mimeType: 'image/png', buffer: Buffer.from('torn') }])
  await expect(dialog(p)).toContainText('No preview')
  await p.getByLabel('Linked', { exact: true }).check()
  await p.getByLabel('How sure are you?').selectOption('LOW')
  await p.getByLabel('Why?').fill('Named in the thread')
  await btn(p, 'Add 1 picture').click()
  await expect(dialog(p).getByRole('alert')).toContainText('Saved as a possible, not linked.')
  // The mock reads anything the second time.
  await btn(p, 'Add 1 picture').click()
  await expect(dialog(p)).toHaveCount(0)
  expect((await assets(p, url)).map((i) => i.state)).toEqual(['LINKED'])
})
test('a picture is pasted, and another joins it', async ({ page: p }) => {
  await login(p)
  const url = await fresh(p, 'Plum Anchor', 'overview')
  const card = p.locator('.panel', { has: p.getByRole('heading', { name: 'Branding' }) })
  await expect(card).toContainText('No pictures yet')
  await btn(card, 'Add').click()
  await expect(dialog(p)).toBeVisible()
  await p.keyboard.press('Escape')
  await btn(p, 'Branding 0').click()
  await expect(p.getByLabel('Browse pictures')).toBeVisible()
  await p.waitForTimeout(100)
  await paste(p, picture('image.png', 150, 150, 50))
  await expect(dialog(p).getByLabel('Title')).toHaveValue(/^Screenshot \d/)
  await paste(p, picture('image.png', 800, 160, 60), 'dialog')
  await expect(kinds(p)).toHaveCount(2)
  await expect(kinds(p).nth(1)).toHaveValue('BANNER')
  await dialog(p).getByRole('button', { name: /^Remove Screenshot/ }).first().click()
  await kinds(p).selectOption('ADVERT')
  await btn(p, 'Add 1 picture').click()
  await expect(dialog(p)).toHaveCount(0)
  const [one] = await assets(p, url)
  expect(one).toMatchObject({ state: 'POSSIBLE', branding: 'ADVERT' })
  await expect(p.locator('.of-advert .plate img')).toBeVisible()
  await expect(p.locator('.tray .item')).toContainText('Advertisement')
})
test('a look-alike leads to the other profile', async ({ page: p }) => {
  await login(p)
  await open(p, 'Quiet Relay', 'branding')
  const found = p.locator('.of-logo .alike')
  await expect(found).toContainText('Looks like the logo on North Loom')
  await expect(found).toContainText('Suggested')
  expect(await found.evaluate((e) => getComputedStyle(e).borderTopStyle)).toBe('dashed')
  await found.getByRole('button').click()
  await expect(p.getByRole('dialog', { name: 'Loom mark, sand on night' })).toContainText(
    'Looks like the logo on Quiet Relay',
  )
  await p.keyboard.press('Escape')
  await found.getByRole('link', { name: 'Compare' }).click()
  const pair = p.locator('.pair')
  await expect(pair).toContainText('Look alike')
  await expect(pair).toContainText('Suggested')
  await expect(pair.locator('img')).toHaveCount(2)
  // The same file on two profiles says so.
  const same = picture('shared.png', 210, 210, 70)
  for (const name of ['Slow Kiln', 'Warm Kiln']) {
    await fresh(p, name)
    await p.getByLabel('Browse pictures').setInputFiles([same])
    await btn(p, 'Add 1 picture').click()
    await expect(dialog(p)).toHaveCount(0)
  }
  await expect(p.locator('.alike')).toContainText('Same file as the avatar on Slow Kiln')
  // A picture that many use shows the closest, and the rest when asked.
  await p.route('**/profiles/*/branding', async (route) => {
    const r = await route.fetch(),
      d: T.Branding = await r.json(),
      like = d.assets[0].looks_like[0]
    d.assets[0].looks_like = Array.from({ length: 12 }, (_, n) => ({ ...like, item_id: like.item_id + n }))
    await route.fulfill({ json: d })
  })
  await p.reload()
  await expect(p.locator('.alike')).toHaveCount(3)
  await btn(p, 'Show all 12').click()
  await expect(p.locator('.alike')).toHaveCount(12)
})
test('a viewer looks and changes nothing', async ({ page: p }) => {
  await login(p, 'viewer')
  await open(p, 'North Loom', 'branding')
  await expect(p.locator('.asset')).toHaveCount(8)
  await expect(p.locator('.drop')).toHaveCount(0)
  await paste(p, picture('image.png', 100, 100))
  await expect(p.getByRole('dialog')).toHaveCount(0)
  await btn(p, 'Board header, spring').click()
  const drawer = p.getByRole('dialog')
  await expect(btn(drawer, 'Zoom in')).toBeVisible()
  for (const gone of ['Change branding', 'Add to branding', 'Use as profile picture'])
    await expect(btn(drawer, gone)).toHaveCount(0)
})
test('intake that is closed says so, before and during', async ({ page: p }) => {
  await login(p)
  await p.route(
    '**/api/v1/meta',
    async (route) => {
      const r = await route.fetch()
      await route.fulfill({ json: { ...(await r.json()), files_accepted: false } })
    },
    { times: 1 },
  )
  await fresh(p, 'Shut Gate')
  await expect(p.locator('.workspacebody > .stack').first()).toContainText('An administrator must complete')
  await expect(p.getByLabel('Browse pictures')).toHaveCount(0)
  await p.reload()
  let sent = 0
  await p.route('**/items/upload', (route) => {
    sent++
    return route.fulfill({
      status: 451,
      json: { error: { code: 'declaration_needed', message: 'Files are not accepted yet.', reasons: [] } },
    })
  })
  await p
    .getByLabel('Browse pictures')
    .setInputFiles([picture('a.png', 100, 100), picture('b.png', 120, 120)])
  await btn(p, 'Add 2 pictures').click()
  await expect(dialog(p).getByRole('status')).toHaveText('2 left')
  await expect(dialog(p).getByRole('alert')).toHaveCount(1)
  await expect(dialog(p).getByRole('link', { name: 'Declarations' })).toBeVisible()
  expect(sent).toBe(1)
})
test('a failed gallery can be asked for again, and saving can be stopped', async ({ page: p }) => {
  await login(p)
  await p.route(
    '**/profiles/*/branding',
    (route) =>
      route.fulfill({
        status: 503,
        json: { error: { code: 'server', message: 'The file storage is away.', reasons: [] } },
      }),
    { times: 1 },
  )
  await fresh(p, 'Grey Winch')
  await expect(p.getByRole('alert')).toContainText('The file storage is away.')
  await btn(p, 'Try again').click()
  await expect(p.getByText('No pictures yet')).toBeVisible()
  let release!: () => void
  const held = new Promise<void>((done) => (release = done))
  await p.route('**/items/upload', async (route) => {
    await held
    await route.continue()
  })
  await p
    .getByLabel('Browse pictures')
    .setInputFiles([picture('c.png', 100, 100, 80), picture('d.png', 120, 120, 81)])
  await btn(p, 'Add 2 pictures').click()
  await expect(dialog(p).getByRole('status')).toHaveText('0 of 2 saved')
  await p.keyboard.press('Escape')
  await expect(btn(p, 'Stopping...')).toBeDisabled()
  release()
  await expect(dialog(p).getByRole('status')).toHaveText('1 saved, 1 left')
  await p.keyboard.press('Escape')
  await expect(dialog(p)).toHaveCount(0)
})
test('evidence is added to branding from the drawer, and filtered by it', async ({ page: p }) => {
  await login(p)
  const url = await fresh(p, 'Oak Ledger', 'evidence')
  await p.getByLabel('Browse files').setInputFiles([picture('desk.png', 320, 180)])
  await btn(p, 'Add possible').click()
  await expect(p.getByText('desk.png finished reading')).toBeVisible()
  await link(p, 'desk.png').first().click()
  await btn(p, 'Add to branding').click()
  await expect(p.getByLabel('What does it show?')).toHaveValue('LOGO')
  await p.getByLabel('What does it show?').selectOption('SITE')
  await p.getByRole('dialog').last().getByRole('button', { name: 'Add to branding' }).click()
  await expect(btn(p, 'Change branding')).toBeVisible()
  await p.keyboard.press('Escape')
  const list = p.locator('.workspacebody > .stack').first()
  await list.getByLabel('Branding').selectOption('SITE')
  await expect(list.locator('.item')).toHaveCount(1)
  await list.getByLabel('Branding').selectOption('LOGO')
  await expect(list).toContainText('No results')
  await p.goto('/evidence?tab=all')
  await p.getByLabel('Branding').selectOption('SITE')
  await expect(p).toHaveURL(/branding=SITE/)
  const rows = p.locator('.queue')
  await expect(rows.filter({ hasText: 'desk.png' })).toBeVisible()
  await expect(rows.filter({ hasNot: p.locator('.kind', { hasText: 'Site' }) })).toHaveCount(0)
  await p.goto(url + '?tab=branding')
  await btn(p.locator('.asset'), 'desk.png').click()
  await btn(p, 'Change branding').click()
  await p.getByLabel('What does it show?').selectOption('')
  await btn(p, 'Save').click()
  await expect(btn(p, 'Add to branding')).toBeVisible()
})
test('it holds at phone width, in both themes, and within the content policy', async ({ page: p }) => {
  const broken: string[] = []
  p.on('console', (m) => {
    if (m.type() === 'error') broken.push(m.text())
  })
  p.on('pageerror', (e) => broken.push(e.message))
  // Colours are measured at rest, not halfway from one theme to the other.
  await p.emulateMedia({ reducedMotion: 'reduce' })
  await login(p)
  const loom = await find(p, 'North Loom'),
    relay = await find(p, 'Quiet Relay')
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
    const over = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth)
    if (over > 0) broken.push(what + ' is ' + over + ' too wide')
  }
  for (const width of [1440, 390]) {
    await p.setViewportSize({ width, height: 860 })
    await p.goto(loom + '?tab=branding')
    await expect(p.locator('.asset').first()).toBeVisible()
    await check('gallery ' + width)
    await p
      .getByLabel('Browse pictures')
      .setInputFiles([picture('wide.png', 400, 100), picture('tall.png', 100, 400)])
    await expect(kinds(p).nth(1)).toHaveValue('THREAD')
    await check('adding ' + width)
    await p.goto('/compare?a=' + loom.split('/').pop() + '&b=' + relay.split('/').pop())
    await expect(p.locator('.pair')).toBeVisible()
    await check('compare ' + width)
  }
  expect(broken).toEqual([])
})
