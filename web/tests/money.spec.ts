import { AxeBuilder } from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'
import { btn, login, open } from './helpers'
import type * as T from '../contract/types'
// Invented, each from the hash of a made-up name: tests/wallets.py. The mock keeps what earlier tests left, so each has its own.
const tron = {
    one: 'TVBG4Wm4fi1vvitBwZi5PE6aEpngB2LBZu',
    two: 'TBYQhTSinFQJg3PaYiRUjqRjUCY6J1pBZ3',
    three: 'TNyyYZnL1bZVKeN5ktr6j1XUHgwZraqf9y',
    four: 'TRBgE5zXZiMRCmTgaiAxCeayThY3fkPNmV',
    five: 'TRyThFF4S3LqtYYsiGKVQscNSv7qq1nuzp',
    six: 'TJJdcAirr17udsQ5gVwpEyvdnei7TkZuSq',
    seven: 'TBVNte6fis81VhtrTozpG6jw6vLcgDajgf',
    eight: 'TJimM7FJoq7pD4Gkk4dMGmdHEJWeoZxf9S',
  },
  bitcoin = 'bc1qys00z3rrw2jhehrrgg564eeyt54s9qvr4tuu58',
  ether = '0xf7e9934b51bbaf62891ebdbe656becf65add6256',
  txid = 'fcfa78dec00b1b1c79023683a826627ae4367c342d9a687aa8f4bf6b00674a2c',
  another = '28f0c25001cc699b201e18f10a3938eec0ba1b8faf67253202420aafe91c6b16'
async function send(p: Page, path: string, data: unknown, method = 'POST') {
  const token = (await p.context().cookies()).find((c) => c.name === '__Host-c8-csrf')!.value
  const r = await p.request.fetch('/api/v1' + path, { method, headers: { 'X-CSRF-Token': token }, data })
  expect(r.ok()).toBe(true)
  return r.status() === 204 ? undefined : r.json()
}
async function fresh(p: Page, name: string, tab = 'accounts', identifiers: { type: string; value: string }[] = []) {
  await send(p, '/profiles', {
    kind: 'INDIVIDUAL',
    display_name: name,
    subject_basis: 'Invented for a test',
    classification: 'AMBER',
    aliases: [],
    identifiers,
    force: true,
  })
  const url = await open(p, name, tab)
  return { url, id: url.split('/').pop()! }
}
const page = async (p: Page, id: string): Promise<T.ProfilePage> =>
  (await p.request.get('/api/v1/profiles/' + id)).json()
const accessible = async (p: Page) =>
  expect((await new AxeBuilder({ page: p }).include('dialog[open]').analyze()).violations).toEqual([])

