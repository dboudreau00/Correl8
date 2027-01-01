import { Link } from 'react-router'
import type * as T from '../contract/types'
import { Copy, defang, Empty, Paged, ProfileLink, Table, urlFor, useSession } from './core'
import './audit.css'
type Detail = Record<string, unknown>
type Label = (group: string, value: string) => string
const text = (v: unknown) => (typeof v === 'string' ? v : typeof v === 'number' ? String(v) : '')
const lower = (s: string) => s.charAt(0).toLowerCase() + s.slice(1)
// The ready-made views. The server holds the actions of each: /ledger?view=<key>.
export const views: [string, string][] = [
  ['signins', 'Sign-ins'],
  ['exports', 'Exports and downloads'],
  ['deletions', 'Deletions'],
  ['accounts', 'Accounts and access'],
  ['partners', 'Other firms'],
  ['refusals', 'Refusals'],
  ['integrity', 'Integrity'],
]
// One row as one plain sentence, after the name of whoever did it. An action without a sentence of its own reads as its label.
export function sentence(l: T.LedgerRow, label: Label) {
  const d = l.detail as Detail,
    thing = l.object?.label ? '“' + defang(l.object.label) + '”' : '',
    of = thing ? ' ' + thing : '',
    reason = d.reason && typeof d.reason === 'string' ? ': ' + defang(d.reason) : '',
    q = text(d.q) ? ' for “' + defang(text(d.q)) + '”' : '',
    level = (k: string, v: unknown): string =>
      Array.isArray(v)
        ? v.map((x) => label('section', String(x)).toLowerCase()).join(', ') || 'none'
        : typeof v === 'boolean'
          ? v
            ? 'on'
            : 'off'
          : k === 'role'
            ? label('role', String(v))
            : k === 'clearance'
              ? label('classification', String(v))
              : String(v),
    changes = () => {
      const was = (d.was ?? {}) as Detail,
        now = (d.now ?? {}) as Detail
      return Object.keys(now)
        .map((k) => (k === 'is_active' ? 'account' : k) + ' ' + level(k, was[k]) + ' to ' + level(k, now[k]))
        .join(', ')
    },
    count = (v: unknown, one: string, many: string) =>
      Array.isArray(v) && v.length ? v.length + ' ' + (v.length === 1 ? one : many) : ''
  const said: Record<string, () => string> = {
    SIGNED_IN: () => 'signed in' + (d.known_browser ? ', on a browser used before' : ''),
    SIGNED_OUT: () => 'signed out',
    SIGN_IN_FAILED: () =>
      'could not sign in: ' + (text(d.reason) || 'refused') + (d.account ? ' (typed mark ' + text(d.account) + ')' : ''),
    CONFIRM_FAILED: () => 'entered a wrong confirmation code',
    ACCESS_REFUSED: () =>
      d.not_listed
        ? 'was refused more often in one minute than is listed'
        : 'was refused: ' +
          text(d.method) +
          ' ' +
          text(d.route) +
          ', answer ' +
          text(d.status) +
          (d.reason ? ', ' + text(d.reason) : '') +
          (thing ? ', asking for ' + thing : ''),
    ACCOUNT_CREATED: () =>
      'made the account' +
      of +
      ': ' +
      [
        d.role && label('role', text(d.role)),
        d.clearance && label('classification', text(d.clearance)),
        d.master && 'master administrator',
      ]
        .filter(Boolean)
        .join(', '),
    ACCOUNT_CHANGED: () =>
      l.object_type === 'user' && d.now && typeof d.now === 'object'
        ? 'changed the account' + of + ': ' + changes()
        : 'changed an account' + of,
    ACCOUNT_RESET: () => 'reset the sign-in details of' + (of || ' an account'),
    ACCOUNT_UNLOCKED: () => 'ended the sign-in lock on' + (of || ' an account'),
    MASTER_GRANTED: () => 'made' + (of || ' an account') + ' a master administrator',
    MASTER_REMOVED: () => 'took the master administrator flag from' + (of || ' an account'),
    ITEM_OPENED: () => 'opened' + (of || ' an item'),
    ITEM_DOWNLOADED: () => 'downloaded the original of' + (of || ' an item'),
    ITEM_IMAGE_SHOWN: () => 'looked at the picture of' + (of || ' an item'),
    ITEM_TRASHED: () => 'put' + (of || ' an item') + ' in the trash' + reason,
    ITEM_RESTORED: () => 'took' + (of || ' an item') + ' out of the trash',
    ITEM_PURGED: () => 'deleted' + (of || ' an item') + ' for good' + reason,
    ITEM_RULED_OUT: () =>
      'ruled out' + (of || ' an item') + (d.was === 'SEALED' ? ', which was sealed' : '') + reason,
    ITEM_SEALED: () => 'sealed' + (of || ' an item'),
    REPORT_MADE: () => 'made the report' + of,
    REPORT_DOWNLOADED: () => 'downloaded the report' + of,
    PROFILE_OPENED: () => 'opened the profile',
    PROFILE_EXPORTED: () => 'exported the ' + (text(d.table) || 'profile') + ' table',
    PROFILES_EXPORTED: () => 'exported the profile list' + q,
    ACCESS_CHANGED: () =>
      'changed who may open the profile' +
      [count(d.added, 'person added or changed', 'people added or changed'), count(d.removed, 'removed', 'removed')]
        .filter(Boolean)
        .map((s, i) => (i ? ', ' : ': ') + s)
        .join(''),
    OWNER_TAKEN: () => 'gave the profile to a new owner' + reason,
    LEDGER_READ: () => 'read the activity log' + (d.whole ? ', whole' : ''),
    LEDGER_EXPORTED: () =>
      'exported ' + text(d.rows) + ' rows of the activity log' + (d.complete ? ', an unbroken run' : ', a chosen part'),
    LEDGER_VERIFIED: () =>
      'checked the ledger: ' +
      (d.intact ? 'intact' : 'changes found') +
      (text(d.unanchored) && d.unanchored !== 0 ? ', ' + text(d.unanchored) + ' rows not yet protected' : ''),
    LEDGER_ANCHORED: () => 'anchored the ledger at row ' + text(d.row),
    USERS_LISTED: () => 'read the account list',
    PROFILES_LISTED: () => 'read the profile list' + q,
    EVENTS_LISTED: () => 'read the event list' + q,
    REPORTS_LISTED: () => 'read the report list' + q,
    EVIDENCE_SEARCHED: () => 'searched the evidence' + q,
    SEARCHED: () => 'searched' + q,
    SIGNING_KEY_MADE: () => 'made the signing key ' + text(d.fingerprint).slice(0, 16),
  }
  return said[l.action]?.() ?? lower(l.label) + of
}
// "Activity" where the question starts: everything recorded about one item, report or account. For those who may read the log.
export function ActivityLink({ id, actor = false }: { id: string; actor?: boolean }) {
  const { reviewer } = useSession()
  return reviewer ? <Link to={'/activity?' + (actor ? 'actor=' : 'object_id=') + id}>Activity</Link> : null
}
// The SHA-256 of a file that leaves, to give to its recipient by another channel.
export function FileHash({ value, title = 'SHA-256 of the file' }: { value: string; title?: string }) {
  return (
    <span className="hash" title={title + ': ' + value}>
      <small>SHA-256</small>
      <code>{value.slice(0, 16)}…</code>
      <Copy text={value} />
    </span>
  )
}
// Shown to administrators and reviewers on Home and on Activity until a check passes again.
export function LedgerNotice() {
  const { me } = useSession()
  return me.notices?.ledger_broken ? (
    <div role="alert" className="problem">
      <strong>The last check of the ledger found changes</strong>
      <p>
        Keep the database as it is. <Link to="/activity">Activity</Link> has Check integrity, which lists the rows.
      </p>
    </div>
  ) : null
}
const about: Record<string, string> = {
  MANY_EXPORTS: 'view=exports',
  MANY_DELETIONS: 'view=deletions',
  SEALED_RULED_OUT: 'view=deletions',
  MANY_REFUSALS: 'view=refusals',
  REFUSALS: 'view=refusals',
  SIGN_IN_LOCKED: 'view=signins',
  ACCOUNT_UNLOCKED: 'view=signins',
  ADMIN_CHANGED: 'view=accounts',
  ACCOUNT_MADE: 'view=accounts',
  OWNER_LEFT: 'view=accounts',
  OWNER_TAKEN: 'view=accounts',
  LEDGER_BROKEN: 'view=integrity',
}
// From an alert for administrators to the rows it is about.
export function AlertLink({ a }: { a: T.Alert }) {
  const { reviewer } = useSession(),
    shared = a.kind === 'SHARE' ? (a.profile ? urlFor(a.profile) + '?tab=sharing' : '/sharing') : /^(SHARING$|PARTNER_)/.test(a.kind) ? '/sharing?tab=access' : '',
    day = new Date(Date.parse(a.at) - 86400000).toISOString().slice(0, 10),
    query = a.kind === 'DAILY_DIGEST' ? 'from=' + day + '&to=' + day : about[a.kind]
  if (shared) return <Link to={shared}>Open Sharing</Link>
  return reviewer && query ? <Link to={'/activity?' + query}>Open Activity</Link> : null
}
function Where({ l, filter }: { l: T.LedgerRow; filter: (v: Record<string, string>) => void }) {
  const via = text(l.detail.via),
    who = text(l.detail.operator) || text(l.detail.os_user)
  if (via) return <small>{via + (who ? ', ' + who : '') + (l.detail.host ? ' on ' + text(l.detail.host) : '')}</small>
  return (
    <>
      {l.address && (
        <button className="link" title="Everything from this address" onClick={() => filter({ address: l.address! })}>
          {l.address}
        </button>
      )}
      {l.session && (
        <button className="link" title="Everything in this session" onClick={() => filter({ session: l.session! })}>
          <small>Session {l.session.slice(0, 8)}</small>
        </button>
      )}
    </>
  )
}
export function ActivityLog({
  path,
  local,
  filter,
  clear,
}: {
  path: string
  local: boolean
  filter: (v: Record<string, string>) => void
  clear?: () => void
}) {
  const { label } = useSession()
  // Seconds, in the same shape either way. 'sv-SE' writes a date as 2027-01-01 09:14:07.
  const when = (at: string) => (local ? new Date(at).toLocaleString('sv-SE') : at.slice(0, 19).replace('T', ' '))
  return (
    <Paged<T.LedgerRow> path={path}>
      {(rows, total) =>
        rows.length ? (
          <>
            <p className="pad count">
              {total.toLocaleString('en-US')} {total === 1 ? 'row' : 'rows'}
            </p>
            <Table
              look="audit"
              cols={['Time (' + (local ? 'local' : 'UTC') + ')', 'Who', 'What', 'Where from', 'Details']}
              rows={rows.map((l) => [
                <>
                  <time dateTime={l.at}>{when(l.at)}</time>
                  <small>Row {l.seq}</small>
                </>,
                <>
                  {l.actor_id ? (
                    <button
                      className="link"
                      title="Everything this person did"
                      onClick={() => filter({ actor: l.actor_id! })}
                    >
                      {l.actor}
                    </button>
                  ) : (
                    <em>{l.actor}</em>
                  )}
                  {l.actor_email && <small>{l.actor_email}</small>}
                </>,
                <>
                  <small>{l.label}</small>
                  <span>{sentence(l, label)}</span>
                  <span className="row">
                    {l.profile && <ProfileLink p={l.profile} />}
                    {l.object_type === 'item' && l.object?.label && (
                      <Link to={(l.profile ? urlFor(l.profile) : '/evidence') + '?item=' + l.object_id}>Open</Link>
                    )}
                    {l.object_id && (
                      <button
                        className="link"
                        title="Everything done to this"
                        onClick={() => filter({ object_id: l.object_id! })}
                      >
                        <small>Its activity</small>
                      </button>
                    )}
                  </span>
                </>,
                <Where l={l} filter={filter} />,
                <details>
                  <summary>Details</summary>
                  <pre tabIndex={0}>
                    {defang(
                      JSON.stringify(
                        {
                          seq: l.seq,
                          at: l.at,
                          actor_id: l.actor_id,
                          action: l.action,
                          object_type: l.object_type,
                          object_id: l.object_id,
                          session: l.session,
                          detail: l.detail,
                        },
                        null,
                        2,
                      ),
                    )}
                  </pre>
                </details>,
              ])}
            />
          </>
        ) : (
          <Empty clear={clear}>No activity matches</Empty>
        )
      }
    </Paged>
  )
}
