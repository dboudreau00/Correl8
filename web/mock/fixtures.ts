import type * as T from '../contract/types'
import { vocabulary } from './vocabulary.ts'
export const id = () => crypto.randomUUID() as string
export const time = (days = 0) => new Date(Date.now() + days * 86400000).toISOString()
export const day = (days = 0) => time(days).slice(0, 10)
export const meta: T.Meta = {
  version: '1',
  ...vocabulary,
  policy: {
    version: '1.2',
    possible_days: 90,
    sealed_days: 365, report_days: 1825,
    stale_claim_days: 180,
    minimum_words: 1000,
    sufficient_words: 5000,
  },
  max_upload_bytes: 33554432,
  files_accepted: true,
  link_capture: false,
  source_url: 'https://github.com/dboudreau00/Correl8',
}
const roles: T.Role[] = ['ADMIN', 'ANALYST', 'REVIEWER', 'VIEWER', 'ANALYST', 'ADMIN', 'ADMIN']
export const users: T.UserRow[] = roles.map((role, i) => ({
  id: id(),
  role,
  name: ['Dana Birch', 'Ari Reed', 'Nell Vale', 'Bo Flint', 'Sam Quill', 'Kim Frost', 'Robin Vane'][i],
  email: ['admin', 'analyst', 'reviewer', 'viewer', 'change', 'intake', 'first'][i] + '@example.test',
  clearance: i === 3 ? 'AMBER' : 'RED',
  sections: i === 3 ? [] : ['BEHAVIOUR', 'IDEOLOGY', 'IDENTITY'],
  is_active: true,
  last_sign_in: time(-1),
  created_at: time(-90),
  // The first account is the master administrator, as on a real installation.
  is_master: i === 0,
  last_address: '192.0.2.' + (10 + i),
  failed_day: i === 3 ? 5 : 0,
  locked_until: i === 3 ? time(0.01) : null,
}))
/** For these two nobody has declared anything yet, and the last one is the first ever to sign in. */
export const undeclared = (u: { email: string }) => /^(intake|first)@/.test(u.email)
export const isFirst = (u: { id: string }) => u.id === users[6].id
export const person = (u: T.PersonRef): T.PersonRef => ({ id: u.id, name: u.name })
export const dana = person(users[0])
export function ref({ id, display_name, kind, classification }: T.ProfileRef): T.ProfileRef {
  return { id, display_name, kind, classification }
}
// The kinds the demonstration values have. Anything else has to be said by the analyst, as with the server.
export const kindOf = (value: string) =>
  /^[0-9A-F]{40}$/i.test(value)
    ? 'PGP_FPR'
    : /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(value)
      ? 'EMAIL'
      : /^@[a-z]\w{4,31}$/i.test(value)
        ? 'TELEGRAM_USER'
        : /^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:example|test)$/i.test(value)
          ? 'DOMAIN'
          : // Wallets by their look alone. The server works out their checksums as well.
            (/^bc1[a-z0-9]{20,60}$/.test(value) && 'BTC_ADDR') ||
            (/^0x[0-9a-f]{40}$/i.test(value) && 'ETH_ADDR') ||
            (/^T[1-9A-HJ-NP-Za-km-z]{33}$/.test(value) && 'TRON_ADDR') ||
            (/^0x[0-9a-f]{64}$/i.test(value) && 'TXID') ||
            (/^(?:\d{1,3}\.){3}\d{1,3}$/.test(value) && 'IPV4') ||
            undefined
