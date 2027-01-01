// Invented pictures for invented people, drawn as plain shapes.
import type * as T from '../contract/types'
import { demo, details, item, ref, time } from './fixtures.ts'
type Art = { type: string; body: string | Buffer; width: number; height: number }
export const art = new Map<string, Art>()
export const size = (i: T.ItemCard) => {
  const a = art.get(i.id)
  return { width: a?.width ?? 320, height: a?.height ?? 180 }
}
const svg = (width: number, height: number, ground: string, inside: string) => ({
  type: 'image/svg+xml',
  width,
  height,
  body: `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}"><rect width="${width}" height="${height}" fill="${ground}"/>${inside}</svg>`,
})
const box = (x: number, y: number, w: number, h: number, fill: string) =>
  `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}"/>`
const word = (x: number, y: number, s: number, fill: string, text: string) =>
  `<text x="${x}" y="${y}" font-family="sans-serif" font-weight="700" font-size="${s}" fill="${fill}">${text}</text>`
// Threads over and under each other, on a square of 200.
const weave = (x: number, y: number, scale: number, a: string, b: string) =>
  `<g transform="translate(${x} ${y}) scale(${scale})">` +
  [20, 90, 160].map((n) => box(n, 0, 20, 200, a)).join('') +
  [20, 90, 160].map((n) => box(0, n, 200, 20, b)).join('') +
  box(90, 10, 20, 40, a) +
  box(20, 80, 20, 40, a) +
  box(160, 80, 20, 40, a) +
  box(90, 150, 20, 40, a) +
  '</g>'
const lines = (x: number, y: number, w: number, n: number, fill: string, step = 26) =>
  Array.from({ length: n }, (_, k) => box(x, y + k * step, w - ((k * 61) % 140), 10, fill)).join('')
const night = '#16202b',
  sand = '#e6c48a',
  clay = '#b8553a',
  paper = '#f2eee4',
  sea = '#2f6f73'
const logo = (ground: string, a: string, b: string, name: string) =>
  svg(640, 360, ground, weave(60, 80, 1, a, b) + word(300, 200, 48, a, name))
const thread = (ground: string, ink: string, mark: string) =>
  svg(
    720,
    1680,
    ground,
    box(0, 0, 720, 240, mark) +
      weave(40, 40, 0.8, ground, ink) +
      word(240, 140, 50, ground, 'NORTH LOOM') +
      [300, 640, 980, 1320].map((y) => box(40, y, 640, 56, mark) + lines(40, y + 84, 640, 8, ink)).join(''),
  )
function add(
  a: T.ProfilePage,
  title: string,
  branding: T.BrandingKind,
  picture: Art,
  age: number,
  state: T.ItemState = 'LINKED',
) {
  const i = item(a, title, 'IMAGE', '', age, state)
  i.branding = branding
  i.occurred_at = time(-age - 2)
  art.set(i.id, picture)
  details.get(i.id)!.media_type = 'image/png'
  return i
}
const { loom, relay, frost } = demo
const first = add(
  loom,
  'Loom mark, sand on night',
  'LOGO',
  logo(night, sand, clay, 'North Loom'),
  40,
  'SEALED',
)
add(loom, 'loom_mark_light.png', 'LOGO', logo(paper, night, clay, 'North Loom'), 21)
add(loom, 'Channel picture', 'AVATAR', svg(512, 512, night, weave(106, 106, 1.5, sand, clay)), 33)
add(loom, 'Support account', 'AVATAR', svg(512, 512, sand, weave(106, 106, 1.5, night, clay)), 12, 'POSSIBLE')
add(
  loom,
  'Board header, spring',
  'BANNER',
  svg(
    1400,
    320,
    night,
    weave(60, 60, 1, sand, clay) +
      word(320, 180, 84, sand, 'NORTH LOOM') +
      word(324, 236, 34, paper, 'Intake is open') +
      box(1160, 0, 240, 320, clay),
  ),
  30,
)
add(loom, 'Intake thread', 'THREAD', thread(paper, '#8b8778', night), 28)
add(
  loom,
  'Affiliate advert',
  'ADVERT',
  svg(
    720,
    1040,
    clay,
    weave(210, 90, 1.5, paper, night) +
      word(120, 500, 64, paper, 'JOIN THE LOOM') +
      box(120, 560, 480, 8, night) +
      lines(120, 620, 480, 8, paper, 40),
  ),
  16,
).classification = 'RED'
add(
  loom,
  'Landing page',
  'SITE',
  svg(
    1280,
    800,
    paper,
    box(0, 0, 1280, 88, night) +
      weave(40, 14, 0.3, sand, clay) +
      word(120, 58, 32, sand, 'North Loom') +
      word(100, 260, 76, night, 'Quiet work, paid well') +
      lines(100, 320, 620, 4, '#a9a392', 34) +
      [100, 480, 860].map((x) => box(x, 540, 320, 190, sand)).join(''),
  ),
  9,
)
const second = add(relay, 'Relay mark', 'LOGO', logo('#0e2a2c', '#d9e7df', sea, 'Quiet Relay'), 5)
add(
  relay,
  'Relay board header',
  'BANNER',
  svg(1400, 320, sea, weave(60, 60, 1, paper, night) + word(320, 190, 84, paper, 'QUIET RELAY')),
  4,
)
add(
  frost,
  'Forum avatar',
  'AVATAR',
  svg(
    256,
    256,
    '#dfe7ee',
    '<path d="M128 30 216 210H40Z" fill="#35516b"/>' + box(112, 120, 32, 70, '#dfe7ee'),
  ),
  14,
)
// A rebrand: other colours and another name, over the same drawing.
const alike = [[first.id, second.id]]
// The safe copy of an upload. Only what starts like a picture is one.
export function addPicture(i: T.ItemCard, body: Buffer, type: string) {
  const png = body.subarray(1, 4).toString() === 'PNG'
  if (!png && !(body[0] === 0xff && body[1] === 0xd8)) return false
  art.set(i.id, {
    type,
    body,
    width: png ? body.readUInt32BE(16) : 320,
    height: png ? body.readUInt32BE(20) : 180,
  })
  i.has_image = true
  return true
}
const shown = (i: T.ItemCard) => i.kind === 'IMAGE' && i.state !== 'RULED_OUT' && !i.purged_at
export function assets(a: T.ProfilePage, pages: T.ProfilePage[]): T.BrandAsset[] {
  const all = pages.flatMap((p) => p.items.filter(shown).map((i) => ({ i, p })))
  const when = (i: T.ItemCard) => i.occurred_at ?? i.captured_at
  return a.items
    .filter((i) => shown(i) && i.branding)
    .sort((x, y) => when(y).localeCompare(when(x)))
    .map((i) => {
      const own = art.get(i.id)
      return {
        ...i,
        width: own?.width ?? null,
        height: own?.height ?? null,
        looks_like: all.flatMap(({ i: o, p }) => {
          const other = art.get(o.id)
          const same_file =
            Buffer.isBuffer(own?.body) && Buffer.isBuffer(other?.body) && own.body.equals(other.body)
          if (o.id === i.id || !(same_file || alike.some((x) => x.includes(i.id) && x.includes(o.id))))
            return []
          return [{ item_id: o.id, title: o.title, branding: o.branding, profile: ref(p.profile), same_file }]
        }),
      }
    })
}
