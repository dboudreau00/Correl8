// The pictures in the README, taken from a running Correl8 with the demonstration case and nothing else in it:
//   node tests/readme-shots.mjs DEMO_OUTPUT FOLDER [names...]      (DEMO_OUTPUT is what `correl8 demo` printed)
import { chromium } from '@playwright/test'
import { createHmac } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'

const [file, out, ...wanted] = process.argv.slice(2)
mkdirSync(out, { recursive: true })
const baseURL = process.env.CORREL8_LIVE || 'http://localhost:8080'
const lines = readFileSync(file, 'utf8').split(/\r?\n/)
const at = lines.findIndex((l) => l.includes('demo.admin@example.test'))
const first = lines[at].trim().split(/\s+/).pop()
const secret = /secret=([A-Z2-7]+)/.exec(lines[at + 1])[1]
const chosen = 'Seven quiet harbours 42'
const state = file + '.state'
function code() {
  const bits = [...secret]
    .map((c) => 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(c).toString(2).padStart(5, '0'))
    .join('')
  const counter = Buffer.alloc(8)
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)))
  const d = createHmac('sha1', Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2))))
    .update(counter)
    .digest()
  return String((d.readUInt32BE(d[19] & 15) & 0x7fffffff) % 1e6).padStart(6, '0')
}
const browser = await chromium.launch()
const look = { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, baseURL }
const ctx = await browser.newContext({ ...look, storageState: existsSync(state) ? state : undefined })
const p = await ctx.newPage()
const api = async (u) => (await p.request.get('/api/v1' + u)).json()
if ((await p.request.get('/api/v1/auth/me')).status() !== 200) {
  const r = await p.request.post('/api/v1/auth/sign-in', {
    data: { email: 'demo.admin@example.test', password: existsSync(state) ? chosen : first, code: code() },
  })
  if (!r.ok()) throw new Error(await r.text())
  const csrf = (await ctx.cookies()).find((c) => c.name === '__Host-c8-csrf').value
  if (!existsSync(state))
    await p.request.post('/api/v1/auth/password', {
      headers: { 'x-csrf-token': csrf },
      data: { current: first, new: chosen },
    })
  await ctx.storageState({ path: state })
}
const all = (await api('/profiles?limit=50')).rows
const id = (n) => all.find((x) => x.display_name === n).id
const [A, G, Q, T] = ['vexmarrow', 'Copper Lantern', 'quillfen', 'Tin Harbour'].map(id)
const page = await api('/profiles/' + A)
const item = (title) => page.items.find((i) => i.title === title).id
const version = page.versions.find((v) => v.purpose === 'ACTOR').id
const a = '/actors/' + A
const shared = (await api('/sharing?which=all')).rows.find((t) => t.profile?.id === A && t.started_by_us)?.id
const button = (name) => p.getByRole('button', { name }).first()
// A picture to drop, and the same conversation each time.
const listing = await (await p.request.get('/api/v1/items/' + item('Screenshot of the listing') + '/image')).body()
async function report() {
  await p.getByLabel('Title', { exact: true }).fill('How vexmarrow sells')
  await p.getByLabel(/Who is it for/).fill('Regional cybercrime unit')
  for (const title of ['October advertisement', 'Shop header', 'Channel export'])
    await p.getByRole('button', { name: new RegExp('^(Add )?' + title) }).first().click()
}

