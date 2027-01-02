// Evidence that is kept: the trash, what is going soon, the custody of one exhibit, and the checks an administrator runs.
import { useState } from 'react'
import { Link } from 'react-router'
import type * as T from '../contract/types'
import {
  Action,
  announce,
  Confirm,
  Copy,
  date,
  Download,
  Empty,
  failure,
  Flag,
  Form,
  ItemLink,
  ItemTitle,
  Loading,
  num,
  Panel,
  Popup,
  ProblemNote,
  ProfileLink,
  refresh,
  request,
  type Slot,
  stamp,
  Table,
  useAction,
  useData,
  useSession,
} from './core'

type Refused = { refused: { id: string; why: string }[] }
const day = 86400000
// "4 Mar 2026, 01:30 UTC+02:00 (3 Mar 2026, 23:30 UTC)": a time of day as it was entered and in UTC. A date alone stays a date.
export const offsetWords = (minutes: number) =>
  'UTC' +
  (minutes < 0 ? '-' : '+') +
  String(Math.floor(Math.abs(minutes) / 60)).padStart(2, '0') +
  ':' +
  String(Math.abs(minutes) % 60).padStart(2, '0')
export function moment(at?: string | null, offset?: number | null) {
  if (!at) return ''
  if (offset === null || offset === undefined) return date(at)
  const local = new Date(Date.parse(at) + offset * 60000).toISOString()
  const utc = new Date(at).toISOString()
  if (!offset) return date(utc) + ', ' + utc.slice(11, 16) + ' UTC'
  const same = local.slice(0, 10) === utc.slice(0, 10)
  return (
    date(local) + ', ' + local.slice(11, 16) + ' ' + offsetWords(offset) +
    ' (' + (same ? '' : date(utc) + ', ') + utc.slice(11, 16) + ' UTC)'
  )
}
// "+02:00" or "-03:30" as minutes, and the other way for a field's first value.
export const toOffset = (text: string) => {
  const m = /^([+-])(\d\d):(\d\d)$/.exec(text.trim())
  return m ? (m[1] === '-' ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3])) : 0
}
export const fromOffset = (minutes?: number | null) => offsetWords(minutes ?? 0).slice(3)
// The instant a date, a time of day and an offset name together, as the server takes it.
export const instant = (on: string, time: string, offset: number) =>
  new Date(Date.parse(on + 'T' + time + ':00Z') - offset * 60000).toISOString()
/** The field a UTC offset is typed in, wherever a time of day is asked for. */
export const offsetField = {
  className: 'mono',
  pattern: '[+\\-](0\\d|1[0-4]):[0-5]\\d',
  placeholder: '+00:00',
  title: 'The clock the time was read on, such as +02:00. Leave it empty for UTC.',
}
export function TimeFields({ at, offset }: { at?: string | null; offset?: number | null }) {
  const timed = at && offset !== null && offset !== undefined
  const local = timed ? new Date(Date.parse(at) + offset * 60000).toISOString() : ''
  return (
    <div className="grid thirds">
      <label>
        Date of the material
        <input name="occurred" type="date" defaultValue={(local || at || '').slice(0, 10)} />
      </label>
      <label>
        Time of day
        <input name="occurred_time" type="time" defaultValue={local.slice(11, 16)} />
      </label>
      <label>
        UTC offset
        <input
          name="occurred_offset"
          {...offsetField}
          defaultValue={timed ? fromOffset(offset) : ''}
        />
      </label>
    </div>
  )
}
// What a form with `TimeFields` sends: the instant and its offset, a day alone, or null for no date.
export function occurred(v: Record<string, string>) {
  if (!v.occurred) return { occurred_at: null, occurred_offset: null }
  if (!v.occurred_time) return { occurred_at: v.occurred + 'T12:00:00Z', occurred_offset: null }
  const offset = toOffset(v.occurred_offset || '+00:00')
  return { occurred_at: instant(v.occurred, v.occurred_time, offset), occurred_offset: offset }
}

