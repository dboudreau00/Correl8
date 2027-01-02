// What a look at one width does not show: a dialog opened from a dialog, the header of a profile at the widths between a
// phone and a wide screen, and the looks that say what a button does.
import { expect, test, type Locator, type Page } from '@playwright/test'
import type * as T from '../contract/types'
import { btn, login, open } from './helpers'

async function send(p: Page, path: string, data: unknown) {
  const token = (await p.context().cookies()).find((c) => c.name === '__Host-c8-csrf')!.value
  const r = await p.request.post('/api/v1' + path, { headers: { 'X-CSRF-Token': token }, data })
  expect(r.ok()).toBe(true)
  return r.json()
}
// A profile of its own, so that no other test finds what this one leaves.
async function fresh(p: Page, name: string, claims: string[] = []) {
  await send(p, '/profiles', {
    kind: 'INDIVIDUAL',
    display_name: name,
    subject_basis: 'Invented for a test',
    classification: 'AMBER',
    aliases: [],
    identifiers: [],
  })
  const url = await open(p, name),
    id = url.split('/').pop()!
  for (const label of claims)
    await send(p, '/profiles/' + id + '/claims', { section: 'OVERVIEW', label, value: 'As first written' })
  if (claims.length) await p.reload()
  return { url, id }
}
const page = async (p: Page, id: string): Promise<T.ProfilePage> =>
  (await p.request.get('/api/v1/profiles/' + id)).json()
const claim = (p: Page, label: string) => p.locator('.claim', { has: p.locator('strong', { hasText: label }) })
const nested = (p: Page) => p.evaluate(() => document.querySelectorAll('form form').length)

test('a claim is edited and withdrawn from its grade dialog, and nothing typed lands in the address', async ({
  page: p,
}) => {
  await login(p)
  const { id } = await fresh(p, 'grade_dialog', ['Role', 'Place'])
  // Edit claim, from the foot of the grade dialog.
  await claim(p, 'Role').locator('.between button').click()
  const grade = p.getByRole('dialog', { name: 'Role', exact: true })
  await btn(grade, 'Edit claim').click()
  const edit = p.getByRole('dialog', { name: 'Edit Role' })
  await expect(edit).toBeVisible()
  // A dialog never stands inside the form it was opened from: a browser would send such a form itself.
  expect(await nested(p)).toBe(0)
  await edit.locator('[name=value]').fill('Changed from the grade dialog')
  const saved = p.waitForResponse((r) => r.request().method() === 'PATCH' && r.url().includes('/claims/'))
  await btn(edit, 'Save claim').click()
  expect((await saved).ok()).toBe(true)
  await expect(edit).toHaveCount(0)
  expect(p.url()).not.toMatch(/[?&](label|value|reason)=/)
  await p.keyboard.press('Escape')
  await expect(claim(p, 'Role')).toContainText('Changed from the grade dialog')
  // Withdraw, confirmed with Enter.
  await claim(p, 'Role').locator('.between button').click()
  await btn(grade, 'Withdraw').click()
  const ask = p.getByRole('dialog', { name: 'Withdraw Role' })
  expect(await nested(p)).toBe(0)
  await ask.getByLabel('Why?').fill('It was wrong')
  const gone = p.waitForResponse((r) => r.request().method() === 'POST' && r.url().endsWith('/withdraw'))
  await p.keyboard.press('Enter')
  expect((await gone).ok()).toBe(true)
  await expect(claim(p, 'Role')).toHaveCount(0)
  await expect(p.getByRole('dialog')).toHaveCount(0)
  expect(p.url()).not.toMatch(/[?&](label|value|reason)=/)
  expect((await page(p, id)).claims.map((c) => c.label)).toEqual(['Place'])
  // And by its button, on the claim that is left.
  await claim(p, 'Place').locator('.between button').click()
  await btn(p.getByRole('dialog', { name: 'Place', exact: true }), 'Withdraw').click()
  const again = p.getByRole('dialog', { name: 'Withdraw Place' })
  await again.getByLabel('Why?').fill('It was wrong too')
  await btn(again, 'Withdraw').click()
  await expect(claim(p, 'Place')).toHaveCount(0)
  expect(p.url()).not.toMatch(/[?&](label|value|reason)=/)
  expect((await page(p, id)).claims).toEqual([])
})

