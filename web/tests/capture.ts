import { chromium, expect } from '@playwright/test'
import { find, login, btn } from './helpers'
import type * as T from '../contract/types'
import { preview } from 'vite'
const server = await preview({ preview: { port: 4184, strictPort: true } })
const browser = await chromium.launch()
try {
  const p = await browser.newPage({
    baseURL: 'http://localhost:4184',
    viewport: { width: 1440, height: 960 },
  })
  const errors: string[] = []
  p.on('pageerror', (e) => errors.push(e.message))
  p.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text())
  })
  // Names given after the command take those pictures alone.
  const wanted = process.argv.slice(2)
  async function capture(name: string, path: string, setup?: () => Promise<void>) {
    if (wanted.length && !wanted.some((w) => name.startsWith(w))) return
    await p.goto(path)
    await expect(p.locator('main')).toBeVisible()
    if (setup) await setup()
    await p.evaluate(() => document.fonts.ready)
    await p.waitForTimeout(100)
    for (const [width, theme] of [
      [1440, 'light'],
      [1440, 'dark'],
      [1100, 'light'],
      [390, 'light'],
    ] as const) {
      await p.setViewportSize({ width, height: width === 390 ? 844 : 960 })
      await p.evaluate((v) => {
        document.documentElement.dataset.theme = v
      }, theme)
      await p.mouse.move(1, 1)
      await p.screenshot({
        animations: 'disabled',
        path: 'shots/' + name + '-' + width + '-' + theme + '.png',
      })
      const overflow = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth)
      if (overflow) errors.push(name + ' ' + width + ' overflow ' + overflow)
    }
    await p.setViewportSize({ width: 1440, height: 960 })
    console.log(name, errors.splice(0))
  }
  await capture('sign-in', '/sign-in')
  await login(p)
  const actor = await find(p, 'bit_forge'),
    group = await find(p, 'North Loom'),
    other = await find(p, 'bit_lathe')
  const get = async (path: string) => (await p.request.get('/api/v1' + path)).json()
  const home: T.Home = await get('/home')
  const a: T.ProfilePage = await get('/profiles/' + actor.split('/').pop())
  const csrf = (await p.context().cookies()).find((c) => c.name === '__Host-c8-csrf')!.value
  const batch: T.ImportBatch = await (
    await p.request.post('/api/v1/profiles/' + group.split('/').pop() + '/imports', {
      headers: { 'X-CSRF-Token': csrf },
      data: { source: 'ROSTER', text: 'bit_forge,operator,loom.07@example.test\ntin_jay,affiliate' },
    })
  ).json()
  for (const name of [
    'home',
    'actors',
    'groups',
    'events',
    'evidence',
    'reports',
    'users',
    'activity',
    'settings',
  ])
    await capture(name, name === 'home' ? '/' : '/' + name)
  await capture('cards', '/actors', async () => {
    await btn(p, 'Cards').click()
  })
  await p.evaluate(() => localStorage.removeItem('INDIVIDUAL'))
  await capture('new-actor', '/actors?new=actor')
  await capture('new-group', '/groups?new=group')
  await capture('new-event', '/events?new=event')
  await capture('new-user', '/users', async () => {
    await btn(p, 'Add user').click()
  })
  await capture('search', '/search?q=loom')
  await capture('alerts', '/', async () => {
    await p.getByRole('button', { name: /Alerts/ }).click()
  })
  await capture('event', '/events/' + home.events[0].id)
  await capture('import', '/imports/' + batch.id)
  await capture('review', '/versions/' + home.reviews[0].id)
  await capture('compare', '/compare?a=' + actor.split('/').pop() + '&b=' + other.split('/').pop())
  await capture('group', group + '?tab=groups')
  await capture('branding', group + '?tab=branding')
  for (const tab of [
    'overview',
    'evidence',
    'timeline',
    'groups',
    'accounts',
    'writing',
    'behaviour',
    'ideology',
    'attribution',
    'reports',
    'history',
  ])
    await capture('profile-' + tab, actor + '?tab=' + tab)
  for (const tab of ['policy', 'health', 'declarations', 'calibration'])
    await capture('settings-' + tab, '/settings?tab=' + tab)
  for (const i of a.items.filter((i) => !i.parent_id))
    await capture('drawer-' + i.kind.toLowerCase(), actor + '?item=' + i.id)
  await capture('submit', actor, async () => {
    await btn(p, 'Submit').click()
  })
  await capture('grade', actor, async () => {
    await p.locator('.claim .between button').first().click()
  })
  await capture('tray', actor + '?tray=open')
  await capture('reports-queue', '/reports?tab=review')
  await capture('evidence-all', '/evidence?tab=all')
  await capture('events-timeline', '/events?tab=timeline')
  await capture('edit-user', '/users', async () => {
    await btn(p, 'Edit').first().click()
  })
  await capture('seal', actor, async () => {
    await btn(p, 'Seal').first().click()
  })
  await capture('complete', actor, async () => {
    await p.getByRole('button', { name: /To complete/ }).click()
  })
  const dialog = (name: string, label: string, path = actor) =>
    capture(name, path, async () => {
      await btn(p, label).first().click()
      await expect(p.getByRole('dialog')).toBeVisible()
    })
  await dialog('edit-profile', 'Edit profile')
  await dialog('add-evidence', '+ Add evidence')
  await dialog('add-identifier', 'Add', actor + '?tab=accounts')
  await dialog('import-dialog', 'Import', group + '?tab=groups')
  await dialog('add-tie', 'Add tie', group + '?tab=groups')
  await dialog('add-indicator', 'Add indicator', actor + '?tab=behaviour')
  await dialog('add-motivation', 'Add motivation', actor + '?tab=ideology')
  await dialog('rule-out', 'Rule out')
  await dialog('merge', 'Merge', '/compare?a=' + actor.split('/').pop() + '&b=' + other.split('/').pop())
  await dialog('filters', 'Filters', '/actors')
  await dialog('edit-event', 'Edit event', '/events/' + home.events[0].id)
  await capture('compare-choose', '/compare')
  await capture('withdraw', actor, async () => {
    await p.locator('.claim .between button').first().click()
    await btn(p, 'Withdraw').click()
  })
  await capture('purge', '/evidence?expiring=true', async () => {
    await p.getByLabel('Select all').check()
    await p.getByRole('button', { name: /^Delete/ }).click()
  })
  await capture('session-ended', actor, async () => {
    const kept = await p.context().cookies()
    await btn(p, 'Edit').first().click()
    await p.getByLabel('Summary').fill('Brokers access for North Loom.')
    await p.context().clearCookies()
    await btn(p, 'Save summary').click()
    await expect(p.getByRole('dialog', { name: 'Your session ended' })).toBeVisible()
    await p.context().addCookies(kept)
  })
  await capture('paste', '/actors?new=actor', async () => {
    await p.getByLabel('Name', { exact: true }).fill('bit_')
    await p.getByLabel('Identifiers', { exact: true }).fill('loom.07@example.test\n771234')
    await p.getByLabel('Aliases').focus()
    await expect(p.getByLabel('Type of 771234')).toBeVisible()
  })
  await capture('search-panel', '/', async () => {
    await p.getByRole('combobox', { name: 'Search' }).fill('bit_')
    await expect(p.getByRole('listbox')).toBeVisible()
  })
  await capture('empty', await find(p, 'empty_page'))
  await capture('failed-hash', await find(p, 'hash_check'))
  await capture('merged', await find(p, 'old_forge'))
  await capture('report-dialog', '/versions/' + home.reviews[0].id, async () => {
    await btn(p, 'Approve').click()
    await p.getByRole('dialog').getByRole('button', { name: 'Approve' }).click()
    await btn(p, 'Report').click()
  })
  await login(p, 'viewer')
  await capture('locked', actor + '?tab=behaviour')
  await capture('viewer', actor)
  await capture('signin-change', '/sign-in', async () => {
    await p.getByLabel('Email').fill('change@example.test')
    await p.getByLabel('Password').fill('DEMO ONLY')
    await p.getByLabel('Code', { exact: true }).fill('111111')
    await btn(p, 'Sign in').click()
    await expect(p.locator('h1')).toContainText('Choose')
  })
} finally {
  await browser.close()
  await server.close()
}
