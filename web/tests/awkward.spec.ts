import { expect, test } from '@playwright/test'
import { btn, find, link, login, open } from './helpers'
test('hostile names, large profiles and empty records', async ({ page: p }) => {
  await login(p)
  await p.goto('/actors')
  for (const name of [
    'тихий_порт',
    'mixed_ЖΩ',
    '*{}#?!',
    'x'.repeat(200),
    'left⟦U+202E⟧right⟦U+0001⟧',
    '<img src=x onerror=alert(1)>',
    '=HYPERLINK("example.test")',
  ])
    await expect(p.locator('main')).toContainText(name)
  await expect(p.locator('img,[onerror]')).toHaveCount(0)
  await open(p, 'empty_page')
  await expect(p.getByText('No summary yet')).toBeVisible()
  await open(p, 'archive_400')
  await expect(p.locator('.claim')).toHaveCount(90)
  await btn(p, 'Evidence 400').click()
  await expect(p.locator('.workspacebody .item')).toHaveCount(400)
  await btn(p, 'Groups 200').click()
  await expect(p.locator('.graph .node')).toHaveCount(201)
  await open(p, 'Long Roster', 'groups')
  await expect(p.locator('.graph .node')).toHaveCount(301)
})
test('merged, purged, failed hash and partial clearance', async ({ page: p }) => {
  await login(p)
  await p.goto(await find(p, 'old_forge'))
  await expect(p.getByText('Merged profile')).toBeVisible()
  await p.locator('main a').click()
  await expect(p.getByText(/and 2 items you cannot open/)).toBeVisible()
  await open(p, 'purged_record', 'evidence')
  await link(p, 'expired.txt').click()
  await expect(p.getByRole('dialog')).toContainText('demo-sha256')
  await expect(p.getByRole('dialog')).toContainText('Deleted')
  await open(p, 'hash_check')
  await expect(p.getByRole('alert')).toContainText('no longer matches its hash')
  await expect(btn(p, 'Report')).toBeDisabled()
})
test('viewer has a read-only tray and locked sections', async ({ page: p }) => {
  await login(p, 'viewer')
  await open(p, 'bit_forge')
  await expect(p.locator('.tray .item')).toHaveCount(4)
  await expect(p.locator('.controls,.drop,.claim form,.profileactions button')).toHaveCount(0)
  await expect(btn(p, 'New')).toHaveCount(0)
  for (const tab of ['Behaviour', 'Ideology', 'Attribution']) {
    await btn(p, tab).click()
    await expect(p.getByText('Locked')).toBeVisible()
  }
  await p.goto('/users')
  await expect(p.getByRole('alert')).toContainText('not yours to open')
})
test('blocked intake and a fresh code replay', async ({ page: p }) => {
  await login(p, 'intake')
  await open(p, 'bit_forge')
  await expect(p.locator('.tray')).toContainText('An administrator must complete')
  await p.getByRole('link', { name: 'Declarations' }).click()
  await btn(p, 'Declare').first().click()
  await p.getByRole('dialog').locator('textarea').fill('Demo decision')
  await p.getByRole('dialog').getByRole('button', { name: 'Declare' }).click()
  await p.getByLabel('Six-digit code').fill('000000')
  await btn(p, 'Confirm').click()
  await expect(p.getByRole('alert')).toContainText('Check the code.')
  await p.getByLabel('Six-digit code').fill('111111')
  await btn(p, 'Confirm').click()
  await expect(p.getByText('Demo decision')).toBeVisible()
})
test('mobile queue and keyboard triage', async ({ page: p }) => {
  await p.setViewportSize({ width: 390, height: 844 })
  await login(p)
  await p.goto('/evidence')
  await expect(p.locator('.selected')).toHaveCount(1)
  await p.keyboard.press('j')
  await p.keyboard.press('s')
  await expect(p.getByRole('dialog')).toContainText('Nobody, administrators included')
  await p.keyboard.press('Escape')
  await p.keyboard.press('k')
  await p.keyboard.press('r')
  await p.getByLabel('Why?').fill('Different subject')
  await p.getByRole('dialog').getByRole('button', { name: 'Rule out' }).click()
  await expect(p.getByRole('dialog')).toHaveCount(0)
})