test('after a claim is added the next one is typed straight on', async ({ page: p }) => {
  await login(p)
  await fresh(p, 'typed_on')
  const form = p.locator('.panel', { has: p.getByRole('heading', { name: 'Add claim' }) })
  for (const label of ['First', 'Second']) {
    await form.getByLabel('Label').fill(label)
    await form.getByLabel('Value', { exact: true }).fill('Said in a post')
    await p.keyboard.press('Enter')
    await expect(claim(p, label)).toBeVisible()
    // The form is off while it saves. The focus is back in it once it is not.
    await expect(form.getByLabel('Label')).toBeFocused()
    await expect(form.getByLabel('Label')).toHaveValue('')
  }
})

test('the header of a profile keeps its name on one line at the widths between a phone and a wide screen', async ({
  page: p,
}) => {
  await login(p, 'analyst')
  for (const name of ['bit_forge', 'тихий_порт'])
    for (const width of [1100, 1180, 1280, 1440]) {
      await p.setViewportSize({ width, height: 900 })
      await open(p, name)
      const size = await p.evaluate(() => {
        const h1 = document.querySelector('.profilehead h1')!,
          line = parseFloat(getComputedStyle(h1).lineHeight)
        return {
          head: document.querySelector('.profilehead')!.getBoundingClientRect().height,
          lines: Math.round(h1.getBoundingClientRect().height / line),
          actions: new Set(
            [...document.querySelectorAll('.profileactions > *')].map((e) => {
              const r = e.getBoundingClientRect()
              return Math.round((r.top + r.bottom) / 20)
            }),
          ).size,
          sideways: document.documentElement.scrollWidth - innerWidth,
        }
      })
      expect(size, name + ' at ' + width).toMatchObject({ lines: 1, actions: 1 })
      expect(size.head, name + ' at ' + width).toBeLessThanOrEqual(230)
      expect(size.sideways, name + ' at ' + width).toBeLessThanOrEqual(0)
    }
})

// How often the header changes between its two forms while the page rests at one place, for a second of frames.
const restless = (p: Page) =>
  p.evaluate(async () => {
    const head = document.querySelector('.profilehead')!,
      frame = () => new Promise((r) => requestAnimationFrame(r)),
      moved: string[] = []
    for (const from of [0, 700])
      for (let y = 40; y <= 220; y += 30) {
        scrollTo(0, from)
        for (let i = 0; i < 4; i++) await frame()
        scrollTo(0, y)
        for (let i = 0; i < 4; i++) await frame()
        let n = 0,
          was = head.className
        for (let i = 0; i < 24; i++) {
          await frame()
          if (head.className !== was) n++
          was = head.className
        }
        if (n) moved.push((from ? 'up to ' : 'down to ') + y + ': ' + n)
      }
    return moved
  })
test('the header of a profile does not flicker between its two heights at any width', async ({ page: p }) => {
  test.setTimeout(90000)
  await login(p, 'analyst')
  for (const [width, height] of [
    [390, 844],
    [1024, 800],
    [1180, 800],
    [1440, 900],
  ]) {
    await p.setViewportSize({ width, height })
    for (const name of ['bit_forge', 'ridge_ferry']) {
      await open(p, name)
      // Shrunk or not, the page is as long: that is what keeps it still.
      const long = () => p.evaluate(() => document.documentElement.scrollHeight)
      const before = await long()
      expect(await restless(p), name + ' at ' + width).toEqual([])
      await p.evaluate(() => scrollTo(0, 0))
      await expect.poll(long, { message: name + ' at ' + width }).toBe(before)
    }
  }
})