// -- deleting, and the trash ------------------------------------------------------------------------------------
/** Why something was refused, one line for each thing that holds it. The server says it in one run of sentences: a sentence
 * that says what to do first stays with the one it is about, and a full stop inside a quoted title ends nothing. */
export function reasonsOf(why: string) {
  const out: string[] = []
  let quoted = 0,
    from = 0
  const end = (to: number) => {
    const sentence = why.slice(from, to).trim()
    if (sentence && out.length && /\bfirst\b/.test(sentence)) out[out.length - 1] += ' ' + sentence
    else if (sentence) out.push(sentence)
    from = to
  }
  for (let n = 0; n < why.length; n++) {
    if (why[n] === '“') quoted++
    else if (why[n] === '”') quoted = Math.max(0, quoted - 1)
    else if (!quoted && '.!?'.includes(why[n]) && /^\s+\S/.test(why.slice(n + 1))) end(n + 1)
  }
  end(why.length)
  return out
}
const refusals = (r: Refused) => r.refused.flatMap((x) => reasonsOf(x.why))
async function restore(ids: string[]) {
  const r = await request<{ restored: number } & Refused>('/items/restore', { ids })
  if (r.refused.length) throw { ...failure('It was not restored.'), reasons: refusals(r) }
  announce(r.restored === 1 ? 'Restored' : r.restored + ' restored')
}
export function DeleteItem({ i, done }: { i: T.ItemCard; done?: () => void }) {
  return (
    <Confirm
      label="Delete"
      title="Delete item"
      go="Move to trash"
      look="danger"
      reason="Why?"
      done={done}
      doIt={async (reason) => {
        const r = await request<{ trashed: number; purge_after: string | null } & Refused>('/items/trash', {
          ids: [i.id],
          reason,
        })
        if (r.refused.length) throw { ...failure('It was not deleted.'), reasons: refusals(r) }
        announce('In the trash until ' + date(r.purge_after), {
          label: 'Restore',
          run: () => void restore([i.id]).then(refresh),
        })
      }}
    >
      It goes to the trash and out of sight. It can be restored from there until it is purged.
    </Confirm>
  )
}
function PurgeNow({ r }: { r: T.TrashRow }) {
  return (
    <Confirm
      label="Purge now"
      title="Purge now"
      go="Destroy the file"
      final
      reason={'Why can it not wait until ' + date(r.purge_after) + '?'}
      doIt={async (reason) => {
        const out = await request<{ purged: number } & Refused>('/items/purge', { ids: [r.id], reason })
        if (out.refused.length) throw { ...failure('It was not purged.'), reasons: refusals(out) }
        announce('Purged')
      }}
    >
      The file is destroyed for good, today. The title, the hash and the history stay.
    </Confirm>
  )
}
export function Trash({ profile }: { profile?: string }) {
  const { write } = useSession(),
    r = useData<T.TrashPage>('/items/trash?limit=200' + (profile ? '&profile_id=' + profile : ''))
  if (r.isPending) return <Loading />
  if (!r.data) return <ProblemNote error={r.error} retry={() => void r.refetch()} />
  const t = r.data
  return (
    <section aria-label="Trash" className="stack">
      <div className="between">
        <h2>
          Trash <span className="chip">{t.total}</span>
        </h2>
        <small>Purged {t.days} days after deletion</small>
      </div>
      {t.rows.length ? (
        t.rows.map((x) => (
          <div className="panel queue" key={x.id}>
            <div className="between">
              <strong>
                <ItemTitle title={x.title} />
              </strong>
              <div className="row">
                {write && <Action doIt={() => restore([x.id])}>Restore</Action>}
                {t.can_purge_now && <PurgeNow r={x} />}
              </div>
            </div>
            <small>
              {!profile && (
                <>
                  <ProfileLink p={x.profile} /> ·{' '}
                </>
              )}
              Deleted {stamp(x.trashed_at)} by {x.trashed_by.name} · Purged after {date(x.purge_after)}
            </small>
            <p>{x.trash_reason}</p>
          </div>
        ))
      ) : (
        <Empty>The trash is empty</Empty>
      )}
    </section>
  )
}

