// Two other firms and what they say, as the server answers it. Everything here is invented, and nothing leaves this file.
import { randomInt } from 'node:crypto'
import type * as T from '../contract/types'
import { account, claim, demo, id, pages, person, profile, ref, time, users } from './fixtures.ts'
type Answer = { status: number; body?: unknown }
type Asked = { path: string[]; method?: string; b: Record<string, unknown>; q: Record<string, string>; user: T.User }
const refuse = (status: number, message: string, code: T.ApiError['error']['code'] = 'conflict', reasons: string[] = []): Answer => ({
  status,
  body: { error: { code, message, reasons } } satisfies T.ApiError,
})
const send = (body?: unknown): Answer => ({ status: body === undefined ? 204 : 200, body })
const [dana, ari] = users
const order: T.Tlp[] = ['CLEAR', 'GREEN', 'AMBER', 'AMBER_STRICT', 'RED']
const hex = (n: number) => Array.from({ length: 64 }, (_, i) => ((i * 7 + n * 5 + ((i * i) % 11)) % 16).toString(16)).join('')
const self: T.PartnerSelf = {
  name: 'Larch Analysis',
  sharing: true,
  sharing_at: time(-20),
  sharing_by: dana.name,
  url: 'https://correl8.larch.example.test',
  fingerprint: hex(1),
}
const firm = (name: string, n: number, more: Partial<T.Partner> = {}): T.Partner => ({
  id: id(),
  name,
  their_name: name,
  state: 'ACTIVE',
  we_invited: true,
  url: 'https://correl8.' + name.split(' ')[0].toLowerCase() + '.example.test',
  most: 'AMBER',
  everything: false,
  scope: [],
  calls: 'WE',
  expires_at: null,
  expired: false,
  created_at: time(-20),
  confirmed_at: time(-19),
  ended_at: null,
  last_ok_at: time(-0.01),
  last_problem: '',
  fingerprint: hex(n),
  offered_fingerprint: null,
  token_hint: hex(n + 1).slice(0, 8),
  mark: '',
  follows: null,
  threads: 0,
  ...more,
})
const birch = firm('Birch Research', 2),
  cedar = firm('Cedar Team', 3, { url: '', calls: 'THEY', most: 'GREEN' }),
  firms = [birch, cedar, firm('Rowan Trust', 4, { state: 'WAITING', most: null, confirmed_at: null, last_ok_at: null })]

