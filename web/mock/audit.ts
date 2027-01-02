// The audit log, the master administrator and the ledger export, as the server answers them. Everything here is invented.
import type * as T from '../contract/types'
import { alerts, id, ledger, pages, person, ref, time, users } from './fixtures.ts'
type Answer = { status: number; body?: unknown; file?: { name: string; text: string; sha256: string } }
type Asked = { path: string; method?: string; b: Record<string, string>; query: URLSearchParams; user: T.User }
const refuse = (status: number, code: T.ApiError['error']['code'], message: string, reasons: string[] = []): Answer => ({
  status,
  body: { error: { code, message, reasons } } satisfies T.ApiError,
})
const FILTERS = ['action', 'view', 'actor', 'profile_id', 'object_id', 'address', 'session', 'from', 'to']
const VIEWS: Record<string, string[]> = {
  signins: ['SIGNED_IN', 'SIGNED_OUT', 'SIGN_IN_FAILED', 'CONFIRM_FAILED', 'ACCOUNT_UNLOCKED'],
  exports: ['ITEM_DOWNLOADED', 'REPORT_DOWNLOADED', 'REPORT_MADE', 'PROFILE_EXPORTED', 'PROFILES_EXPORTED', 'LEDGER_EXPORTED'],
  deletions: ['ITEM_TRASHED', 'ITEM_RESTORED', 'ITEM_PURGED', 'ITEM_RULED_OUT'],
  accounts: ['ACCOUNT_CREATED', 'ACCOUNT_CHANGED', 'ACCOUNT_RESET', 'ACCOUNT_UNLOCKED', 'MASTER_GRANTED', 'ACCESS_CHANGED', 'OWNER_TAKEN'],
  partners: ['SHARING_ALLOWED', 'SHARE_RELEASED', 'SHARE_RECEIVED'],
  refusals: ['ACCESS_REFUSED', 'SIGN_IN_FAILED', 'CONFIRM_FAILED'],
  integrity: ['LEDGER_VERIFIED', 'LEDGER_ANCHORED', 'LEDGER_EXPORTED', 'LEDGER_READ'],
}
const [dana, ari, nell, bo, , kim] = users
const [forge] = pages
const screenshot = forge.items[0]
const other = id(),
  sessionOf: Record<string, string> = { [ari.id]: other }
