import { AxeBuilder } from '@axe-core/playwright'
import { expect, test, type Locator, type Page } from '@playwright/test'
import { btn, link, login, open } from './helpers'
import type * as T from '../contract/types'
// What makes a day's work shorter: a pasted post that stays, many things judged at once, a crew list from anywhere, and help.
const made = (p: Page) => p.getByRole('dialog', { name: 'New actor' })
async function send<X = { id: string }>(p: Page, path: string, data: unknown, method = 'post'): Promise<X> {
  const token = (await p.context().cookies()).find((c) => c.name === '__Host-c8-csrf')!.value,
    r = await p.request.fetch('/api/v1' + path, { method, headers: { 'X-CSRF-Token': token }, data })
  expect(r.ok()).toBe(true)
  return r.json()
}
const get = async <X>(p: Page, path: string): Promise<X> => (await p.request.get('/api/v1' + path)).json()
async function fresh(p: Page, name: string, tab = 'overview') {
  const { id } = await send(p, '/profiles', {
    kind: 'INDIVIDUAL',
    display_name: name,
    subject_basis: 'Invented for a test',
    classification: 'AMBER',
    aliases: [],
    identifiers: [],
  })
  await open(p, name, tab)
  return id
}
const page = (p: Page, id: string) => get<T.ProfilePage>(p, '/profiles/' + id)
const pasteInto = (p: Page, label: string, text: string) =>
  p.getByLabel(label, { exact: true }).evaluate((el, text) => {
    const d = new DataTransfer()
    d.setData('text', text)
    if (
      el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: d, bubbles: true, cancelable: true }))
    ) {
      ;(el as HTMLTextAreaElement).focus()
      document.execCommand('insertText', false, text)
    }
  }, text)
const post = [
  'Hello all, back after a long break.',
  'Selling seats on three panels, ask for a price.',
  'vole.19@example.test',
  '---',
  'Contact:',
  'umber__lark',
].join('\n')