export function account(value: string, type = kindOf(value) ?? 'TELEGRAM_USER'): T.Account {
  const t = meta.identifier_types.find((t) => t.key === type)!
  return {
    id: id(),
    value,
    type,
    type_label: t.label,
    strong: t.strong,
    norm: type === 'PGP_FPR' ? value.toUpperCase() : value.toLowerCase(),
    platform: '',
    control: 'OBSERVED',
    first_seen: null,
    last_seen: null,
    note: '',
    item_id: null,
    held_by: 'ACTOR',
    holder: '',
    belongs_to: '',
    cluster: '',
    shared_with: [],
  }
}
export function profile(
  display_name: string,
  kind: T.ProfileKind = 'INDIVIDUAL',
  aliases: string[] = [],
): T.ProfilePage {
  const profile: T.ProfilePage['profile'] = {
    id: id(),
    kind,
    display_name,
    aliases: aliases.slice(0, 5),
    alias_count: aliases.length,
    classification: 'AMBER',
    status: 'UNKNOWN',
    work_state: 'DRAFT',
    roles: [],
    languages: [],
    tags: [],
    groups: [],
    member_count: kind === 'GROUP' ? 0 : null,
    owner: dana,
    completeness: 0,
    attribution: null,
    possibles: 0,
    first_seen: null,
    last_seen: null,
    updated_at: time(),
    avatar: false,
    summary: '',
    subject_basis: 'Named in the fictional Atlas roster.',
    visibility: 'TEAM',
    created_at: time(-90),
    created_by: dana,
    case_reference: '',
    legal_basis: '',
    officer_in_case: '',
    reopened_reason: null,
    accounts_reviewed_at: null,
    merged_into: null,
    merges: [],
    can_write: true,
    can_manage: true,
  }
  return {
    profile,
    aliases: aliases.map((value) => ({ id: id(), value, note: '' })),
    accounts: [],
    items: [],
    claims: [],
    relationships: [],
    payments: [],
    forums: [],
    notes: [],
    tasks: [],
    assessments: [],
    gates: [],
    versions: [],
    reports: [],
    imports: [],
    behaviour: [],
    ideology: { motivations: [] },
    attribution: { hypotheses: [], identity_locked: false },
    sharing: 0,
  }
}
export const pages: T.ProfilePage[] = [
  'bit_forge',
  'тихий_порт',
  'bit_lathe',
  'moss_byte',
  'glass_finch',
  'zero_socket',
  'frost_line',
  'quartz.8',
  'noon_shift',
].map((n, i) => {
  const a = profile(
    n,
    'INDIVIDUAL',
    [
      ['forge.b1', 'b1tforge', 'forge_07'],
      ['tihiy.port'],
      ['lathe_08'],
      ['moss.b'],
      ['glass.2'],
      [],
      ['fr0st'],
      ['qtz'],
      ['noon_7'],
    ][i],
  )
  Object.assign(a.profile, {
    roles: [['Access broker', 'Operator', 'Developer', 'Recruiter', 'Affiliate'][i % 5]],
    languages: i % 2 ? ['RU'] : ['RU', 'EN'],
    status: i % 4 === 3 ? 'DORMANT' : 'ACTIVE',
    owner: person(users[i % 3]),
    last_seen: day(-2 - i),
    updated_at: time(-i),
    work_state: i === 0 ? 'REOPENED' : 'WORKING',
    reopened_reason: i === 0 ? '“Role” dropped to moderate because a source was ruled out' : null,
    attribution: i === 0 ? 'LOW' : i === 1 ? 'MODERATE' : null,
    accounts_reviewed_at: time(-4),
  })
  a.accounts = [account('@' + n.replace('_', '__'))]
  return a
})
const [forge, port, lathe] = pages
const groups = ['North Loom', 'Paper Orbit', 'Cinder Club', 'Quiet Relay', 'Tin Prism'].map((name, i) => {
  const g = profile(name, 'GROUP')
  Object.assign(g.profile, {
    status: 'ACTIVE',
    work_state: 'WORKING',
    last_seen: day(-i - 1),
    updated_at: time(-i - 1),
  })
  return g
})
pages.push(...groups)
export function tie(
  name: string,
  other?: T.ProfileRef,
  type = 'MEMBER_OF',
  role = 'Affiliate',
): T.Relationship {
  return {
    id: id(),
    type,
    label: meta.relationship_types.find((t) => t.key === type)!.label,
    direction: 'OUT',
    other: { name, id: other?.id ?? null, kind: other?.kind ?? null },
    role,
    sign: meta.relationship_types.find((t) => t.key === type)!.sign,
    valid_from: day(-40),
    valid_to: null,
    suggested: false,
    explanation: '',
    claim: null,
  }
}
pages.slice(0, 9).forEach(({ profile: p, relationships }, i) => {
  const g = groups[i % 3]
  p.groups.push({ id: g.profile.id, name: g.profile.display_name, role: p.roles[0] })
  relationships.push(tie(g.profile.display_name, g.profile, 'MEMBER_OF', p.roles[0]))
  g.relationships.push({
    ...tie(p.display_name, p, 'MEMBER_OF', p.roles[0]),
    label: 'has member',
    direction: 'IN',
  })
})
forge.relationships.push(
  {
    ...tie('bit_lathe', lathe.profile, 'VOUCHED_FOR', ''),
    suggested: true,
    explanation: 'Two shared references in the same thread.',
  },
  tie('cobalt_9', undefined, 'RIVAL_OF', ''),
)
forge.profile.summary =
  'Brokers access for North Loom. Posts in Russian and English under several related handles. The latest roster places the account in the group’s intake team.'