// Every label on the page is as wide as its words: none is squeezed by what stands beside it.
const labels = (p: Page) =>
  p.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>('.tlp')]
      .filter((e) => e.offsetParent && e.scrollWidth > e.clientWidth)
      .map((e) => e.textContent + ' ' + e.clientWidth + ' of ' + e.scrollWidth),
  )
test('a classification label is never cut, on a phone least of all', async ({ page: p }) => {
  await login(p)
  await p.setViewportSize({ width: 390, height: 844 })
  const url = await open(p, 'bit_forge')
  expect(await labels(p)).toEqual([])
  // The shrunk header: the name gives way, the label does not, and one button is left.
  await p.evaluate(() => scrollTo(0, 500))
  const head = p.locator('.profilehead.small')
  await expect(head).toBeVisible()
  await expect(head.locator('.tlp')).toBeInViewport({ ratio: 1 })
  expect(await labels(p)).toEqual([])
  await expect(head.locator('.profileactions > :visible')).toHaveCount(1)
  await expect(btn(head, 'Add evidence')).toBeVisible()
  for (const at of [url + '?tab=reports', url + '?tab=evidence', '/reports?tab=all', '/', '/evidence', '/events', '/sharing?tab=all']) {
    await p.goto(at)
    await expect(p.locator('main .tlp').first()).toBeVisible()
    expect(await labels(p), at).toEqual([])
    expect(await p.evaluate(() => document.documentElement.scrollWidth - innerWidth), at).toBeLessThanOrEqual(0)
  }
})

const red = (p: Page) =>
  p.evaluate(() => {
    const probe = document.body.appendChild(document.createElement('i'))
    probe.style.color = 'var(--danger)'
    const colour = getComputedStyle(probe).color
    probe.remove()
    return colour
  })
const colour = (b: Locator) => b.evaluate((e) => getComputedStyle(e).color)
test('what cannot be undone is in red words, wherever the button stands', async ({ page: p }) => {
  // A colour is read at rest, not on its way from one to the other.
  await p.emulateMedia({ reducedMotion: 'reduce' })
  await login(p)
  const { id } = await fresh(p, 'red_words', ['Role'])
  const danger = await red(p)
  // In the foot of a dialog.
  await claim(p, 'Role').locator('.between button').click()
  const withdraw = btn(p.getByRole('dialog', { name: 'Role', exact: true }), 'Withdraw')
  expect(await colour(withdraw)).toBe(danger)
  await withdraw.hover()
  expect(await colour(withdraw)).toBe(danger)
  await p.keyboard.press('Escape')
  // In the drawer of an item.
  const item = await send(p, '/profiles/' + id + '/items/text', { body: 'A post to delete' })
  await p.goto('/actors/' + id + '?tab=evidence&item=' + item.id)
  const drawer = p.locator('dialog.drawer')
  await expect(btn(drawer, 'Delete')).toBeVisible()
  expect(await colour(btn(drawer, 'Delete'))).toBe(danger)
  // In the last cell of a table row it is grey like the rest until the row is under the pointer.
  await p.goto('/sharing?tab=access')
  const row = p.locator('.partners tbody tr', { has: p.getByRole('button', { name: 'End', exact: true }) }).first()
  await row.hover()
  expect(await colour(btn(row, 'End'))).toBe(danger)
  // And a button that is only quiet is not red.
  expect(await colour(row.getByRole('button').first())).not.toBe(danger)
})

test('a profile with its reviewer says so in its bar, whatever was signed past', async ({ page: p }) => {
  await login(p)
  await open(p, 'тихий_порт')
  const bar = p.locator('footer.complete')
  await expect(bar).toContainText('In review')
  await expect(bar).not.toContainText('To complete')
  await expect(bar.getByRole('link', { name: /^Open version \d+$/ })).toBeVisible()
})

