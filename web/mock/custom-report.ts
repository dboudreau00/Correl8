// Custom reports, and one invented profile with enough on it to choose from.
import type * as T from '../contract/types'
import { art } from './branding.ts'
import { paymentsOf } from './money.ts'
import {
  account,
  claim,
  day,
  details,
  id,
  item,
  meta,
  pages,
  person,
  profile,
  time,
  users,
  version,
} from './fixtures.ts'
import { style } from './style.ts'
meta.labels.report.CUSTOM ??= 'Custom report'
meta.labels.report_type.CUSTOM ??= 'Custom report'

const ferry = profile('ridge_ferry', 'INDIVIDUAL', ['ridgef', 'ferry.19'])
pages.push(ferry)
Object.assign(ferry.profile, {
  roles: ['Operator'],
  status: 'ACTIVE',
  work_state: 'COMPLETE',
  updated_at: time(-130),
  accounts_reviewed_at: time(-6),
  summary: 'Runs crossings for a small group and answers for its support channel.',
} satisfies Partial<T.ProfilePage['profile']>)
ferry.accounts = [account('@ridge__ferry'), account('ferry19@example.test')]
const draw = (width: number, height: number, ground: string, inside: string) => ({
  type: 'image/svg+xml',
  width,
  height,
  body: `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}"><rect width="${width}" height="${height}" fill="${ground}"/>${inside}</svg>`,
})
const hull = (x: number, y: number, k: number, a: string, b: string) =>
  `<g transform="translate(${x} ${y}) scale(${k})"><path d="M0 60h160l-30 50H30Z" fill="${a}"/><path d="M76 0v52H26Z" fill="${b}"/><path d="M86 14v38h40Z" fill="${a}"/></g>`
const words = (x: number, y: number, size: number, fill: string, text: string) =>
  `<text x="${x}" y="${y}" font-family="sans-serif" font-weight="700" font-size="${size}" fill="${fill}">${text}</text>`
const ink = '#1b2a33',
  foam = '#dbe7e4',
  rust = '#c4673a'
function shown(
  title: string,
  branding: T.BrandingKind | null,
  picture: ReturnType<typeof draw>,
  age: number,
  state: T.ItemState = 'LINKED',
) {
  const i = item(ferry, title, 'IMAGE', '', age, state)
  i.branding = branding
  i.occurred_at = time(-age - 1)
  art.set(i.id, picture)
  return i
}
const rules = item(
  ferry,
  'Crossing rules',
  'TEXT',
  'Pay the keeper first. Ask for the blue list. No names in the channel.',
  44,
  'SEALED',
)
item(ferry, 'rates_spring.csv', 'FILE', 'Route, fee, keeper. Nine rows.', 31, 'LINKED')
item(
  ferry,
  'Board thread on fees',
  'LINK',
  'Fees go up on Monday, see https://board.example/thread/19',
  27,
  'LINKED',
)
const ledgerDump = item(ferry, 'keepers_0311.zip', 'DUMP', 'Two matching entries.', 25, 'LINKED')
const row = item(ferry, 'Row 41', 'DUMP_MATCH', 'ridge_ferry, keeper, ferry19@example.test', 25, 'LINKED')
row.parent_id = ledgerDump.id
item(ferry, 'Row 388', 'DUMP_MATCH', 'ridge_ferry, night shift', 25, 'LINKED').parent_id = ledgerDump.id
const mark = shown(
  'Ferry mark',
  'LOGO',
  draw(640, 360, ink, hull(70, 125, 1, foam, rust) + words(270, 205, 52, foam, 'Ridge Ferry')),
  40,
  'SEALED',
)
shown('Channel picture', 'AVATAR', draw(512, 512, rust, hull(96, 140, 2, foam, ink)), 36)
shown(
  'Winter header',
  'BANNER',
  draw(1400, 320, foam, hull(80, 100, 1.2, ink, rust) + words(330, 205, 84, ink, 'NIGHT CROSSINGS')),
  22,
)
shown(
  'Support advert',
  'ADVERT',
  draw(
    720,
    1040,
    ink,
    hull(200, 120, 2, foam, rust) +
      words(110, 560, 62, foam, 'ASK THE KEEPER') +
      [620, 670, 720, 770]
        .map((y) => `<rect x="110" y="${y}" width="${480 - (y % 90)}" height="12" fill="${foam}"/>`)
        .join(''),
  ),
  18,
).classification = 'AMBER_STRICT'
shown('pier_photo.webp', null, draw(900, 600, '#8fa3a8', hull(360, 220, 1.6, ink, rust)), 9)
shown('Not theirs', 'LOGO', draw(300, 200, '#999', ''), 3, 'POSSIBLE')