forge.accounts.unshift(account('loom.07@example.test'), account('C0FFEE00C0FFEE00C0FFEE00C0FFEE00C0FFEE00'))
lathe.accounts.push(account('loom.07@example.test'))
forge.accounts[0].shared_with = [ref(lathe.profile)]
lathe.accounts[1].shared_with = [ref(forge.profile)]
forge.notes.push({
  id: id(),
  body: 'Check the roster dates against the original post.',
  by: dana,
  at: time(-1),
})
export const ledger: T.LedgerRow[] = [
  ['PROFILE_CREATED', 'Profile created', {}],
  [
    'ITEM_LINKED',
    'Item accepted',
    { was: 'POSSIBLE', relevance: 'MODERATE', reason: 'Handle matches the roster.' },
  ],
  ['ACCOUNTS_REVIEWED', 'Accounts reviewed', {}],
  ['CLAIM_LOWERED', 'Grade lowered', { was: 'HIGH', now: 'MODERATE', reason: 'a source was ruled out' }],
]
  .map(([action, label, detail], i) => ({
    seq: i + 1,
    at: time(i - 5),
    actor: dana.name,
    actor_id: dana.id,
    actor_email: users[0].email,
    action: action as string,
    label: label as string,
    profile: ref(forge.profile),
    object_type: 'profile',
    object_id: forge.profile.id,
    object: { type: 'profile', id: forge.profile.id, label: forge.profile.display_name },
    address: '192.0.2.10',
    session: null,
    detail: detail as Record<string, unknown>,
  }))
  .reverse()
