import { expect, test, type Page } from '@playwright/test'
import type * as T from '../contract/types'
import { btn, find, login, open } from './helpers'

const intake = (p: Page) => p.getByRole('dialog', { name: 'Add evidence' })
const pageOf = async (p: Page, id: string): Promise<T.ProfilePage> =>
  (await p.request.get('/api/v1/profiles/' + id)).json()

test('a batch with a saved row stays with its profile, through another try and after it is brought back', async ({
  page: p,
}) => {
  await login(p)
  const a = (await find(p, 'moss_byte')).split('/').pop()!,
    b = (await find(p, 'bit_forge')).split('/').pop()!
  const file = await p.evaluateHandle(() => {
    const d = new DataTransfer()
    d.items.add(new File(['A fictional paper'], 'pinned.txt', { type: 'text/plain' }))
    return d
  })
  await p.locator('header').dispatchEvent('drop', { dataTransfer: file })
  const dialog = intake(p),
    who = dialog.getByLabel('Which actor or group?')
  await who.selectOption(a)
  await dialog.getByLabel('Linked', { exact: true }).check()
  await dialog.getByLabel('How sure are you?').selectOption('LOW')
  await dialog.getByLabel('Why?').fill('Reason for the first profile')
  await p.route(
    '**/items/*/state',
    (r) => r.fulfill({ status: 503, json: { error: { code: 'server', message: 'Try again', reasons: [] } } }),
    { times: 1 },
  )
  await btn(dialog, 'Add and link').click()
  await expect(dialog.getByRole('alert')).toContainText('Try again')
  await expect(who).toBeDisabled()
  await expect(who).toHaveValue(a)
  await btn(dialog, 'Cancel').click()
  await btn(p.locator('.notice'), 'Bring back').click()
  // Brought back, the batch comes with its profile: there is nothing to choose, and the question names it.
  await expect(who).toHaveCount(0)
  await expect(dialog.getByRole('group', { name: 'Is this about moss_byte?' })).toBeVisible()
  await dialog.getByLabel('Linked', { exact: true }).check()
  await dialog.getByLabel('How sure are you?').selectOption('LOW')
  await dialog.getByLabel('Why?').fill('Reason for the first profile')
  await btn(dialog, 'Add and link').click()
  await expect(dialog).toHaveCount(0)
  const saved = (await pageOf(p, a)).items.filter((x) => x.title === 'pinned.txt')
  expect(saved.map((x) => x.state)).toEqual(['LINKED'])
  expect((await pageOf(p, b)).items.filter((x) => x.title === 'pinned.txt')).toHaveLength(0)
})

test('text is sent as it was typed, whatever it looks like', async ({ page: p }) => {
  await login(p)
  await open(p, 'moss_byte')
  // Both look like the marks the portal puts in for hidden characters. Neither is one.
  const value = 'The printed marker is ⟦U+0041⟧ and then ⟦U+202E⟧.'
  await p
    .getByRole('button', { name: /Add evidence$/ })
    .first()
    .click()
  const dialog = intake(p)
  await btn(dialog, 'Text').click()
  await dialog.getByRole('textbox', { name: 'Text', exact: true }).fill(value)
  const sent = p.waitForRequest('**/items/text')
  await btn(dialog, 'Add possible').click()
  expect((await sent).postDataJSON().body).toBe(value)
})

const drop = async (p: Page, names: string[]) => {
  const files = await p.evaluateHandle((names) => {
    const d = new DataTransfer()
    for (const name of names) d.items.add(new File(['About ' + name], name, { type: 'text/plain' }))
    return d
  }, names)
  await p.locator('header').dispatchEvent('drop', { dataTransfer: files })
}

test('a batch that is half saved goes on to the same profile, wherever the page has gone', async ({
  page: p,
}) => {
  await login(p)
  // Moving about inside the portal, not by loading pages: a page that loads afresh has no dialog to keep.
  await open(p, 'bit_forge')
  await p.getByRole('navigation').getByRole('link', { name: 'Actors' }).click()
  await p.getByRole('link', { name: 'moss_byte', exact: true }).first().click()
  await expect(p.locator('h1')).toHaveText('moss_byte')
  let sent = 0
  await p.route('**/items/upload', (r) =>
    ++sent === 2
      ? r.fulfill({ status: 503, json: { error: { code: 'server', message: 'Try again', reasons: [] } } })
      : r.continue(),
  )
  await drop(p, ['first.txt', 'second.txt'])
  const dialog = intake(p)
  await btn(dialog, 'Add 2 possibles').click()
  await expect(dialog.getByRole('alert')).toContainText('Try again')
  // Back on another page with the dialog still open.
  await p.goBack()
  await p.goBack()
  await expect(p.locator('h1')).toHaveText('bit_forge')
  await expect(dialog.getByRole('group', { name: 'Is this about moss_byte?' })).toBeVisible()
  const again = p.waitForRequest('**/items/upload')
  await btn(dialog, 'Add possible').click()
  expect((await again).url()).toContain((await find(p, 'moss_byte')).split('/').pop()!)
})

test('Escape closes the dialog it is pressed in, and leaves the one under it with what was typed', async ({
  page: p,
}) => {
  await login(p)
  await open(p, 'bit_forge')
  await p.locator('.claim', { hasText: 'Region' }).getByRole('button', { name: /Ungraded/ }).click()
  const grade = p.getByRole('dialog', { name: 'Region', exact: true })
  await grade.getByLabel('Reason', { exact: true }).fill('Half written')
  await btn(grade, 'Edit claim').click()
  await expect(p.getByRole('dialog', { name: 'Edit Region' })).toBeVisible()
  await p.keyboard.press('Escape')
  await expect(p.getByRole('dialog', { name: 'Edit Region' })).toHaveCount(0)
  await expect(grade.getByLabel('Reason', { exact: true })).toHaveValue('Half written')
})

test('a long name on a phone does not throw the page back to the top', async ({ page: p }) => {
  await login(p)
  await p.setViewportSize({ width: 390, height: 844 })
  await p.goto(await find(p, 'x'.repeat(200)))
  await expect(p.locator('h1')).toBeVisible()
  await p.mouse.move(195, 600)
  let last = 0
  for (let n = 0; n < 60; n++) {
    await p.mouse.wheel(0, 10)
    await p.waitForTimeout(30)
    const now = await p.evaluate(() => scrollY)
    expect(now, 'after ' + (n + 1) + ' steps').toBeGreaterThanOrEqual(last)
    last = now
  }
})

test('what takes the focus in the grade dialog on a phone is not under its foot', async ({ page: p }) => {
  await login(p)
  await p.setViewportSize({ width: 390, height: 667 })
  await open(p, 'bit_forge')
  await p.locator('.claim', { hasText: 'Region' }).getByRole('button', { name: /Ungraded/ }).click()
  const grade = p.getByRole('dialog', { name: 'Region', exact: true })
  await grade.getByLabel('Reason', { exact: true }).waitFor()
  for (let n = 0; n < 20; n++) {
    await p.keyboard.press('Tab')
    const under = await p.evaluate(() => {
      const at = document.activeElement as HTMLElement,
        foot = document.querySelector('dialog[open] .pad > form:last-child > fieldset > .formend')
      if (!foot || !at.matches('input, select, textarea, button, a') || at.closest('.formend, .dialoghead'))
        return 0
      if (!at.closest('dialog')) return 0
      return at.getBoundingClientRect().bottom - foot.getBoundingClientRect().top
    })
    expect(under, 'field ' + n).toBeLessThanOrEqual(1)
  }
})