const kinds: T.ShareType[] = ['alias', 'id', 'forum', 'status', 'summary', 'role', 'language', 'claim', 'event', 'tie', 'picture']
const entry = (type: T.ShareType, value: string, more: Partial<T.ShareEntry> = {}): T.ShareEntry => {
  const one = ['status', 'summary'].includes(type)
  return {
    key: type === 'claim' ? ['claim', more.section, more.about, value].join(':').toLowerCase() : one ? type : type + ':' + value.toLowerCase(),
    type,
    group: type === 'claim' ? ['claim', more.section, more.about].join(':') : type,
    label: 'AMBER',
    words: type === 'claim' ? more.about + ': ' + value : value,
    origin: ['us'],
    value,
    ...more,
  }
}
const open: T.ClaimSection[] = ['OVERVIEW', 'ACTIVITY', 'CAPABILITY', 'GROUPS', 'STYLE']
const titled = (s: string) => s[0] + s.slice(1).toLowerCase()
function ours(a: T.ProfilePage): T.ShareEntry[] {
  const p = a.profile,
    label = p.classification,
    all = [
      ...[p.display_name, ...a.aliases.map((x) => x.value)].map((v) => entry('alias', v, { words: 'Also known as: ' + v, label })),
      ...a.accounts.map((x) => entry('id', x.value, { words: x.type_label + ' ' + x.value, label })),
      entry('status', p.status, { words: 'Status: ' + titled(p.status), label }),
      ...(p.summary ? [entry('summary', p.summary, { words: 'Summary: ' + p.summary, label })] : []),
      ...p.roles.map((v) => entry('role', v, { words: 'Role: ' + v, label })),
      ...p.languages.map((v) => entry('language', v, { words: 'Language: ' + v, label })),
      ...a.claims
        .filter((c) => open.includes(c.section))
        .map((c) =>
          entry('claim', c.value, {
            section: c.section,
            about: c.label,
            confidence: c.confidence,
            sources: c.items.length,
            label: order[Math.max(order.indexOf(c.classification), order.indexOf(label))],
          }),
        ),
    ]
  return all.sort((x, y) => kinds.indexOf(x.type) - kinds.indexOf(y.type))
}
type Decision = NonNullable<T.ShareCell['decision']>
type Thread = {
  t: Omit<T.ShareThread, 'partner' | 'profile' | 'similar' | 'status' | 'attention' | 'unsent'>
  firm: T.Partner
  page?: T.ProfilePage
  like: [T.ProfilePage, string][]
  entries: T.ShareEntry[]
  answers: Map<string, { decision: 'TAKEN' | 'DENIED'; reason: string }>
  decided: Map<string, Decision>
  kept: Map<string, { reason: string; by: T.PersonRef; at: string }>
  theyKeep: Map<string, string>
  offered: string[]
  draft: { verdict: T.ShareVerdict['value'] | null; verdict_reason: string; note: string; withdrawn: string | null }
  sent: string | null
}
const said = (more: Partial<T.ShareSaid>): T.ShareSaid => ({
  number: 1,
  at: time(-1),
  written: time(-1),
  label: 'AMBER',
  verdict: null,
  note: '',
  withdrawn: null,
  closed: null,
  entries: 0,
  unread: 0,
  by: null,
  kept_whole: null,
  ...more,
})
function thread(firm: T.Partner, title: string, entries: T.ShareEntry[], page: T.ProfilePage | undefined, more: Partial<Thread> = {}): Thread {
  return {
    t: {
      id: id(),
      title,
      kind: 'INDIVIDUAL',
      classification: 'AMBER',
      started_by_us: false,
      created_at: time(-3),
      updated_at: time(-1),
      closed_at: null,
      closed_reason: '',
      delivered: false,
      theirs: said({ entries: entries.length }),
      ours: null,
    },
    firm,
    page,
    like: [],
    entries,
    answers: new Map(),
    decided: new Map(),
    kept: new Map(),
    theyKeep: new Map(),
    offered: [],
    draft: { verdict: null, verdict_reason: '', note: '', withdrawn: null },
    sent: null,
    ...more,
  }
}
// One profile of ours that two firms know something of.
const wren = profile('amber_wren__', 'INDIVIDUAL', ['wren_07'])
pages.push(wren)
Object.assign(wren.profile, {
  roles: ['Access broker'],
  languages: ['EN'],
  status: 'ACTIVE',
  work_state: 'WORKING',
  updated_at: time(-140),
  summary: 'Sells access to small networks.',
} satisfies Partial<T.ProfilePage['profile']>)
wren.accounts.push(account('wren__07@example.test'))
wren.claims.push(claim('Role', 'Initial access broker'), claim('Last seen', 'Answers on weekdays only', 'ACTIVITY'))
wren.claims.push({ ...claim('Held back', 'Known from a source that stays here'), classification: 'RED' })
const of = (name: string) => ({ origin: [name] }),
  b = of('Birch Research'),
  c = of('Cedar Team'),
  base = ours(wren)
const ferry = pages.find((a) => a.profile.display_name === 'ridge_ferry')!
birch.scope = [wren, ferry].map((a) => ({ profile: ref(a.profile), members: false }))
cedar.scope = [...birch.scope, { profile: ref(demo.loom.profile), members: true }]
const covers = (f: T.Partner, a?: T.ProfilePage) =>
  !!a &&
  (f.everything ||
    f.scope.some(
      (s) =>
        s.profile.id === a.profile.id || (s.members && a.relationships.some((r) => r.direction === 'OUT' && r.other.id === s.profile.id)),
    ))