test('pasted identifiers keep their text, and an exchange address is not the actor’s own', async ({ page: p }) => {
  await login(p)
  const { id } = await fresh(p, 'paste_many')
  await btn(p, 'Paste identifiers').click()
  const box = p.getByRole('dialog', { name: 'Paste identifiers' })
  await box
    .getByLabel('Text')
    .fill(`Pay me at ${bitcoin}. My Example Exchange deposit address is ${tron.one}.\n${another}\n${'0x' + 'ab'.repeat(19)}`)
  const rows = box.getByRole('group', { name: 'Identifiers found' }).locator('> div')
  await expect(rows).toHaveCount(3)
  // What the words around it say is offered, and can be changed.
  await expect(rows.nth(1).getByLabel('Whose is it?')).toHaveValue('EXCHANGE')
  await expect(rows.nth(1).getByLabel('Name of the exchange')).toHaveValue('Example Exchange')
  await expect(rows.nth(0).getByLabel('Whose is it?')).toHaveValue('ACTOR')
  // 64 digits can be three things, so nothing is added before somebody says which.
  await rows.nth(2).getByLabel('What is this?').selectOption({ label: 'Transaction ID' })
  await expect(box.getByText('Check for a typing slip')).toContainText('0xabab')
  await box.getByLabel('Cluster').fill('October')
  await box.getByLabel('Is this about paste_many?').selectOption('HIGH')
  await box.getByLabel('Why?').fill('Their own post')
  await accessible(p)
  await btn(box, 'Add 3 identifiers').click()
  await expect(box).toHaveCount(0)
  const others = p.locator('.panel', { has: p.getByRole('heading', { name: 'Belonging to others' }) })
  await expect(others).toContainText('Belongs to Example Exchange, an exchange')
  await expect(others).toContainText('Cluster October')
  const a = await page(p, id)
  expect(a.accounts.find((x) => x.value === tron.one)).toMatchObject({ strong: false, held_by: 'EXCHANGE' })
  expect(a.items).toHaveLength(1)
  expect(a.items[0].state).toBe('LINKED')
  expect(new Set(a.accounts.map((x) => x.item_id))).toEqual(new Set([a.items[0].id]))
})
test('whose it is can be put right, and a set can be labelled, filtered and copied', async ({ page: p, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await login(p)
  await fresh(p, 'other_shop', 'accounts', [{ type: 'TRON_ADDR', value: tron.two }])
  const { id } = await fresh(p, 'put_right', 'accounts', [
    { type: 'TRON_ADDR', value: tron.two },
    { type: 'ETH_ADDR', value: ether },
  ])
  const strong = p.locator('.panel', { has: p.getByRole('heading', { name: 'Strong identifiers' }) })
  await expect(strong).toContainText('Also on')
  await btn(strong.locator('.line').first(), 'Edit').click()
  const edit = p.getByRole('dialog', { name: 'Edit identifier' })
  await edit.getByLabel('Whose is it?').selectOption({ label: "A mixer's" })
  await edit.getByLabel('Name of the mixer').fill('Quiet Pool')
  await accessible(p)
  await btn(edit, 'Save identifier').click()
  await expect(p.getByText('Belongs to Quiet Pool, a mixer')).toBeVisible()
  await expect(p.getByText('Also on')).toHaveCount(0)
  await btn(p, 'Label a set').click()
  const label = p.getByRole('dialog', { name: 'Label a set' })
  await label.getByLabel('Cluster').fill('Cash-out')
  await btn(label, 'Save label').click()
  await expect(label.getByRole('alert')).toContainText('Choose the identifiers')
  await label.getByRole('checkbox').last().check()
  await btn(label, 'Save label').click()
  await expect(label).toHaveCount(0)
  await p.getByLabel('Cluster').selectOption('Cash-out')
  await expect(p.locator('.identifier code')).toHaveCount(1)
  await btn(p, 'Copy all').click()
  await expect(p.getByText('Copied 1')).toBeVisible()
  expect((await page(p, id)).accounts.map((x) => x.cluster).sort()).toEqual(['', 'Cash-out'])
  expect(await p.evaluate(() => navigator.clipboard.readText())).toBe((await page(p, id)).accounts.find((x) => x.cluster)!.value)
  const [file] = await Promise.all([p.waitForEvent('download'), p.getByText('Export indicators (CSV)').click()])
  expect(file.suggestedFilename()).toBe('put_right-indicators.csv')
})
test('a pasted payment fills the form, and is on both pages, both timelines and the network', async ({ page: p }) => {
  await login(p)
  const other = await fresh(p, 'paid_to', 'money', [{ type: 'TRON_ADDR', value: tron.three }])
  const { id, url } = await fresh(p, 'paid_from', 'money', [{ type: 'TRON_ADDR', value: tron.four }])
  await expect(p.getByText('No payments')).toBeVisible()
  await btn(p, 'Record payment').click()
  const box = p.getByRole('dialog', { name: 'Record payment' })
  await box
    .getByLabel('Paste the payment')
    .fill(`On 2026-11-03 14:22 UTC he sent 1,200.50 USDT from ${tron.four} to ${tron.three}, tx ${txid}`)
  await expect(box.getByLabel('From', { exact: true })).toHaveValue(tron.four)
  await expect(box.getByLabel('To', { exact: true })).toHaveValue(tron.three)
  for (const [name, value] of [
    ['Amount', '1200.50'],
    ['Asset', 'USDT'],
    ['Chain', 'Tron'],
    ['Transaction ID', txid],
    ['Date', '2026-11-03'],
    ['Time (UTC)', '14:22:00'],
  ])
    await expect(box.getByLabel(name, { exact: true })).toHaveValue(value)
  await expect(box.getByRole('link', { name: /paid_from/ })).toBeVisible()
  await expect(box.getByLabel('Keep the pasted text as evidence')).toBeChecked()
  await accessible(p)
  await btn(box, 'Record payment').click()
  await expect(box).toHaveCount(0)
  // Kept, and not counted before somebody has judged what shows it.
  const row = p.locator('article.payment')
  await expect(row).toContainText('1,200.50 USDT')
  await expect(row).toContainText('3 Nov 2026, 14:22 UTC')
  await expect(row).toContainText('Does not count yet')
  const a = await page(p, id)
  await send(p, '/items/' + a.items[0].id + '/state', { state: 'LINKED', relevance: 'HIGH', reason: 'Their own words' })
  await p.reload()
  await expect(p.getByText('Paid 1,200.5 USDT')).toBeVisible()
  await expect(row).not.toContainText('Does not count yet')
  await p.goto(url + '?tab=timeline')
  await expect(p.getByText('Paid 1,200.50 USDT to paid_to')).toBeVisible()
  await p.goto(other.url + '?tab=timeline')
  await expect(p.getByText('Received 1,200.50 USDT from paid_from')).toBeVisible()
  await p.goto(other.url + '?tab=money')
  await expect(p.getByText('Received 1,200.5 USDT')).toBeVisible()
  await expect(row).toContainText('Recorded on')
  await expect(btn(row, 'Edit')).toHaveCount(0)
  await p.goto(other.url + '?tab=groups')
  await expect(p.locator('.graph text', { hasText: '1,200.50 USDT' })).toBeAttached()
  await p.getByText('Network table').click()
  await expect(p.getByRole('button', { name: /paid 1,200.50 USDT · 3 Nov 2026/ })).toBeVisible()
  // The same transaction again is pointed out before anything is saved, and refused.
  await p.goto(url + '?tab=money')
  await btn(p, 'Record payment').click()
  await box.getByLabel('Paste the payment').fill(txid)
  await expect(box.getByText('on record already')).toBeVisible()
})
test('an address nobody holds can be given to an exchange while the payment is recorded', async ({ page: p }) => {
  await login(p)
  const { id } = await fresh(p, 'cash_out', 'money', [{ type: 'TRON_ADDR', value: tron.five }])
  await btn(p, 'Record payment').click()
  const box = p.getByRole('dialog', { name: 'Record payment' })
  await box.getByLabel('From', { exact: true }).fill(tron.five)
  await box.getByLabel('To', { exact: true }).fill(tron.six)
  await box.getByLabel('Amount').fill('75')
  await expect(box.getByText('Tron address, not on any profile')).toBeVisible()
  await box.getByLabel('Whose is it?').selectOption({ label: "An exchange's" })
  await box.getByLabel('Name of the exchange').fill('Example Exchange')
  await box.getByLabel('Asset').fill('')
  await btn(box, 'Record payment').click()
  await expect(box.getByRole('alert')).toContainText('Say what was paid')
  await box.getByLabel('Asset').fill('USDT')
  await btn(box, 'Record payment').click()
  await expect(p.locator('article.payment')).toContainText('Example Exchange, an exchange')
  await expect(p.locator('article.payment')).toContainText('Nothing supports it yet')
  expect((await page(p, id)).accounts.find((x) => x.value === tron.six)).toMatchObject({ held_by: 'EXCHANGE', strong: false })
  await btn(p.locator('article.payment'), 'Edit').click()
  const edit = p.getByRole('dialog', { name: 'Edit payment' })
  await expect(edit.getByLabel('Amount')).toHaveValue('75')
  await edit.getByLabel('Note').fill('Half of the sale')
  await btn(edit, 'Save payment').click()
  await expect(p.getByText('Half of the sale')).toBeVisible()
  await btn(p.locator('article.payment'), 'Remove').click()
  await btn(p.getByRole('dialog', { name: 'Remove payment' }), 'Remove').click()
  await expect(p.getByText('No payments')).toBeVisible()
})
test('search offers a known kind of wallet that nobody holds to a profile there is', async ({ page: p }) => {
  await login(p)
  const { id } = await fresh(p, 'takes_wallet')
  const search = p.getByRole('combobox', { name: 'Search' }),
    address = '0x241ef1446372a57cdc634229aae7245d2b028183'
  await search.fill(address)
  const hits = p.getByRole('listbox', { name: 'Results' })
  await expect(hits.getByRole('option', { name: 'Create actor' })).toBeVisible()
  await hits.getByRole('option', { name: 'Add to an existing profile' }).click()
  const box = p.getByRole('dialog', { name: 'Add to an existing profile' })
  await expect(box).toContainText('Ethereum address')
  await box.getByLabel('Which profile?').last().selectOption({ label: 'takes_wallet' })
  await box.getByLabel('Whose is it?').selectOption({ label: "Another person's" })
  await box.getByLabel('Name or handle').fill('A cousin')
  await accessible(p)
  await btn(box, 'Add identifier').click()
  await expect(p).toHaveURL(new RegExp(id + '\\?tab=accounts'))
  await expect(p.getByText('Belongs to A cousin, another person')).toBeVisible()
  await search.fill(address)
  await expect(hits.getByRole('option', { name: /takes_wallet.*Says it belongs to A cousin/ })).toBeVisible()
  await expect(hits.getByRole('option', { name: 'Create actor' })).toHaveCount(0)
})
test('another wallet is added with its chain, and techniques go on a capability claim', async ({ page: p }) => {
  await login(p)
  const { id } = await fresh(p, 'odd_chain')
  await btn(p, 'Add').first().click()
  const add = p.getByRole('dialog', { name: 'Add identifier' })
  await expect(add.getByLabel('Chain')).toHaveCount(0)
  await add.getByLabel('Type').selectOption({ label: 'Other wallet' })
  await add.getByLabel('Chain').fill('Cardano')
  await add.getByLabel('Value').fill('addr1inventedinventedinvented')
  await btn(add, 'Add identifier').click()
  await expect(add).toHaveCount(0)
  expect((await page(p, id)).accounts[0].value).toBe('Cardano:addr1inventedinventedinvented')
  await p.goto(p.url().replace('accounts', 'overview'))
  const claim = p.locator('.panel', { has: p.getByRole('heading', { name: 'Add claim' }) })
  await claim.getByLabel('Label').fill('Initial access')
  await claim.getByLabel('Value').fill('Sends invoices with a loader')
  await expect(claim.getByLabel(/techniques/)).toHaveCount(0)
  await claim.getByLabel('Section').selectOption('CAPABILITY')
  await claim.getByLabel(/techniques/).fill('phishing')
  await btn(claim, 'Add claim').click()
  await expect(p.locator('article.claim')).toHaveCount(0)
  await claim.getByLabel(/techniques/).fill('t1566.001, T1204')
  await btn(claim, 'Add claim').click()
  await expect(p.locator('article.claim').getByText('T1566.001')).toBeVisible()
})
test('a post pasted into New actor does not make an exchange’s address the actor’s own', async ({ page: p }) => {
  await login(p)
  await p.goto('/actors?new=actor')
  const box = p.getByRole('dialog', { name: 'New actor' }),
    address = 'TLDZmC4hbCdEykhhnrCbRrUetsnurbs98y'
  await box.getByLabel('Name', { exact: true }).fill('fresh_moth')
  await box.getByLabel('Why is this a subject?').fill('Invented for a test')
  await box.getByLabel('Identifiers').fill(`My Example Exchange deposit address ${address}\n${another}`)
  await box.getByLabel('Name', { exact: true }).click()
  await expect(box.getByLabel(/^Whose is TLDZ/)).toHaveValue('EXCHANGE')
  await expect(box.getByLabel('Name of the exchange')).toHaveValue('Example Exchange')
  // 64 digits can be a key, a file or a transaction, so they are asked about.
  await box.getByLabel('Type of ' + another).selectOption('none')
  await btn(box, 'Create actor').click()
  await expect(p).toHaveURL(/actors\/[0-9a-f-]{36}/)
  const a = await page(p, p.url().split('/').pop()!)
  expect(a.accounts).toHaveLength(1)
  expect(a.accounts[0]).toMatchObject({ held_by: 'EXCHANGE', holder: 'Example Exchange', strong: false })
})
test('money fits a narrow screen', async ({ page: p }) => {
  await login(p)
  await fresh(p, 'narrow_to', 'money', [{ type: 'TRON_ADDR', value: tron.seven }])
  const { id } = await fresh(p, 'narrow_from', 'money', [{ type: 'TRON_ADDR', value: tron.eight }])
  await send(p, '/profiles/' + id + '/payments', {
    sender: { value: tron.eight },
    receiver: { value: tron.seven },
    amount: '123456789.123456789',
    asset: 'USDT',
    chain: 'Tron',
    paid_at: '2026-11-03T14:22:00Z',
    note: 'A very long note '.repeat(20),
  })
  await p.setViewportSize({ width: 390, height: 844 })
  await p.reload()
  await expect(p.locator('article.payment')).toBeVisible()
  expect(await p.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0)
  await btn(p, 'Record payment').click()
  expect(await p.locator('dialog[open]').evaluate((d) => d.scrollWidth - d.clientWidth)).toBe(0)
})
