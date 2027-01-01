import type * as T from '../contract/types'
import { account, id, item, kindOf, meta, pages, person, ref, time } from './fixtures.ts'
// Payments and whose an identifier is, in invented data. No checksum is worked out here: the server does that, and its tests show it.
type Kept = Omit<T.Payment, 'sender' | 'receiver' | 'direction' | 'counts' | 'items' | 'can_write' | 'recorded_on'> & {
  home: string
  from: { type: string; value: string } | null
  to: { type: string; value: string } | null
  item_ids: string[]
}
export const payments: Kept[] = []
const nouns: Record<string, string> = {
  EXCHANGE: 'an exchange',
  MIXER: 'a mixer',
  PAYMENT_SERVICE: 'a payment service',
  PERSON: 'another person',
}
export const belongs = (held_by: T.HeldBy, holder: string) =>
  held_by === 'ACTOR'
    ? ''
    : held_by === 'OTHER'
      ? holder || 'somebody else'
      : holder
        ? holder + ', ' + nouns[held_by]
        : nouns[held_by] + ', name not known'
const kind = (type: string) => meta.identifier_types.find((t) => t.key === type)
const same = (a: { norm: string }, value: string) => a.norm.replace(/^0x/, '') === value.toLowerCase().replace(/^0x/, '')
const holding = (value: string) => pages.filter((p) => p.accounts.some((a) => a.held_by === 'ACTOR' && same(a, value)))
export const marked = (value: string): T.IdentifierHit['marked'] =>
  pages.flatMap((p) =>
    p.accounts
      .filter((a) => a.held_by !== 'ACTOR' && same(a, value))
      .map((a) => ({ held_by: a.held_by, holder: a.holder, belongs_to: a.belongs_to, profile: ref(p.profile) })),
  )
/** What the words in front of a value say about whose it is. */
export function hint(text: string, value: string): T.SuggestedHolder | null {
  const before = text.slice(0, text.indexOf(value)),
    m = /((?:[A-Z]\w+ ){0,3})(deposit address|exchange|mixer)(?: is| at)?\W*$/.exec(before)
  return m && !marked(value).length && !holding(value).length
    ? { held_by: m[2] === 'mixer' ? 'MIXER' : 'EXCHANGE', holder: m[1].replace(/^(My|The|An?) /, '').trim() }
    : null
}
export const withTransaction = (txid: string) =>
  payments
    .filter((p) => p.txid && same({ norm: p.txid.toLowerCase() }, txid))
    .map((p) => ({ id: p.id, profile: ref(pages.find((a) => a.profile.id === p.home)!.profile) }))
/** 64 digits alone: a hit for each thing they can be, until one is on record. */
export function digits(v: string): T.IdentifierHit[] {
  const paid = withTransaction(v),
    hits = ['TOX_PK', 'HASH_SHA256', 'TXID'].map((type): T.IdentifierHit => {
      const a = account(v, type)
      return {
        type,
        type_label: a.type_label,
        value: v,
        norm: a.norm,
        strong: a.strong,
        items: 0,
        unsure: !paid.length,
        profiles: pages.filter((p) => p.accounts.some((x) => x.type === type && same(x, v))).map((p) => ref(p.profile)),
        marked: [],
        payments: type === 'TXID' ? paid : [],
        suggested: null,
      }
    })
  return paid.length ? hits.filter((h) => h.type === 'TXID') : hits
}
function end(x: Kept['from']): T.PaymentEnd | null {
  if (!x) return null
  const mark = marked(x.value)[0]
  return {
    ...x,
    type_label: kind(x.type)?.label ?? x.type,
    norm: x.value.toLowerCase(),
    profiles: holding(x.value).map((p) => ref(p.profile)),
    held_by: mark?.held_by ?? null,
    holder: mark?.holder ?? '',
    belongs_to: mark?.belongs_to ?? '',
  }
}
function shape(p: Kept, side: string, write: boolean): T.Payment {
  const { home, from, to, item_ids, ...rest } = p,
    page = pages.find((a) => a.profile.id === home)!,
    sender = end(from),
    receiver = end(to),
    items = page.items.filter((i) => item_ids.includes(i.id)),
    out = !!sender?.profiles.some((x) => x.id === side),
    into = !!receiver?.profiles.some((x) => x.id === side)
  return {
    ...rest,
    sender,
    receiver,
    direction: out && into ? 'WITHIN' : out ? 'OUT' : into ? 'IN' : null,
    counts: items.some((i) => ['LINKED', 'SEALED'].includes(i.state)),
    items: items.map(({ id, title, kind, state }) => ({ id, title, kind, state })),
    recorded_on: ref(page.profile),
    can_write: write,
  }
}
export const paymentsOf = (profile: string, write = true) =>
  payments
    .filter((p) => p.home === profile || [p.from, p.to].some((e) => e && holding(e.value).some((h) => h.profile.id === profile)))
    .sort((a, b) => (b.paid_at ?? '').localeCompare(a.paid_at ?? ''))
    .map((p) => shape(p, profile, write))