const screens = {
  'sign-in': ['/sign-in'],
  home: ['/'],
  actors: ['/actors'],
  overview: [a],
  add: [
    a,
    async () => {
      await p.getByRole('button', { name: 'Add evidence', exact: true }).first().click()
      await p.locator('dialog input[type=file]').first().setInputFiles([
        { name: 'listing_0301.webp', mimeType: 'image/webp', buffer: listing },
        { name: 'result.json', mimeType: 'application/json', buffer: Buffer.from('{"name":"x","messages":[]}') },
        { name: 'members.zip', mimeType: 'application/zip', buffer: Buffer.from('PK') },
        { name: 'answer.txt', mimeType: 'text/plain', buffer: Buffer.from('Escrow only.') },
      ])
    },
  ],
  judge: [a, async () => p.locator('.tray').getByRole('button', { name: 'Link' }).last().click()],
  queue: ['/evidence'],
  branding: ['/groups/' + G + '?tab=branding'],
  compare: [`/compare?a=${G}&b=${T}`],
  chat: [a + '?item=' + item('Channel export')],
  picture: [a + '?item=' + item('Screenshot of the listing')],
  grade: [a, async () => p.locator('.claim .between button').first().click()],
  network: ['/groups/' + G + '?tab=groups'],
  timeline: [a + '?tab=timeline'],
  accounts: [a + '?tab=accounts'],
  forums: [a + '?tab=accounts', async () => p.locator('.forum').first().waitFor(), { width: 1440, height: 1100 }],
  money: [a + '?tab=money'],
  writing: [a + '?tab=writing'],
  behaviour: [a + '?tab=behaviour'],
  attribution: [a + '?tab=attribution'],
  requirements: ['/actors/' + Q, async () => button(/To complete/).click()],
  messages: ['/versions/' + version + '/report', report],
  builder: [
    '/versions/' + version + '/report',
    async () => {
      await report()
      await button('Add to the report').click()
      await p.getByRole('list', { name: 'Chosen appendices' }).scrollIntoViewIfNeeded()
    },
  ],
  reports: [a + '?tab=reports'],
  search: [
    '/',
    async () =>
      p
        .getByRole('combobox', { name: 'Search' })
        .fill('Seen today: vexmarrow@jabber.example.test paying bc1q6k3ac2llejfx0dd4fk7lpjg7rszdefws62ja02'),
  ],
  sharing: ['/sharing/' + shared + '?show=all', async () => p.locator('.board').first().waitFor(), { width: 1440, height: 1420 }],
  'sharing-send': ['/sharing/' + shared, async () => button('Review and send').click()],
  partners: ['/sharing?tab=access'],
  activity: ['/activity', async () => button(/integrity/i).click()],
  health: ['/settings?tab=health'],
  help: ['/help'],
  users: ['/users'],
  trash: [
    '/evidence?tab=trash',
    async () => {
      const csrf = (await ctx.cookies()).find((c) => c.name === '__Host-c8-csrf').value
      const ids = page.items.filter((i) => i.state === 'POSSIBLE').map((i) => i.id)
      await p.request.post('/api/v1/items/trash', {
        headers: { 'x-csrf-token': csrf },
        data: { ids, reason: 'Taken in twice' },
      })
      await p.reload()
    },
  ],
  custody: [a + '?item=' + item('Screenshot of the listing'), async () => p.getByText('Custody').first().scrollIntoViewIfNeeded()],
}
async function shoot(name, [path, then], tag, theme, size) {
  await p.setViewportSize(size)
  await p.goto(path)
  await p.evaluate((t) => (document.documentElement.dataset.theme = t), theme)
  await p.waitForLoadState('networkidle')
  if (then) await then()
  await p.evaluate((t) => (document.documentElement.dataset.theme = t), theme)
  await p.mouse.move(1, 1)
  await p.waitForTimeout(900)
  await p.screenshot({ path: `${out}/${name}${tag}.png`, animations: 'disabled' })
}
const wide = { width: 1440, height: 900 }
for (const [name, screen] of Object.entries(screens)) {
  if (wanted.length && !wanted.includes(name)) continue
  try {
    if (name === 'sign-in') {
      const other = await (await browser.newContext(look)).newPage()
      await other.goto(screen[0])
      await other.waitForTimeout(600)
      await other.screenshot({ path: out + '/sign-in.png' })
      continue
    }
    await shoot(name, screen, '', 'light', screen[2] ?? wide) // a taller one where the point is further down
    if (['overview', 'branding', 'network'].includes(name)) await shoot(name, screen, '-dark', 'dark', wide)
    if (['overview', 'branding', 'chat', 'queue'].includes(name))
      await shoot(name, screen, '-phone', 'light', { width: 390, height: 844 })
  } catch (e) {
    console.log(name, e.message.split('\n').slice(0, 4).join(' | '))
  }
}
writeFileSync(out + '/done', '')
await browser.close()