// What an audit is asked about: sign-ins, a refusal, an account change, downloads, a deletion. Restricted rows are whole,
// because the first account of the mock is the master administrator.
const story: [T.UserRow | null, string, string, Partial<T.LedgerRow>][] = [
  [dana, 'SIGNED_IN', 'Signed in', { address: '192.0.2.10', object: { type: 'user', id: dana.id, label: 'Dana Birch (admin@example.test)' } }],
  [null, 'SIGN_IN_FAILED', 'Sign-in failed', { address: '203.0.113.77', detail: { reason: 'wrong password', address: '203.0.113.77' }, object: { type: 'user', id: bo.id, label: 'Bo Flint (viewer@example.test)' } }],
  [ari, 'ITEM_DOWNLOADED', 'Original downloaded', { address: '192.0.2.24', session: other, object: { type: 'item', id: screenshot.id, label: screenshot.title }, detail: { sha256: '9f2c'.repeat(16) } }],
  [ari, 'PROFILE_EXPORTED', 'Table exported', { address: '192.0.2.24', session: other, detail: { table: 'claims' } }],
  [bo, 'ACCESS_REFUSED', 'Request refused', { address: '192.0.2.31', profile: null, object: { type: 'user', id: dana.id, label: 'Dana Birch (admin@example.test)' }, detail: { method: 'PATCH', route: '/users/{id}', status: 403, code: 'refused' } }],
  [kim, 'ACCOUNT_CHANGED', 'Account changed', { address: '192.0.2.10', profile: null, object: { type: 'user', id: nell.id, label: 'Nell Vale (reviewer@example.test)' }, detail: { was: { role: 'ANALYST', clearance: 'AMBER' }, now: { role: 'REVIEWER', clearance: 'RED' } } }],
  [ari, 'SEARCHED', 'Searched', { address: '192.0.2.24', session: other, profile: null, object: null, detail: { q: 'loom_07 escrow', route: '/search' } }],
  [ari, 'ITEM_TRASHED', 'Item put in the trash', { address: '192.0.2.24', session: other, object: { type: 'item', id: screenshot.id, label: screenshot.title }, detail: { reason: 'A duplicate of the roster post.' } }],
  [nell, 'LEDGER_VERIFIED', 'Ledger checked', { address: '192.0.2.40', profile: null, object: null, detail: { intact: true, rows: 12, anchors: 3, unanchored: 2 } }],
  [null, 'ACCOUNT_UNLOCKED', 'Account unlocked', { profile: null, object: { type: 'user', id: bo.id, label: 'Bo Flint (viewer@example.test)' }, detail: { via: 'command line', os_user: 'ops', host: 'correl8-01' } }],
]
story.forEach(([who, action, label, more], i) =>
  ledger.unshift({
    seq: ledger.length + 1,
    at: time(-0.2 + i * 0.01),
    actor: who?.name ?? (more.detail?.via ? 'command line' : 'system'),
    actor_id: who?.id ?? null,
    actor_email: who?.email ?? null,
    action,
    label,
    object_type: more.object?.type ?? null,
    object_id: more.object?.id ?? null,
    object: null,
    profile: ref(forge.profile),
    address: null,
    session: who ? (sessionOf[who.id] ??= id()) : null,
    detail: {},
    ...more,
  }),
)
const state = { anchor: ledger.length - 2, anchored_at: time(-0.01) }
const exportsMade: T.LedgerExport[] = []
const keys: T.SigningKey[] = [{ fingerprint: '4e1a7c09b2d35f68'.repeat(4), created_at: time(-40), retired_at: null }]
export const signingKeys = keys
export const notices = (user: T.User) => (['ADMIN', 'REVIEWER'].includes(user.role) ? { ledger_broken: false } : {})
// Administrators who are not the master, and reviewers, are shown a row as far as their clearance goes: here, without what
// a refused request asked for and without the words of a search.
function shown(l: T.LedgerRow, user: T.User): T.LedgerRow {
  if (user.master) return l
  const detail = { ...l.detail }
  delete detail.q
  return l.action === 'ACCESS_REFUSED' ? { ...l, detail, object: null, object_id: null } : { ...l, detail }
}
function ledgerState(): T.LedgerState {
  const open = ledger.filter((l) => l.seq > state.anchor)
  return {
    rows: ledger.length,
    unanchored: open.length,
    unanchored_since: open.length ? open[open.length - 1].at : null,
    anchor: state.anchor,
    anchored_at: state.anchored_at,
    checked_at: time(-0.5),
    intact: true,
  }
}
function chosen(query: URLSearchParams) {
  const actions = [...query.getAll('action').filter(Boolean), ...(VIEWS[query.get('view') ?? ''] ?? [])],
    actor = query.get('actor')?.toLowerCase(),
    at = (name: string) => query.get(name) ?? ''
  return ledger.filter(
    (l) =>
      (!actions.length || actions.includes(l.action)) &&
      (!actor || l.actor_id === actor || l.actor.toLowerCase().includes(actor) || !!l.actor_email?.includes(actor)) &&
      (!at('profile_id') || l.profile?.id === at('profile_id')) &&
      (!at('object_id') || l.object_id === at('object_id')) &&
      (!at('address') || l.address === at('address')) &&
      (!at('session') || l.session === at('session')) &&
      (!at('from') || l.at >= at('from')) &&
      (!at('to') || l.at.slice(0, 10) <= at('to')),
  )
}
/** What this file answers. Nothing for everything else. */
export function audit({ path, method, b, query, user }: Asked): Answer | undefined {
  const get = method === 'GET',
    admin = user.role === 'ADMIN',
    auditor = admin || user.role === 'REVIEWER',
    onlyMaster = refuse(403, 'refused', 'Only a master administrator can do that. Ask the person who answers for this installation.'),
    [area, key, sub] = path.split('/')
  if (area === 'ledger') {
    if (!auditor) return refuse(403, 'refused', 'Only an administrator or a reviewer can read the whole ledger.')
    if (!key && get) {
      const unknown = [...query.keys()].filter((k) => ![...FILTERS, 'limit', 'offset'].includes(k))
      if (unknown.length || (query.get('view') && !VIEWS[query.get('view')!]))
        return refuse(400, 'invalid', 'This list has no filter called ' + (unknown.join(', ') || query.get('view')) + '.')
      const rows = chosen(query).map((l) => shown(l, user)),
        start = Number(query.get('offset')) || 0
      return { status: 200, body: { total: rows.length, rows: rows.slice(start, start + (Number(query.get('limit')) || 50)) } }
    }
    if (key === 'state') return { status: 200, body: ledgerState() }
    if (key === 'verify')
      return {
        status: 200,
        body: {
          rows: ledger.length,
          anchors: 3,
          intact: true,
          problems: [],
          checked_at: time(),
          unanchored: ledgerState().unanchored,
          unanchored_since: ledgerState().unanchored_since,
          restored: [],
          clock: '',
        } satisfies T.LedgerVerdict,
      }
    if (key === 'anchor') {
      if (!admin) return refuse(403, 'refused', 'Only an administrator can do that.')
      Object.assign(state, { anchor: ledger.length, anchored_at: time() })
      return { status: 200, body: { ...ledgerState(), anchored: state.anchor } }
    }
    if (key === 'exports') return user.master ? { status: 200, body: { total: exportsMade.length, rows: exportsMade } } : onlyMaster
    if (key === 'export') {
      if (!user.master) return onlyMaster
      if (!user.fresh) return refuse(403, 'confirm', 'Enter a new authenticator code to continue.')
      const rows = chosen(query),
        whole = ![...query.keys()].length,
        seqs = rows.map((l) => l.seq),
        stamp = time().replace(/[-:]/g, '').slice(0, 15).replace('T', '-')
      const made: T.LedgerExport = {
        id: id(),
        by: person(user),
        at: time(),
        filters: Object.fromEntries(query),
        first_seq: seqs.length ? Math.min(...seqs) : null,
        last_seq: seqs.length ? Math.max(...seqs) : null,
        rows: rows.length,
        complete: whole,
        filename: 'correl8-ledger-' + stamp + '-rows-' + (seqs.length ? Math.min(...seqs) + '-' + Math.max(...seqs) : 'empty') + (whole ? '' : '-part') + '.zip',
        sha256: Array.from({ length: 64 }, (_, i) => '0123456789abcdef'[(rows.length * 7 + i * 5 + exportsMade.length) % 16]).join(''),
        size: 2048 + rows.length * 300,
        fingerprint: keys[0].fingerprint,
      }
      exportsMade.unshift(made)
      return { status: 200, file: { name: made.filename, text: 'A demonstration export of ' + rows.length + ' rows.', sha256: made.sha256 } }
    }
  }
  if (area === 'users' && sub === 'unlock' && admin) {
    const row = users.find((x) => x.id === key)
    if (!row) return refuse(404, 'not_found', 'That account does not exist, or you cannot open it.')
    Object.assign(row, { locked_until: null, failed_day: 0 })
    return { status: 200, body: row }
  }
  if (area === 'users' && key && admin && !get) {
    // Who may change an administrator, and that nobody clears themselves.
    const row = users.find((x) => x.id === key)
    const lowers =
      sub === 'reset' ||
      (b.role && b.role !== 'ADMIN') ||
      (b as { is_active?: boolean }).is_active === false ||
      (Array.isArray((b as { sections?: string[] }).sections) && row?.sections.some((s) => !(b as unknown as { sections: string[] }).sections.includes(s)))
    if (row?.role === 'ADMIN' && lowers && !user.master)
      return refuse(403, 'refused', 'Only a master administrator can demote, lower, switch off or reset an administrator. Ask one, or use the `correl8` command on the server.')
    if (row?.is_master && b.role && b.role !== 'ADMIN')
      return refuse(409, 'conflict', row.name + ' is a master administrator, and a master is an administrator. Take that away first, on the server: `correl8 master --email ' + row.email + ' --remove`.')
  }
  if (path === 'profiles/ownerless')
    return user.master
      ? {
          status: 200,
          body: pages
            .filter((a) => users.find((u) => u.id === a.profile.owner.id)?.is_active === false)
            .map((a) => ({
              ...ref(a.profile),
              visibility: a.profile.visibility,
              owner_id: a.profile.owner.id,
              owner_name: a.profile.owner.name,
              listed: 0,
            })) satisfies T.OwnerlessProfile[],
        }
      : onlyMaster
  if (area === 'profiles' && sub === 'owner' && method === 'POST') {
    if (!user.master) return onlyMaster
    if (!user.fresh) return refuse(403, 'confirm', 'Enter a new authenticator code to continue.')
    const a = pages.find((x) => x.profile.id === key),
      to = users.find((u) => u.id === (b.owner_id || user.id))
    if (!a || !to) return refuse(404, 'not_found', 'That profile does not exist, or you cannot open it.')
    if ((b.reason ?? '').trim().length < 10)
      return refuse(400, 'invalid', 'Say why, in a sentence: it is recorded and sent to everybody concerned.')
    const old = a.profile.owner
    a.profile.owner = person(to)
    const message = user.name + ', a master administrator, gave this profile to ' + to.name + ' because the account of its owner, ' + old.name + ', is switched off. The reason given: ' + b.reason
    alerts.unshift({ id: id(), kind: 'OWNER_TAKEN', message, profile: ref(a.profile), other: null, item_id: null, at: time(), read: false })
    ledger.unshift({
      ...ledger[0],
      seq: ledger.length + 1,
      at: time(),
      actor: user.name,
      actor_id: user.id,
      actor_email: user.email,
      action: 'OWNER_TAKEN',
      label: 'Profile given to a new owner',
      object_type: 'profile',
      object_id: a.profile.id,
      object: { type: 'profile', id: a.profile.id, label: a.profile.display_name },
      profile: ref(a.profile),
      detail: { was: old.id, now: to.id, reason: b.reason },
    })
    return { status: 200, body: { id: a.profile.id, owner: person(to) } }
  }
  return undefined
}
