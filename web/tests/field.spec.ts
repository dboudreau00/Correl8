import { AxeBuilder } from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'
import { btn, find, login, open } from './helpers'
import type * as T from '../contract/types'
// What three whole jobs in the field found: a pasted post that can be read back, a delete that ends cleanly, a refusal that
// can be read, and a date of material that says no more than was known.
async function send<X = { id: string }>(p: Page, path: string, data: unknown): Promise<X> {
  const token = (await p.context().cookies()).find((c) => c.name === '__Host-c8-csrf')!.value,
    r = await p.request.post('/api/v1' + path, { headers: { 'X-CSRF-Token': token }, data })
  expect(r.ok()).toBe(true)
  return r.json()
}
const page = async (p: Page, id: string): Promise<T.ProfilePage> =>
  (await p.request.get('/api/v1/profiles/' + id)).json()
async function fresh(p: Page, name: string, tab = 'overview') {
  const { id } = await send(p, '/profiles', {
    kind: 'INDIVIDUAL',
    display_name: name,
    subject_basis: 'Invented for a test',
    classification: 'AMBER',
    aliases: [],
    identifiers: [],
    force: true,
  })
  return { id, url: await open(p, name, tab) }
}
// Invented addresses, as long as real ones are. The mock goes by their look, the server by their checksum.
const wallets = {
  short: 'bc1qinventedinventedinventedinvented0000',
  ether: '0x00000000000000000000000000000000000000ab',
  long: 'bc1pinventedinventedinventedinventedinventedinventedinvented00',
  deposit: 'Tinventeddepositaddressforatestxyz',
  key: '7A9FC4E90E33587DA2C7EC1D0A9E4F7B210B3055',
}
test('identifiers read from a pasted post can be read back, at both widths and in both themes', async ({
  page: p,
}) => {
  await p.emulateMedia({ reducedMotion: 'reduce' })
  await login(p)
  const held = (await page(p, (await find(p, 'bit_forge')).split('/').pop()!)).accounts[0]
  const post = [
    'Access for sale, escrow only.',
    `Pay to ${wallets.short} or`,
    wallets.ether,
    'Long one: ' + wallets.long,
    'My Example Exchange deposit address ' + wallets.deposit,
    'PGP ' + wallets.key,
    held.value,
  ].join('\n')
  for (const kind of ['actor', 'group'])
    for (const width of [1440, 390]) {
      await p.setViewportSize({ width, height: 900 })
      await p.goto(`/${kind}s?new=${kind}`)
      const box = p.getByRole('dialog', { name: 'New ' + kind }),
        rows = box.getByRole('list', { name: 'Identifiers in it' }).getByRole('listitem')
      await box.getByRole('textbox', { name: 'Identifiers' }).fill(post)
      await box.getByLabel('Name', { exact: true }).click()
      await expect(rows).toHaveCount(6)
      await expect(rows.last()).toContainText('On bit_forge')
      await expect(box.getByLabel('Name of the exchange')).toHaveValue('Example Exchange')
      const shapes = await rows.evaluateAll((all) =>
        all.map((li) => {
          const box = (e: Element | null) => e?.getBoundingClientRect(),
            tick = box(li.querySelector(':scope > input'))!,
            value = box(li.querySelector('code'))!,
            rest = [...li.querySelectorAll('select, .whose input, :scope > small')].map((e) => box(e)!)
          return {
            text: li.querySelector('code')!.textContent,
            tick: tick.width,
            beside: value.left >= tick.right,
            wide: value.width,
            high: value.height,
            after: rest.every((r) => r.left >= tick.right && r.top >= value.bottom),
          }
        }),
      )
      // Every character of each, beside a narrow tick box, with whose it is and where else it is held under it.
      expect(shapes.map((s) => s.text)).toEqual([...Object.values(wallets), held.value])
      for (const s of shapes) {
        expect(s.tick, s.text).toBeLessThanOrEqual(28)
        expect(s.beside, s.text).toBe(true)
        expect(s.after, s.text).toBe(true)
        expect(s.wide, s.text).toBeGreaterThan(200)
        // On one line where it fits, and never broken into a column of a few characters.
        expect(s.high, s.text).toBeLessThan(width === 1440 && s.text.length <= 42 ? 24 : 70)
      }
      expect(await box.evaluate((d) => d.scrollWidth - d.clientWidth)).toBe(0)
      // An address that is somebody else's, or left out, keeps its line whole.
      await box.getByLabel('Take ' + wallets.ether).uncheck()
      await expect(box.getByLabel(/^Whose is 0x0000/)).toHaveCount(0)
      await expect(rows.nth(3).locator('code')).not.toHaveCSS('text-decoration-line', 'line-through')
      for (const theme of ['light', 'dark']) {
        await p.evaluate((t) => {
          document.documentElement.dataset.theme = t
        }, theme)
        const found = await new AxeBuilder({ page: p })
          .include('dialog[open]')
          .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
          .analyze()
        expect(found.violations.map((v) => [kind, width, theme, v.id, v.nodes[0].target])).toEqual([])
      }
    }
  // By keyboard: from the text to the first tick box, which the space bar takes off.
  await p.getByLabel('Where it was found').focus()
  await p.keyboard.press('Tab')
  await expect(p.getByLabel('Take ' + wallets.short)).toBeFocused()
  await p.keyboard.press('Space')
  await expect(p.getByLabel('Take ' + wallets.short)).not.toBeChecked()
})
test('an address with a typing slip is named in New actor, as it is where identifiers are pasted', async ({
  page: p,
}) => {
  await login(p)
  await p.goto('/actors?new=actor')
  const box = p.getByRole('dialog', { name: 'New actor' }),
    slipped = wallets.short.replace(/0000$/, 'O000'),
    digits = 'a1'.repeat(32)
  await box.getByLabel('Name', { exact: true }).fill('slip_of_the_key')
  const text = box.getByRole('textbox', { name: 'Identifiers' })
  await text.fill(slipped + '\nmarten.4@example.test\n' + digits)
  await box.getByLabel('Name', { exact: true }).click()
  const warning = box.locator('.warning')
  await expect(warning).toHaveText(`Not read: ${slipped}. Check for a typing slip, or say what it is below.`)
  // 64 digits are read, and asked about: they are no slip.
  await expect(warning).not.toContainText('a1a1')
  // Left out, or given a type, it is no longer in question.
  await box.getByLabel('Type of ' + slipped).selectOption('none')
  await expect(warning).toHaveCount(0)
  // Put right in the text, it is read and the warning goes.
  await text.fill(wallets.short + '\nmarten.4@example.test\n' + digits)
  await box.getByLabel('Name', { exact: true }).click()
  await expect(box.getByLabel('Take ' + wallets.short)).toBeChecked()
  await expect(warning).toHaveCount(0)
  // In the middle of a sentence there is no line of its own to give a type to.
  await text.fill('Send it to ' + slipped + ' by Friday')
  await box.getByLabel('Name', { exact: true }).click()
  await expect(warning).toContainText('Check for a typing slip, and correct it in the text.')
})
test('after a delete from its drawer the item is gone from view, with the way back in sight', async ({
  page: p,
}) => {
  await login(p)
  const { id, url } = await fresh(p, 'deleted_from_drawer')
  await send(p, `/profiles/${id}/items/text`, { body: 'A namesake on another board' })
  await send(p, `/profiles/${id}/items/text`, { body: 'The post that stays' })
  await p.goto(url + '?tab=evidence')
  await p.getByRole('link', { name: 'A namesake on another board' }).first().click()
  const drawer = p.locator('dialog.drawer')
  await btn(drawer, 'Delete').click()
  await p.getByLabel('Why?').fill('Not this actor')
  await btn(p, 'Move to trash').click()
  await expect(p.getByText(/In the trash until/)).toBeVisible()
  await expect(p.getByRole('dialog')).toHaveCount(0)
  await expect(p.getByRole('alert')).toHaveCount(0)
  await expect(p.getByText('That item does not exist')).toHaveCount(0)
  await expect(p.locator('main')).not.toContainText('A namesake on another board')
  await btn(p, 'Restore').click()
  await expect(p.getByRole('link', { name: 'A namesake on another board' }).first()).toBeVisible()
})
test('why a delete was refused is a list, one line for each thing that holds the item', async ({ page: p }) => {
  await login(p)
  const { id, url } = await fresh(p, 'held_by_much')
  const item = await send(p, `/profiles/${id}/items/text`, { body: 'Answer to an accusation' })
  // As the server words it: a title may hold a full stop, and what to do first belongs to what it is said of.
  const why =
    'It is kept, because something rests on it. A finished report is permanent, so what it cites is kept for good. ' +
    'The event “A buyer accuses the seller. Twice” uses it. Take it off the event first. ' +
    'It was weighed for the explanation “Two people who trade with each other.”. Take that answer back first. ' +
    'A payment of 0.4821 BTC rests on it. Take it off the payment first. ' +
    'Actor profile of version 1 cites it. STIX 2.1 bundle of version 1 cites it.'
  await p.route('**/api/v1/items/trash', (route) =>
    route.request().method() === 'POST'
      ? route.fulfill({ json: { trashed: 0, refused: [{ id: item.id, why }], purge_after: null } })
      : route.continue(),
  )
  await p.goto(url + '?tab=evidence')
  await p.getByRole('link', { name: 'Answer to an accusation' }).first().click()
  await btn(p.locator('dialog.drawer'), 'Delete').click()
  const ask = p.getByRole('dialog', { name: 'Delete item' })
  await ask.getByLabel('Why?').fill('Trying it')
  await btn(ask, 'Move to trash').click()
  const refusal = ask.getByRole('alert')
  await expect(refusal).toContainText('It was not deleted')
  await expect(refusal.getByRole('listitem')).toHaveText([
    'It is kept, because something rests on it.',
    'A finished report is permanent, so what it cites is kept for good.',
    'The event “A buyer accuses the seller. Twice” uses it. Take it off the event first.',
    'It was weighed for the explanation “Two people who trade with each other.”. Take that answer back first.',
    'A payment of 0.4821 BTC rests on it. Take it off the payment first.',
    'Actor profile of version 1 cites it.',
    'STIX 2.1 bundle of version 1 cites it.',
  ])
  // It is still there, and so is its drawer.
  await expect(p.locator('dialog.drawer')).toBeVisible()
})
test('material dated to a day shows no time of day, and a time can be given when it is added', async ({
  page: p,
}) => {
  await login(p)
  const { id, url } = await fresh(p, 'dated_material')
  const box = p.getByRole('dialog', { name: 'Add evidence' })
  // Opened by its address, as the first steps do, it is for the profile of the page.
  await p.goto(url + '?new=evidence')
  await btn(box, 'Text').click()
  await box.getByLabel('Text', { exact: true }).fill('Seen on a board, day only')
  // When the material is from is asked for on request.
  await expect(box.getByLabel('Date of the material')).toHaveCount(0)
  await btn(box, 'Add a date').click()
  await expect(box.getByLabel('Date of the material')).toBeFocused()
  await box.getByLabel('Date of the material').fill('2026-03-04')
  await btn(box, 'Add possible').click()
  await expect(box).toHaveCount(0)
  await p.goto(url + '?new=evidence')
  await btn(box, 'Text').click()
  await box.getByLabel('Text', { exact: true }).fill('Seen on a board, to the minute')
  // A time of day belongs to a day.
  await btn(box, 'Add a date').click()
  await box.getByLabel('Time of day').fill('01:30')
  await btn(box, 'Add possible').click()
  expect(await box.getByLabel('Date of the material').evaluate((e: HTMLInputElement) => e.validity.valueMissing)).toBe(true)
  await box.getByLabel('Date of the material').fill('2026-03-05')
  await box.getByLabel('UTC offset').fill('+02:00')
  const sent = p.waitForRequest('**/items/text')
  await btn(box, 'Add possible').click()
  expect((await sent).postDataJSON()).toMatchObject({
    occurred_at: '2026-03-04T23:30:00.000Z',
    occurred_offset: 120,
  })
  await expect(box).toHaveCount(0)
  // A file takes them the same way.
  const file = await p.evaluateHandle(() => {
    const d = new DataTransfer()
    d.items.add(new File(['DEMO FILE'], 'timed.txt', { type: 'text/plain' }))
    return d
  })
  await p.locator('.tray').dispatchEvent('drop', { dataTransfer: file })
  await btn(box, 'Add a date').click()
  await box.getByLabel('Date of the material').fill('2026-03-06')
  await box.getByLabel('Time of day').fill('09:15')
  await box.getByLabel('UTC offset').fill('-03:30')
  await btn(box, 'Add possible').click()
  await expect(box).toHaveCount(0)
  const items = (await page(p, id)).items,
    when = (title: string) => {
      const i = items.find((i) => i.title === title)!
      return [i.occurred_at, i.occurred_offset]
    }
  expect(when('Seen on a board, day only')).toEqual(['2026-03-04T12:00:00Z', null])
  expect(when('timed.txt')).toEqual(['2026-03-06T12:45:00.000Z', -210])
  await p.goto(url + '?tab=timeline')
  const entry = (title: string) => p.locator('article.entry', { hasText: title }).locator('time')
  await expect(entry('Seen on a board, day only')).toHaveText('4 Mar 2026')
  await expect(entry('Seen on a board, to the minute')).toHaveText('4 Mar 2026, 23:30 UTC')
  await p.locator('article.entry').getByRole('link', { name: 'Seen on a board, to the minute' }).click()
  await expect(p.locator('dialog.drawer').getByRole('table')).toContainText(
    'Date of the material5 Mar 2026, 01:30 UTC+02:00 (4 Mar 2026, 23:30 UTC)',
  )
  await p.keyboard.press('Escape')
  await p.locator('article.entry').getByRole('link', { name: 'Seen on a board, day only' }).click()
  await expect(p.locator('dialog.drawer').getByRole('row').filter({ hasText: 'Date of the material' })).toHaveText(
    'Date of the material4 Mar 2026',
  )
})
test('Add evidence with its time of day holds at phone width, in both themes', async ({ page: p }) => {
  await p.emulateMedia({ reducedMotion: 'reduce' })
  await login(p)
  const { url } = await fresh(p, 'narrow_times')
  await p.setViewportSize({ width: 390, height: 844 })
  await p.goto(url + '?new=evidence')
  const box = p.getByRole('dialog', { name: 'Add evidence' })
  await btn(box, 'Text').click()
  await btn(box, 'Add a date').click()
  await expect(box.getByLabel('UTC offset')).toBeVisible()
  expect(await box.evaluate((d) => d.scrollWidth - d.clientWidth)).toBe(0)
  for (const theme of ['light', 'dark']) {
    await p.evaluate((t) => {
      document.documentElement.dataset.theme = t
    }, theme)
    const found = await new AxeBuilder({ page: p })
      .include('dialog[open]')
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze()
    expect(found.violations.map((v) => [theme, v.id, v.nodes[0].target])).toEqual([])
  }
})