// -- going soon -------------------------------------------------------------------------------------------------
const soon = (i: T.ItemCard) =>
  !!i.retention_until && !i.purged_at && !i.original_deleted && Date.parse(i.retention_until) <= Date.now() + 14 * day
export function GoingSoon({
  items,
  names = false,
  more,
}: {
  items: (T.ItemCard & { profile?: T.ProfileRef })[]
  names?: boolean
  more?: Slot
}) {
  const { write } = useSession(),
    due = items.filter(soon)
  if (!due.length) return null
  return (
    <section aria-label="Going soon" className="panel">
      <div className="between panelhead">
        <h2>
          Going soon <span className="chip">{due.length}</span>
        </h2>
        {more}
      </div>
      {due.map((i) => (
        <div className="line" key={i.id}>
          <span className="grow">
            <ItemLink i={i} />
            <span className="row metadata">
              {names && i.profile && <ProfileLink p={i.profile} />}
              <Flag tone="warn">
                {i.kind === 'DUMP' || i.state === 'LINKED' ? 'The original is deleted after ' : 'Due for deletion on '}
                {date(i.retention_until)}
              </Flag>
            </span>
          </span>
          {write && (
            <span className="end">
              <KeepLonger i={i} />
            </span>
          )}
        </div>
      ))}
    </section>
  )
}
/** What goes soon, everywhere, or on one profile when the list beside it is of that profile. */
export function ExpiringSoon({ more = false, profile }: { more?: boolean; profile?: string }) {
  // Asked for one profile, the list is of that profile, and not what is left of the first twenty of them all.
  const r = useData<{ rows: (T.ItemCard & { profile: T.ProfileRef })[]; total: number }>(
    '/items?expiring=true&limit=20' + (profile ? '&profile_id=' + encodeURIComponent(profile) : ''),
  )
  if (r.error) return <ProblemNote error={r.error} retry={() => void r.refetch()} />
  return r.data ? (
    <GoingSoon
      items={r.data.rows}
      names
      more={
        more && (
          <Link className="button" to="/evidence?expiring=true">
            See all {num(r.data.total)}
          </Link>
        )
      }
    />
  ) : null
}
export function KeepLonger({ i }: { i: T.ItemCard }) {
  return (
    <Popup label="Keep 90 days longer" title="Keep 90 days longer">
      {(close) => (
        <Form
          label="Keep 90 days longer"
          done={close}
          save={(v) =>
            request('/items/' + i.id + '/retention', {
              until: new Date(Math.max(Date.now(), Date.parse(i.retention_until!)) + 90 * day).toISOString(),
              reason: v.reason,
            })
          }
        >
          <label>
            Why?
            <input name="reason" required pattern=".*\S.*" />
          </label>
        </Form>
      )}
    </Popup>
  )
}