const unchosen = 'This profile was not chosen for this firm. An administrator chooses them under Sharing, API access.'
const first = thread(
  birch,
  'amber_wren__',
  [
    { ...base[0], ...b },
    entry('alias', 'a_wren__b', { ...b, words: 'Also known as: a_wren__b' }),
    entry('id', 'a_wren__b@example.test', { ...b, words: 'Email a_wren__b@example.test' }),
    entry('status', 'DORMANT', { ...b, words: 'Status: Dormant' }),
    entry('claim', 'Ransomware affiliate', { ...b, section: 'OVERVIEW', about: 'Role', confidence: 'MODERATE', sources: 2 }),
    entry('claim', 'Left the forum in May', { ...b, section: 'ACTIVITY', about: 'Last seen', confidence: null, sources: 0 }),
  ],
  wren,
  {
    offered: base.filter((e) => e.label !== 'RED').map((e) => e.key),
    answers: new Map([['claim:overview:role:initial access broker', { decision: 'DENIED', reason: 'We watched them run the lockers themselves.' }]]),
  },
)
first.t.started_by_us = true
first.t.ours = said({ number: 1, entries: first.offered.length, by: person(ari), written: time(-2), at: time(-2) })
first.t.delivered = true
first.t.theirs!.verdict = { value: 'NOT_ADEQUATE', reason: 'The role is wrong, and one account changed hands in spring.' }
first.sent = JSON.stringify(content(first))
const second = thread(
  cedar,
  'amber_wren__',
  [
    { ...base[0], ...c, label: 'GREEN' },
    entry('claim', 'Initial access broker', { ...c, section: 'OVERVIEW', about: 'Role', confidence: 'LOW', sources: 1, label: 'GREEN' }),
    entry('language', 'PL', { ...c, words: 'Language: PL', label: 'GREEN' }),
  ],
  wren,
)
const third = thread(
  cedar,
  'paper_heron__',
  [
    entry('alias', 'paper_heron__', { ...c, words: 'Also known as: paper_heron__' }),
    entry('id', '@paper__heron', { ...c, words: 'Telegram username @paper__heron' }),
    entry('role', 'Recruiter', { ...c, words: 'Role: Recruiter' }),
    entry('claim', 'Hires callers for other crews', { ...c, section: 'OVERVIEW', about: 'What they do', confidence: 'LOW', sources: 1 }),
  ],
  undefined,
  { like: [[demo.lathe, 'alias paper_heron__']] },
)
const threads = [first, second, third]

function content(x: Thread) {
  const mine = x.page ? ours(x.page) : []
  return {
    go: x.draft.withdrawn !== null || x.t.closed_at ? [] : mine.filter((e) => x.offered.includes(e.key) && !stays(e, x.firm, covers(x.firm, x.page))),
    answers: [...x.decided].map(([key, d]) => ({ key, decision: d.decision, reason: d.reason })),
    kept: [...x.kept].map(([key, k]) => ({ key, reason: k.reason })),
    draft: x.draft,
    closed: x.t.closed_at ? x.t.closed_reason : null,
  }
}
const nothing = JSON.stringify({
  go: [],
  answers: [],
  kept: [],
  draft: { verdict: null, verdict_reason: '', note: '', withdrawn: null },
  closed: null,
})
const unsent = (x: Thread) => JSON.stringify(content(x)) !== (x.sent ?? nothing)
// What they have from us, by the last thing that was sent.
const had = (x: Thread): T.ShareEntry[] => (x.sent ? JSON.parse(x.sent).go : [])
const waits = (x: Thread) => (shown(x).attention > 0 && !x.t.closed_at) || (unsent(x) && x.firm.state !== 'ENDED')
function stays(e: T.ShareEntry, f: T.Partner, covered: boolean): string | null {
  if (!covered) return unchosen
  if (['RED', 'AMBER_STRICT'].includes(e.label)) return 'TLP:RED never leaves this firm.'
  if (!f.most) return 'Nothing may leave for this firm yet. An administrator allows it under Sharing, API access.'
  return order.indexOf(e.label) > order.indexOf(f.most) ? 'It is TLP:' + e.label + ', and this firm gets TLP:' + f.most + ' at most.' : null
}
const toDo = (x: Thread, e: T.ShareEntry, mine: T.ShareEntry[]) =>
  !!x.page && !x.t.closed_at && !x.decided.has(e.key) && !mine.some((m) => m.key === e.key && m.value === e.value)