const much = (p: T.Payment) =>
  p.amount ? p.amount.replace(/^\d+/, (n) => Number(n).toLocaleString('en-US')) + ' ' + p.asset : 'an amount not known'
const who = (e: T.PaymentEnd | null) => (e ? e.profiles[0]?.display_name || e.belongs_to || e.value : 'somebody not known')
export const paidEntries = (profile: string) =>
  paymentsOf(profile).map((p): T.TimelineEntry => ({
    at: p.precision === 'DAY' && p.paid_at ? p.paid_at.slice(0, 10) : (p.paid_at ?? p.created_at),
    precision: p.precision === 'DAY' ? 'day' : 'time',
    kind: 'PAYMENT',
    title: p.direction === 'IN' ? `Received ${much(p)} from ${who(p.sender)}` : `Paid ${much(p)} to ${who(p.receiver)}`,
    detail: [p.chain && 'On ' + p.chain + '.', p.note, !p.counts && 'No accepted evidence supports it yet.'].filter(Boolean).join(' '),
    confidence: null,
    suggested: !p.counts,
    ref: { type: 'payment', id: p.id },
  }))
/** What a profile's money adds to its network: one line for each pair and way, and a dashed one for a wallet held twice. */
export function paidEdges(a: T.ProfilePage) {
  const nodes: T.Network['nodes'] = [],
    edges: T.Network['edges'] = [],
    node = (e: T.PaymentEnd) => {
      const p = e.profiles[0],
        n = p
          ? { id: p.id, name: p.display_name, kind: p.kind, profiled: true, centre: p.id === a.profile.id }
          : { id: 'holder:' + e.holder, name: e.holder, kind: null, profiled: false, centre: false }
      nodes.push(n)
      return n.id
    }
  for (const p of paymentsOf(a.profile.id))
    if (p.counts && p.sender && p.receiver && [p.sender, p.receiver].every((e) => e.profiles.length || e.holder)) {
      const source = node(p.sender),
        target = node(p.receiver),
        day = p.paid_at?.slice(0, 10) ?? null,
        there = edges.find((e) => e.source === source && e.target === target)
      if (there) there.label = 'paid 2 times: ' + there.label.replace('paid ', '') + ', ' + much(p)
      else
        edges.push({
          id: 'paid:' + source + ':' + target,
          kind: 'PAYMENT',
          source,
          target,
          label: 'paid ' + much(p),
          sign: 0,
          suggested: false,
          confidence: null,
          from: day,
          to: day,
        })
    }
  for (const x of a.accounts.filter((x) => x.strong))
    for (const p of x.shared_with) {
      nodes.push({ id: p.id, name: p.display_name, kind: p.kind, profiled: true, centre: false })
      edges.push({
        id: 'shared:' + a.profile.id + ':' + p.id,
        kind: 'SHARED',
        source: a.profile.id,
        target: p.id,
        label: 'has the same ' + x.type_label + ': ' + x.value,
        sign: 0,
        suggested: true,
        confidence: null,
        from: null,
        to: null,
      })
    }
  return { nodes, edges }
}
/** Puts right what follows from whose an identifier is, on every page that holds it. */
export function settle(x: T.Account) {
  x.holder = x.held_by === 'ACTOR' ? '' : x.holder
  x.belongs_to = belongs(x.held_by, x.holder)
  x.strong = x.held_by === 'ACTOR' && !!kind(x.type)?.strong
  for (const p of pages)
    for (const a of p.accounts)
      if (a.norm === x.norm)
        a.shared_with =
          a.held_by === 'ACTOR' ? holding(a.value).filter((o) => o !== p).map((o) => ref(o.profile)) : []
}
const wallets = ['BTC_ADDR', 'ETH_ADDR', 'TRON_ADDR']
const chains: Record<string, string> = { BTC_ADDR: 'Bitcoin', ETH_ADDR: 'Ethereum', TRON_ADDR: 'Tron' }
function read(text: string): T.PaymentDraft {
  const words = [...new Set(text.split(/[\s,;()]+/).map((w) => w.replace(/[.:]$/, '')))],
    found = words.filter((w) => wallets.includes(kindOf(w) ?? '')),
    tx = words.find((w) => /^(0x)?[0-9a-f]{64}$/i.test(w)) ?? null,
    amount = /([\d,]+(?:\.\d+)?) (BTC|ETH|USDT|TRX)\b/.exec(text),
    at = /(\d{4}-\d\d-\d\d) (\d\d:\d\d)( UTC)?/.exec(text),
    full = (value?: string) => {
      const e = value ? end({ type: kindOf(value)!, value }) : null
      return e && { ...e, suggested: hint(text, value!) }
    }
  return {
    sender: full(found[0]),
    receiver: full(found[1]),
    amount: amount ? amount[1].replaceAll(',', '') : null,
    asset: amount?.[2] ?? (kindOf(found[0] ?? '') === 'BTC_ADDR' ? 'BTC' : ''),
    chain: chains[kindOf(found[0] ?? '') ?? ''] ?? '',
    txid: tx,
    paid_at: at ? at[1] + 'T' + at[2] + ':00Z' : null,
    precision: 'TIME',
    notes: at && !at[3] ? ['No time zone was given, so the time was read as UTC.'] : [],
    recorded: tx ? withTransaction(tx) : [],
  }
}
type Answer = { body?: unknown; status?: number }
type Given = { type?: string; value: string; held_by?: T.HeldBy; holder?: string }
type Sent = {
  text: string
  relevance?: T.Confidence
  reason?: string
  cluster: string
  account_ids: string[]
  accounts: (Given & { type: string })[]
  sender?: Given | null
  receiver?: Given | null
  item_ids?: string[]
  paid_at?: string | null
} & Partial<Record<'amount' | 'asset' | 'chain' | 'txid' | 'note', string>> & { precision?: 'TIME' | 'DAY' }
const no = (message: string, status = 400): Answer => ({
  status,
  body: { error: { message, reasons: [], code: status === 404 ? 'not_found' : status === 409 ? 'conflict' : 'invalid' } },
})
function keep(a: T.ProfilePage, text: string, b: { relevance?: T.Confidence; reason?: string }) {
  const i = a.items.find((x) => x.kind === 'TEXT' && x.excerpt === text) ?? item(a, text.split('\n')[0].slice(0, 80), 'TEXT', text)
  if (b.relevance) Object.assign(i, { state: 'LINKED', relevance: b.relevance, relevance_reason: b.reason })
  return i
}
function own(a: T.ProfilePage, x: { type: string; value: string; held_by?: T.HeldBy; holder?: string }, item_id: string | null, cluster = '') {
  let row = a.accounts.find((y) => y.type === x.type && y.norm === account(x.value, x.type).norm)
  const fresh = !row
  if (!row) a.accounts.push((row = { ...account(x.value, x.type), item_id }))
  const was = JSON.stringify(row)
  Object.assign(row, { held_by: x.held_by ?? 'ACTOR', holder: x.holder ?? '' }, cluster && { cluster })
  settle(row)
  return fresh ? 'added' : was === JSON.stringify(row) ? 'unchanged' : 'changed'
}
/** The routes of `api/money.py`. Undefined: not one of them. */
export function money({
  path,
  method,
  b,
  user,
}: {
  path: string[]
  method?: string
  b: Sent
  user: T.User
}): Answer | undefined {
  const [area, key, sub, part] = path,
    a = pages.find((p) => p.profile.id === key)
  if (area === 'profiles' && a && sub === 'payments' && part === 'read') return { body: read(b.text) }
  if (area === 'profiles' && a && sub === 'accounts' && part === 'paste') {
    const bad = b.accounts.filter((x) => !kind(x.type))
    if (bad.length) return no('Some identifiers could not be read, so nothing was added.')
    const i = keep(a, b.text, b),
      count = { added: 0, changed: 0, unchanged: 0 }
    for (const x of b.accounts) count[own(a, x, i.id, b.cluster)]++
    a.profile.accounts_reviewed_at = null
    return { body: { item: { id: i.id, title: i.title, state: i.state }, ...count } }
  }
  if (area === 'profiles' && a && sub === 'clusters') {
    a.accounts.filter((x) => b.account_ids.includes(x.id)).forEach((x) => (x.cluster = b.cluster))
    return { body: a.accounts }
  }
  const row = area === 'payments' ? payments.find((p) => p.id === key) : undefined,
    home = row ? pages.find((p) => p.profile.id === row.home) : a
  if (!(area === 'profiles' && sub === 'payments' && method === 'POST') && area !== 'payments') return
  if (!home || (area === 'payments' && !row)) return no('That payment does not exist, or you cannot open it.', 404)
  if (method === 'DELETE') {
    payments.splice(payments.indexOf(row!), 1)
    return {}
  }
  const ends = { from: row?.from ?? null, to: row?.to ?? null }
  for (const [side, name] of [
    ['from', 'sender'],
    ['to', 'receiver'],
  ] as const)
    if (name in b) {
      const given = b[name],
        type = given && (given.type ?? kindOf(given.value))
      if (given && !type)
        return no(
          `The ${name}, “${given.value}”, is not a wallet or account Correl8 knows. Check it for a typing slip, or choose Other wallet and put the chain in front, like Cardano: addr1...`,
        )
      ends[side] = given && type ? { type, value: given.value } : null
    }
  if (!ends.from && !ends.to) return no('Give at least one end of the payment: who sent it, or who received it.')
  if (b.amount && !(b.asset ?? row?.asset)) return no('Say what was paid, such as BTC or USDT. An amount alone can be read as anything.')
  if (!row && b.txid && withTransaction(b.txid).length)
    return no('That payment is on record already, on ' + home.profile.display_name + '. Change it there if something in it is wrong.', 409)
  const item_ids: string[] = b.item_ids ?? row?.item_ids ?? []
  if (b.text) item_ids.push(keep(home, b.text, b).id)
  for (const given of [b.sender, b.receiver])
    if (given?.held_by) own(home, { ...given, type: given.type ?? kindOf(given.value)! }, item_ids[0] ?? null)
  const facts = {
    amount: b.amount || (row?.amount ?? null),
    asset: b.asset ?? row?.asset ?? '',
    chain: b.chain ?? row?.chain ?? '',
    txid: 'txid' in b ? b.txid || null : (row?.txid ?? null),
    paid_at: b.paid_at === undefined ? (row?.paid_at ?? null) : b.paid_at,
    precision: b.precision ?? row?.precision ?? 'TIME',
    note: b.note ?? row?.note ?? '',
  }
  const now: Kept = {
    id: row?.id ?? id(),
    home: home.profile.id,
    classification: home.profile.classification,
    created_by: row?.created_by ?? person(user),
    created_at: row?.created_at ?? time(),
    ...facts,
    ...ends,
    item_ids,
  }
  if (row) Object.assign(row, now)
  else payments.push(now)
  return { body: shape(now, home.profile.id, true) }
}
