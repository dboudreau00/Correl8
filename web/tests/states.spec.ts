import { expect, test } from '@playwright/test'
import { btn, link, login, open } from './helpers'
test('slow, failed, retried, empty and concealed responses', async ({ page: p }) => {
  await login(p)
  let release!: () => void
  const suspended = new Promise<void>((resolve) => (release = resolve))
  await p.route(
    '**/api/v1/profiles?*',
    async (route) => {
      await suspended
      await route.fulfill({
        status: 503,
        json: { error: { message: 'Demo failure', reasons: ['Retry the registry.'], code: 'server' } },
      })
    },
    { times: 1 },
  )
  await p.goto('/actors')
  await expect(p.locator('.skeleton')).toBeVisible()
  await expect(p.locator('header')).toBeVisible()
  release()
  await expect(p.getByRole('alert')).toContainText('Retry the registry.')
  await btn(p, 'Try again').click()
  await expect(p.locator('table')).toBeVisible()
  await p.getByLabel('Search actors').fill('no_such_actor')
  await expect(p.getByText('No results')).toBeVisible()
  await btn(p, 'Clear filters').first().click()
  await expect(p.locator('table')).toBeVisible()
  await p.goto('/actors/missing')
  await expect(p.getByRole('alert')).toContainText('does not exist, or you cannot open it')
})
test('a refused edit preserves input and retry succeeds', async ({ page: p }) => {
  await login(p)
  await open(p, 'empty_page')
  await btn(p, 'Edit').click()
  await p.getByLabel('Summary').fill('First observation')
  await p.route(
    '**/api/v1/profiles/*',
    (route) =>
      route.fulfill({
        status: 409,
        json: {
          error: { message: 'Try this edit again.', reasons: ['Temporary conflict.'], code: 'conflict' },
        },
      }),
    { times: 1 },
  )
  await btn(p, 'Save summary').click()
  await expect(p.getByRole('alert')).toContainText('Temporary conflict.')
  await expect(p.getByLabel('Summary')).toHaveValue('First observation')
  await btn(p, 'Save summary').click()
  await expect(p.getByText('First observation')).toBeVisible()
})
test('recovery code and mandatory password change', async ({ page: p }) => {
  await p.goto('/sign-in')
  await btn(p, 'Use a recovery code').click()
  await p.getByLabel('Email').fill('change@example.test')
  await p.getByLabel('Password').fill('DEMO ONLY')
  await p.getByLabel('Recovery code').fill('DEMO-RECOVERY')
  await btn(p, 'Sign in').click()
  // It was typed a moment ago, so it is not asked for again.
  await expect(p.getByLabel('Current password')).toHaveCount(0)
  await p.getByLabel('New password', { exact: true }).fill('DEMO ONLY NEW')
  await btn(p, 'Change password').click()
  await expect(p.locator('h1')).toHaveText('Home')
})
test('drawer survives reload, shows defanged text and returns keyboard focus', async ({ page: p }) => {
  await login(p)
  await open(p, 'bit_forge')
  await link(p, 'Forum announcement').click()
  await expect(p).toHaveURL(/item=/)
  await p.reload()
  await expect(p.getByRole('dialog')).toContainText('hxxps://board[.]example/thread/8')
  await expect(p.locator('a[href^="http"]')).toHaveCount(0)
  await p.keyboard.press('Escape')
  await expect(p.getByRole('dialog')).toHaveCount(0)
  await p.keyboard.press('/')
  await expect(p.getByRole('combobox', { name: 'Search' })).toBeFocused()
  await p.keyboard.type('bit_forge')
  await expect(p.getByRole('listbox')).toBeVisible()
  await p.keyboard.press('ArrowDown')
  await p.keyboard.press('Escape')
  await expect(p.getByRole('combobox', { name: 'Search' })).toBeFocused()
})
test('filter, save, restore, export and compare profiles', async ({ page: p }) => {
  await login(p)
  await p.goto('/actors')
  await p.getByLabel('Search actors').fill('bit_')
  await expect(p).toHaveURL(/q=bit_/)
  await expect(p.locator('tbody tr').first()).toBeVisible()
  await btn(p, 'Save view').click()
  await p.getByRole('dialog').getByLabel('Name').fill('Shared intake')
  await p.getByRole('dialog').getByRole('button', { name: 'Save view' }).click()
  await btn(p, 'Clear filters').click()
  await p.getByLabel('Saved views').selectOption({ label: 'Shared intake' })
  await expect(p).toHaveURL(/q=bit_/)
  const capture = p.waitForEvent('download')
  await p.getByRole('link', { name: 'Export CSV' }).click()
  const csv = Buffer.concat(await (await (await capture).createReadStream()).toArray()).toString()
  expect(csv).toContain('bit_forge')
  expect(csv).not.toContain('moss_byte')
  await p.getByLabel('Select bit_forge').check()
  await p.getByLabel('Select bit_lathe').first().check()
  await p.getByRole('link', { name: 'Compare' }).click()
  await expect(p.locator('.compare')).toContainText('Shared')
})
test('policy validation and one-time credentials', async ({ page: p }) => {
  await login(p)
  await p.goto('/settings?tab=policy')
  await btn(p, 'Edit policy').click()
  await p.locator('textarea').fill('invalid\nincomplete')
  await btn(p, 'Save policy').click()
  await expect(p.locator('[role=alert] li')).toHaveCount(2)
  await expect(p.locator('textarea')).toHaveValue('invalid\nincomplete')
  await p.goto('/users')
  await btn(p, 'Add user').click()
  await p.getByLabel('Name', { exact: true }).fill('Mint Ember')
  await p.getByLabel('Email').fill('mint@example.test')
  await p.getByRole('dialog').getByRole('button', { name: 'Add user' }).click()
  await expect(p.getByText('This will not be shown again')).toBeVisible()
  await p.keyboard.press('Escape')
  await p.reload()
  await expect(p.getByText('Mint Ember')).toBeVisible()
  await expect(p.getByText('DEMO-RECOVERY')).toHaveCount(0)
})
test('sealing locks an item and removes state actions', async ({ page: p }) => {
  await login(p)
  await open(p, 'bit_forge')
  await link(p, 'desk_02.webp').click()
  const drawer = p.getByRole('dialog', { name: 'desk_02.webp' })
  await drawer.getByRole('button', { name: 'Seal' }).click()
  const decision = p.getByRole('dialog', { name: 'Seal', exact: true })
  await decision.getByLabel('Is this about bit_forge?').selectOption('MODERATE')
  await decision.getByLabel('Why?').fill('Documented original image')
  await decision.getByRole('button', { name: 'Seal' }).click()
  await expect(drawer).toContainText('Sealed, locked until')
  for (const gone of ['Link', 'Seal', 'Back to possible']) await expect(btn(drawer, gone)).toHaveCount(0)
  await p.reload()
  await expect(drawer).toContainText('Sealed, locked until')
})
test('page requests keep navigation available and conceal unavailable records', async ({ page: p }) => {
  await login(p)
  const routes = [
    ['/', 'home'],
    ['/actors', 'profiles'],
    ['/groups', 'profiles'],
    ['/actors/gone', 'profiles/gone'],
    ['/events', 'events'],
    ['/events/gone', 'events/gone'],
    ['/evidence', 'items'],
    // Somebody with versions waiting opens Reports on those, so the list of all is asked for by name.
    ['/reports?tab=all', 'reports'],
    ['/versions/gone', 'versions/gone'],
    ['/compare?a=gone&b=lost', 'compare'],
    ['/imports/gone', 'imports/gone'],
    ['/activity', 'ledger'],
    ['/users', 'users'],
    ['/settings', 'settings'],
    ['/search?q=missing', 'search'],
    ['/?item=gone', 'items/gone'],
  ]
  for (const [path, endpoint] of routes) {
    const match = (url: URL) => url.pathname === '/api/v1/' + endpoint
    await p.route(
      match,
      (route) =>
        route.fulfill({
          status: 404,
          json: { error: { code: 'not_found', message: 'That is gone, or not yours.', reasons: [] } },
        }),
      { times: 1 },
    )
    await p.goto(path)
    await expect(p.locator('header')).toBeVisible()
    await expect(p.getByText('That is gone, or not yours.', { exact: true }).first()).toBeVisible()
  }
})
