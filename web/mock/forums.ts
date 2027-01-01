import type * as T from '../contract/types'
import { id, pages, person, ref, time } from './fixtures.ts'
// Accounts on forums, in invented data. What counts and what is a doubt is the server's to say, and its tests show it: this is enough to draw.
type Asked = { path: string[]; method?: string; b: Record<string, unknown>; user: T.User }
type Answer = { status?: number; body?: unknown }
const outside = ['SIGNED_KEY', 'WALLET', 'CONTACT', 'PROVIDER', 'SEIZED'],
  telling = [
    ['uid', 'user ID'],
    ['handle', 'name'],
    ['key_fpr', 'PGP key'],
  ] as const
const no = (message: string, status = 400, reasons: string[] = []): Answer => ({
  status,
  body: { error: { code: status === 404 ? 'not_found' : status === 409 ? 'conflict' : 'invalid', message, reasons } } satisfies T.ApiError,
})
function sighting(more: Partial<T.ForumSighting>, by: T.PersonRef): T.ForumSighting {
  return {
    id: id(),
    seen_at: time(-30),
    precision: 'DAY',
    uid: '',
    handle: '',
    url: '',
    status: 'UNKNOWN',
    rank: '',
    posts: null,
    joined_on: null,
    key_fpr: '',
    note: '',
    classification: 'AMBER',
    counts: false,
    created_at: time(),
    item: null,
    created_by: person(by),
    ...more,
  }
}
// Works out again what changed and what is doubtful, as the server does when it is read.
function settle(x: T.ForumAccount) {
  x.sightings.sort((a, b) => b.seen_at.localeCompare(a.seen_at))
  const old = new Map(x.changes.map((c) => [c.before + c.after, c.link])),
    rows = [...x.sightings].reverse()
  x.changes = rows
    .slice(1)
    .flatMap((s, n) => {
      const was = rows[n],
        what = telling.filter(([k]) => s[k] && was[k] && s[k] !== was[k]).map(([k, name]) => ({ name, was: was[k], now: s[k] }))
      return what.length
        ? [{ before: was.id, after: s.id, from: was.seen_at, to: s.seen_at, ordered: was.seen_at.slice(0, 10) !== s.seen_at.slice(0, 10), what, link: old.get(was.id + s.id) ?? null }]
        : []
    })
    .reverse()
  const firm = x.changes.length > 0 && x.changes.every((c) => c.link && c.link.confidence !== 'LOW' && c.link.basis.some((b) => outside.includes(b)))
  x.doubts = [
    x.changes.some((c) => !c.link && c.what.some((w) => w.name !== 'PGP key')) &&
      'The user ID changed, and nothing on record says why this is still the same account.',
    x.changes.some((c) => c.what.some((w) => w.name === 'PGP key')) && !firm && 'The PGP key changed. The account may have been sold or taken over.',
    x.remarks.length > 0 && 'Staff of this forum are on record for changing or selling accounts.',
    !firm && 'All of this is what the forum showed, and whoever runs it can change it.',
  ].filter((d): d is string => !!d)
  return x
}
const account = (forum: string, first: T.ForumSighting): T.ForumAccount => ({
  id: id(),
  forum,
  note: '',
  created_at: time(-30),
  sightings: [first],
  changes: [],
  earlier: 0,
  doubts: [],
  remarks: [],
  possible: [],
})
const brief = (i: T.ItemCard) => ({ id: i.id, title: i.title, kind: i.kind, state: i.state })
export function seedForums(users: T.PersonRef[]) {
  const [a, other] = ['bit_forge', 'bit_lathe'].map((n) => pages.find((p) => p.profile.display_name === n)!),
    by = users[1],
    proof = a.items.find((i) => i.state === 'LINKED' || i.state === 'SEALED')
  const x = account(
    'Example Forum',
    sighting(
      { uid: '4242', handle: 'bit_forge', url: 'https://forum.example.test/u/4242', joined_on: '2024-02-11', posts: 318, seen_at: time(-60), item: proof ? brief(proof) : null, counts: !!proof },
      by,
    ),
  )
  x.sightings.push(sighting({ uid: '9001', handle: 'bit_forge', joined_on: '2024-02-11', posts: 12, seen_at: time(-20) }, by))
  x.possible = [{ profile: ref(other.profile), what: ['name'], seen_at: time(-25) }]
  a.forums.push(settle(x))
}
export function forums({ path, method, b, user }: Asked): Answer | undefined {
  const [area, one, step, last] = path,
    find = (f: (x: T.ForumAccount) => boolean) => {
      for (const p of pages) {
        const x = p.forums.find(f)
        if (x) return { p, x }
      }
    },
    made = (p: T.ProfilePage) => {
      const i = p.items.find((i) => i.id === b.item_id)
      return sighting(
        {
          ...Object.fromEntries(
            ['seen_at', 'precision', 'uid', 'handle', 'url', 'status', 'rank', 'posts', 'joined_on', 'key_fpr', 'note'].map((k) => [k, b[k] ?? (k === 'posts' || k === 'joined_on' ? null : '')]),
          ),
          item: i ? brief(i) : null,
          counts: !!i && ['LINKED', 'SEALED'].includes(i.state),
          classification: p.profile.classification,
        },
        user,
      )
    }
  if (area === 'profiles' && step === 'forums' && method === 'POST') {
    const p = pages.find((p) => p.profile.id === one)
    if (!p) return no('That profile does not exist, or you cannot open it.', 404)
    if (!b.uid && !b.handle && !b.url) return no('Give what the forum showed: a user ID, a name, or the address of the page.')
    const x = settle(account(String(b.forum), made(p)))
    p.forums.push(x)
    return { body: x }
  }
  if (area !== 'forums') return
  if (!one) return { body: [...new Set(pages.flatMap((p) => p.forums.map((x) => x.forum)))] }
  if (one === 'sightings') {
    const hit = find((x) => x.sightings.some((s) => s.id === step))
    if (!hit || last !== 'take-back') return no('That sighting does not exist, or you cannot open it.', 404)
    hit.x.sightings = hit.x.sightings.filter((s) => s.id !== step)
    if (hit.x.sightings.length) return { body: settle(hit.x) }
    hit.p.forums = hit.p.forums.filter((x) => x !== hit.x)
    return { body: null }
  }
  if (one === 'links') {
    const hit = find((x) => x.changes.some((c) => c.link?.id === step))
    if (!hit) return no('That reason does not exist, or you cannot open it.', 404)
    for (const c of hit.x.changes) if (c.link?.id === step) c.link = null
    return { body: settle(hit.x) }
  }
  if (one === 'remarks') {
    for (const p of pages)
      for (const x of p.forums) {
        x.remarks = x.remarks.filter((r) => r.id !== step)
        settle(x)
      }
    return { status: 204 }
  }
  const hit = find((x) => x.id === one)
  if (!hit) return no('That forum account does not exist, or you cannot open it.', 404)
  if (step === 'sightings') hit.x.sightings.push(made(hit.p))
  else if (step === 'links') {
    const c = hit.x.changes.find((c) => c.before === b.before && c.after === b.after),
      basis = b.basis as string[]
    if (!c) return no('Nothing changed between those two sightings now. Look at the account again.', 409)
    if (b.confidence !== 'LOW' && !basis.some((k) => outside.includes(k)))
      return no('Whoever runs the forum could have made all of that, so it carries a low grade at most.', 409)
    const proof = hit.p.items.find((i) => i.id === b.item_id)
    if (b.confidence !== 'LOW' && !(proof && ['LINKED', 'SEALED'].includes(proof.state)))
      return no('Above low, it has to rest on accepted evidence. Choose the item that shows it, or keep the grade low.', 409)
    c.link = { id: id(), basis, confidence: b.confidence as T.Confidence, given: b.confidence as T.Confidence, item: proof ? brief(proof) : null, reason: String(b.reason), by: person(user), at: time() }
  } else if (step === 'remarks')
    hit.x.remarks.push({ id: id(), reason: String(b.reason), classification: hit.p.profile.classification, by: person(user), at: time() })
  return { body: settle(hit.x) }
}