test('a field that takes the focus in a long dialog is not behind its foot', async ({ page: p }) => {
  await login(p, 'analyst')
  for (const [width, height] of [
    [390, 844],
    [1366, 640],
  ]) {
    await p.setViewportSize({ width, height })
    await open(p, 'bit_forge', 'money')
    await btn(p, 'Record payment').click()
    const box = p.getByRole('dialog', { name: 'Record payment' })
    await expect(box).toBeVisible()
    for (let n = 0; n < 24; n++) {
      await p.keyboard.press('Tab')
      const under = await p.evaluate(() => {
        const d = document.querySelector('dialog[open]')!,
          at = document.activeElement as HTMLElement,
          foot = d.querySelector('.formend')!,
          head = d.querySelector('.dialoghead')!
        if (!d.contains(at) || foot.contains(at) || head.contains(at)) return null
        const a = at.getBoundingClientRect()
        return {
          field: at.closest('label')?.textContent?.slice(0, 30) ?? at.textContent?.slice(0, 30),
          foot: Math.round(a.bottom - foot.getBoundingClientRect().top),
          head: Math.round(head.getBoundingClientRect().bottom - a.top),
        }
      })
      if (under) expect(Math.max(under.foot, under.head), under.field + ' at ' + width).toBeLessThanOrEqual(0)
    }
    await p.keyboard.press('Escape')
  }
})

test('Users keeps a role, an address and a time unbroken, and the sharing board keeps its views in sight on a phone', async ({
  page: p,
}) => {
  await login(p)
  for (const width of [1100, 1280, 1440]) {
    await p.setViewportSize({ width, height: 900 })
    await p.goto('/users')
    await expect(p.locator('table.users tbody tr').first()).toBeVisible()
    // No word of the table is broken in the middle, at any width. A line may turn at a space or after a hyphen.
    const broken = await p.evaluate(() => {
      const out: string[] = [],
        texts = document.createTreeWalker(document.querySelector('table.users')!, NodeFilter.SHOW_TEXT)
      for (let t = texts.nextNode(); t; t = texts.nextNode())
        for (const word of t.textContent!.matchAll(/[^\s-]+/g)) {
          const r = document.createRange()
          r.setStart(t, word.index)
          r.setEnd(t, word.index + word[0].length)
          if (new Set([...r.getClientRects()].map((x) => Math.round(x.top))).size > 1) out.push(word[0])
        }
      return out
    })
    expect(broken, 'at ' + width).toEqual([])
    // Where there is room, the role, the address and the last sign-in are one line each, and so are the actions.
    const lines = await p.evaluate(() =>
      [...document.querySelectorAll('table.users tbody tr')].flatMap((tr) =>
        [2, 3, 6, 7].flatMap((n) => {
          const cell = tr.querySelector('td:nth-child(' + n + ')')!,
            words = document.createRange()
          words.selectNodeContents(n === 6 ? cell.firstChild! : cell)
          // The centres of what stands in it are on one level, give or take the few pixels between a word and a button.
          const at = [...words.getClientRects()].map((r) => (r.top + r.bottom) / 2)
          return Math.max(...at) - Math.min(...at) > 12 ? [cell.textContent] : []
        }),
      ),
    )
    if (width >= 1280) expect(lines, 'at ' + width).toEqual([])
    expect(await p.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0)
  }
  await p.setViewportSize({ width: 390, height: 844 })
  await open(p, 'amber_wren__', 'sharing')
  const views = p.locator('.strip .tabs')
  await views.scrollIntoViewIfNeeded()
  for (const name of [/^To decide/, /^Differs/, /^All/])
    await expect(views.getByRole('button', { name })).toBeInViewport({ ratio: 1 })
  expect(await views.evaluate((e) => e.scrollWidth - e.clientWidth)).toBe(0)
})