export const custody = (row: T.LedgerRow): T.CustodyRow => ({ ...row, hash: 'demo-row-hash-' + row.seq, report: null })
export const details = new Map<string, T.ItemDetail>()
export function item(
  a: T.ProfilePage,
  title: string,
  kind: T.ItemKind = 'TEXT',
  text = '',
  age = 0,
  state: T.ItemState = 'POSSIBLE',
) {
  const created = time(-age),
    sealed = state === 'SEALED',
    possible = state === 'POSSIBLE'
  const c: T.ItemCard = {
    id: id(),
    profile_id: a.profile.id,
    parent_id: null,
    kind,
    state,
    title,
    excerpt: text.slice(0, 120),
    source_url: null,
    relevance: possible ? null : 'MODERATE',
    relevance_reason: possible ? '' : 'Handle matches the roster.',
    classification: a.profile.classification,
    pinned: false,
    branding: null,
    processing: 'DONE',
    processing_note: '',
    has_image: kind === 'IMAGE',
    children: 0,
    identifiers: 0,
    sources_shared_with: 0,
    captured_at: created,
    occurred_at: null,
    sealed_at: sealed ? created : null,
    retention_until: possible ? time(90 - age) : null,
    purged_at: null,
    integrity_failed: false,
    created_by: dana,
    created_at: created,
    exhibit_ref: '',
    occurred_offset: null,
    original_deleted: false,
  }
  a.items.unshift(c)
  const d: T.ItemDetail = {
    ...c,
    profile: ref(a.profile),
    description: '',
    text,
    text_truncated: false,
    sha256: 'demo-sha256-' + c.id,
    blake3: 'demo-blake3-' + c.id,
    size: 128,
    media_type: 'text/plain',
    filename: ['FILE', 'DUMP', 'IMAGE'].includes(kind) ? title : null,
    name_received: null,
    receipt: 'Correl8 intake receipt\nItem: ' + title + '\nSize: 128 bytes\nSHA-256: demo-sha256-' + c.id + '\nLedger row: 2\n',
    acquisition: ['FILE', 'DUMP', 'IMAGE', 'CHAT'].includes(kind) ? 'MANUAL_UPLOAD' : 'PASTED',
    provenance_class: kind === 'CHAT' ? 'OPEN_GROUP' : null,
    authority: null,
    written_by_subject: false,
    can_write: true,
    sealed_by: sealed ? dana : null,
    locked_until: sealed ? time(365 - age) : null,
    found: [],
    image: null,
    chat: null,
    dump: null,
    checks: [],
    used_by: [],
    events: [],
    custody: ledger.slice(-2).map(custody),
    custody_total: 2,
    custody_first: [],
  }
  details.set(c.id, d)
  return c
}
export const demo = { forge, port, lathe, frost: pages[6], loom: groups[0], orbit: groups[1], relay: groups[3] }
const sealed = item(
  forge,
  'Intake roster',
  'TEXT',
  'Meet at noon. Use escrow. Wait for confirmation.',
  30,
  'SEALED',
)
const chat = item(
  forge,
  'North Loom channel',
  'CHAT',
  'Three messages from the intake channel.',
  8,
  'LINKED',
)
details.get(chat.id)!.chat = {
  kind: 'Group',
  messages: 3,
  notes: [],
  speakers: ['bit_forge', 'tin_echo'].map((name, i) => ({
    name,
    key: String(i),
    messages: i ? 1 : 2,
    first_at: time(-4),
    last_at: time(-2),
    incidental: false,
    profile: i ? null : ref(forge.profile),
  })),
}
const dump = item(forge, 'roster_0412.zip', 'DUMP', 'One matching entry in the April roster.', 82)
dump.children = 1
details.get(dump.id)!.dump = {
  files: [{ path: 'roster.csv', lines: 4210334, matches: 1, note: '' }],
  lines: 4210334,
  matched: 1,
  needles: ['bit_forge'],
  skipped: ['bf'],
  truncated: false,
  original_deleted: false,
}
item(forge, 'Row 872', 'DUMP_MATCH', 'bit_forge, intake', 8).parent_id = dump.id
const img = item(forge, 'desk_02.webp', 'IMAGE', 'Photograph from the public channel.', 4)
details.get(img.id)!.image = {
  width: 320,
  height: 180,
  format: 'WebP',
  exif: { GPS: '0.00, 0.00', Camera: 'Demo camera' },
  ocr_state: 'done',
}
item(forge, 'Forum announcement', 'LINK', 'New intake hours posted by @bit__forge.', 2).source_url =
  'https://board.example/thread/8'