test('a pasted post stays as evidence, and its sentences are not asked about', async ({ page: p }) => {
  await login(p)
  await p.goto('/actors?new=actor')
  await p.getByLabel('Name', { exact: true }).fill('pasted_post')
  await p.getByLabel(/Why is this a subject/).fill('Sells seats on panels')
  await pasteInto(p, 'Identifiers', post)
  // Read as it is pasted, without leaving the box.
  await expect(made(p).getByRole('list', { name: 'Identifiers in it' })).toContainText('vole.19@example.test')
  await expect(made(p).getByText('1 line to sort out')).toBeVisible()
  await expect(made(p).getByText('4 lines left out')).toBeVisible()
  await expect(made(p).getByLabel('Keep this text as evidence')).toBeChecked()
  await made(p).getByLabel('Where it was found').fill('https://board.example.test/thread/7')
  await made(p).getByLabel('Written by this actor').check()
  // The refusal is in view without scrolling, and names the line.
  await btn(p, 'Create actor').click()
  const refusal = made(p).getByRole('alert')
  await expect(refusal).toContainText('umber__lark')
  await expect(refusal).toBeInViewport()
  await btn(p, 'Leave all out').click()
  await expect(made(p).getByLabel('Type of umber__lark')).toHaveValue('none')
  await btn(p, 'Create actor').click()
  await expect(p.locator('h1')).toHaveText('pasted_post')
  const { items, accounts } = await page(p, p.url().split('/').pop()!)
  expect(items.map((i) => [i.kind, i.state, i.source_url])).toEqual([
    ['TEXT', 'POSSIBLE', 'https://board.example.test/thread/7'],
  ])
  expect(accounts.map((a) => [a.value, a.item_id])).toEqual([['vole.19@example.test', items[0].id]])
  await expect(link(p.locator('.tray'), 'Hello all, back after a long break.')).toBeVisible()
})
test('a typed handle is no evidence, and somebody else in a post can be left out', async ({ page: p }) => {
  await login(p)
  await p.goto('/actors?new=actor')
  await p.getByLabel('Name', { exact: true }).fill('typed_handle')
  await p.getByLabel(/Why is this a subject/).fill('Named by two sources')
  await p.getByLabel('Identifiers').fill('@typed__handle')
  await expect(made(p).getByLabel('Keep this text as evidence')).toHaveCount(0)
  await p.getByLabel('Identifiers').fill('Ask @typed__handle\nor the escrow judge.4@example.test\nlarch__ten')
  await p.getByLabel('Aliases').focus()
  await made(p).getByLabel('Take judge.4@example.test').uncheck()
  // A word of their own gets a kind, and one sentence can be given one too.
  await made(p).getByLabel('Type of larch__ten').selectOption('TELEGRAM_USER')
  await made(p).getByLabel('Keep this text as evidence').uncheck()
  await btn(p, 'Create actor').click()
  await expect(p.locator('h1')).toHaveText('typed_handle')
  const { items, accounts } = await page(p, p.url().split('/').pop()!)
  expect(items).toEqual([])
  expect(accounts.map((a) => a.value).sort()).toEqual(['@typed__handle', 'larch__ten'])
})
test('a crew list on an actor takes a group name, and a line that does not read is put right', async ({
  page: p,
}) => {
  await login(p)
  const id = await fresh(p, 'quartz__seller', 'groups')
  await btn(p, 'Import').click()
  const ask = p.getByRole('dialog', { name: 'Import group map' })
  // Every source shows what it looks like.
  for (const [source, sample] of [
    ['CONTACT_BLOCK', 'Escrow:'],
    ['STIX', 'threat-actor'],
    ['ROSTER', 'name,role'],
    ['STAFF_LIST', 'quartz__vole - money, cash-out'],
  ]) {
    await ask.getByLabel('Source').selectOption(source)
    await expect(ask.locator('.sample')).toContainText(sample)
  }
  await p.reload()
  await btn(p, 'Import').click()
  // And what it is, is seen from the text.
  await ask.locator('textarea[name=text]').fill('{"type": "bundle", "objects": []}')
  await expect(ask.getByLabel('Source')).toHaveValue('STIX')
  await ask.locator('textarea[name=text]').fill('name,role\number__lark,owner')
  await expect(ask.getByLabel('Source')).toHaveValue('ROSTER')
  await ask
    .locator('textarea[name=text]')
    .fill('quartz__seller - money, cash-out\number__lark - owner\nask larch__ten about the drops')
  await expect(ask.getByLabel('Source')).toHaveValue('STAFF_LIST')
  await btn(ask, 'Review import').click()
  await expect(ask).toBeVisible()
  await ask.getByLabel('Group name').fill('Tin Kestrel')
  await btn(ask, 'Review import').click()
  await expect(p.locator('h1')).toHaveText('Import review')
  await expect(p.getByLabel('Decision for Tin Kestrel')).toHaveValue('NEW')
  await expect(p.locator('main')).toContainText('money, cash-out')
  const left = p.locator('.panel', { hasText: '1 line was not read' })
  await expect(left).toContainText('ask larch__ten about the drops')
  await expect(left.getByLabel('Name')).toHaveValue('larch__ten')
  // What was decided already stays while the line is put right.
  await p.getByLabel('Decision for umber__lark').selectOption('NEW')
  await left.getByLabel('Role').fill('drops')
  await btn(left, 'Add').click()
  await expect(left).toHaveCount(0)
  await expect(p.getByLabel('Decision for larch__ten')).toHaveValue('NAME_ONLY')
  await expect(p.getByLabel('Decision for umber__lark')).toHaveValue('NEW')
  // A button that cannot be pressed yet says why.
  await expect(btn(p, 'Apply')).toBeDisabled()
  await expect(btn(p, 'Apply')).toHaveAccessibleDescription(/^Accept or ignore the (tie|\d+ ties) still marked Decide\.$/)
  await btn(p, 'Accept all ties').click()
  await expect(p.locator('#apply-waits')).toHaveCount(0)
  const create = p.getByRole('button', { name: /^Create 2 profiles, match \d, add 3 ties/ })
  // The list itself can be judged here, with the two answers every piece of evidence needs.
  await p.getByLabel('Linked', { exact: true }).check()
  await create.click()
  await expect(p.getByRole('alert')).toContainText('how sure you are')
  await p.getByLabel('How sure are you?').selectOption('MODERATE')
  await p.getByLabel('Why?').fill('Posted by the crew itself')
  const judged = p.waitForRequest('**/state')
  await create.click()
  expect((await judged).postDataJSON()).toEqual({
    state: 'LINKED',
    relevance: 'MODERATE',
    reason: 'Posted by the crew itself',
  })
  await expect(p).toHaveURL(new RegExp(id + '\\?tab=groups'))
})
test('ticked possibles are linked with one reason, by mouse and by keyboard', async ({ page: p }) => {
  await login(p)
  const id = await fresh(p, 'many_at_once')
  for (const n of [1, 2, 3, 4, 5]) await send(p, `/profiles/${id}/items/text`, { body: 'Thread ' + n })
  await p.reload()
  await link(p.locator('.tray'), 'Judge together').click()
  await expect(p).toHaveURL(new RegExp('/evidence\\?profile_id=' + id))
  await expect(p.locator('.queue')).toHaveCount(5)
  await p.getByLabel('Select all').check()
  await p.getByLabel('Select Thread 5').uncheck()
  await p.getByLabel('Select Thread 4').uncheck()
  let asked = 0
  // One of them is refused. The others are not held up by it.
  await p.route('**/api/v1/items/*/state', async (route) =>
    ++asked === 2
      ? route.fulfill({
          status: 409,
          json: { error: { code: 'conflict', message: 'Somebody else judged it.', reasons: [] } },
        })
      : route.continue(),
  )
  await btn(p, 'Link 3...').click()
  const ask = p.getByRole('dialog')
  await expect(ask).toContainText('Are these about many_at_once?')
  await expect(ask.getByLabel('Ticked').getByRole('listitem')).toHaveCount(3)
  // Nothing is chosen for the person.
  await expect(ask.getByLabel('Are these about many_at_once?')).toHaveValue('')
  await ask.getByLabel('Are these about many_at_once?').selectOption('MODERATE')
  await ask.getByLabel('Why?').fill('Started by this account')
  await btn(ask, 'Link 3 items').click()
  await expect(ask.getByRole('alert')).toContainText('1 of 3 stayed as they were')
  await expect(ask.getByRole('alert')).toContainText('Thread 2: Somebody else judged it.')
  await p.keyboard.press('Escape')
  await expect(p.locator('.queue')).toHaveCount(3)
  await expect(p.getByLabel('Select Thread 2')).toBeChecked()
  // The same by keyboard alone: tick, move, tick, rule out.
  await p.getByLabel('Select Thread 2').uncheck()
  await p.locator('h1').click()
  await p.keyboard.press('j')
  await p.keyboard.press('x')
  await p.keyboard.press('j')
  await p.keyboard.press('x')
  await p.keyboard.press('r')
  await expect(p.getByRole('dialog', { name: 'Rule out 2 items' })).toBeVisible()
  await p.keyboard.type('Another account of that name')
  await p.keyboard.press('Enter')
  await expect(p.getByRole('dialog')).toHaveCount(0)
  const { items } = await page(p, id)
  expect(Object.fromEntries(items.map((i) => [i.title, [i.state, i.relevance_reason]]))).toEqual({
    'Thread 1': ['LINKED', 'Started by this account'],
    'Thread 2': ['POSSIBLE', ''],
    'Thread 3': ['LINKED', 'Started by this account'],
    'Thread 4': ['RULED_OUT', 'Another account of that name'],
    'Thread 5': ['RULED_OUT', 'Another account of that name'],
  })
})
test('sealing stays one at a time, whatever is ticked', async ({ page: p }) => {
  await login(p)
  const id = await fresh(p, 'one_seal')
  for (const n of [1, 2]) await send(p, `/profiles/${id}/items/text`, { body: 'Paper ' + n })
  await p.goto('/evidence?profile_id=' + id)
  await p.getByLabel('Select all').check()
  await expect(p.getByRole('button', { name: /^Seal \d/ })).toHaveCount(0)
  await p.keyboard.press('s')
  await expect(p.getByRole('dialog', { name: 'Seal', exact: true })).toContainText('Paper 1')
  await expect(p.getByRole('dialog')).not.toContainText('Paper 2')
  await p.keyboard.press('Escape')
  // Linked already, it has a reason, and sealing it starts from that one.
  const item = (await page(p, id)).items[0]
  await send(p, `/items/${item.id}/state`, { state: 'LINKED', relevance: 'HIGH', reason: 'Same key' })
  await p.goto('/evidence?tab=all&item=' + item.id)
  await btn(p.locator('dialog.drawer'), 'Seal').click()
  await expect(p.getByLabel('Why?')).toHaveValue('Same key')
})
test('many addresses go in through one box', async ({ page: p }) => {
  await login(p)
  const id = await fresh(p, 'many_links')
  await btn(p, 'Add evidence').click()
  const intake = p.getByRole('dialog', { name: 'Add evidence' })
  await btn(intake, 'Link').click()
  const box = intake.getByLabel('Addresses, one per line')
  await box.fill('hxxps://board[.]example[.]test/1\nhttps://board.example.test/2\nboard, page 3')
  await expect(box).toHaveValue('https://board.example.test/1\nhttps://board.example.test/2\nboard, page 3')
  await btn(p, 'Add 5 possibles').click()
  expect(await box.evaluate((el: HTMLTextAreaElement) => el.validationMessage)).toContain('board')
  expect((await page(p, id)).items).toEqual([])
  await box.fill('https://board.example.test/1\nhttps://board.example.test/2\n\nhttps://board.example.test/1')
  await intake.getByLabel('Note for each of them').fill('From the index page')
  await btn(p, 'Add 2 possibles').click()
  await expect(intake).toHaveCount(0)
  expect((await page(p, id)).items.map((i) => [i.kind, i.source_url]).sort()).toEqual([
    ['LINK', 'https://board.example.test/1'],
    ['LINK', 'https://board.example.test/2'],
  ])
})
test('the first steps lead to each place in turn, tick themselves off and can be put away', async ({
  page: p,
}) => {
  await login(p, 'first')
  const list = p.locator('.panel', { hasText: 'First steps' }),
    next = list.locator('[aria-current=step]')
  await expect(list.getByRole('listitem').first()).toContainText('Make the three declarations')
  // A health check is named here for what is to be done, and says how.
  await expect(list.getByRole('listitem').filter({ hasText: 'Turn on automatic backups' })).toContainText(
    './install.sh --configure',
  )
  await expect(list).not.toContainText('Last backup')
  await link(list, 'Add a second administrator or a reviewer').click()
  await expect(btn(p, 'Add user')).toBeFocused()
  await p.goto('/')
  await link(list, 'Make the three declarations').click()
  await expect(p.getByLabel('Prohibited content policy')).toBeFocused()
  for (const [name, text] of [
    ['prohibited content policy', 'Nothing that shows abuse. Report it to the lead.'],
    ['responsible person', 'The head of the desk'],
    ['lawful basis', 'Defence of our own customers'],
  ]) {
    await p.getByLabel(new RegExp(name, 'i')).fill(text)
    await btn(p, 'Declare ' + name).click()
    const code = p.getByLabel('Six-digit code')
    await expect(code.or(p.getByText(text, { exact: true }).locator('visible=true'))).toBeVisible()
    if (await code.count()) {
      await code.fill('111111')
      await btn(p, 'Confirm').click()
    }
    await expect(p.locator('p.pre', { hasText: text })).toBeVisible()
  }
  await p.goto('/')
  await expect(list.locator('.done').first()).toContainText('Make the three declarations')
  await link(list, 'Make a profile of the first actor').click()
  await expect(made(p)).toBeVisible()
  await p.getByLabel('Name', { exact: true }).fill('first_ever')
  await p.getByLabel(/Why is this a subject/).fill('The first one on this desk')
  await btn(p, 'Create actor').click()
  await expect(p.locator('h1')).toHaveText('first_ever')
  await p.goto('/')
  await link(list, 'Write a claim, rest it on that evidence and grade it').click()
  await expect(p.locator('h1')).toHaveText('first_ever')
  await expect(p.getByLabel('Label', { exact: true })).toBeFocused()
  await p.goto('/')
  await link(list, 'Submit a version and make the first report').click()
  await expect(p.locator('[data-step=submit]')).toBeFocused()
  await p.goto('/')
  await expect(next).not.toHaveCount(0)
  await btn(list, 'Put away').click()
  await expect(list).toHaveCount(0)
  await p.reload()
  await expect(p.locator('.home')).toBeVisible()
  await expect(list).toHaveCount(0)
  await p.goto('/help')
  await btn(p, 'Show the first steps on Home').click()
  await link(p, 'Home').click()
  await expect(list).toBeVisible()
})
// A claim that names somebody, graded by its author, in a version that waits for a reviewer.
async function naming(p: Page, name: string) {
  const id = await fresh(p, name),
    item = await send(p, `/profiles/${id}/items/text`, { body: 'Registry extract' }),
    claim = await send(p, `/profiles/${id}/claims`, {
      section: 'IDENTITY',
      label: 'Real name',
      value: 'A person invented for this test',
    })
  await send(p, `/items/${item.id}/seal`, { relevance: 'HIGH', reason: 'Issued by the registry' })
  await send(p, `/claims/${claim.id}/items/${item.id}`, { role: 'SUPPORTS' }, 'put')
  await send(p, `/claims/${claim.id}/grade`, {
    confidence: 'LOW',
    reliability: 'B',
    credibility: '2',
    basis: 'LEGAL_PROCESS',
    rationale: 'One extract',
  })
  await send(p, `/profiles/${id}/accounts`, { type: 'EMAIL', value: name + '@example.test' })
  const token = (await p.context().cookies()).find((c) => c.name === '__Host-c8-csrf')!.value
  await p.request.post(`/api/v1/profiles/${id}/accounts/reviewed`, { headers: { 'X-CSRF-Token': token } })
  return id
}
test('one reason serves what was not assessed, and the reviewer sees what approval leaves open', async ({
  page: p,
  browser,
}) => {
  await login(p)
  await naming(p, 'named_subject')
  await p.reload()
  await btn(p, 'Submit').click()
  const ask = p.getByRole('dialog', { name: 'Submit' })
  await ask.getByLabel('Include the identity section').check()
  const why = ask.getByLabel('Submit without this, because...')
  await expect(why).toHaveCount(4)
  await why.first().fill('Not in scope for the first version')
  await btn(ask, 'Same reason for the others').click()
  for (const one of await why.all()) await expect(one).toHaveValue('Not in scope for the first version')
  await btn(ask, 'Submit for review').click()
  await expect(p.locator('h1')).toHaveText('Version 1')
  // What was signed past stands under Overrides and not among the open requirements as well. That somebody else has to
  // approve it is what this page is for, so that is not listed as missing either.
  await expect(p.locator('.panel', { hasText: 'Requirements' }).locator('.gatesdone')).toBeVisible()
  await expect(p.locator('.panel', { hasText: 'Requirements' }).locator('.gate')).toHaveCount(0)
  const open = p.locator('.panel', { hasText: 'Not covered by approval' })
  await expect(open).toContainText('A claim is reviewed by somebody who did not grade it.')
  const r = await browser.newPage()
  await login(r, 'reviewer')
  await r.goto(p.url())
  const theirs = r.locator('.panel', { hasText: 'Not covered by approval' })
  await expect(theirs).toContainText('Real name')
  await btn(r, 'Approve').click()
  await expect(r.getByRole('dialog')).toContainText('Printed as not reviewed by a second person: Real name.')
  await r.keyboard.press('Escape')
  await btn(theirs, 'Mark as reviewed Real name').click()
  await expect(theirs).toHaveCount(0)
  await btn(r, 'Approve').click()
  await expect(r.getByRole('dialog')).not.toContainText('Printed as')
  await btn(r.getByRole('dialog'), 'Approve').click()
  // Several reports in one go, and one that fails stops nothing.
  await btn(r, 'Report').click()
  const which = r.getByRole('dialog', { name: 'Report' })
  await expect(which.getByLabel('Actor profile')).toBeChecked()
  await which.getByLabel('One-page summary').check()
  await which.getByLabel(/STIX/).check()
  await r.route('**/reports', (route) =>
    route.request().postData()?.includes('STIX')
      ? route.fulfill({
          status: 409,
          json: {
            error: {
              code: 'conflict',
              message: 'This version cannot be exported as STIX.',
              reasons: ['Its label is too strict.'],
            },
          },
        })
      : route.fallback(),
  )
  await btn(which, 'Create 3 reports').click()
  await expect(which.getByRole('alert')).toContainText('1 of 3 could not be made')
  await expect(which.getByRole('alert')).toContainText('Its label is too strict.')
  await expect(which.getByLabel('One-page summary')).not.toBeChecked()
  await r.close()
})
test('a claim that names somebody can be reviewed where it stands', async ({ page: p, browser }) => {
  await login(p)
  const id = await naming(p, 'reviewed_here')
  const r = await browser.newPage()
  await login(r, 'reviewer')
  await r.goto('/actors/' + id + '?tab=attribution')
  await btn(r, 'Mark as reviewed').click()
  await expect(btn(r, 'Mark as reviewed')).toHaveCount(0)
  await r.close()
  await p.goto('/actors/' + id + '?tab=attribution')
  await p.locator('.claim .between button').first().click()
  await expect(p.getByRole('dialog')).toContainText('Reviewed by Nell Vale')
})
test('an actor profile goes to a reviewer when somebody asks, and the next one starts from that', async ({
  page: p,
}) => {
  await login(p, 'first')
  await naming(p, 'four_eyes')
  await p.reload()
  await btn(p, 'Submit').click()
  const ask = p.getByRole('dialog', { name: 'Submit' })
  await expect(btn(ask, 'Submit version')).toBeVisible()
  await ask.getByLabel('Ask for a second reviewer').check()
  for (const one of await ask.getByLabel('Submit without this, because...').all())
    await one.fill('Not in scope for the first version')
  const sent = p.waitForRequest('**/versions')
  await btn(ask, 'Submit for review').click()
  expect((await sent).postDataJSON()).toMatchObject({ purpose: 'ACTOR', request_review: true })
  await expect(p.locator('h1')).toHaveText('Version 1')
  await expect(p.locator('.heading')).toContainText('In review')
  await p.goBack()
  await btn(p, 'Submit').click()
  await expect(ask.getByLabel('Ask for a second reviewer')).toBeChecked()
})
test('help is one key away, except where a question mark is being typed', async ({ page: p }) => {
  await login(p)
  // On an installation in use there is no list.
  await expect(p.getByText('First steps')).toHaveCount(0)
  await p.goto('/evidence')
  await expect(p.locator('.queue').first()).toBeVisible()
  await p.getByRole('combobox', { name: 'Search' }).pressSequentially('who?')
  await expect(p).toHaveURL(/\/evidence$/)
  await p.keyboard.press('Escape')
  await p.locator('h1').click()
  await p.keyboard.press('r')
  await expect(p.getByRole('dialog')).toBeVisible()
  await p.getByRole('dialog').getByRole('button', { name: 'Close' }).focus()
  await p.keyboard.press('?')
  await expect(p).toHaveURL(/\/evidence$/)
  await p.keyboard.press('Escape')
  await expect(p.getByRole('dialog')).toHaveCount(0)
  await p.keyboard.press('?')
  await expect(p.locator('h1')).toHaveText('Help')
  for (const word of [
    'Possible',
    'Sealed',
    'Ceiling',
    'Second reviewer',
    'TLP:AMBER+STRICT',
    'Completely reliable',
  ])
    await expect(p.locator('main')).toContainText(word)
  await expect(p.locator('.shortcuts')).toContainText('Rule it out, or all that are ticked')
  await p.getByRole('button', { name: /^User menu/ }).click()
  await link(p, 'Help and shortcuts').click()
  await expect(p.locator('h1')).toHaveText('Help')
})
test('a declaration is changed with its words in view, and never replaced unseen', async ({ page: p }) => {
  await login(p)
  await p.goto('/settings?tab=declarations')
  const panel = p.locator('main .panel', { hasText: 'Lawful basis' })
  await expect(p.getByRole('button', { name: /^Declare/ })).toHaveCount(0)
  await btn(panel, 'Change Lawful basis').click()
  const ask = p.getByRole('dialog', { name: 'Lawful basis' })
  await expect(ask).toContainText(/This takes the place of what .+ declared on/)
  await expect(ask.getByLabel('Declaration')).not.toHaveValue('')
  // Somebody else was faster.
  const at = (await get<T.Settings>(p, '/settings')).declarations.find((d) => d.key === 'LAWFUL_BASIS')!.at
  await send(p, '/settings/declarations', { key: 'LAWFUL_BASIS', value: 'Theirs', replaces: at })
  await ask.getByLabel('Declaration').fill('Mine')
  await btn(ask, 'Replace declaration').click()
  await expect(ask.getByRole('alert')).toContainText('on record already')
  await p.keyboard.press('Escape')
  await p.reload()
  await expect(panel).toContainText('Theirs')
  await btn(panel, 'Change Lawful basis').click()
  await ask.getByLabel('Declaration').fill('Demo declaration')
  await btn(ask, 'Replace declaration').click()
  await expect(ask).toHaveCount(0)
  await expect(panel).toContainText('Demo declaration')
})
test('a report starts as a court bundle or a SOC handover', async ({ page: p }) => {
  await login(p)
  await open(p, 'ridge_ferry', 'reports')
  await p.getByRole('link', { name: 'Custom report' }).click()
  const outline = p.getByRole('region', { name: 'Outline' }),
    options = await get<T.ReportOptions>(p, '/versions/' + p.url().split('/').at(-2) + '/report-options'),
    cited = options.appendices.filter((a) => a.cited && (a.chat?.messages ?? 0) <= 500)
  await btn(p, 'Court bundle').click()
  await expect(p.getByLabel('Custody log')).toBeChecked()
  await expect(p.getByLabel('Reasoning behind each grade')).toBeChecked()
  // A court follows the money. A SOC has the wallets among the identifiers, and is not handed who paid whom.
  const payments = p.getByRole('group', { name: 'Standard' }).getByLabel(/^Payments/)
  await expect(payments).toBeChecked()
  // A restricted section is never brought in without somebody saying why.
  for (const box of ['Behaviour', 'Ideology and motivation', 'Real identity']) {
    const one = p.getByLabel(box, { exact: true })
    if (await one.count()) await expect(one).not.toBeChecked()
  }
  await expect(outline).toContainText(cited.length + (cited.length === 1 ? ' appendix' : ' appendices'))
  await btn(p, 'SOC handover').click()
  await expect(p.getByLabel('Custody log')).not.toBeChecked()
  await expect(payments).not.toBeChecked()
  await expect(p.getByRole('group', { name: 'Standard' }).getByLabel(/identifiers/i)).toBeChecked()
  await expect(outline).toContainText('0 appendices')
})
test('a claim rests on evidence from the moment it is written', async ({ page: p }) => {
  await login(p)
  const id = await fresh(p, 'rests_at_once')
  await expect(p.getByLabel('Rests on')).toHaveCount(0)
  const item = await send(p, `/profiles/${id}/items/text`, { body: 'The offer itself' })
  await send(p, `/items/${item.id}/state`, { state: 'LINKED', relevance: 'HIGH', reason: 'Their own words' })
  await p.reload()
  await p.getByLabel('Label', { exact: true }).fill('Role')
  await p.getByLabel('Value', { exact: true }).fill('Sells seats')
  await p.getByLabel('Rests on').selectOption({ label: 'The offer itself' })
  await btn(p, 'Add claim').click()
  await expect(p.locator('.claim .rests')).toContainText('The offer itself')
  await expect(btn(p.locator('.claim'), 'Grade')).toBeVisible()
})
test('the grade of a source is a click away the next time, and how sure somebody is never is', async ({
  page: p,
}) => {
  await login(p)
  const id = await fresh(p, 'same_source')
  const item = await send(p, `/profiles/${id}/items/text`, { body: 'Their own advertisement' })
  await send(p, `/items/${item.id}/state`, { state: 'LINKED', relevance: 'HIGH', reason: 'Their own words' })
  for (const label of ['Role', 'Price'])
    await send(p, `/profiles/${id}/claims`, {
      section: 'OVERVIEW',
      label,
      value: 'Sells seats',
      item_ids: [item.id],
    })
  await p.reload()
  const claim = (label: string) => p.locator('.claim', { hasText: label }),
    ask = p.getByRole('dialog')
  await btn(claim('Role'), 'Grade').click()
  await expect(ask.getByRole('group', { name: 'Sources graded before' })).toHaveCount(0)
  await ask.getByLabel('Is this true?').selectOption('LOW')
  await ask.getByLabel('Reliability of the source').selectOption('C')
  await ask.getByLabel('Credibility of the information').selectOption('3')
  await ask.getByLabel('Basis').selectOption('SELF_CLAIM')
  await ask.getByLabel('Reason', { exact: true }).fill('They say so themselves')
  await btn(ask, 'Save grade').click()
  await expect(ask).toHaveCount(0)
  await btn(claim('Price'), 'Grade').click()
  await ask.getByRole('group', { name: 'Sources graded before' }).getByRole('button').click()
  await expect(ask.getByLabel('Reliability of the source')).toHaveValue('C')
  await expect(ask.getByLabel('Basis')).toHaveValue('SELF_CLAIM')
  await expect(ask.getByLabel('Is this true?')).toHaveValue('')
  await btn(ask, 'They say so themselves').click()
  await ask.getByLabel('Is this true?').selectOption('LOW')
  await btn(ask, 'Save grade').click()
  await expect(ask).toHaveCount(0)
  const { claims } = await page(p, id)
  expect(claims.map((c) => [c.confidence, c.reliability, c.credibility, c.basis, c.rationale])).toEqual(
    Array(2).fill(['LOW', 'C', '3', 'SELF_CLAIM', 'They say so themselves']),
  )
})
test('a tie that still has to be graded is graded where the bar leads, or on the tie itself', async ({
  page: p,
}) => {
  await login(p)
  const id = await fresh(p, 'tie_to_grade'),
    item = await send(p, `/profiles/${id}/items/text`, { body: 'The staff page' })
  await send(p, `/items/${item.id}/state`, { state: 'LINKED', relevance: 'HIGH', reason: 'Their own page' })
  await send(p, `/profiles/${id}/claims`, {
    section: 'GROUPS',
    label: 'Is a member of',
    value: 'Tin Kestrel',
    item_ids: [item.id],
  })
  await p.goto('/actors/' + id + '?tab=groups')
  await btn(p, 'Claims graded').click()
  await expect(p.locator('[data-step=claims_graded]')).toBeFocused()
  await p.goto('/actors/' + id + '?tab=reports')
  await p.locator('[data-step=submit]').click()
  await btn(p.getByRole('dialog'), 'Claims graded').click()
  await expect(p.getByRole('dialog')).toHaveCount(0)
  await expect(p.locator('[data-step=claims_graded]')).toBeFocused()
})
test('a small job from a pasted post to a linked crew list, by keyboard alone', async ({ page: p }) => {
  test.setTimeout(60_000)
  await login(p)
  // Tab is pressed until the control has the focus, as a person without a mouse would.
  const to = async (what: Locator) => {
    for (let n = 0; n < 120; n++) {
      if (await what.evaluate((el) => el === document.activeElement).catch(() => false)) return
      await p.keyboard.press('Tab')
    }
    throw new Error('Tab never reached ' + what)
  }
  const press = async (what: Locator) => {
    await to(what)
    await p.keyboard.press('Enter')
  }
  await press(btn(p, 'New'))
  await press(btn(p, 'Actor'))
  await expect(p.getByLabel('Name', { exact: true })).toBeFocused()
  await p.keyboard.type('by_keyboard')
  await to(p.getByLabel(/Why is this a subject/))
  await p.keyboard.type('Everything here is typed')
  await to(p.getByLabel('Identifiers', { exact: true }))
  await p.keyboard.type('Selling seats, ask me\nvole.77@example.test\nlarch__nine')
  await press(btn(p, 'Create actor'))
  // The line that holds it up has the focus now.
  await expect(p.getByLabel('Type of larch__nine')).toBeFocused()
  await p.keyboard.press('L')
  await expect(p.getByLabel('Type of larch__nine')).toHaveValue('none')
  await press(btn(p, 'Create actor'))
  await expect(p.locator('h1')).toHaveText('by_keyboard')
  await p.keyboard.press('?')
  await expect(p.locator('h1')).toHaveText('Help')
  await p.goBack()
  await press(p.locator('.tabs').getByRole('button', { name: /^Groups/ }))
  await press(btn(p, 'Import'))
  const ask = p.getByRole('dialog')
  await expect(ask.locator('textarea')).toBeFocused()
  await p.keyboard.type('by_keyboard - seller\number__lark - owner')
  await to(ask.getByLabel('Group name'))
  await p.keyboard.type('Quiet Kestrel')
  await p.keyboard.press('Enter')
  await expect(p.locator('h1')).toHaveText('Import review')
  await press(btn(p, 'Accept all ties'))
  await to(p.getByRole('radio', { name: 'Possible, to judge later' }))
  await p.keyboard.press('ArrowRight')
  await to(p.getByLabel('How sure are you?'))
  await p.keyboard.press('M')
  await to(p.getByLabel('Why?'))
  await p.keyboard.type('Their own page')
  await press(p.getByRole('button', { name: /^Create 1 profile,/ }))
  await expect(p.locator('h1')).toHaveText('by_keyboard')
  // The post is the one possible left. The queue takes it by letters.
  await p.goto('/evidence?profile_id=' + p.url().split('/').pop()!.split('?')[0])
  await expect(p.locator('.queue')).toHaveCount(1)
  await p.keyboard.press('x')
  await p.keyboard.press('l')
  await expect(ask).toContainText('Is this about by_keyboard?')
  await p.keyboard.press('H')
  await to(ask.getByLabel('Why?'))
  await p.keyboard.type('Posted by the account itself')
  await p.keyboard.press('Enter')
  await expect(p.getByText('No possibles waiting')).toBeVisible()
  await press(link(p, 'Back to by_keyboard'))
  await expect(p.locator('h1')).toHaveText('by_keyboard')
})
test('the new screens hold at both widths, in both themes', async ({ page: p }) => {
  test.setTimeout(120_000)
  const broken: string[] = []
  p.on('console', (m) => {
    if (m.type() === 'error' && !/status of 4\d\d/.test(m.text())) broken.push(m.text())
  })
  await p.emulateMedia({ reducedMotion: 'reduce' })
  await login(p, 'first')
  const id = await naming(p, 'both_widths')
  for (const n of [1, 2]) await send(p, `/profiles/${id}/items/text`, { body: 'Something to judge ' + n })
  const batch = await send(p, `/profiles/${id}/imports`, {
    source: 'STAFF_LIST',
    group: 'Tin Kestrel Two',
    text: 'umber__lark - owner\na line that nobody could read as somebody with a role',
  })
  const { id: version } = await send(p, `/profiles/${id}/versions`, {
    purpose: 'ACTOR',
    include_identity: true,
    request_review: true,
    overrides: ['groups', 'typing_signature', 'behaviour', 'ideology'].map((gate) => ({
      gate,
      reason: 'Not in scope here',
    })),
  })
  const check = async (what: string) => {
    for (const theme of ['light', 'dark']) {
      await p.evaluate((t) => (document.documentElement.dataset.theme = t), theme)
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
    const at = async (path: string, ready: string, what: string) => {
      await p.goto(path)
      await expect(p.getByText(ready).first()).toBeVisible()
      await check(what + ' ' + width)
    }
    await at('/', 'First steps', 'home')
    await at('/help', 'The work in six steps', 'help')
    await at('/settings?tab=declarations', 'Prohibited content policy', 'declarations')
    await at('/imports/' + batch.id, 'was not read', 'import review')
    await at('/versions/' + version, 'Not covered by approval', 'version')
    await p.goto('/actors?new=actor')
    await pasteInto(p, 'Identifiers', post)
    await expect(made(p).getByText('1 line to sort out')).toBeVisible()
    await made(p).getByText('4 lines left out').click()
    await check('new actor ' + width)
    await p.goto('/actors/' + id + '?tab=groups')
    await btn(p, 'Import').click()
    await check('import ' + width)
    await p.goto('/actors/' + id)
    await btn(p, 'Submit').first().click()
    await p.getByLabel('Submit without this, because...').first().fill('Not in scope here')
    await check('submit ' + width)
    await p.goto('/evidence?profile_id=' + id)
    await p.getByLabel('Select all').check()
    await check('ticked ' + width)
    await p.getByRole('button', { name: /^Link \d/ }).click()
    await check('link many ' + width)
  }
  expect(broken).toEqual([])
})