const people = ['ridge_ferry', 'keeper_two', 'passer_by']
const lines = [
  'The list is open until noon.',
  'Who holds the second key?',
  'Ask the keeper, not here.',
  'Paid. Same account as before.',
  'I only came for the timetable.',
  'Crossing moved to Thursday.',
  'Confirmed.',
]
function talk(title: string, age: number, count: number, kind: string) {
  const i = item(ferry, title, 'CHAT', lines[0], age, 'LINKED')
  const said = Array.from({ length: count }, (_, n): T.ChatMessage => {
    const who = n % 11 === 4 ? 2 : n % 3 === 1 ? 1 : 0
    return {
      seq: n + 1,
      speaker_key: 'p' + who,
      speaker: people[who],
      at: new Date(Date.parse(i.captured_at) - (count - n) * 1500000).toISOString(),
      body: lines[(n * 5 + who) % lines.length],
      reply_to: null,
      incidental: who === 2,
    }
  })
  details.get(i.id)!.chat = {
    kind,
    messages: count,
    notes: [],
    speakers: people.map((name, n) => {
      const own = said.filter((m) => m.speaker_key === 'p' + n)
      return {
        key: 'p' + n,
        name,
        messages: own.length,
        first_at: own[0]?.at ?? null,
        last_at: own.at(-1)?.at ?? null,
        incidental: n === 2,
        profile: null,
      }
    }),
  }
  chats.set(i.id, said)
  return i
}
const chats = new Map<string, T.ChatMessage[]>()
const channel = talk('Keepers channel', 12, 640, 'Group')
talk('Direct messages', 7, 46, 'Private')
ferry.claims = [
  { ...claim('Role', 'Runs the crossings', 'OVERVIEW', rules), key_judgement: true },
  { ...claim('Support', 'Answers for the support channel', 'ACTIVITY', channel), key_judgement: true },
  claim('Own mark', 'Uses the ferry mark on two boards', 'ACTIVITY', mark),
  claim('Listed', 'Named as a keeper in a leaked list', 'GROUPS', row),
  { ...claim('Trust', 'Takes payment first', 'BEHAVIOUR', rules), stance: 'OBSERVED' },
]
ferry.notes.push({
  id: id(),
  body: 'Check the March list against the thread.',
  by: person(users[0]),
  at: time(-9),
})
const finished = version(ferry, person(users[1]))
Object.assign(finished, {
  state: 'COMPLETE',
  created_at: time(-5),
  can_report: ['ACTOR', 'ONE_PAGE', 'STIX', 'EVIDENCE_PACK'],
  reviews: [
    {
      kind: 'INDEPENDENT',
      decision: 'APPROVED',
      note: 'Read against the originals.',
      by: person(users[2]),
      at: time(-4),
    },
  ],
} satisfies Partial<T.VersionDetail>)
ferry.versions.push(finished)