item(port, 'Harbour notes', 'TEXT', 'A reference to the former operator.', 86)
item(lathe, 'Shift schedule', 'FILE', 'List of active operators.', 11)
export function claim(
  label: string,
  value: string,
  section: T.ClaimSection = 'OVERVIEW',
  support?: T.ItemCard,
): T.Claim {
  return {
    id: id(),
    section,
    label,
    value,
    stance: null,
    key_judgement: false,
    confidence: support ? 'MODERATE' : null,
    reliability: support ? 'B' : null,
    credibility: support ? '2' : null,
    basis: support ? 'DIRECT_OBSERVATION' : null,
    rationale: support ? 'Listed in the original roster.' : '',
    graded_by: support ? dana : null,
    graded_at: support ? time(-3) : null,
    second_review: null,
    cap: support ? 'MODERATE' : null,
    cap_reasons: [support ? 'One independent source.' : 'Nothing supports this yet'],
    to_raise: ['Add another independent source.'],
    may_raise: false,
    lowered_from: null,
    lowered_reason: null,
    has_open_contradiction: false,
    contradiction_note: null,
    stale: false,
    last_reviewed_at: time(-3),
    observed_at: null,
    valid_from: null,
    valid_to: null,
    classification: 'AMBER',
    techniques: [],
    items: support ? [{ ...support, role: 'SUPPORTS', note: '' }] : [],
    hidden_items: 0,
    created_at: time(-7),
  }
}
forge.claims = [
  {
    ...claim('Role', 'Initial access broker', 'OVERVIEW', sealed),
    key_judgement: true,
    hidden_items: 2,
    lowered_from: 'HIGH',
    lowered_reason: 'a source was ruled out',
  },
  {
    ...claim('Affiliation', 'North Loom intake team', 'GROUPS', chat),
    key_judgement: true,
    stance: 'OBSERVED',
  },
  claim('Languages', 'Russian and English', 'OVERVIEW', chat),
  { ...claim('Active hours', '08:00 to 15:00 UTC', 'ACTIVITY', sealed), stale: true },
  claim('Region', 'Unconfirmed', 'ATTRIBUTION'),
  { ...claim('Trust', 'Uses escrow', 'BEHAVIOUR', sealed), stance: 'OBSERVED' },
  { ...claim('Motivation', 'We work for a share.', 'IDEOLOGY', chat), stance: 'STATED' },
]
forge.behaviour = [
  {
    id: id(),
    dimension: 'TRUST',
    statement: 'Uses escrow for first exchanges.',
    mode: 'OBSERVED',
    counter_evidence: 'One exchange used a direct transfer.',
    excerpts: ['Meet at noon.', 'Use escrow.', 'Wait for confirmation.'].map((quote) => ({
      quote,
      item_id: sealed.id,
      item_title: sealed.title,
      said_at: sealed.created_at,
    })),
    claim: forge.claims[5],
  },
]
forge.ideology = {
  motivations: [
    { id: id(), value: 'personal-gain', label: 'Personal gain', rank: 'PRIMARY', claim: forge.claims[6] },
  ],
}
forge.attribution.hypotheses = ['One operator', 'Shared account'].map((statement, i) => ({
  id: id(),
  statement,
  names_person: false,
  status: 'OPEN',
  reason: '',
  stances: { [sealed.id]: i ? 'INCONSISTENT' : 'CONSISTENT' },
  inconsistent: i,
  unanswered: 1,
}))
;[forge, port].forEach((a, i) =>
  a.tasks.push({
    id: id(),
    profile: ref(a.profile),
    title: i ? 'Review the harbour notes' : 'Verify the second alias',
    due: day(i + 1),
    assignee: dana,
    done_at: null,
  }),
)
export const events: T.EventDetail[] = [
  'North Loom opens recruitment',
  'Paper Orbit changes its name',
  'Dispute over an escrow payment',
  'Cinder Club roster published',
].map((title, i) => ({
  id: id(),
  title,
  kind: (['RECRUITMENT', 'REBRAND', 'DISPUTE', 'LEAK'] as const)[i],
  starts_on: day(-i * 4 - 1),
  ends_on: null,
  precision: 'DAY',
  summary: i ? 'Recorded in the public channel.' : 'Intake reopened for two operator roles.',
  location: '',
  classification: 'AMBER',
  confidence: 'MODERATE',
  items: 1,
  starts_time: null,
  ends_time: null,
  utc_offset: null,
  when: '',
  participants: [
    { profile: ref(pages[i].profile), name: pages[i].profile.display_name, part: 'Participant' },
    { profile: null, name: 'tin_echo', part: 'Witness' },
  ],
  created_by: dana,
  updated_at: time(-i),
  evidence: [sealed],
  rationale: 'Original post reviewed.',
  reliability: 'B',
  credibility: '2',
  can_write: true,
  cap: 'MODERATE',
  cap_reasons: ['It has one independent source.'],
  to_raise: ['Add a source with a different origin. Reposts of the same material count once.'],
}))
export function version(a: T.ProfilePage, author = dana): T.VersionDetail {
  return {
    id: id(),
    profile: ref(a.profile),
    number: a.versions.length + 1,
    purpose: 'ACTOR',
    state: 'IN_REVIEW',
    names_person: false,
    author,
    created_at: time(),
    policy_version: '1.2',
    content_sha256: 'demo-version',
    classification: a.profile.classification,
    overrides: [],
    reviews: [],
    review: { allowed: 'INDEPENDENT', why: '' },
    claims: structuredClone(a.claims),
    gates: structuredClone(a.gates),
    sections: [...new Set(a.claims.map((c) => c.section))],
    withheld: [],
    can_report: [],
    cannot_report: [],
    unreviewed: [],
  }
}
port.claims.push(
  claim(
    'Activity',
    'Posted the harbour notes',
    'ACTIVITY',
    item(port, 'Original note', 'TEXT', 'Harbour', 21, 'SEALED'),
  ),
)
port.versions.push(version(port, person(users[1])))
port.profile.work_state = 'IN_REVIEW'
export const alerts: T.Alert[] = [
  'Role dropped to moderate.',
  'loom.07@example.test is held by bit_forge and by bit_lathe.',
  'A version is ready for review.',
  'loom.07@example.test, held by bit_lathe, is mentioned in Forum announcement on bit_forge.',
].map((message, i) => ({
  id: id(),
  kind: 'PROFILE',
  message,
  profile: ref(i === 2 ? port.profile : forge.profile),
  other: i === 1 ? ref(lathe.profile) : null,
  item_id: i === 3 ? forge.items.find((x) => x.kind === 'LINK')!.id : null,
  read: false,
  at: time(-i),
}))
const big = profile('archive_400'),
  roster = profile('Long Roster', 'GROUP'),
  failed = profile('hash_check'),
  merged = profile('old_forge'),
  deleted = profile('purged_record')
for (let i = 1; i <= 400; i++) item(big, 'Exhibit ' + i, 'TEXT', 'Sample ' + i, 5, 'LINKED')
big.claims = Array.from({ length: 90 }, (_, i) => claim('Claim ' + (i + 1), 'Sample observation'))
roster.relationships = Array.from({ length: 300 }, (_, i) => tie('member_' + i))
big.relationships = roster.relationships.slice(0, 200).map((t) => ({ ...t, id: id() }))
merged.profile.merged_into = ref(forge.profile)
item(failed, 'altered.txt', 'FILE', 'Mismatch', 1, 'LINKED').integrity_failed = true
Object.assign(item(deleted, 'expired.txt', 'FILE', '', 100), { purged_at: time(-1), retention_until: null })
pages.push(
  ...[
    'empty_page',
    'mixed_ЖΩ',
    '*{}#?!',
    'x'.repeat(200),
    'left\u202eright\u0001',
    '<img src=x onerror=alert(1)>',
    '=HYPERLINK("example.test")',
  ].map((s) => profile(s)),
  big,
  roster,
  failed,
  merged,
  deleted,
)
pages.slice(14).forEach((a, i) => (a.profile.updated_at = time(-100 - i)))