const answering = (x: Thread, key: string) => x.answers.get(key)?.decision === 'DENIED' && !x.kept.has(key) && x.offered.includes(key) && !x.t.closed_at
const objects = (x: Thread) => x.t.theirs?.verdict?.value === 'NOT_ADEQUATE' && !!x.t.ours && !x.kept.has('verdict') && !x.t.closed_at
function shown(x: Thread): T.ShareThread {
  const mine = x.page ? ours(x.page) : [],
    n =
      x.entries.filter((e) => toDo(x, e, mine)).length +
      [...x.answers.keys()].filter((k) => answering(x, k)).length +
      +objects(x) +
      +(!x.page && !x.t.closed_at)
  return {
    ...x.t,
    attention: n,
    unsent: unsent(x),
    status: x.t.closed_at
      ? 'CLOSED'
      : x.t.theirs && !x.page
        ? 'TO_PLACE'
        : n
          ? 'TO_DECIDE'
          : !x.t.theirs && !x.t.ours
            ? 'DRAFT'
            : x.t.ours && !x.t.delivered
              ? 'SENDING'
              : 'UP_TO_DATE',
    profile: x.page ? ref(x.page.profile) : null,
    partner: { id: x.firm.id, name: x.firm.name, state: x.firm.state, most: x.firm.most, problem: x.firm.last_problem, covers: x.page ? covers(x.firm, x.page) : null },
    similar: x.page ? [] : x.like.map(([a, match]) => ({ ...(a.profile as T.ProfileCard), match })),
  }
}
export const sharingWaits = () => (self.sharing ? threads.filter(waits).length : 0)
export const sharingOf = (a: T.ProfilePage) => (self.sharing ? threads.filter((x) => x.page?.profile.id === a.profile.id && waits(x)).length : 0)
export const sharingOn = () => self.sharing
const connected = (a?: T.ProfilePage) =>
  firms
    .filter((f) => self.sharing && ['ACTIVE', 'PAUSED'].includes(f.state))
    .map((f) => ({ id: f.id, name: f.name, state: f.state as 'ACTIVE' | 'PAUSED', most: f.most, covers: covers(f, a) }))
function board(list: Thread[], page: T.ProfilePage | undefined, write: boolean): T.SharePage {
  const mine = page ? ours(page) : [],
    rows: T.ShareRow[] = [],
    every = new Map<string, T.ShareEntry>()
  for (const e of [...mine, ...list.flatMap((x) => x.entries)]) if (!every.has(e.key)) every.set(e.key, e)
  const groups = [...new Set([...every.values()].map((e) => e.group))]
  for (const [key, e] of every) {
    const here = mine.find((m) => m.key === key) ?? null
    rows.push({
      key,
      type: e.type,
      group: e.group,
      ours: here,
      cells: list.map((x) => {
        const theirs = x.entries.find((y) => y.key === key) ?? null,
          sent = had(x).some((y) => y.key === key)
        return {
          thread_id: x.t.id,
          entry: theirs,
          picture: null,
          same: !!theirs && theirs.value === here?.value,
          from_us: false,
          decision: x.decided.get(key) ?? null,
          offered: x.offered.includes(key),
          sent,
          stays: here && stays(here, x.firm, covers(x.firm, page)),
          answer: sent ? (x.answers.get(key) ?? null) : null,
          kept: x.kept.get(key) ?? null,
          they_keep: x.theyKeep.get(key) ?? null,
          to_do: theirs && toDo(x, theirs, mine) ? 'DECIDE' : answering(x, key) ? 'ANSWER' : null,
        }
      }),
    })
  }
  rows.sort((x, y) => kinds.indexOf(x.type) - kinds.indexOf(y.type) || groups.indexOf(x.group) - groups.indexOf(y.group) || +!x.ours - +!y.ours)
  return {
    profile: page ? ref(page.profile) : null,
    can_write: write,
    allowed: self.sharing,
    partners: write ? connected(page) : [],
    rows,
    threads: list.map((x) => ({
      ...shown(x),
      draft: {
        offered: x.offered,
        verdict: x.draft.verdict,
        verdict_reason: x.draft.verdict_reason,
        note: x.draft.note,
        withdrawn: x.draft.withdrawn !== null,
        label: 'AMBER',
        entries: content(x).go.length,
        mark: mark(x),
        held: [],
        changed: unsent(x),
        why_not: whyNot(x),
      },
      verdict_to_answer: objects(x),
      verdict_kept: x.kept.get('verdict') ?? null,
    })),
  }
}
const whyNot = (x: Thread) =>
  !self.sharing
    ? 'Sharing with other firms is off.'
    : x.firm.state !== 'ACTIVE'
      ? 'The connection with ' + x.firm.name + ' is ' + x.firm.state.toLowerCase() + '.'
      : x.firm.most
        ? null
        : 'Nothing may leave for ' + x.firm.name + ' yet.'