const templates: (T.ReportTemplate & { by: string })[] = [
  {
    id: id(),
    name: 'Partner brief',
    parts: ['SUMMARY', 'KEY_JUDGEMENTS', 'IDENTIFIERS', 'BRANDING', 'GAPS'],
    recipient: 'Partner desk',
    introduction: '',
    appendix_kinds: ['BRANDING'],
    shared: true,
    mine: false,
    by: users[1].id,
  },
]
const levels: T.Tlp[] = ['CLEAR', 'GREEN', 'AMBER', 'AMBER_STRICT', 'RED']
const most = 500
function options(a: T.ProfilePage, v: T.VersionDetail, user: T.User): T.ReportOptions {
  const cited = new Set(v.claims.flatMap((c) => c.items.map((i) => i.id)))
  const appendices = a.items
    .filter(
      (i) =>
        ['LINKED', 'SEALED'].includes(i.state) &&
        !i.purged_at &&
        levels.indexOf(i.classification) <= levels.indexOf(user.clearance),
    )
    .map((i): T.AppendixChoice => {
      const chat = i.kind === 'CHAT' ? details.get(i.id)!.chat : null
      return {
        item_id: i.id,
        title: i.title,
        kind: i.kind,
        state: i.state,
        branding: i.branding,
        classification: i.classification,
        occurred_at: i.occurred_at,
        captured_at: i.captured_at,
        excerpt: i.excerpt,
        has_image: i.has_image,
        cited: cited.has(i.id),
        chat: chat && {
          messages: chat.messages,
          speakers: chat.speakers.map(({ key, name, messages, incidental }) => ({
            key,
            name,
            messages,
            incidental,
            mask: incidental ? 'Speaker ' + (people.indexOf(name) + 1) : null,
          })),
        },
      }
    })
  const claims = (section: T.ClaimSection) => v.claims.filter((c) => c.section === section).length
  const part = (
    key: T.ReportPart,
    label: string,
    count: number | null,
    why = '',
  ): T.ReportOptions['parts'][number] => {
    const on = [
      'SUMMARY',
      'KEY_JUDGEMENTS',
      'IDENTIFIERS',
      'BRANDING',
      'TIMELINE',
      'PAYMENTS',
      'GROUPS',
      'CAPABILITY',
      'STYLE',
      'ATTRIBUTION',
      'GAPS',
    ].includes(key)
    return {
      key,
      label,
      count,
      why,
      available: !why,
      on: on && !why,
      group: on ? 'STANDARD' : 'EXTRA',
      needs_reason: ['BEHAVIOUR', 'IDEOLOGY', 'IDENTITY'].includes(key),
    }
  }
  const restricted = (section: T.RestrictedSection, label: string) =>
    part(
      section,
      label,
      claims(section) || null,
      v.state === 'WORKING'
        ? 'A working copy never holds it.'
        : !user.sections.includes(section)
          ? 'You are not cleared for it.'
          : claims(section)
            ? ''
            : 'This version holds none.',
    )
  return {
    parts: [
      part('SUMMARY', 'Summary', null),
      part('KEY_JUDGEMENTS', 'Key judgements', v.claims.filter((c) => c.key_judgement).length),
      part('IDENTIFIERS', 'Identifiers', a.accounts.length),
      part('BRANDING', 'Branding', a.items.filter((i) => i.branding && i.state !== 'POSSIBLE').length),
      part('TIMELINE', 'Timeline', claims('ACTIVITY')),
      part('PAYMENTS', 'Payments', paymentsOf(a.profile.id).filter((p) => p.counts).length),
      part('GROUPS', 'Groups and associates', a.relationships.length),
      part('CAPABILITY', 'Capability', claims('CAPABILITY')),
      part(
        'STYLE',
        'Typing signature',
        null,
        style(a).sources.words >= 1000 ? '' : 'The typing signature has not been run.',
      ),
      part('ATTRIBUTION', 'Attribution', a.attribution.hypotheses.length),
      part('GAPS', 'What is not known', null),
      restricted('BEHAVIOUR', 'Behaviour'),
      restricted('IDEOLOGY', 'Ideology and motivation'),
      restricted('IDENTITY', 'Identity'),
      part('REASONING', 'Reasoning behind each grade', v.claims.filter((c) => c.rationale).length),
      part('NOTES', 'Analyst notes', a.notes.length),
      part('SOURCES', 'Source addresses', a.items.filter((i) => i.source_url).length),
      part('IMAGE_DETAILS', 'Picture details', appendices.filter((i) => i.has_image).length),
      part('REJECTED', 'Ruled-out evidence', a.items.filter((i) => i.state === 'RULED_OUT').length),
      part('CUSTODY', 'Custody log', null),
    ],
    fixed: [
      'Cover with its label',
      'Review line',
      'Evidence register',
      'Confidence scale',
      'Note that this is a selection',
    ],
    appendices,
    classification: v.classification,
    templates: templates.filter((t) => t.shared || t.by === user.id).map((t) => template(t, user)),
  }
}
const template = ({ by, ...t }: (typeof templates)[number], user: T.User): T.ReportTemplate => ({
  ...t,
  mine: by === user.id,
})
function problems(b: T.CustomReport, o: T.ReportOptions) {
  const wrong: string[] = []
  if (b.title.length < 3 || b.title.length > 120) wrong.push('The title needs 3 to 120 characters.')
  for (const key of b.parts)
    if (!o.parts.find((p) => p.key === key)?.available) wrong.push('A part cannot be included: ' + key)
  if (b.appendices.length > 40) wrong.push('At most 40 appendices.')
  let names = false
  for (const x of b.appendices) {
    const found = o.appendices.find((i) => i.item_id === x.item_id)
    if (!found) wrong.push('An appendix is not in this version.')
    else if (found.chat) {
      const held = chosen(x, details.get(x.item_id)!.chat!)
      if (!held.length || held.length > most) wrong.push(found.title + ': choose 1 to 500 messages.')
      names ||= !!x.chat?.show_incidental
    }
  }
  if ((names || b.parts.some((k) => o.parts.find((p) => p.key === k)?.needs_reason)) && !b.reason?.trim())
    wrong.push('Say why the restricted parts are included.')
  return wrong
}
function chosen(x: T.CustomAppendix, chat: NonNullable<T.ItemDetail['chat']>) {
  const all = chats.get(x.item_id) ?? Array.from({ length: chat.messages }, () => undefined)
  return all.filter(
    (m) =>
      !m ||
      !x.chat ||
      (m.seq >= (x.chat.from_seq ?? 0) &&
        m.seq <= (x.chat.to_seq ?? Infinity) &&
        (!x.chat.speakers || x.chat.speakers.includes(m.speaker_key))),
  )
}
type Asked = {
  path: string[]
  method?: string
  b: unknown
  q: Record<string, string>
  user: T.User
  downloads: Map<string, string>
}
type Answer = { body?: unknown; status?: number }
const refuse = (
  status: number,
  code: T.ApiError['error']['code'],
  message: string,
  reasons: string[] = [],
): Answer => ({ status, body: { error: { code, message, reasons } } satisfies T.ApiError })
/** What this file answers. Nothing for everything else. */
export function customReports({
  path: [area, key, sub, last],
  method,
  b,
  q,
  user,
  downloads,
}: Asked): Answer | undefined {
  const post = method === 'POST',
    absent = refuse(404, 'not_found', 'That record does not exist, or you cannot open it.')
  if (area === 'items' && sub === 'messages' && chats.has(key)) {
    const rows = chats
        .get(key)!
        .filter((m) => !q.speaker || m.speaker_key === q.speaker)
        .filter((m) => !q.q || m.body.toLowerCase().includes(q.q.toLowerCase())),
      start = Number(q.offset) || 0
    return {
      body: { rows: rows.slice(start, start + Math.min(200, Number(q.limit) || 50)), total: rows.length },
    }
  }
  if (area === 'report-templates') {
    if (post) {
      const { share_words, ...asked } = b as Omit<T.ReportTemplate, 'id' | 'mine'> & { share_words?: boolean },
        t = { ...asked, id: id(), mine: true, by: user.id }
      if (!t.name.trim()) return refuse(400, 'invalid', 'Give it a name.')
      if (t.shared && (t.recipient || t.introduction) && !share_words)
        return refuse(400, 'invalid', 'Everybody with an account could read the recipient and the introduction.')
      templates.push(t)
      return { body: template(t, user) }
    }
    if (method === 'DELETE') {
      const at = templates.findIndex((t) => t.id === key && t.by === user.id)
      if (at < 0) return absent
      templates.splice(at, 1)
      return {}
    }
    return { body: templates.filter((t) => t.shared || t.by === user.id).map((t) => template(t, user)) }
  }
  const working = area === 'profiles' && sub === 'versions' && last === 'working' && post,
    a = pages.find((p) =>
      working ? p.profile.id === key : area === 'versions' && p.versions.some((v) => v.id === key),
    )
  if (working && a) {
    const v = version(a, person(user))
    Object.assign(v, {
      state: 'WORKING',
      purpose: 'WORKING',
      claims: v.claims.filter((c) => !['BEHAVIOUR', 'IDEOLOGY', 'IDENTITY'].includes(c.section)),
    })
    a.versions.unshift(v)
    return { body: v }
  }
  const v = a?.versions.find((x) => x.id === key) as T.VersionDetail | undefined,
    making = post && sub === 'reports' && last === 'custom'
  if (!a || !v || !(making || sub === 'report-options')) return
  if (user.role === 'VIEWER') return absent
  if (!['COMPLETE', 'WORKING'].includes(v.state))
    return refuse(409, 'conflict', 'This version is not finished.')
  const o = options(a, v, user)
  if (!making) return { body: o }
  const report = b as T.CustomReport,
    wrong = problems(report, o)
  if (wrong.length) return refuse(400, 'invalid', 'The report was not made.', wrong)
  const parts = o.parts.filter((p) => report.parts.includes(p.key)),
    text = [
      ...(v.state === 'WORKING' ? ['WORKING COPY'] : []),
      report.title,
      report.recipient,
      report.introduction,
      ...parts.map((p) => p.label),
      'Left out: ' +
        o.parts
          .filter((p) => p.available && !parts.includes(p))
          .map((p) => p.label)
          .join(', '),
      report.reason ?? '',
      ...report.appendices.map((x, n) => {
        const i = o.appendices.find((c) => c.item_id === x.item_id)!
        return [
          'Appendix ' + (n + 1),
          i.title,
          x.note,
          ...(i.chat
            ? [chosen(x, details.get(x.item_id)!.chat!).length + ' of ' + i.chat.messages + ' messages']
            : []),
        ].join(' · ')
      }),
    ].join('\n'),
    made: T.ReportRow = {
      id: id(),
      profile: v.profile,
      version: v.number,
      type: 'CUSTOM',
      sections: parts.filter((p) => p.needs_reason).map((p) => p.key),
      classification:
        levels[
          Math.max(
            ...[
              v.classification,
              ...report.appendices.map(
                (x) => o.appendices.find((c) => c.item_id === x.item_id)!.classification,
              ),
            ].map((c) => levels.indexOf(c)),
          )
        ],
      sha256: 'demo-custom-report',
      size: text.length,
      filename: 'demo-v' + v.number + '-custom.pdf',
      locked_until: day(1825),
      superseded_at: null,
      superseded_reason: null,
      created_by: person(user),
      created_at: time(),
    }
  downloads.set(made.id, text)
  a.reports.unshift(made)
  return { body: made }
}
