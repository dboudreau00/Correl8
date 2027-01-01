import { evaluate, levels } from './grading.ts'
import type { Plugin, Connect } from 'vite'
import type * as T from '../contract/types'
import {
  kindOf,
  users,
  meta,
  alerts,
  pages,
  events,
  person,
  ref,
  time,
  id,
  account,
  profile,
  item,
  details,
  custody,
  day,
  ledger,
  claim,
  version,
  tie,
  isFirst,
  undeclared,
} from './fixtures.ts'
import { addPicture, art, assets, size } from './branding.ts'
import { comparison, style, calibration } from './style.ts'
import { customReports } from './custom-report.ts'
import { digits, hint, marked, money, paidEdges, paidEntries, paymentsOf, settle } from './money.ts'
import { firstSteps, putAway } from './first-steps.ts'
import { audit, notices, signingKeys } from './audit.ts'
import { actions } from './actions.ts'
import { forums, seedForums } from './forums.ts'
import { sharing, sharingOf, sharingOn, sharingWaits } from './sharing.ts'

// What was uploaded, kept so that a file can be recognised, and read again as another kind.
const files = new Map<string, { bytes: Buffer; type: string }>()
const talks = new Map<string, { speaker_key: string; speaker: string; at: string | null; body: string }[]>()
function readFile(i: T.ItemCard) {
  const d = details.get(i.id)!,
    file = files.get(i.id)
  i.processing = 'PENDING'
  i.has_image = false
  d.chat = null
  setTimeout(() => {
    const fail = (why: string) => Object.assign(i, { processing: 'FAILED', processing_note: why })
    if (i.kind === 'IMAGE' && file && !addPicture(i, file.bytes, file.type))
      return fail('That is not a picture Correl8 can open (PNG, JPEG, WebP, GIF, BMP or TIFF).')
    if (i.kind === 'CHAT' && file) {
      let rows: { from?: string; text?: unknown; date_unixtime?: string }[] = []
      try {
        rows = JSON.parse(file.bytes.toString()).messages
      } catch {
        return fail('No messages were found.')
      }
      const names = [...new Set(rows.map((m) => m.from ?? 'Unknown'))]
      talks.set(
        i.id,
        rows.map((m) => ({
          speaker_key: String(names.indexOf(m.from ?? 'Unknown')),
          speaker: m.from ?? 'Unknown',
          at: m.date_unixtime ? new Date(Number(m.date_unixtime) * 1000).toISOString() : null,
          body: String(m.text ?? ''),
        })),
      )
      d.chat = {
        kind: 'json',
        messages: rows.length,
        notes: [],
        speakers: names.map((name, n) => ({
          key: String(n),
          name,
          messages: rows.filter((m) => (m.from ?? 'Unknown') === name).length,
          first_at: null,
          last_at: null,
          incidental: false,
          profile: null,
        })),
      }
    }
    if (i.kind === 'FILE' && file && /json|text/.test(file.type)) {
      d.text = file.bytes.toString().slice(0, 5000)
      i.excerpt = d.text.slice(0, 240)
    }
    i.processing = 'DONE'
    i.processing_note = 'Reading complete.'
  }, 1400)
}
const downloads = new Map<string, string>()
const trash: T.TrashRow[] = []
// The start of an event with a time of day, as the server words it: as entered, and in UTC.
function timeWords(e: { starts_on: string; starts_time?: string | null; utc_offset?: number | null }) {
  if (!e.starts_time) return ''
  const offset = e.utc_offset ?? 0,
    utc = new Date(Date.parse(e.starts_on + 'T' + e.starts_time + ':00Z') - offset * 60000).toISOString(),
    day = (s: string) => new Date(s).toLocaleDateString('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'short', year: 'numeric' }),
    sign = (offset < 0 ? '-' : '+') + String(Math.floor(Math.abs(offset) / 60)).padStart(2, '0') + ':' + String(Math.abs(offset) % 60).padStart(2, '0')
  return offset
    ? day(e.starts_on) + ', ' + e.starts_time + ' UTC' + sign + ' (' + (utc.slice(0, 10) === e.starts_on ? '' : day(utc) + ', ') + utc.slice(11, 16) + ' UTC)'
    : day(utc) + ', ' + utc.slice(11, 16) + ' UTC'
}
let checked: T.EvidenceCheck['last'] = null
const seedProfile = pages.find((a) => a.profile.display_name === 'bit_forge')!
const oldReport: T.ReportRow = {
  id: id(),
  profile: ref(seedProfile.profile),
  version: 1,
  type: 'ACTOR',
  sections: ['OVERVIEW'],
  classification: 'AMBER',
  sha256: 'demo-sha256-report',
  size: 32,
  filename: 'forge-v1.txt',
  locked_until: day(340),
  superseded_at: time(-1),
  superseded_reason: 'Role lowered after a source was ruled out.',
  created_by: person(users[0]),
  created_at: time(-25),
}
seedProfile.reports.push(oldReport)
downloads.set(oldReport.id, 'Demo snapshot · superseded')
function publicVersion(v: T.Version): T.Version {
  const {
    id,
    profile,
    number,
    purpose,
    state,
    names_person,
    author,
    created_at,
    policy_version,
    content_sha256,
    classification,
    overrides,
    reviews,
    review,
  } = v
  return {
    id,
    profile,
    number,
    purpose,
    state,
    names_person,
    author,
    created_at,
    policy_version,
    content_sha256,
    classification,
    overrides,
    reviews,
    review,
  }
}
function gates(a: T.ProfilePage, purpose: string) {
  return purpose === 'ATTRIBUTION'
    ? [
        ...a.gates.filter((g) => !['behaviour', 'ideology'].includes(g.key)),
        {
          key: 'hypotheses',
          label: meta.labels.gate.hypotheses,
          tab: 'attribution',
          requirement: 'required',
          can_override: false,
          ok: a.attribution.hypotheses.length >= 2,
          detail: 'Test at least two, and keep the rejected ones.',
        } satisfies T.Gate,
      ]
    : // The rules that come with Correl8 ask nobody to review an actor profile. Here that goes for the first account's own.
      a.gates.filter((g) => g.key !== 'reviewed' || !isFirst(a.profile.created_by))
}
const avatars = new Map<string, string>()
const batches = new Map<string, T.ImportBatch>()
const access = new Map<string, (T.PersonRef & { can_write: boolean })[]>()
const recovery = ['DEMO-RECOVERY', 'DEMO-SECOND']
function credentials(id: string): T.NewCredentials {
  return {
    id,
    password: 'DEMO ONLY',
    otpauth: 'DEMO ONLY',
    qr_svg:
      '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="120"><rect width="120" height="120" fill="white"/><text x="10" y="60">Demo QR</text></svg>',
    recovery_codes: recovery,
  }
}
const settings: T.Settings = {
  policy: {
    version: '1.2',
    activated_at: time(-10),
    text: 'possible_days: 90\nsealed_days: 365\nminimum_words: 1000',
  },
  declarations: (
    [
      { key: 'PROHIBITED_CONTENT_POLICY', label: 'Prohibited content policy' },
      { key: 'RESPONSIBLE_PERSON', label: 'Responsible person' },
      { key: 'LAWFUL_BASIS', label: 'Lawful basis' },
    ] as const
  ).map((d) => ({
    ...d,
    help: 'Record the approved ' + d.label.toLowerCase() + '.',
    value: 'Demo declaration',
    by: person(users[0]),
    at: time(-20),
  })),
  health: [
    { key: 'jobs', label: 'Processing queue', ok: true, detail: 'No delayed jobs' },
    { key: 'storage', label: 'Evidence storage', ok: true, detail: 'Available' },
    {
      key: 'backup',
      label: 'Last backup',
      ok: false,
      detail:
        'The backup on 2027-01-01 at 03:00 UTC failed. The backup folder is full. Free some space, choose another folder or keep fewer backups (./install.sh --configure). The last good one is from 2026-12-31 at 03:00 UTC.',
    },
    {
      key: 'backup_check',
      label: 'Last backup check',
      ok: true,
      detail:
        'Backup 2026-12-31T030000Z was read from end to end on 2026-12-31 at 03:02 UTC. All 42 files opened and matched.',
    },
  ],
  calibrations: [calibration],
  signing_keys: signingKeys,
  sessions: [
    { id: id(), created_at: time(), last_seen_at: time(), current: true, address: '192.0.2.10' },
    { id: id(), created_at: time(-3), last_seen_at: time(-2), current: false, address: '198.51.100.4' },
  ],
}
// For two of the accounts nobody else has declared anything.
const shownTo = (user: T.User): T.Settings =>
  !undeclared(user)
    ? settings
    : {
        ...settings,
        declarations: settings.declarations.map((d) =>
          d.by?.id === user.id ? d : { ...d, value: null, by: null, at: null },
        ),
      }
seedForums(users)
const sessions = new Map<string, T.User>()
const d0 = (i: T.ItemCard) => details.get(i.id)!
const views: T.SavedView[] = []
const active = (i: T.ItemCard) => i.state === 'POSSIBLE' && !i.purged_at
const expiring = (i: T.ItemCard) => active(i) && !!i.retention_until && i.retention_until <= time(14)
const has = (s: string, q: string) => s.toLowerCase().includes(q.toLowerCase())
const bare = (v: string) => v.toLowerCase().replace(/^@/, '')
// As the server does: what has a known shape, and bare words only when a profile already holds them.
function identifiers(text: string): T.IdentifierHit[] {
  const held = pages.flatMap((p) => p.accounts)
  return [...new Set(text.split(/[\s,;]+/).map((w) => w.replace(/[.:]$/, '')))].filter(Boolean).flatMap((v) => {
    if (/^[0-9a-f]{64}$/i.test(v)) return digits(v)
    const known = text.includes('\n') ? held.find((a) => bare(a.value) === bare(v)) : undefined,
      type = kindOf(v) ?? known?.type
    if (!type) return []
    const a = account(known?.value ?? v, type)
    return {
      type,
      type_label: a.type_label,
      value: v,
      norm: a.norm,
      strong: a.strong,
      profiles: pages
        .filter((p) => p.accounts.some((x) => x.norm === a.norm && x.held_by === 'ACTOR'))
        .map((p) => ref(p.profile)),
      unsure: false,
      marked: marked(v),
      payments: [],
      suggested: hint(text, v),
      items: 0,
    }
  })
}
function update(a: T.ProfilePage) {
  const p = a.profile
  p.possibles = a.items.filter(active).length
  if (p.kind === 'GROUP')
    p.member_count = a.relationships.filter((t) => t.type === 'MEMBER_OF' && !t.suggested).length
  const missing = a.claims.filter((c) => !c.confidence).length
  function gate(
    key: string,
    tab: T.ProfileTab,
    ok: boolean,
    detail: string,
    can_override = true,
    section?: T.Assessment['section'],
  ): T.Gate {
    return {
      key,
      label: meta.labels.gate[key],
      tab,
      ok: ok || a.assessments.some((s) => s.section === section && !!s.reason),
      detail,
      requirement: section ? 'or_reason' : 'required',
      can_override,
    }
  }
  a.gates = [
    gate(
      'exhibits_verified',
      'evidence',
      !a.items.some((i) => i.integrity_failed),
      '1 stored file no longer matching the hash taken on arrival.',
      false,
    ),
    gate(
      'primary_identifier',
      'accounts',
      !!a.accounts.length,
      'Add at least one account or identifier.',
      false,
    ),
    gate(
      'accounts_reviewed',
      'accounts',
      !!p.accounts_reviewed_at,
      'Look through the accounts and aliases, then mark them reviewed.',
      false,
    ),
    gate(
      'claims_graded',
      'overview',
      !missing,
      missing + (missing === 1 ? ' claim' : ' claims') + ' still to grade.',
      false,
    ),
    gate(
      'sealed_exhibit',
      'evidence',
      a.items.some((i) => i.state === 'SEALED'),
      'No claim rests on sealed evidence. Seal at least one supporting item.',
    ),
    gate(
      'groups',
      'groups',
      a.relationships.some((r) => !r.suggested),
      'No group or associate is recorded. Add it, or say why it was not assessed.',
      true,
      'GROUPS',
    ),
    gate(
      'typing_signature',
      'writing',
      style(a).sources.words >= 1000,
      'The typing signature has not been run. Add it, or say why it was not assessed.',
      true,
      'STYLE',
    ),
    gate(
      'behaviour',
      'behaviour',
      !!a.behaviour?.length,
      'No behaviour is recorded. Add it, or say why it was not assessed.',
      true,
      'BEHAVIOUR',
    ),
    gate(
      'ideology',
      'ideology',
      !!a.ideology?.motivations.length,
      'No motivation is recorded. Add it, or say why it was not assessed.',
      true,
      'IDEOLOGY',
    ),
    gate(
      'reviewed',
      'reports',
      p.work_state === 'COMPLETE',
      'After you submit it, somebody else has to approve the version.',
      false,
    ),
  ]
  p.completeness = Math.round((100 * a.gates.filter((g) => g.ok).length) / a.gates.length)
}
for (const a of pages) {
  if (!a.versions.length) continue
  update(a)
  for (const snapshot of a.versions as T.VersionDetail[]) {
    snapshot.gates = structuredClone(a.gates)
    snapshot.overrides = snapshot.gates
      .filter((g) => !g.ok && g.can_override)
      .map((g) => ({
        gate: g.key,
        label: g.label,
        reason: 'No additional material available for this version.',
        by: snapshot.author,
      }))
  }
}
function visible(a: T.ProfilePage, u: T.User): T.ProfilePage {
  const write = u.role !== 'VIEWER'
  return {
    ...a,
    payments: paymentsOf(a.profile.id, write),
    versions: a.versions.map(publicVersion),
    profile: {
      ...a.profile,
      can_write: write,
      can_manage: u.role === 'ADMIN' || (write && a.profile.owner.id === u.id),
    },
    behaviour: u.sections.includes('BEHAVIOUR') ? a.behaviour : null,
    ideology: u.sections.includes('IDEOLOGY') ? a.ideology : null,
    attribution: { ...a.attribution, identity_locked: !u.sections.includes('IDENTITY') },
    sharing: sharingOf(a),
    claims: a.claims.filter(
      (c) =>
        !['BEHAVIOUR', 'IDENTITY', 'IDEOLOGY'].includes(c.section) ||
        u.sections.some((s) => s === c.section),
    ),
  }
}
const handler: Connect.NextHandleFunction = async (req, res, next) => {
  if (!req.url?.startsWith('/api/v1/')) return next()
  const url = new URL(req.url, 'http://localhost'),
    path = url.pathname.slice(8),
    [area, key, sub] = path.split('/'),
    q = Object.fromEntries(url.searchParams),
    method = req.method,
    post = method === 'POST',
    get = method === 'GET'
  const send = (data?: unknown, status = data === undefined ? 204 : 200) => {
    res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' })
    res.end(JSON.stringify(data))
  }
  const fail = (
    message: string,
    status = 400,
    code: T.ApiError['error']['code'] = 'invalid',
    reasons: string[] = [],
    similar?: T.ProfileCard[],
    existing?: T.ItemCard,
  ) =>
    send(
      {
        error: {
          message,
          reasons,
          code,
          similar,
          existing: existing && { id: existing.id, title: existing.title, state: existing.state },
        },
      } satisfies T.ApiError,
      status,
    )
  const absent = (what = 'That record') =>
    fail(what + ' does not exist, or you cannot open it.', 404, 'not_found')
  try {
    const token = req.headers.cookie?.match(/(?:^|; )__Host-c8=([^;]+)/)?.[1] ?? ''
    let u = sessions.get(token)
    const chunks: Buffer[] = []
    for await (const chunk of req) chunks.push(chunk)
    const raw = Buffer.concat(chunks),
      ct = req.headers['content-type'] ?? ''
    const b = ct.startsWith('multipart')
      ? Object.fromEntries(await new Response(raw, { headers: { 'Content-Type': ct } }).formData())
      : raw.length
        ? JSON.parse(raw.toString())
        : {}
    // The server refuses an empty string where a date, an id or a code belongs, and so does this.
    for (const [k, v] of Object.entries(ct.startsWith('multipart') ? {} : b))
      if (
        v === '' &&
        /(_id|_on|_from|_to|_seen|_at|^due|^until|^type|^kind|^role|^stance|^classification)$/.test(k) &&
        !(k === 'role' && area === 'relationships')
      )
        return fail('Some of that was missing or not in the right form.', 400, 'invalid', [
          k + ': is empty',
        ])
    if (path === 'auth/sign-in' && post) {
      const row = users.find((x) => x.email === b.email && x.is_active)
      if (!row || !b.password || !(/^\d{6}$/.test(b.code) || b.code === 'DEMO-RECOVERY'))
        return fail('Sign-in failed. Check your details.', 401, 'unauthenticated')
      u = {
        ...row,
        must_change_password: b.email === 'change@example.test',
        fresh: !b.email.startsWith('intake'),
        master: row.is_master,
      }
      const t = id()
      sessions.set(t, u)
      res.setHeader('Set-Cookie', [
        '__Host-c8=' + t + '; Path=/; Secure; SameSite=Strict; HttpOnly',
        '__Host-c8-csrf=' + t.slice(0, 8) + '; Path=/; Secure; SameSite=Strict',
      ])
    }
    if (!u) return fail('Sign in to continue.', 401, 'unauthenticated')
    const user = u
    const admin = user.role === 'ADMIN',
      write = user.role !== 'VIEWER',
      reviewer = admin || user.role === 'REVIEWER'
    if (!get && token && path !== 'auth/sign-in' && req.headers['x-csrf-token'] !== token.slice(0, 8))
      return fail('Refresh and try again.', 403, 'refused')
    if (path === 'auth/sign-out') {
      sessions.delete(token)
      return send()
    }
    if (path === 'auth/password') {
      user.must_change_password = false
      return send()
    }
    if (path === 'auth/confirm') {
      if (!/^\d{6}$/.test(b.code) || b.code === '000000') return fail('Check the code.', 403, 'bad_code')
      user.fresh = true
      return send()
    }
    if (!write && !get && !['auth', 'alerts', 'search', 'views', 'first-steps'].includes(area)) return absent()
    if ((area === 'users' && !admin) || (area === 'ledger' && !reviewer)) return absent()
    if (
      !get &&
      !user.fresh &&
      /^(users|settings|auth\/recovery|items\/purge|merges|evidence\/check|partners(?!.*\/call$))|\/(review|merge|repair|release)$/.test(path)
    )
      return fail('Enter a fresh code.', 403, 'confirm')
    pages.forEach(update)
    const items = pages.flatMap((a) => a.items.map((i) => ({ ...i, profile: ref(a.profile) })))
    const possible = items.filter(active).sort((a, b) => a.created_at.localeCompare(b.created_at)),
      due = possible.filter(expiring)
    const tasks = pages.flatMap((a) => a.tasks).filter((t) => !t.done_at && t.assignee?.id === user.id)
    const custom = customReports({ path: path.split('/'), method, b, q, user, downloads })
    if (custom) return send(custom.body, custom.status)
    const shared = sharing({ path: path.split('/'), method, b, q, user })
    if (shared) return send(shared.body, shared.status)
    const board = forums({ path: path.split('/'), method, b, user })
    if (board) return send(board.body, board.status)
    const moved = money({ path: path.split('/'), method, b, user })
    if (moved) return send(moved.body, moved.status)
    if (sub === 'export.csv') {
      res.writeHead(200, { 'Content-Type': 'text/csv' })
      return void res.end('table\r\n' + q.table + '\r\n')
    }
    const versions = pages.flatMap((a) => a.versions) as T.VersionDetail[]
    const reviews = versions.filter((v) => reviewer && v.state === 'IN_REVIEW' && v.author.id !== user.id)
    if (['auth/sign-in', 'auth/me'].includes(path))
      return send({
        user,
        notices: notices(user),
        counts: {
          alerts: alerts.filter((a) => !a.read).length,
          possibles: possible.length,
          reviews: reviews.length,
          tasks: tasks.length,
          sharing: sharingWaits(),
        },
        sharing: sharingOn(),
      } satisfies T.Me)
    if (user.must_change_password) return fail('Choose a new password', 403, 'password_change')
    const accepted =
      meta.files_accepted &&
      (!undeclared(user) || settings.declarations.some((d) => d.by?.id === user.id))
    if (path === 'meta')
      return send({ ...meta, labels: { ...meta.labels, action: actions }, files_accepted: accepted })
    // The audit log, the master administrator's steps and the ledger export.
    const audited = audit({ path, method, b, query: url.searchParams, user })
    if (audited?.file) {
      res.writeHead(200, {
        'Content-Type': 'application/zip',
        'Content-Disposition': 'attachment; filename=' + audited.file.name,
        'X-Correl8-SHA256': audited.file.sha256,
      })
      res.end(audited.file.text)
      return
    }
    if (audited) return send(audited.body, audited.status)
    const cards = pages.map((a) => a.profile)
    if (path === 'people') return send(users.map(person))
    if (path === 'first-steps') {
      if (!get) putAway(user, b.hidden)
      return send(firstSteps(user, pages, settings, users))
    }
    if (path === 'home')
      return send({
        tasks,
        reviews: reviews.map(publicVersion),
        reopened: cards.filter((c) => c.work_state === 'REOPENED'),
        recent: cards.slice(0, 5),
        possibles: { total: possible.length, oldest: possible.slice(0, 4) },
        expiring: { total: due.length, rows: due },
        events: events.slice(0, 3),
        totals: { actors: 0, groups: 0, sealed: 0, reports: 0 },
      } satisfies T.Home)
    const page = <X>(rows: X[]) => {
      const start = Number(q.offset) || 0
      return send({
        rows: rows.slice(start, start + Math.min(200, Number(q.limit) || 50)),
        total: rows.length,
      })
    }
    const term = q.q || ''
    const matches = cards.filter((p) =>
      has(
        [
          p.display_name,
          ...p.aliases,
          ...pages.find((a) => a.profile === p)!.accounts.map((a) => a.value),
        ].join(' '),
        term,
      ),
    )
    const foundEvents = events.filter((e) => has(e.title + ' ' + e.summary, term))
    const foundItems = items.filter((i) => has(i.title + ' ' + i.excerpt, term))
    if (path === 'search/identifiers') return send(identifiers(b.text))
    if (path === 'search')
      return send({
        profiles: matches
          .slice(0, 5)
          .map((p) => ({ ...p, match: has(p.display_name, term) ? 'Name' : 'Alias or identifier' })),
        events: foundEvents.slice(0, 5),
        items: foundItems.slice(0, 5),
        identifiers: identifiers(term),
        forums: pages.flatMap((p) =>
          p.forums.flatMap((x) =>
            x.sightings
              .filter((s) => term && [s.uid, s.handle].some((v) => v.toLowerCase() === term.toLowerCase()))
              .slice(0, 1)
              .map((s) => ({ profile: ref(p.profile), forum: x.forum, uid: s.uid, handle: s.handle, seen_at: s.seen_at })),
          ),
        ),
        totals: {
          actors: matches.filter((p) => p.kind === 'INDIVIDUAL').length,
          groups: matches.filter((p) => p.kind === 'GROUP').length,
          events: foundEvents.length,
          items: foundItems.length,
        },
      } satisfies T.SearchHits)
    if (path === 'alerts') return page(alerts)
    if (path === 'alerts/read') {
      alerts.filter((a) => b.all || b.ids.includes(a.id)).forEach((a) => (a.read = true))
      return send()
    }
    if (area === 'views') {
      if (get) return send(views)
      if (post) {
        const v = { ...b, id: id(), mine: true }
        views.push(v)
        return send(v)
      }
      views.splice(
        views.findIndex((v) => v.id === key),
        1,
      )
      return send()
    }
    const a = pages.find((p) => p.profile.id === key)
    if (a && area === 'profiles' && !sub && get) return send(visible(a, user))
    if (path === 'profiles/similar')
      return send(
        cards
          .filter((p) => p.kind === q.kind && !p.merged_into && has(p.display_name, q.name))
          .slice(0, 20),
      )
    if ((area === 'profiles' || area === 'profiles.csv') && !key && get) {
      const asc = q.sort?.startsWith('-') ? -1 : 1,
        field = q.sort?.replace('-', '') || 'updated',
        grade = Object.keys(meta.labels.confidence)
      function sortVal(p: T.ProfileCard) {
        return field === 'name'
          ? p.display_name
          : field === 'last_seen'
            ? p.last_seen || ''
            : field === 'completeness'
              ? String(p.completeness).padStart(3, '0')
              : p.updated_at
      }
      const rows = matches
        .filter((p) => {
          const page = pages.find((x) => x.profile === p)!
          return (
            (!q.kind || p.kind === q.kind) &&
            (!q.status || p.status === q.status) &&
            (!q.work_state || p.work_state === q.work_state) &&
            (!q.owner || p.owner.id === q.owner) &&
            (!q.role || has(p.roles.join(), q.role)) &&
            (!q.tag || has(p.tags.join(), q.tag)) &&
            (!q.language || has(p.languages.join(), q.language)) &&
            (!q.group || p.groups.some((g) => g.id === q.group)) &&
            (!q.confidence || grade.indexOf(p.attribution || '') >= grade.indexOf(q.confidence)) &&
            (!q.min_completeness || p.completeness >= Number(q.min_completeness)) &&
            (!q.active_since || (p.last_seen || '') >= q.active_since) &&
            (!q.platform || page.accounts.some((a) => has(a.platform, q.platform))) &&
            (!q.motivation || page.ideology?.motivations.some((m) => m.value === q.motivation))
          )
        })
        .sort((x, y) => asc * sortVal(x).localeCompare(sortVal(y)))
      if (area === 'profiles.csv') {
        res.writeHead(200, {
          'Content-Type': 'text/csv',
          'Content-Disposition': 'attachment; filename=profiles.csv',
        })
        res.end(
          [
            'Name,Status,Owner',
            ...rows.map((p) =>
              [p.display_name, p.status, p.owner.name]
                .map((v) => '"' + (/^[=+@-]/.test(v) ? "'" : '') + v.replaceAll('"', '""') + '"')
                .join(','),
            ),
          ].join('\r\n'),
        )
        return
      }
      return page(rows)
    }
    if (path === 'profiles' && post) {
      const similar = cards.filter(
        (p) => p.kind === b.kind && p.display_name.toLowerCase() === b.display_name.toLowerCase(),
      )
      if (similar.length && !b.force)
        return fail('This profile may already exist.', 409, 'duplicate', [], similar)
      if (b.subject_basis.trim().length < 10) return fail('Give a reason of at least 10 characters.')
      const next = profile(b.display_name, b.kind, b.aliases)
      Object.assign(next.profile, {
        classification: b.classification,
        subject_basis: b.subject_basis,
        owner: person(user),
        created_by: person(user),
      })
      if (b.identifiers.some((x: T.Account) => !meta.identifier_types.some((t) => t.key === x.type)))
        return fail('That is not a type of identifier Correl8 knows.')
      const kept = b.text?.trim() ? item(next, b.text.trim().split('\n')[0].slice(0, 80), 'TEXT', b.text, 0) : undefined
      if (kept) {
        details.get(kept.id)!.written_by_subject = !!b.written_by_subject
        kept.source_url = b.source_url || null
      }
      next.accounts = b.identifiers.map((x: T.Account) => ({
        ...account(x.value, x.type),
        item_id: kept && has(b.text, x.value) ? kept.id : null,
        held_by: x.held_by ?? 'ACTOR',
        holder: x.holder ?? '',
      }))
      pages.unshift(next)
      next.accounts.forEach(settle)
      return send({ id: next.profile.id })
    }
    if (a && area === 'profiles') {
      const p = a.profile
      if (!sub && method === 'PATCH') {
        Object.assign(p, b)
        if (b.avatar_item_id) {
          p.avatar = true
          avatars.set(p.id, b.avatar_item_id)
        }
        if (b.owner_id) p.owner = person(users.find((u) => u.id === b.owner_id)!)
        return send()
      }
      if (sub === 'branding') return send({ assets: assets(a, pages) } satisfies T.Branding)
      if (sub === 'avatar') {
        const own = art.get(avatars.get(p.id) ?? '')
        if (!own) return absent()
        res.writeHead(200, { 'Content-Type': own.type })
        res.end(own.body)
        return
      }
      if (sub === 'history') return page(ledger.filter((l) => l.profile?.id === key))
      if (sub === 'timeline') {
        const rows: T.TimelineEntry[] = [
          // As the server does it: material is placed by its own date, which is an instant even when only the day is known.
          ...a.items.map((i): T.TimelineEntry => ({
            at: i.occurred_at ?? i.created_at,
            precision: 'time',
            kind: 'EVIDENCE',
            title: i.title,
            detail: i.excerpt,
            confidence: i.relevance,
            suggested: false,
            ref: { type: 'item', id: i.id },
          })),
          ...events
            .filter((e) => e.participants.some((x) => x.profile?.id === key))
            .map((e): T.TimelineEntry => ({
              at: e.starts_on,
              precision: 'day',
              kind: 'EVENT',
              title: e.title,
              detail: e.summary,
              confidence: e.confidence,
              suggested: false,
              ref: { type: 'event', id: e.id },
            })),
          ...a.accounts.filter((x) => x.shared_with.length || x.belongs_to).map((x): T.TimelineEntry => ({
            at: day(),
            precision: 'day',
            kind: 'ACCOUNT',
            title: x.type_label + ' ' + x.value,
            detail:
              'Added to the profile' +
              (x.shared_with.length
                ? '. Also held by ' + x.shared_with.map((p) => p.display_name).join(', ')
                : '. Belongs to ' + x.belongs_to),
            confidence: null,
            suggested: false,
            ref: { type: 'account', id: x.id },
          })),
          ...paidEntries(a.profile.id),
        ]
        return send(rows.sort((a, b) => b.at.localeCompare(a.at)))
      }
      const part = path.split('/')[3]
      if (sub === 'assessments') {
        if (!['GROUPS', 'STYLE', 'BEHAVIOUR', 'IDEOLOGY'].includes(part))
          return fail('Only groups, typing signature, behaviour and ideology are answered this way.')
        const entry = { section: part, ...b, by: person(user), at: time() }
        a.assessments = [...a.assessments.filter((s) => s.section !== part), entry]
        return send(entry)
      }
      if (sub === 'accounts') {
        if (part === 'reviewed') {
          p.accounts_reviewed_at = time()
          return send()
        }
        if (!meta.identifier_types.some((t) => t.key === b.type))
          return fail('That is not a type of identifier Correl8 knows.')
        const entry = { ...account(b.value, b.type), ...b }
        a.accounts.push(entry)
        settle(entry)
        p.accounts_reviewed_at = null
        return send(entry)
      }
      if (sub === 'aliases') {
        const entry = { id: id(), value: b.value, note: b.note || '' }
        a.aliases.push(entry)
        p.aliases = a.aliases.slice(0, 5).map((x) => x.value)
        p.alias_count = a.aliases.length
        p.accounts_reviewed_at = null
        return send(entry)
      }
      if (sub === 'access') {
        const people = access.get(p.id) ?? []
        if (get) return send({ people })
        access.set(
          p.id,
          b.people.map((x: { user_id: string; can_write: boolean }) => ({
            ...person(users.find((u) => u.id === x.user_id)!),
            can_write: x.can_write,
          })),
        )
        return send({ people: access.get(p.id) })
      }
      if (sub === 'notes') {
        const note = { ...b, id: id(), by: person(user), at: time() }
        a.notes.unshift(note)
        return send(note)
      }
      if (sub === 'tasks') {
        const t = {
          ...b,
          id: id(),
          profile: ref(p),
          due: b.due ?? null,
          assignee: b.assignee_id ? person(users.find((u) => u.id === b.assignee_id)!) : null,
          done_at: null,
        }
        a.tasks.push(t)
        return send(t)
      }
      if (sub === 'items' && post) {
        if (!accepted && b.file)
          return fail('An administrator must complete the declarations.', 451, 'declaration_needed')
        if (b.branding && (b.kind !== 'IMAGE' || !meta.labels.branding[b.branding]))
          return fail('Only a picture can be branding.')
        if (b.kind === 'CHAT' && !b.provenance_class)
          return fail('Say on what footing the chat was obtained.')
        const bytes = b.file ? Buffer.from(await b.file.arrayBuffer()) : undefined,
          line = String(b.body ?? '').trim().split('\n')[0].slice(0, 80),
          name = b.title || b.file?.name || (b.url ? String(b.url).replace(/^https?:\/\//, '') : line),
          same = a.items.find(
            (i) => !i.purged_at && (bytes ? files.get(i.id)?.bytes.equals(bytes) : b.url && i.source_url === b.url),
          )
        if (same && !b.force)
          return fail(
            'Already on this profile' + (same.state === 'RULED_OUT' ? ', ruled out' : '') + '.',
            409,
            'conflict',
            [],
            undefined,
            same,
          )
        const i = item(
          a,
          name,
          b.kind || (b.url ? 'LINK' : 'TEXT'),
          b.body || b.note || b.description || '',
        )
        d0(i).written_by_subject = !!b.written_by_subject
        i.source_url = b.url || b.source_url || null
        i.created_by = person(user)
        const d = details.get(i.id)!
        d.provenance_class = b.provenance_class || null
        d.authority = b.authority || null
        i.occurred_at = b.occurred_at || null
        // Minutes east of UTC, as a number or from a form. Without it only the day is known.
        i.occurred_offset = i.occurred_at && b.occurred_offset != null && b.occurred_offset !== '' ? Number(b.occurred_offset) : null
        d.description = b.description || ''
        i.branding = b.branding || null
        if (bytes) {
          d.size = bytes.length
          d.media_type = b.file.type || 'application/octet-stream'
          d.filename = b.file.name
          files.set(i.id, { bytes, type: d.media_type })
          readFile(i)
        }
        return send(i)
      }
    }
    if (area === 'tasks') {
      const t = pages.flatMap((a) => a.tasks).find((t) => t.id === key)
      if (!t) return absent()
      t.done_at = b.done ? time() : null
      return send(t)
    }
    // Deleting puts an item in the trash: out of every list, and back exactly as it was when it is restored.
    if (path === 'items/trash' && post) {
      const refused: { id: string; why: string }[] = [],
        after = time(30)
      let trashed = 0
      for (const x of b.ids as string[]) {
        const owner = pages.find((a) => a.items.some((i) => i.id === x)),
          i = owner?.items.find((i) => i.id === x)
        if (!owner || !i) refused.push({ id: x, why: 'That item does not exist, or you cannot open it.' })
        else if (i.state === 'SEALED') refused.push({ id: x, why: 'It is sealed evidence.' })
        else if (i.state === 'LINKED') refused.push({ id: x, why: 'It is linked as evidence. Rule it out first.' })
        else if (owner.claims.some((c) => c.items.some((s) => s.id === x)))
          refused.push({
            id: x,
            why:
              'It is kept, because something rests on it. ' +
              owner.claims
                .filter((c) => c.items.some((s) => s.id === x))
                .map((c) => 'The claim “' + c.label + '” lists it. Take it off the claim first.')
                .join(' '),
          })
        else {
          owner.items = owner.items.filter((y) => y !== i)
          trash.push({ ...i, profile: ref(owner.profile), trashed_at: time(), trashed_by: person(user), trash_reason: b.reason, purge_after: after })
          trashed++
        }
      }
      return send({ trashed, refused, purge_after: trashed ? after : null })
    }
    if (path === 'items/trash')
      return send({
        ...JSON.parse(JSON.stringify({ rows: trash.filter((t) => !q.profile_id || t.profile_id === q.profile_id) })),
        total: trash.filter((t) => !q.profile_id || t.profile_id === q.profile_id).length,
        days: 30,
        can_purge_now: !!user.master,
      })
    if (path === 'items/restore') {
      const back = trash.filter((t) => b.ids.includes(t.id))
      for (const t of back) {
        const { profile: home, trashed_at, trashed_by, trash_reason, purge_after, ...card } = t
        void [trashed_at, trashed_by, trash_reason, purge_after]
        pages.find((a) => a.profile.id === home.id)!.items.unshift(card)
        trash.splice(trash.indexOf(t), 1)
      }
      return send({ restored: back.length, refused: [] })
    }
    if (path === 'evidence/keys')
      return admin ? send([{ id: 'k1', active: true, present: true, files: items.length, check: '3fa9c1d2', matches: true }]) : absent()
    if (path === 'evidence/check') {
      if (!admin) return absent()
      if (post) checked = { at: time(), by: user.name, files: items.length, matched: items.length, failed: 0, unreachable: 0 }
      return send({ running: false, last: checked }, post ? 202 : 200)
    }
    if (area === 'profiles' && sub?.startsWith('disclosure.')) {
      const a = pages.find((p) => p.profile.id === key)
      if (!a) return absent('That profile')
      res.setHeader('Content-Type', sub.endsWith('pdf') ? 'application/pdf' : 'text/csv; charset=utf-8')
      res.setHeader('Content-Disposition', 'attachment; filename="disclosure-schedule.' + sub.slice(11) + '"')
      return res.end(['No.,Title,State,SHA-256', ...a.items.map((i, n) => [n + 1, i.title, i.state, 'demo-sha256-' + i.id].join(','))].join('\n'))
    }
    if (area === 'items' && key && trash.some((t) => t.id === key)) return absent('That item')
    if (area === 'items' && key && details.has(key)) {
      const d = details.get(key)!,
        owner = pages.find((a) => a.profile.id === d.profile_id)!,
        i = owner.items.find((i) => i.id === key)!
      if (sub === 'custody') return page([...d.custody].reverse())
      if (sub?.startsWith('custody.')) {
        res.setHeader('Content-Type', sub.endsWith('pdf') ? 'application/pdf' : 'text/csv; charset=utf-8')
        res.setHeader('Content-Disposition', 'attachment; filename="custody.' + sub.slice(8) + '"')
        return res.end(['Ledger row,Time (UTC),By,Action,Row hash', ...d.custody.map((r) => [r.seq, r.at, r.actor, r.label, r.hash].join(','))].join('\n'))
      }
      if (sub === 'repair') {
        if (!admin) return fail('Only an administrator can do that.', 403, 'refused')
        i.integrity_failed = false
        return send(i)
      }
      if (get && !sub) {
        d.used_by = visible(owner, user).claims.flatMap((c) =>
          c.items
            .filter((it) => it.id === key)
            .map((it) => ({ claim_id: c.id, label: c.label, section: c.section, role: it.role })),
        )
        d.found = identifiers(i.excerpt).map((h) => ({
          ...h,
          on_profile: h.profiles.some((p) => p.id === i.profile_id),
          also_on: h.profiles,
        }))
        if (art.has(key)) d.image = { ...size(i), format: 'PNG', exif: {}, ocr_state: 'done' }
        return send({ ...d, ...i, can_write: write })
      }
      if (sub === 'processing')
        return send({ processing: i.processing, processing_note: i.processing_note })
      if (i.purged_at) return fail('It was deleted before.', 409, 'conflict')
      if (sub === 'move') {
        const target = pages.find((p) => p.profile.id === b.profile_id)
        if (!target) return absent('That profile')
        if (!b.reason?.trim()) return fail('Give a reason.')
        if (i.state === 'SEALED')
          return fail('Sealed evidence stays where it was sealed.', 409, 'conflict')
        const own = files.get(i.id)?.bytes,
          same = own && target.items.find((x) => files.get(x.id)?.bytes.equals(own))
        if (same)
          return fail('That profile already has it.', 409, 'conflict', [], undefined, same)
        const lowered: string[] = []
        for (const c of owner.claims) {
          if (!c.items.some((x) => x.id === i.id)) continue
          c.items = c.items.filter((x) => x.id !== i.id)
          if (evaluate(owner, c)) lowered.push(c.label)
        }
        owner.items = owner.items.filter((x) => x !== i)
        Object.assign(i, {
          profile_id: target.profile.id,
          state: 'POSSIBLE',
          relevance: null,
          relevance_reason: '',
          retention_until: time(90),
        })
        d.profile_id = target.profile.id
        d.profile = ref(target.profile)
        d.custody.unshift(
          custody({
            ...ledger[0],
            seq: ledger.length + 1,
            at: time(),
            label: 'Moved from ' + owner.profile.display_name,
            actor: user.name,
          }),
        )
        target.items.unshift(i)
        const gone = owner.accounts.filter((a) => a.item_id === i.id)
        owner.accounts = owner.accounts.filter((a) => a.item_id !== i.id)
        return send({ item: i, lowered, identifiers_removed: gone.map((a) => a.value) })
      }
      if (sub === 'verify') return send({ matches: !i.integrity_failed })
      if (sub === 'retention') {
        i.retention_until = b.until
        return send(i)
      }
      if (sub === 'download') {
        res.writeHead(200, { 'Content-Type': 'application/octet-stream' })
        res.end(d.text || 'Demo original')
        return
      }
      if (sub === 'image') {
        const own = art.get(key)
        res.writeHead(200, { 'Content-Type': own?.type ?? 'image/svg+xml' })
        res.end(
          own?.body ??
          '<svg viewBox="0 0 320 180" xmlns="http://www.w3.org/2000/svg"><rect width="320" height="180" fill="#999"/><rect x="50" y="24" width="220" height="132" fill="#333"/><text x="76" y="96" fill="white">Demo image · 02</text></svg>',
        )
        return
      }
      const talk = talks.get(key)
      if (sub === 'messages' && talk)
        return page(
          talk
            .map((m, seq) => ({ ...m, seq, reply_to: null, incidental: false }))
            .filter((m) => (!q.speaker || q.speaker === m.speaker_key) && has(m.body, q.q || '')),
        )
      if (sub === 'messages')
        return page(
          ['Meet at noon.', 'Confirmed.', 'Wait for the roster.']
            .map((body, n) => ({
              body,
              seq: n,
              speaker_key: String(n % 2),
              speaker: d.chat!.speakers[n % 2].name,
              at: time(n - 4),
              reply_to: null,
              incidental: false,
            }))
            .filter((m) => !q.speaker || q.speaker === m.speaker_key),
        )
      if (sub === 'speakers') {
        const speaker = d.chat!.speakers.find((s) => s.key === b.key)!
        speaker.incidental = b.incidental
        speaker.profile = b.profile_id ? ref(cards.find((c) => c.id === b.profile_id)!) : null
        return send(speaker)
      }
      if (sub === 'search-again') {
        i.processing = 'PENDING'
        setTimeout(() => (i.processing = 'DONE'), 1300)
        return send()
      }
      if (!sub && method === 'PATCH') {
        const { description, written_by_subject, kind, provenance_class, authority, ...rest } = b
        if (i.state === 'SEALED' && Object.keys(b).some((k) => !['pinned', 'branding', 'exhibit_ref'].includes(k)))
          return fail('Sealed evidence cannot be changed. It can still be pinned.', 409, 'conflict')
        Object.assign(i, rest)
        Object.assign(d, {
          ...(description !== undefined && { description }),
          ...(written_by_subject !== undefined && { written_by_subject }),
          ...(provenance_class !== undefined && { provenance_class }),
          ...(authority !== undefined && { authority }),
        })
        if (kind && kind !== i.kind) {
          if (kind === 'CHAT' && !d.provenance_class)
            return fail('Say on what footing the chat was obtained.')
          i.kind = kind
          if (kind !== 'IMAGE') i.branding = null
          readFile(i)
        }
        return send(i)
      }
      if (sub === 'state' || sub === 'seal') {
        if (i.state === 'SEALED' && b.state !== 'RULED_OUT')
          return fail(
            'Sealed evidence cannot go back to possible. Rule it out if it does not concern this actor.',
            409,
            'conflict',
          )
        if (!b.reason?.trim()) return fail('Give a reason.')
        if (sub === 'seal' && !b.accept_third_party_data && /\.(zip|7z|rar)$/i.test(d.filename ?? ''))
          return fail(
            'This may hold other people\'s data, and sealed it cannot be deleted. Seal what you need from it instead, or confirm that you accept this.',
            409,
            'third_party_data',
          )
        i.state = sub === 'seal' ? 'SEALED' : b.state
        i.relevance = b.relevance || null
        i.relevance_reason = b.reason
        i.retention_until = i.state === 'LINKED' || i.state === 'SEALED' ? null : time(90)
        if (sub === 'seal') {
          i.sealed_at = time()
          d.locked_until = day(365)
          d.sealed_by = person(user)
        }
        d.custody.unshift(
          custody({
            ...ledger[0],
            seq: ledger.length + d.custody.length + 1,
            at: time(),
            label: meta.labels.state[i.state],
            actor: user.name,
          }),
        )
        d.custody_total = d.custody.length
        const lowered: string[] = []
        for (const c of owner.claims) {
          const source = c.items.find((s) => s.id === key)
          if (source) {
            source.state = i.state
            if (evaluate(owner, c)) lowered.push(c.label)
          }
        }
        return send(sub === 'seal' ? i : { item: i, lowered })
      }
    }
    if (path === 'items')
      return page(
        foundItems
          .filter(
            (i) =>
              (!q.state || i.state === q.state) &&
              (!q.kind || i.kind === q.kind) &&
              (!q.branding || (q.branding === 'any' ? !!i.branding : i.branding === q.branding)) &&
              (!q.profile_id || i.profile_id === q.profile_id) &&
              (!q.mine || i.created_by.id === user.id) &&
              (!q.added_from || i.created_at.slice(0, 10) >= q.added_from) &&
              (!q.added_to || i.created_at.slice(0, 10) <= q.added_to) &&
              (!q.expiring || expiring(i)) &&
              (q.state !== 'POSSIBLE' || !i.purged_at),
          )
          .sort((x, y) => x.created_at.localeCompare(y.created_at)),
      )
    if (a && sub === 'claims' && post) {
      const c = claim(b.label, b.value, b.section)
      c.classification = a.profile.classification
      c.stance = b.stance || null
      c.key_judgement = !!b.key_judgement
      if (b.techniques?.some((t: string) => !/^T\d{4}(\.\d{3})?$/i.test(t)))
        return fail(
          '“' + b.techniques[0] + '” is not an ATT&CK technique id. They look like T1566, or T1566.001 for a sub-technique.',
        )
      c.techniques = (b.techniques ?? []).map((t: string) => t.toUpperCase())
      for (const i of a.items.filter((i) => b.item_ids?.includes(i.id)))
        c.items.push({ id: i.id, kind: i.kind, state: i.state, title: i.title, role: 'SUPPORTS', note: '' })
      a.claims.push(c)
      evaluate(a, c)
      return send(c)
    }
    if (area === 'claims') {
      const owner = pages.find((x) => x.claims.some((c) => c.id === key)),
        c = owner?.claims.find((c) => c.id === key)
      if (!owner || !c) return absent()
      if (sub === 'items') {
        const i = owner.items.find((i) => i.id === path.split('/')[3])
        if (!i || (method === 'PUT' && !['SEALED', 'LINKED'].includes(i.state)))
          return fail('Choose linked or sealed evidence.')
        c.items = c.items.filter((x) => x.id !== i.id)
        if (method === 'PUT')
          c.items.push({
            id: i.id,
            kind: i.kind,
            state: i.state,
            title: i.title,
            role: b.role,
            note: b.note || '',
          })
        evaluate(owner, c)
      }
      if (sub === 'grade') {
        evaluate(owner, c)
        if (!c.cap || levels.indexOf(b.confidence) > levels.indexOf(c.cap))
          return fail('Confidence exceeds the evidence cap.', 409, 'conflict', c.cap_reasons)
        if (!b.rationale.trim()) return fail('Give a reason.')
        Object.assign(c, b, {
          graded_by: person(user),
          graded_at: time(),
          lowered_from: null,
          lowered_reason: null,
        })
        evaluate(owner, c)
      }
      if (sub === 'current') c.stale = false
      if (sub === 'review') {
        if (c.graded_by?.id === user.id)
          return fail('You graded this claim, so somebody else has to review it.', 409, 'conflict')
        c.second_review = person(user)
      }
      if (sub === 'withdraw') {
        owner.claims = owner.claims.filter((x) => x !== c)
        return send()
      }
      if (method === 'PATCH') {
        if (
          (b.label && b.label !== c.label) ||
          (b.value && b.value !== c.value) ||
          (b.techniques && b.techniques.join() !== c.techniques.join())
        )
          Object.assign(c, {
            confidence: null,
            reliability: null,
            credibility: null,
            basis: null,
            graded_by: null,
          })
        Object.assign(c, b)
        evaluate(owner, c)
      }
      return send(c)
    }
    if (path === 'items/purge') {
      if (!user.master)
        return fail('Only the master administrator can purge what is in the trash before its time.', 403, 'refused')
      const selected = trash.filter((t) => b.ids.includes(t.id))
      selected.forEach((t) => {
        const { profile: home, trashed_at, trashed_by, trash_reason, purge_after, ...card } = t
        void [trashed_at, trashed_by, trash_reason, purge_after]
        pages.find((a) => a.profile.id === home.id)!.items.unshift({ ...card, purged_at: time(), excerpt: '', retention_until: null })
        details.get(t.id)!.text = ''
        trash.splice(trash.indexOf(t), 1)
      })
      return send({ purged: selected.length, refused: [] })
    }
    if (area === 'events') {
      if (key) {
        const e = events.find((e) => e.id === key)
        if (!e) return absent()
        if (method === 'DELETE') {
          events.splice(events.indexOf(e), 1)
          return send()
        }
        if (method === 'PATCH') {
          const { participants, item_ids, ...rest } = b
          Object.assign(e, rest, {
            participants: participants.map((x: { profile_id?: string; name?: string; part: string }) => {
              const p = cards.find((p) => p.id === x.profile_id)
              return { part: x.part, name: p?.display_name || x.name, profile: p ? ref(p) : null }
            }),
            evidence: items.filter((i) => item_ids.includes(i.id)),
          })
          e.when = timeWords(e)
        }
        if (post && sub === 'grade') Object.assign(e, b)
        return send({ ...e, can_write: write })
      }
      if (get)
        return page(
          [...foundEvents]
            .sort((x, y) => y.starts_on.localeCompare(x.starts_on))
            .filter(
              (e) =>
                (!q.kind || q.kind === e.kind) &&
                (!q.from || e.starts_on >= q.from) &&
                (!q.to || e.starts_on <= q.to) &&
                (!q.profile_id || e.participants.some((p) => p.profile?.id === q.profile_id)),
            ),
        )
      const evidence = items.filter((i) => b.item_ids.includes(i.id))
      const entry: T.EventDetail = {
        ...b,
        id: id(),
        participants: b.participants.map((x: { profile_id?: string; name: string; part: string }) => {
          const p = cards.find((p) => p.id === x.profile_id)
          return { ...x, name: p?.display_name || x.name, profile: p ? ref(p) : null }
        }),
        items: evidence.length,
        evidence,
        confidence: null,
        rationale: '',
        reliability: null,
        credibility: null,
        can_write: true,
        cap: evidence.length ? 'MODERATE' : null,
        cap_reasons: [evidence.length ? 'It has one independent source.' : 'Nothing accepted as evidence supports it yet.'],
        to_raise: [],
        when: timeWords(b),
        updated_at: time(),
        created_by: person(user),
      }
      events.unshift(entry)
      return send(entry)
    }
    if (a && sub === 'gates') return send(gates(a, q.purpose))
    if (a && sub === 'versions') {
      const list = gates(a, b.purpose)
      const failed = list.filter(
        (g) =>
          !g.ok &&
          g.key !== 'reviewed' &&
          !(
            g.can_override &&
            b.overrides.some((x: { gate: string; reason: string }) => x.gate === g.key && x.reason.trim())
          ),
      )
      if (failed.length)
        return fail(
          'Requirements not met.',
          409,
          'conflict',
          failed.map((g) => g.detail),
        )
      const v = version(a, person(user))
      v.number = Math.max(v.number, ...a.reports.map((r) => r.version + 1))
      v.purpose = b.purpose
      v.names_person = b.include_identity
      v.gates = structuredClone(list)
      v.claims = v.claims.filter((c) => v.names_person || c.section !== 'IDENTITY')
      v.overrides = b.overrides.map((x: { gate: string }) => ({
        ...x,
        label: list.find((g) => g.key === x.gate)?.label,
        by: person(user),
      }))
      a.versions.unshift(v)
      if (list.some((g) => g.key === 'reviewed') || b.request_review) a.profile.work_state = 'IN_REVIEW'
      else {
        v.state = a.profile.work_state = 'COMPLETE'
        v.can_report = ['ACTOR', 'ONE_PAGE', 'EVIDENCE_PACK']
        v.cannot_report = [{ type: 'STIX', why: 'Claims graded: 1 claim still to grade.' }]
      }
      return send(v)
    }
    const v = versions.find((v) => v.id === key)
    if (v && area === 'versions' && sub === 'seal-cited') {
      const home = pages.find((a) => a.profile.id === v.profile.id)!,
        cited = new Set(v.claims.flatMap((c) => c.items.map((i) => i.id))),
        linked = home.items.filter((i) => cited.has(i.id) && i.state === 'LINKED')
      const left = linked.filter((i) => i.kind === 'DUMP')
      for (const i of linked.filter((i) => i.kind !== 'DUMP')) {
        i.state = 'SEALED'
        i.sealed_at = time()
        i.retention_until = null
        Object.assign(details.get(i.id)!, { locked_until: day(365), sealed_by: person(user) })
      }
      return send({
        sealed: linked.length - left.length,
        left: left.map((i) => ({ id: i.id, title: i.title, why: 'Sealing a dump locks other people\'s data. Confirm it on the item.' })),
        remaining: 0,
      })
    }
    if (v && area === 'versions' && sub !== 'reports') {
      const can = reviewer && v.author.id !== user.id && v.state === 'IN_REVIEW'
      // A review given to a claim since is part of what the version shows.
      const live = new Map(pages.flatMap((a) => a.claims).map((c) => [c.id, c.second_review]))
      for (const c of v.claims) c.second_review ??= live.get(c.id) ?? null
      if (sub === 'review' && post) {
        if (!can) return fail('An independent reviewer is required.', 403, 'refused')
        v.reviews.push({
          by: person(user),
          note: b.note,
          decision: b.decision,
          kind: 'INDEPENDENT',
          at: time(),
        })
        const approved = b.decision === 'APPROVED'
        v.state = approved ? 'COMPLETE' : 'RETURNED'
        v.can_report = approved
          ? [v.purpose === 'ATTRIBUTION' ? 'ATTRIBUTION' : 'ACTOR', 'ONE_PAGE', 'STIX', 'EVIDENCE_PACK']
          : []
        cards.find((c) => c.id === v.profile.id)!.work_state = approved ? 'COMPLETE' : 'WORKING'
      }
      return send({
        ...v,
        claims: v.claims.filter(
          (c) =>
            !['BEHAVIOUR', 'IDEOLOGY', 'IDENTITY'].includes(c.section) ||
            user.sections.some((s) => s === c.section),
        ),
        unreviewed: v.claims
          .filter((c) => c.confidence && !c.second_review && user.sections.some((s) => s === 'IDENTITY' || c.section !== 'IDENTITY'))
          .sort((x, y) => Number(y.section === 'IDENTITY') - Number(x.section === 'IDENTITY'))
          .map(({ id, label, value, section, graded_by }) => {
            const why =
              graded_by?.id === user.id
                ? 'A claim is reviewed by somebody who did not grade it.'
                : reviewer
                  ? ''
                  : 'Reviewing needs the reviewer role.'
            return { id, label, value, section, allowed: !why, why }
          }),
        review: {
          allowed: can ? 'INDEPENDENT' : null,
          why: can
            ? ''
            : v.state === 'IN_REVIEW'
              ? 'An independent reviewer is required.'
              : 'Review closed.',
        },
      })
    }
    if (post && ((v && sub === 'reports') || (a && sub === 'reports'))) {
      const owner = a || pages.find((p) => p.profile.id === v!.profile.id)!
      if (owner.items.some((i) => i.integrity_failed)) return fail('Hash check failed.', 409, 'conflict')
      if (v && !v.can_report.includes(b.type)) return fail('Review required.', 409, 'refused')
      const source = v || version(owner, person(user)),
        include: string[] = b.include || []
      if (include.length && !b.include_reason?.trim())
        return fail('Give a reason for including restricted sections.')
      if (include.some((section) => !user.sections.some((s) => s === section))) return absent()
      const text = [
        v ? b.type : 'Working copy',
        source.profile.display_name,
        source.classification,
        ...source.claims
          .filter((c) => !['BEHAVIOUR', 'IDEOLOGY'].includes(c.section) || include.includes(c.section))
          .map((c) => c.label + ' · ' + c.value),
        ...source.overrides.map((o) => o.label + ' · ' + o.reason),
        b.include_reason,
      ].join('\n')
      const row: T.ReportRow = {
        id: id(),
        profile: source.profile,
        version: source.number,
        type: b.type || 'WORKING',
        sections: include,
        classification: source.classification,
        sha256: 'demo-report',
        size: text.length,
        filename: 'demo-v' + source.number + '.txt',
        locked_until: day(365),
        superseded_at: null,
        superseded_reason: null,
        created_by: person(user),
        created_at: time(),
      }
      downloads.set(row.id, text)
      owner.reports.unshift(row)
      return send(row)
    }
    if (area === 'reports') {
      const rows = pages.flatMap((p) => p.reports).sort((x, y) => y.created_at.localeCompare(x.created_at))
      if (!key)
        return page(
          rows.filter(
            (r) => has(r.profile.display_name, term) && (!q.profile_id || q.profile_id === r.profile.id),
          ),
        )
      const r = rows.find((r) => r.id === key)
      if (!r || pages.find((a) => a.profile.id === r.profile.id)?.items.some((i) => i.integrity_failed))
        return absent()
      res.writeHead(200, {
        'Content-Type': 'text/plain',
        'Content-Disposition': 'attachment; filename=' + r.filename,
      })
      res.end(downloads.get(key))
      return
    }
    if (a && sub === 'network') {
      const p = a.profile,
        nodes: T.Network['nodes'] = [
          { id: p.id, name: p.display_name, profiled: true, kind: p.kind, centre: true },
        ]
      const edges = a.relationships.map((r) => {
        const target = r.other.id || r.id
        if (!nodes.some((n) => n.id === target))
          nodes.push({
            id: target,
            name: r.other.name,
            profiled: !!r.other.id,
            kind: r.other.kind,
            centre: false,
          })
        return {
          kind: 'TIE' as const,
          source: p.id,
          target,
          id: r.id,
          sign: r.sign,
          label: r.label,
          suggested: r.suggested,
          confidence: r.claim?.confidence || null,
          from: r.valid_from,
          to: r.valid_to,
        }
      })
      const paid = paidEdges(a)
      for (const n of paid.nodes) if (!nodes.some((x) => x.id === n.id)) nodes.push(n)
      return send({
        nodes,
        edges: [...edges, ...paid.edges],
        clusters:
          nodes.length === 4
            ? [{ ids: nodes.slice(1, 3).map((n) => n.id), explanation: 'Two shared references.' }]
            : [],
      } satisfies T.Network)
    }
    if (a && sub === 'relationships') {
      const other = cards.find((c) => c.id === b.other_id),
        kind = meta.relationship_types.find((t) => t.key === b.type)!,
        r = tie(other?.display_name || b.other_name, other, b.type, b.role || '')
      const [from, to] =
        b.direction === 'IN' ? [other?.kind, a.profile.kind] : [a.profile.kind, other?.kind]
      if ((from && !kind.from.includes(from)) || (to && !kind.to.includes(to)))
        return fail('“' + kind.label + '” cannot be used here.')
      r.direction = b.direction
      r.label = b.direction === 'IN' ? kind.inverse : kind.label
      r.valid_from = b.valid_from || null
      r.valid_to = b.valid_to || null
      a.relationships.push(r)
      return send(r)
    }
    if (area === 'relationships') {
      const owner = pages.find((p) => p.relationships.some((r) => r.id === key))!
      const r = owner.relationships.find((r) => r.id === key)!
      if (method === 'DELETE') {
        owner.relationships = owner.relationships.filter((t) => t !== r)
        return send()
      }
      const { other_id, ...rest } = b
      if (other_id) {
        const other = cards.find((c) => c.id === other_id)
        if (!other) return absent('That profile')
        if (r.other.id) return fail('That end has a profile already.', 409, 'conflict')
        r.other = { id: other.id, name: other.display_name, kind: other.kind }
      }
      Object.assign(r, rest)
      return send(r)
    }
    if (area === 'aliases' || area === 'accounts' || area === 'notes') {
      const owner = pages.find((p) => p[area].some((x) => x.id === key)),
        row = owner?.[area].find((x) => x.id === key)
      if (!owner || !row) return absent()
      if (method === 'PATCH') {
        Object.assign(row, b)
        if ('held_by' in row) settle(row)
        return send(row)
      }
      Object.assign(owner, { [area]: owner[area].filter((x) => x.id !== key) })
      return send()
    }
    if (a && sub === 'imports') {
      const source: string =
        b.text ||
        details
          .get(b.item_id)
          ?.chat?.speakers.map((s) => s.name)
          .join('\n') ||
        ''
      const lines = source
        .trim()
        .split(/\r?\n/)
        .filter((l) => l && !/^name,/i.test(l))
      if (!lines.length) return fail('Add a party to the roster.')
      if (b.source === 'ROSTER' && lines.every((l) => / - /.test(l) && !l.includes(',')))
        return fail(
          'No names were found. A roster needs a first line that names its columns, one of them "name". A staff list needs one person on each line, such as "umber__lark - owner".',
        )
      const group = a.profile.kind === 'GROUP' ? a.profile.display_name : b.group?.trim()
      if (b.source === 'STAFF_LIST' && !group)
        return fail('Say which group this list belongs to, so that its members have a group to belong to.')
      // As the server does: one word, a dash and a role. Anything else on a staff list is shown, not guessed at.
      const reads = (l: string) => b.source !== 'STAFF_LIST' || /^\S+( [-–] .+|,.+)?$/.test(l)
      const parties = lines.filter(reads).map((line): T.ImportBatch['parties'][number] => {
        const name = line.split(b.source === 'STAFF_LIST' ? / - |,/ : ',')[0].trim(),
          found = identifiers(line),
          strong = found.find((f) => f.strong && f.profiles.length),
          match = strong?.profiles[0] || cards.find((p) => p.display_name === name)
        return {
          id: id(),
          name,
          kind: 'INDIVIDUAL',
          identifiers: found.map((f) => ({ ...f, also_on: f.profiles, on_profile: false })),
          evidence: line,
          match: match ? ref(match) : null,
          match_reason: strong ? 'Strong identifier' : match ? 'Same handle' : null,
          decision: null,
          decided: null,
        }
      })
      if (a.profile.kind !== 'GROUP' && group) {
        const there = cards.find((p) => p.display_name === group)
        parties.unshift({
          id: id(),
          name: group,
          kind: 'GROUP',
          identifiers: [],
          evidence: group,
          match: there ? ref(there) : null,
          match_reason: there ? 'Same handle' : null,
          decision: there ? 'MATCH' : 'NEW',
          decided: there ? ref(there) : null,
        })
      }
      // What was pasted is kept, as a possible on the page it was pasted on.
      const pasted = b.text && item(a, meta.labels.source[b.source] + ' (pasted)', 'TEXT', b.text, 0)
      const batch: T.ImportBatch = {
        id: id(),
        profile: ref(a.profile),
        source: b.source,
        state: 'REVIEW',
        item_id: b.item_id || pasted.id,
        created_by: person(user),
        created_at: time(),
        notes: [],
        unread: lines.filter((l) => !reads(l)),
        parties,
        ties: parties.filter((p) => p.kind !== 'GROUP').map((p) => ({
          id: id(),
          source_name: p.name,
          target_name: group ?? a.profile.display_name,
          type: 'MEMBER_OF',
          label: 'is a member of',
          role: p.evidence.split(b.source === 'STAFF_LIST' ? / [-–] |,/ : ',').slice(1, 2).join() || '',
          valid_from: null,
          valid_to: null,
          evidence: p.evidence,
          decision: null,
        })),
      }
      batches.set(batch.id, batch)
      a.imports.push(batch)
      return send(batch)
    }
    if (area === 'imports') {
      const batch = batches.get(key)
      if (!batch) return absent()
      if (get) return send(batch)
      if (batch.state !== 'REVIEW') return fail('Review closed.', 409, 'conflict')
      if (sub === 'decisions') {
        for (const x of b.parties || []) {
          const p = batch.parties.find((p) => p.id === x.id)!
          p.decision = x.decision
          p.decided = x.profile_id ? ref(cards.find((c) => c.id === x.profile_id)!) : null
        }
        for (const x of b.ties || []) batch.ties.find((t) => t.id === x.id)!.decision = x.decision
        return send(batch)
      }
      if (sub === 'lines') {
        if (!batch.unread.includes(b.line)) return absent('That line')
        batch.unread = batch.unread.filter((l) => l !== b.line)
        if (b.name) {
          const there = cards.find((p) => p.display_name === b.name)
          batch.parties.push({
            id: id(),
            name: b.name,
            kind: 'INDIVIDUAL',
            identifiers: [],
            evidence: b.line,
            match: there ? ref(there) : null,
            match_reason: there ? 'Same handle' : null,
            decision: null,
            decided: null,
          })
          batch.ties.push({ ...batch.ties[0], id: id(), source_name: b.name, role: b.role ?? '', evidence: b.line, decision: null })
        }
        return send(batch)
      }
      if (sub === 'discard') {
        batch.state = 'DISCARDED'
        return send({ created: 0, matched: 0, ties: 0 })
      }
      if ([...batch.ties, ...batch.parties].some((p) => !p.decision))
        return fail('Decide every row.', 409, 'conflict')
      const owner = pages.find((a) => a.profile.id === batch.profile.id)!
      let created = 0,
        matched = 0,
        ties = 0
      batch.parties.forEach((p) => {
        if (p.decision === 'NEW') {
          const next = profile(p.name)
          pages.push(next)
          p.decided = ref(next.profile)
          created++
        }
        if (p.decision === 'MATCH') matched++
        const entry = batch.ties.find((t) => t.source_name === p.name)
        if (entry?.decision === 'ACCEPT' && p.decision !== 'IGNORE') {
          owner.relationships.push({
            ...tie(p.name, p.decided || undefined, entry.type, entry.role),
            direction: 'IN',
            label: 'has member',
          })
          ties++
        }
      })
      batch.state = 'APPLIED'
      return send({ created, matched, ties })
    }
    if (path === 'compare') {
      const first = pages.find((a) => a.profile.id === q.a),
        second = pages.find((a) => a.profile.id === q.b)
      if (!first || !second) return absent()
      const x = first.profile,
        y = second.profile
      return send({
        a: x,
        b: y,
        shared_accounts: first.accounts.filter((i) => second.accounts.some((j) => i.norm === j.norm)),
        shared_aliases: x.aliases.filter((v) => y.aliases.includes(v)),
        similar_aliases: [],
        shared_sources: [],
        shared_branding: assets(first, pages).flatMap(({ width, height, looks_like, ...one }) => {
          void width
          void height
          return looks_like
            .filter((l) => l.profile.id === y.id)
            .map((l) => ({
              a: one,
              b: second.items.find((i) => i.id === l.item_id)!,
              same_file: l.same_file,
            }))
        }),
        shared_groups: x.groups.filter((g) => y.groups.some((h) => h.id === g.id)),
        style: style(first).comparisons.find((c) => c.other.id === y.id) || null,
        previous_merge: x.merges.find((m) => m.loser.id === y.id) || null,
      } satisfies T.Compare)
    }
    if (a && sub === 'merge') {
      const other = cards.find((p) => p.id === b.loser_id)!
      other.merged_into = ref(a.profile)
      a.profile.merges.push({
        id: id(),
        loser: ref(other),
        reason: b.reason,
        by: person(user),
        at: time(),
        reversed: false,
      })
      return send()
    }
    if (area === 'merges') {
      const merge = cards.flatMap((p) => p.merges).find((m) => m.id === key)!
      merge.reversed = true
      cards.find((c) => c.id === merge.loser.id)!.merged_into = null
      return send()
    }
    if (a && sub === 'style') {
      const report = style(a)
      if (post && b.other_id) {
        const other = cards.find((p) => p.id === b.other_id)
        if (!other) return absent()
        const c = comparison(other, report.sources.words >= meta.policy.minimum_words)
        report.comparisons.unshift(c)
        return send(c)
      }
      return send(report)
    }
    if (a && sub === 'indicators') {
      if (b.excerpts.length < 3 || !b.counter_evidence)
        return fail('Three excerpts and evidence against are required.')
      if (
        b.excerpts.some(
          (e: { item_id: string; quote: string }) => !details.get(e.item_id)?.text.includes(e.quote),
        )
      )
        return fail('A quote is missing from the selected item.')
      const c = claim('Observation', b.statement, 'BEHAVIOUR')
      c.stance = b.mode
      a.claims.push(c)
      const x = {
        ...b,
        id: id(),
        claim: c,
        excerpts: b.excerpts.map((e: { item_id: string }) => ({
          ...e,
          item_title: details.get(e.item_id)!.title,
        })),
      }
      a.behaviour!.push(x)
      return send(x)
    }
    if (a && sub === 'motivations') {
      const label = meta.motivations.find((m) => m.key === b.value)!.label,
        c = claim(label, b.quote || label, 'IDEOLOGY')
      c.stance = b.stance
      a.claims.push(c)
      const x = { ...b, label, id: id(), claim: c }
      a.ideology!.motivations.push(x)
      return send(x)
    }
    if (a && sub === 'hypotheses') {
      const x = {
        id: id(),
        statement: b.statement,
        names_person: !!b.names_person,
        status: 'OPEN' as const,
        reason: '',
        stances: {},
        inconsistent: 0,
        unanswered: 0,
      }
      a.attribution.hypotheses.push(x)
      return send(x)
    }
    if (path.startsWith('style/comparisons/')) {
      for (const p of pages) {
        const c = style(p).comparisons.find((c) => path.split('/')[2] === c.id)
        if (!c) continue
        const i = item(
          p,
          'Typing signature compared with ' + c.other.display_name,
          'ANALYSIS',
          'Comparison of two texts.',
          0,
          'LINKED',
        )
        c.saved_item_id = i.id
        return send(i)
      }
    }
    if (['indicators', 'motivations'].includes(area)) {
      for (const p of pages) {
        const list = (area === 'indicators' ? p.behaviour : p.ideology?.motivations) ?? [],
          n = list.findIndex((x) => x.id === key)
        if (n < 0) continue
        p.claims = p.claims.filter((c) => c !== list[n].claim)
        list.splice(n, 1)
        return send()
      }
      return absent()
    }
    if (area === 'hypotheses') {
      const h = pages.flatMap((a) => a.attribution.hypotheses).find((x) => x.id === key)!
      if (method === 'DELETE') {
        for (const p of pages)
          p.attribution.hypotheses = p.attribution.hypotheses.filter((x) => x.id !== key)
        return send()
      }
      if (sub === 'items') {
        const k = path.split('/')[3]
        if (b.stance) h.stances[k] = b.stance
        else delete h.stances[k]
        h.inconsistent = Object.values(h.stances).filter((x) => x === 'INCONSISTENT').length
      } else Object.assign(h, b)
      return send(h)
    }
    if (area === 'users') {
      if (get) return send(users)
      if (!key) {
        const row: T.UserRow = {
          ...b,
          id: id(),
          is_active: true,
          created_at: time(),
          last_sign_in: null,
          is_master: false,
          last_address: null,
          failed_day: 0,
          locked_until: null,
        }
        users.push(row)
        return send(credentials(row.id))
      }
      const row = users.find((x) => x.id === key)
      if (!row) return absent()
      if (sub === 'reset') return send(credentials(row.id))
      Object.assign(row, b)
      return send(row)
    }
    if (path === 'auth/recovery-codes') return send({ codes: recovery })
    if (key === 'sessions' && area === 'auth') {
      settings.sessions = settings.sessions.filter((s) => s.id !== sub)
      return send()
    }
    if (area === 'settings') {
      if (!admin && !get) return absent()
      if (key === 'policy') {
        const problems = String(b.text)
          .split('\n')
          .filter((s) => !/^\w+: \d+$/.test(s))
          .map((s) => 'Check this line: ' + s)
        if (problems.length) return fail('Policy is invalid.', 400, 'invalid', problems)
        settings.policy.text = b.text
        settings.policy.activated_at = time()
      }
      if (key === 'declarations') {
        const declaration = settings.declarations.find((d) => d.key === b.key)!
        if (shownTo(user).declarations.find((d) => d.key === b.key)!.value && declaration.at !== b.replaces)
          return fail('This is on record already. Read it, then change it.', 409, 'conflict')
        Object.assign(declaration, { value: b.value, by: person(user), at: time() })
        if (undeclared(user)) user.fresh = true
      }
      return send(shownTo(user))
    }
    if (path === 'style/calibrations' && admin) {
      const r = { ...calibration, id: id(), language: b.language, synthetic: true, created_at: time() }
      settings.calibrations.unshift(r)
      return send(r)
    }
    // Routes
    return absent()
  } catch (e) {
    console.error(e)
    if (!res.headersSent) fail('Unable to process this request.', 500, 'server')
  }
}
export const api: Plugin = {
  name: 'local-api',
  configureServer(server) {
    server.middlewares.use(handler)
  },
  configurePreviewServer(server) {
    server.middlewares.use(handler)
  },
}