// -- one exhibit's record ---------------------------------------------------------------------------------------
function CustodyRows({ rows }: { rows: T.CustodyRow[] }) {
  return (
    <>
      {rows.map((l) => (
        <div key={l.seq}>
          <time>{stamp(l.at)}</time> {l.label} · {l.actor}
        </div>
      ))}
    </>
  )
}
export function Custody({ d }: { d: T.ItemDetail }) {
  const [all, show] = useState(false),
    whole = useData<{ rows: T.CustodyRow[]; total: number }>('/items/' + d.id + '/custody?limit=200', all),
    name = 'custody-' + (d.exhibit_ref || d.title)
  return (
    <>
      <div className="between">
        <h2>
          Custody log <span className="chip">{d.custody_total}</span>
        </h2>
        <div className="row">
          <Download path={'/items/' + d.id + '/custody.pdf'} filename={name + '.pdf'}>
            Custody record PDF
          </Download>
          <Download path={'/items/' + d.id + '/custody.csv'} filename={name + '.csv'}>
            Custody record CSV
          </Download>
        </div>
      </div>
      <div className="log" role="region" aria-label="Custody log" tabIndex={0}>
        {all && whole.data ? (
          <CustodyRows rows={[...whole.data.rows].reverse()} />
        ) : (
          <>
            <CustodyRows rows={d.custody} />
            {!!d.custody_first.length && (
              <>
                <div>
                  <small>{d.custody_total - d.custody.length - d.custody_first.length} rows between</small>
                </div>
                <CustodyRows rows={[...d.custody_first].reverse()} />
              </>
            )}
          </>
        )}
      </div>
      {d.custody_total > d.custody.length && !all && (
        <div className="row">
          <button onClick={() => show(true)}>Show the first 200 rows</button>
          <small>The downloads hold every row.</small>
        </div>
      )}
    </>
  )
}
export function Receipt({ d }: { d: T.ItemDetail }) {
  return (
    <span className="row nowrap">
      <small>Intake receipt</small>
      <Copy text={d.receipt} />
    </span>
  )
}
export function Repair({ d }: { d: T.ItemDetail }) {
  const { admin } = useSession()
  if (!admin || !d.integrity_failed || d.purged_at) return null
  return (
    <Popup label="Repair from a copy" title="Repair from a copy">
      {(close) => (
        <Form
          label="Put the file back"
          done={close}
          save={(_, f) => request('/items/' + d.id + '/repair', f)}
        >
          <p>Only a file with the SHA-256 and the BLAKE3 taken when it arrived is accepted.</p>
          <label>
            The copy
            <input name="file" type="file" required />
          </label>
        </Form>
      )}
    </Popup>
  )
}

// -- for an administrator: the keys, and a check of every file ---------------------------------------------------
export function KeysAndChecks() {
  const keys = useData<T.KeyInfo[]>('/evidence/keys'),
    check = useData<T.EvidenceCheck>('/evidence/check', true, { poll: (d) => !!d?.running }),
    a = useAction(),
    last = check.data?.last
  return (
    <>
      <Panel title="Encryption keys">
        <ProblemNote error={keys.error} />
        {keys.data && (
          <Table
            cols={['Key', 'Check value', 'Stored files', 'State']}
            rows={keys.data.map((k) => [
              <code>{k.id}</code>,
              k.check ? <code>{k.check}</code> : 'Not known',
              k.files,
              !k.present
                ? 'Not given to this server'
                : k.matches === false
                  ? 'Not the key the database knows'
                  : k.active
                    ? 'In use for new files'
                    : 'Retired, still opens older files',
            ])}
          />
        )}
      </Panel>
      <Panel
        title="Stored files"
        action={
          <button disabled={a.busy || check.data?.running} onClick={() => a.run(() => request('/evidence/check', {}))}>
            Check every file now
          </button>
        }
      >
        <ProblemNote error={a.error ?? check.error} />
        {check.data?.running ? (
          <p role="status">Every stored file is being hashed again.</p>
        ) : last ? (
          <p className={last.failed || last.unreachable ? 'problem' : 'success'} role="status">
            {last.matched} of {last.files} files matched their hash on {stamp(last.at)}, asked for by {last.by}.
            {!!last.failed && ' ' + last.failed + ' did not match.'}
            {!!last.unreachable && ' ' + last.unreachable + ' could not be reached.'}
          </p>
        ) : (
          <Empty>Not checked in full yet</Empty>
        )}
      </Panel>
    </>
  )
}

// -- sealing what a version cites --------------------------------------------------------------------------------
type Sealed = { sealed: number; left: { id: string; title: string; why: string }[]; remaining: number }
export async function sealCited(version: string) {
  let sealed = 0
  for (;;) {
    const r = await request<Sealed>('/versions/' + version + '/seal-cited', {})
    sealed += r.sealed
    if (r.remaining && r.sealed) continue
    return announce(
      (sealed === 1 ? '1 exhibit sealed' : sealed + ' exhibits sealed') +
        (r.left.length ? '. ' + r.left.length + ' left as they are: ' + r.left.map((x) => x.title).join(', ') : ''),
    )
  }
}
export function SealCited({ version }: { version: string }) {
  return <Action doIt={() => sealCited(version)}>Seal what it cites</Action>
}