// Not a hash, but it changes when what would leave does.
function mark(x: Thread) {
  let n = 7
  for (const ch of JSON.stringify(content(x))) n = (n * 31 + ch.charCodeAt(0)) >>> 0
  return n.toString(16).padStart(64, '0')
}
function add(x: Thread, e: T.ShareEntry) {
  const a = x.page!,
    p = a.profile
  if (e.type === 'alias') a.aliases.push({ id: id(), value: e.value!, note: 'From ' + x.firm.name + '.' })
  else if (e.type === 'id') a.accounts.push(account(e.value!))
  else if (e.type === 'status') p.status = e.value as T.ProfileStatus
  else if (e.type === 'summary') p.summary = e.value!
  else if (e.type === 'role') p.roles.push(e.value!)
  else if (e.type === 'language') p.languages.push(e.value!)
  else if (e.type === 'claim') a.claims.push(claim(e.about!, e.value!, e.section!))
}
function take(x: Thread, keys: string[], user: T.User) {
  const taken = x.entries.filter((e) => keys.includes(e.key) && toDo(x, e, ours(x.page!)))
  for (const e of taken) {
    add(x, e)
    x.decided.set(e.key, { decision: 'TAKEN', reason: '', by: person(user), at: time(), changed: false })
  }
  return taken.map((e) => e.key)
}
const secret = () => Array.from({ length: 8 }, () => Array.from({ length: 4 }, () => 'ABCDEFGHJKLMNPQR'[randomInt(16)]).join('')).join('-')
const connection = (p: T.Partner): T.NewConnection => ({
  partner: p,
  invitation: 'correl8-invite-1.DEMO' + hex(firms.length + 9).repeat(3),
  secret: secret(),
})
export function sharing({ path, method, b, q, user }: Asked): Answer | undefined {
  const get = method === 'GET',
    [area, one, step] = path,
    write = user.role !== 'VIEWER'
  if (area === 'profiles' && step === 'sharing') {
    const page = pages.find((a) => a.profile.id === one)
    if (!page) return refuse(404, 'Not found', 'not_found')
    if (get) return send(board(threads.filter((x) => x.page === page), page, write))
    const f = firms.find((f) => f.id === b.partner_id)!,
      had = threads.find((x) => x.firm === f && x.page === page && !x.t.closed_at)
    if (!covers(f, page)) return refuse(409, unchosen)
    if (had) {
      had.offered = [...new Set([...had.offered, ...(b.keys as string[])])]
      return send({ id: had.t.id })
    }
    const x = thread(f, page.profile.display_name, [], page, { offered: b.keys as string[] })
    x.t.theirs = null
    x.t.started_by_us = true
    x.t.updated_at = time()
    threads.unshift(x)
    return send({ id: x.t.id })
  }
  if (area === 'partners') return partners(path, get, b, user)
  if (area !== 'sharing') return
  if (!one) {
    const all = threads.filter((x) => q.which === 'all' || waits(x)).map(shown)
    return send({ rows: all, total: all.length, allowed: self.sharing, partners: write ? connected() : [] } satisfies T.ShareList)
  }
  const x = threads.find((x) => x.t.id === one)
  if (!x) return refuse(404, 'Not found', 'not_found')
  const page = () => board([x, ...threads.filter((y) => y !== x && x.page && y.page === x.page && !y.t.closed_at)], x.page, write),
    by = { by: person(user), at: time() },
    reason = String(b.reason ?? '').trim()
  if (get && !step) return send(page())
  if (step === 'preview') {
    const now = content(x),
      word = (k: string) => (k === 'verdict' ? 'The profile as a whole' : ([...x.entries, ...now.go].find((e) => e.key === k)?.words ?? k))
    return send({
      partner: x.firm.name,
      title: now.go.length ? x.page!.profile.display_name : '',
      label: 'AMBER',
      mark: mark(x),
      why_not: whyNot(x),
      dropped:
        now.closed === null && x.draft.withdrawn === null
          ? had(x)
              .filter((e) => !now.go.some((y) => y.key === e.key))
              .map((e) => e.words)
          : [],
      held: [],
      entries: now.go.map((e) => ({ type: e.type, new: !had(x).some((y) => y.key === e.key && y.value === e.value), words: e.words, label: e.label, confidence: e.confidence ?? null, sources: e.sources ?? null })),
      answers: now.answers.map((a) => ({ ...a, words: word(a.key) })),
      kept: now.kept.map((k) => ({ ...k, words: word(k.key) })),
      verdict: x.draft.verdict && { value: x.draft.verdict, reason: x.draft.verdict_reason },
      note: x.draft.note,
      withdrawn: x.draft.withdrawn,
      closed: now.closed,
    } satisfies T.SharePreview)
  }
  if (['take', 'deny', 'keep', 'profile'].includes(step) && b.number !== x.t.theirs?.number)
    return refuse(409, x.firm.name + ' sent something new while you were reading, so nothing was changed. Look at it again.')
  x.t.updated_at = time()
  if (method === 'PATCH') {
    Object.assign(x.draft, b)
    return send(page())
  }
  if (step === 'offer') {
    x.offered = [...new Set([...x.offered.filter((k) => !((b.drop as string[]) ?? []).includes(k)), ...((b.add as string[]) ?? [])])]
    return send(page())
  }
  if (step === 'place') {
    x.page = pages.find((a) => a.profile.id === b.profile_id)
    return send(page())
  }
  if (step === 'profile') {
    x.page = profile(String(b.display_name || x.t.title), x.t.kind)
    Object.assign(x.page.profile, { subject_basis: b.subject_basis, owner: person(user), status: 'ACTIVE', work_state: 'DRAFT' })
    pages.push(x.page)
    return send({ profile_id: x.page.profile.id, taken: take(x, b.keys as string[], user), refused: [] })
  }
  if (step === 'take') {
    const taken = take(x, b.keys as string[], user)
    return taken.length ? send({ ...page(), taken, refused: [] }) : refuse(409, 'Nothing was added.')
  }
  if (step === 'deny') {
    for (const k of b.keys as string[]) x.decided.set(k, { decision: 'DENIED', reason, ...by, changed: false })
    return send(page())
  }
  if (step === 'undecide') {
    for (const k of b.keys as string[]) if (!x.kept.delete(k.replace(/^objection:/, ''))) x.decided.delete(k)
    return send(page())
  }
  if (step === 'keep') {
    x.kept.set(String(b.key), { reason, ...by })
    return send(page())
  }
  if (step === 'release') {
    if (whyNot(x)) return refuse(409, 'Nothing was sent. ' + whyNot(x))
    if (b.mark !== mark(x)) return refuse(409, 'Something changed since you looked at it, so nothing was sent. Look at it again, then send it.')
    x.sent = JSON.stringify(content(x))
    x.t.ours = said({
      number: (x.t.ours?.number ?? 0) + 1,
      entries: content(x).go.length,
      by: person(user),
      at: time(),
      written: time(),
      verdict: x.draft.verdict && { value: x.draft.verdict, reason: x.draft.verdict_reason },
      note: x.draft.note,
    })
    x.t.delivered = true
    return send(shown(x))
  }
  if (step === 'withdraw') {
    x.draft.withdrawn = reason
    x.offered = []
    return send(page())
  }
  if (step === 'close') {
    if (!x.t.ours && !x.t.theirs) threads.splice(threads.indexOf(x), 1)
    else Object.assign(x.t, { closed_at: time(), closed_reason: reason })
    return send({ closed: true })
  }
  if (step === 'reopen') {
    Object.assign(x.t, { closed_at: null, closed_reason: '' })
    return send(page())
  }
  return undefined
}
const members = (g: string) => pages.filter((a) => a.relationships.some((r) => r.direction === 'OUT' && r.other.id === g)).length
const counted = (f: T.Partner): T.Partner => ({ ...f, scope: f.scope.map((s) => ({ ...s, count: members(s.profile.id) })) })
function partners([, one, step]: string[], get: boolean, b: Record<string, unknown>, user: T.User): Answer {
  if (user.role !== 'ADMIN') return refuse(403, 'Only an administrator can do that.', 'refused')
  if (get) return send({ self, partners: firms.map(counted).sort((x, y) => +(x.state === 'ENDED') - +(y.state === 'ENDED')) } satisfies T.Partners)
  if (one === 'self') {
    if (step === 'sharing') {
      if (!user.master) return refuse(403, 'Only a master administrator can do that. Ask the person who answers for this installation.', 'refused')
      Object.assign(self, { sharing: !!b.on, sharing_at: time(), sharing_by: user.name })
    } else self.name = String(b.name)
    return send(self)
  }
  const most = (b.most ?? null) as T.MayLeave,
    picked = {
      everything: !!b.everything,
      scope: ((b.scope ?? []) as { profile_id: string; members?: boolean }[]).map((s) => ({
        profile: ref(pages.find((a) => a.profile.id === s.profile_id)!.profile),
        members: !!s.members,
      })),
    }
  if (!one) {
    const p = firm(String(b.name), firms.length + 5, {
      their_name: '',
      state: 'INVITED',
      most,
      ...picked,
      url: '',
      calls: 'THEY',
      confirmed_at: null,
      last_ok_at: null,
      fingerprint: null,
      expires_at: time(7),
      created_at: time(),
    })
    firms.push(p)
    return send(connection(p))
  }
  if (one === 'join') {
    if (!String(b.invitation).startsWith('correl8-invite-1.'))
      return refuse(400, 'That is not a whole invitation. Copy all of it: it starts with correl8-invite-1.', 'invalid')
    const p = firm(String(b.name || 'Spruce Desk'), firms.length + 5, { we_invited: false, state: 'WAITING', most, ...picked, confirmed_at: null })
    firms.push(p)
    return send(p)
  }
  const p = firms.find((f) => f.id === one)
  if (!p) return refuse(404, 'Not found', 'not_found')
  if (step === 'renew') {
    Object.assign(p, { state: 'INVITED', expires_at: time(7), ended_at: null })
    return send(connection(p))
  }
  if (step === 'confirm') Object.assign(p, { state: 'ACTIVE', confirmed_at: time(), last_ok_at: time() })
  else if (step === 'pause') p.state = 'PAUSED'
  else if (step === 'resume') p.state = 'ACTIVE'
  else if (step === 'same') p.follows = String(b.partner_id)
  else if (step === 'end') Object.assign(p, { state: 'ENDED', ended_at: time(), token_hint: null })
  else if (!step) Object.assign(p, { ...(b.name !== undefined && { name: b.name }), ...('most' in b && { most }), ...('scope' in b && picked) })
  return send(p)
}
