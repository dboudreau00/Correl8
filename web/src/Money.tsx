import { useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import type * as T from '../contract/types'
import {
  announce,
  Confirm,
  Copy,
  date,
  Dialog,
  Download,
  Empty,
  failure,
  Form,
  ItemLink,
  ItemTitle,
  keep,
  Options,
  Panel,
  Popup,
  ProfileLink,
  ProfileSelect,
  reasons,
  request,
  restore,
  short,
  TlpChip,
  useAction,
  useParamsState,
  useSession,
  urlFor,
  type Values,
  Why,
} from './core'
import { possible, usable } from './Items'
import './money.css'
export type Holder = { held_by: T.HeldBy | ''; holder: string }
const name: Record<string, string> = {
  EXCHANGE: 'Name of the exchange',
  MIXER: 'Name of the mixer',
  PAYMENT_SERVICE: 'Name of the service',
  PERSON: 'Name or handle',
  OTHER: 'Name',
}
/** Whose an identifier is. In a form it sends held_by and holder. With `on` its value is kept by whoever shows it. */
export function Whose({
  initial,
  value,
  on,
  label = 'Whose is it?',
  none,
}: {
  initial?: { held_by: T.HeldBy; holder: string }
  value?: Holder
  on?: (v: Holder) => void
  label?: string
  none?: string
}) {
  const [own, set] = useState<Holder>(initial ?? { held_by: 'ACTOR', holder: '' }),
    now = value ?? own,
    change = (v: Holder) => (on ? on(v) : set(v)),
    named = now.held_by && now.held_by !== 'ACTOR'
  return (
    <div className="whose">
      <label>
        {label}
        <select
          name={on ? undefined : 'held_by'}
          value={now.held_by}
          onChange={(e) => change({ ...now, held_by: e.target.value as T.HeldBy })}
        >
          {none && <option value="">{none}</option>}
          <Options group="held_by" />
        </select>
      </label>
      {named && (
        <label>
          {name[now.held_by]}
          <input
            name={on ? undefined : 'holder'}
            value={now.holder}
            maxLength={200}
            placeholder="If it is known"
            onChange={(e) => change({ ...now, holder: e.target.value })}
          />
        </label>
      )}
    </div>
  )
}
/** A wallet on a chain Correl8 does not know is kept with the chain in front of it. */
export const typed = ({ chain, ...v }: Values): Values => (chain ? { ...v, value: chain.trim() + ':' + v.value } : v)

// -- the tools over the Accounts tab --------------------------------------------------------------------------

export function AccountTools({
  a,
  shown,
  clusters,
  cluster,
  pick,
}: {
  a: T.ProfilePage
  shown: T.Account[]
  clusters: string[]
  cluster: string
  pick: (v: string) => void
}) {
  const p = a.profile,
    act = useAction(),
    file = (table: string) => '/profiles/' + p.id + '/export.csv?table=' + table
  return (
    <div className="row">
      {p.can_write && <PasteIdentifiers a={a} clusters={clusters} />}
      {p.can_write && a.accounts.length > 1 && <LabelSet a={a} clusters={clusters} now={cluster} />}
      {a.accounts.length > 0 && (
        <>
          <button
            type="button"
            onClick={() =>
              act.run(async () => {
                await navigator.clipboard.writeText(shown.map((x) => restore(x.value)).join('\n'))
                announce('Copied ' + shown.length)
              }, false)
            }
          >
            Copy all
          </button>
          <Download path={file('identifiers')} filename={p.display_name + '-identifiers.csv'}>
            Export CSV
          </Download>
          <Download path={file('indicators')} filename={p.display_name + '-indicators.csv'}>
            Export indicators (CSV)
          </Download>
        </>
      )}
      {clusters.length > 0 && (
        <select className="auto" aria-label="Cluster" value={cluster} onChange={(e) => pick(e.target.value)}>
          <option value="">All clusters</option>
          {clusters.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
      )}
      {act.note}
    </div>
  )
}
function LabelSet({ a, clusters, now }: { a: T.ProfilePage; clusters: string[]; now: string }) {
  return (
    <Popup label="Label a set" title="Label a set" roomy>
      {(close) => (
        <Form
          label="Save label"
          done={close}
          save={(v, f) => {
            const account_ids = f.getAll('account')
            if (!account_ids.length) throw failure('Choose the identifiers that get the label.')
            return request('/profiles/' + a.profile.id + '/clusters', { cluster: v.cluster, account_ids }, 'PUT')
          }}
        >
          <label>
            Cluster
            <input name="cluster" defaultValue={now} maxLength={80} list="clusters" placeholder="Cash-out wallets" />
            <datalist id="clusters">
              {clusters.map((c) => (
                <option key={c} value={c} />
              ))}
            </datalist>
            <small>Leave it empty to take the label off.</small>
          </label>
          <div className="attach" role="group" aria-label="Identifiers">
            <ul>
              {a.accounts.map((x) => (
                <li key={x.id}>
                  <label>
                    <input type="checkbox" name="account" value={x.id} defaultChecked={!!now && x.cluster === now} />
                    <span>
                      <code className="break">{x.value}</code>
                      <small>{[x.type_label, x.belongs_to, x.cluster && 'Cluster ' + x.cluster].filter(Boolean).join(' · ')}</small>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          </div>
        </Form>
      )}
    </Popup>
  )
}
/** Long words with digits in them that nothing was read from: likelier a slip in an address than prose. The server works out
 * the checksums, and a value that fails one is simply not among what it read. */
export const slips = (text: string, read: string[]) =>
  text
    .split(/[\s,;"'()<>]+/)
    .filter((w) => /^[\w:.+-]{26,}$/.test(w) && /\d/.test(w) && !read.some((v) => w.includes(v) || v.includes(w)))
/** What is said about them, wherever text is pasted. */
export const slipWords = (words: string[], then = 'or add it with its type') =>
  'Not read: ' + words.slice(0, 5).map((w) => short(w, 44)).join(', ') + '. Check for a typing slip, ' + then + '.'
// Nobody holds a transaction or a file's hash, so whose it is is not asked.
const notHeld = /^(none|TXID|HASH_)/
type Row = { key: string; readings: T.IdentifierHit[]; type: string; on: boolean; whose: Holder }
/** One row for each value. Where it can be several things, the person says which. */
function rowsOf(hits: T.IdentifierHit[], profile: string): Row[] {
  const by = Map.groupBy(hits, (h) => (h.unsure ? h.norm.toLowerCase() : h.type + h.norm))
  return [...by].map(([key, readings]) => {
    const [h] = readings,
      here = h.marked.find((m) => m.profile.id === profile),
      said = here ?? h.marked[0] ?? h.suggested
    return {
      key,
      readings,
      type: readings.length > 1 ? '' : h.type,
      on: !here && !h.profiles.some((p) => p.id === profile),
      whose: said ? { held_by: said.held_by, holder: said.holder } : { held_by: 'ACTOR', holder: '' },
    }
  })
}
function Judge({ p }: { p: T.ProfileRef }) {
  const [sure, set] = useState('')
  return (
    <>
      <label>
        <span>
          Is this about <bdi>{short(p.display_name)}</bdi>?
        </span>
        <select name="relevance" value={sure} onChange={(e) => set(e.target.value)}>
          <option value="">Not judged yet</option>
          <Options group="confidence" />
        </select>
      </label>
      {sure && <Why from={reasons('Link', p.id)} />}
    </>
  )
}
function PasteIdentifiers({ a, clusters }: { a: T.ProfilePage; clusters: string[] }) {
  const p = a.profile,
    [text, write] = useState(''),
    [read, set] = useState<{ text: string; rows: Row[] }>(),
    timer = useRef(0),
    act = useAction(),
    rows = read?.rows ?? [],
    chosen = rows.filter((r) => r.on && r.type !== 'none'),
    change = (row: Row, v: Partial<Row>) =>
      set((now) => now && { ...now, rows: now.rows.map((r) => (r.key === row.key ? { ...r, ...v } : r)) })
  const odd = slips(
    read?.text ?? '',
    rows.flatMap((r) => r.readings.map((h) => h.value)),
  )
  function input(v: string, wait = 500) {
    write(v)
    clearTimeout(timer.current)
    timer.current = window.setTimeout(
      () =>
        void act.run(async () => {
          const hits = v.trim() ? await request<T.IdentifierHit[]>('/search/identifiers', { text: v }) : []
          set({ text: v, rows: rowsOf(hits, p.id) })
        }, false),
      wait,
    )
  }
  return (
    <Popup label="Paste identifiers" title="Paste identifiers" roomy primary>
      {(close) => (
        <Form
          label={chosen.length ? 'Add ' + chosen.length + (chosen.length === 1 ? ' identifier' : ' identifiers') : 'Add identifiers'}
          disabled={!chosen.length || read?.text !== text}
          done={() => {
            close()
            write('')
            set(undefined)
          }}
          save={async (v) => {
            const r = await request<{ added: number; changed: number }>('/profiles/' + p.id + '/accounts/paste', {
              text,
              cluster: v.cluster,
              relevance: v.relevance || undefined,
              reason: v.reason,
              accounts: chosen.map((r) => ({
                type: r.type,
                value: r.readings.find((h) => h.type === r.type)!.value,
                held_by: r.whose.held_by,
                holder: r.whose.held_by === 'ACTOR' ? '' : r.whose.holder,
              })),
            })
            if (v.reason) keep(reasons('Link', p.id), v.reason, 3)
            announce(r.added + ' added' + (r.changed ? ', ' + r.changed + ' changed' : ''))
          }}
        >
          <label>
            Text
            <textarea
              className="mono"
              rows={5}
              value={text}
              placeholder="A post, a list of wallets, a chat"
              onPaste={() => (timer.current = -1)}
              onChange={(e) => input(e.target.value, timer.current === -1 ? 0 : 500)}
            />
            <small>The text is kept as evidence, and the identifiers rest on it.</small>
          </label>
          {act.note}
          {read && !rows.length && !!read.text.trim() && <Empty>No identifiers in this text</Empty>}
          {rows.length > 0 && (
            <div className="pasted" role="group" aria-label="Identifiers found">
              {rows.map((r) => {
                const h = r.readings[0],
                  value = h.value
                return (
                  <div key={r.key} className={r.on ? 'on' : ''}>
                    <label>
                      <input
                        type="checkbox"
                        aria-label={'Add ' + value}
                        checked={r.on}
                        onChange={(e) => change(r, { on: e.target.checked })}
                      />
                      <span>
                        <code className="break">{value}</code>
                        <small>
                          {[
                            r.readings.length === 1 && h.type_label,
                            h.profiles.length > 0 && 'On ' + h.profiles.map((x) => x.display_name).join(', '),
                            h.marked.length > 0 && h.marked[0].profile.display_name + ' says it belongs to ' + h.marked[0].belongs_to,
                          ]
                            .filter(Boolean)
                            .join(' · ')}
                        </small>
                      </span>
                    </label>
                    {r.on && (
                      <div className="grid">
                        {r.readings.length > 1 && (
                          <label>
                            What is this?
                            <select required value={r.type} onChange={(e) => change(r, { type: e.target.value })}>
                              <option value="">Choose</option>
                              {r.readings.map((x) => (
                                <option key={x.type} value={x.type}>
                                  {x.type_label}
                                </option>
                              ))}
                              <option value="none">Leave it out</option>
                            </select>
                          </label>
                        )}
                        {r.type && !notHeld.test(r.type) && (
                          <Whose value={r.whose} on={(whose) => change(r, { whose })} />
                        )}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
          {odd.length > 0 && (
            <div className="warning">{slipWords(odd)}</div>
          )}
          {rows.length > 0 && (
            <div className="grid">
              <label>
                Cluster
                <input name="cluster" maxLength={80} list="pasted-clusters" placeholder="Cash-out wallets" />
                <datalist id="pasted-clusters">
                  {clusters.map((c) => (
                    <option key={c} value={c} />
                  ))}
                </datalist>
              </label>
              <Judge p={p} />
            </div>
          )}
        </Form>
      )}
    </Popup>
  )
}
/** From the search box: an identifier nobody holds goes on a profile there already is. */
export function AddToProfile() {
  const { params, change } = useParamsState(),
    { meta } = useSession(),
    nav = useNavigate(),
    [type, ...rest] = (params.identifier ?? '').split(' '),
    value = rest.join(' '),
    kind = meta.identifier_types.find((t) => t.key === type),
    [to, choose] = useState<T.ProfileRef>()
  return (
    <Dialog title="Add to an existing profile" close={() => change({ new: '', identifier: '' })}>
      <Form
        label="Add identifier"
        save={async (v) => {
          await request('/profiles/' + v.profile_id + '/accounts', {
            type,
            value,
            held_by: v.held_by,
            holder: v.holder ?? '',
          })
          nav((to ? urlFor(to) : '/actors/' + v.profile_id) + '?tab=accounts', { replace: true })
        }}
      >
        <div>
          <small>{kind?.label ?? type}</small>
          <p>
            <code className="break">{value}</code>
          </p>
        </div>
        <label>
          Which profile?
          <ProfileSelect label="Which profile?" name="profile_id" required choose={choose} />
        </label>
        <Whose />
      </Form>
    </Dialog>
  )
}

// -- payments -------------------------------------------------------------------------------------------------

type Side = 'sender' | 'receiver'
const grouped = (v: string) => v.replace(/^\d+/, (n) => BigInt(n).toLocaleString('en-US'))
const much = (p: Pick<T.Payment, 'amount' | 'asset'>) => (p.amount ? grouped(p.amount) + ' ' + p.asset : 'Amount not known')
/** Sums without a float, which would round money. */
export function total(amounts: string[]) {
  const most = Math.max(...amounts.map((a) => (a.split('.')[1] ?? '').length)),
    sum = amounts.reduce((n, a) => {
      const [whole, part = ''] = a.split('.')
      return n + BigInt(whole + part.padEnd(most, '0'))
    }, 0n),
    text = sum.toString().padStart(most + 1, '0'),
    part = most ? text.slice(-most).replace(/0+$/, '') : ''
  return grouped(most ? text.slice(0, -most) : text) + (part && '.' + part)
}
function sums(rows: T.Payment[], direction: T.Payment['direction']) {
  const by = Map.groupBy(
    rows.filter((p) => p.counts && p.direction === direction && p.amount),
    (p) => p.asset,
  )
  return [...by].map(([asset, list]) => total(list.map((p) => p.amount!)) + ' ' + asset).join(', ')
}
const when = (p: Pick<T.Payment, 'paid_at' | 'precision'>) =>
  p.paid_at ? date(p.paid_at) + (p.precision === 'TIME' ? ', ' + p.paid_at.slice(11, 16) + ' UTC' : '') : 'Date not known'
function End({ end: e, title }: { end: T.PaymentEnd | null; title: string }) {
  return (
    <div className="end-of">
      <small>{title}</small>
      {e ? (
        <>
          {e.profiles.map((p) => (
            <ProfileLink key={p.id} p={p} />
          ))}
          {!e.profiles.length && <span>{e.belongs_to || 'Not on any profile'}</span>}
          <span className="row nowrap">
            <code title={e.type_label}>{e.value.length > 28 ? e.value.slice(0, 14) + '…' + e.value.slice(-12) : e.value}</code>
            <Copy text={e.value} />
          </span>
        </>
      ) : (
        <span>Not known</span>
      )}
    </div>
  )
}
export function Money({ a }: { a: T.ProfilePage }) {
  const p = a.profile,
    { label } = useSession(),
    rows = a.payments,
    paid = sums(rows, 'OUT'),
    got = sums(rows, 'IN')
  return (
    <div className="stack">
      <div className="row">
        {p.can_write && (
          <Popup label="Record payment" title="Record payment" roomy primary>
            {(close) => <PaymentForm a={a} close={close} />}
          </Popup>
        )}
        {rows.length > 0 && (
          <Download path={'/profiles/' + p.id + '/export.csv?table=payments'} filename={p.display_name + '-payments.csv'}>
            Export CSV
          </Download>
        )}
        {(paid || got) && (
          <span>{[paid && 'Paid ' + paid, got && 'Received ' + got].filter(Boolean).join(' · ')}</span>
        )}
      </div>
      <Panel title="Payments">
        {rows.map((x) => (
          <article key={x.id} className={'line payment ' + (x.counts ? '' : 'suggested')}>
            <div className="grow stack">
              <div className="row">
                <strong>{much(x)}</strong>
                <span>{when(x)}</span>
                {x.chain && <small>{x.chain}</small>}
                {!x.counts && <span className="chip">Does not count yet</span>}
                {x.classification !== p.classification && <TlpChip value={x.classification} />}
              </div>
              <div className="ends">
                <End title="From" end={x.sender} />
                <span aria-hidden="true">→</span>
                <End title="To" end={x.receiver} />
              </div>
              {x.txid && (
                <div className="row">
                  <small>Transaction</small>
                  <code title={x.txid}>{x.txid.slice(0, 14) + '…' + x.txid.slice(-12)}</code>
                  <Copy text={x.txid} />
                </div>
              )}
              {x.note && <p className="pre">{x.note}</p>}
              <div className="rests">
                {x.recorded_on.id !== p.id ? (
                  <>
                    Recorded on <ProfileLink p={x.recorded_on} />
                  </>
                ) : x.items.length ? (
                  <>
                    Rests on{' '}
                    {x.items.map((i) => (
                      <span key={i.id}>
                        <ItemLink i={i} /> ({label('state', i.state)})
                      </span>
                    ))}
                  </>
                ) : (
                  !x.counts && <small>Nothing supports it yet</small>
                )}
              </div>
            </div>
            {x.can_write && x.recorded_on.id === p.id && (
              <span className="row end">
                <Popup label="Edit" title="Edit payment" roomy>
                  {(close) => <PaymentForm a={a} now={x} close={close} />}
                </Popup>
                <Confirm
                  label="Remove"
                  title="Remove payment"
                  doIt={() => request('/payments/' + x.id, undefined, 'DELETE')}
                >
                  The payment leaves both pages, and a report that gave it is marked superseded. The history keeps it.
                </Confirm>
              </span>
            )}
          </article>
        ))}
        {!rows.length && <Empty>No payments</Empty>}
      </Panel>
    </div>
  )
}
type Known = T.PaymentEnd & { suggested?: T.SuggestedHolder | null }
type Fields = Record<Side | 'amount' | 'asset' | 'chain' | 'txid' | 'day' | 'time' | 'note', string>
const fieldsOf = (x?: T.Payment | T.PaymentDraft): Fields => ({
  sender: x?.sender?.value ?? '',
  receiver: x?.receiver?.value ?? '',
  amount: x?.amount ?? '',
  asset: x?.asset ?? '',
  chain: x?.chain ?? '',
  txid: x?.txid ?? '',
  day: x?.paid_at?.slice(0, 10) ?? '',
  time: x?.paid_at && x.precision === 'TIME' ? x.paid_at.slice(11, 19) : '',
  note: x && 'note' in x ? x.note : '',
})
const nobody: Holder = { held_by: '', holder: '' }
const offered = (e?: Known | null): Holder => (e?.suggested ? { ...e.suggested } : nobody)
function PaymentForm({ a, now, close }: { a: T.ProfilePage; now?: T.Payment; close: () => void }) {
  const p = a.profile,
    root = '/profiles/' + p.id,
    [text, write] = useState(''),
    [f, fill] = useState(() => fieldsOf(now)),
    [known, learn] = useState<Record<Side, Known | null>>({ sender: now?.sender ?? null, receiver: now?.receiver ?? null }),
    [whose, say] = useState<Record<Side, Holder>>({ sender: nobody, receiver: nobody }),
    [draft, set] = useState<T.PaymentDraft>(),
    [saveText, keepText] = useState(false),
    [chosen, choose] = useState<string[]>(now?.items.map((i) => i.id) ?? []),
    timer = useRef(0),
    act = useAction(),
    items = a.items.filter((i) => usable(i) || possible(i)),
    waiting = items.filter((i) => possible(i) && chosen.includes(i.id)),
    put = (v: Partial<Fields>) => fill((x) => ({ ...x, ...v })),
    read = (t: string) => request<T.PaymentDraft>(root + '/payments/read', { text: t })
  function paste(v: string, wait: number) {
    write(v)
    clearTimeout(timer.current)
    timer.current = window.setTimeout(
      () =>
        void act.run(async () => {
          if (!v.trim()) return set(undefined)
          const d = await read(v),
            got = Object.entries(fieldsOf(d)).filter(([, x]) => x)
          set(d)
          // What was filled in by hand stays where the text says nothing.
          put(Object.fromEntries(got))
          learn((x) => ({ sender: d.sender ?? x.sender, receiver: d.receiver ?? x.receiver }))
          say((x) => ({
            sender: d.sender ? offered(d.sender) : x.sender,
            receiver: d.receiver ? offered(d.receiver) : x.receiver,
          }))
          // Words around the addresses are worth keeping. Two addresses alone show nothing.
          keepText(v.trim().split(/\s+/).length > 6)
        }, false),
      wait,
    )
  }
  // An address typed by hand is looked up when its field is left.
  const look = (side: Side) =>
    act.run(async () => {
      const v = f[side].trim()
      if (v === (known[side]?.value ?? '')) return
      const d = v ? await read(v) : undefined,
        e = d?.sender ?? d?.receiver ?? null
      learn((x) => ({ ...x, [side]: e }))
      say((x) => ({ ...x, [side]: offered(e) }))
      if (e && d?.chain && !f.chain) put({ chain: d.chain, asset: f.asset || d.asset })
    }, false)
  async function save(v: Values) {
    const end = (side: Side) => {
      const value = f[side].trim(),
        w = whose[side]
      return value ? { value, ...(w.held_by && { held_by: w.held_by, holder: w.holder }) } : null
    }
    for (const i of v.relevance ? waiting : [])
      await request('/items/' + i.id + '/state', { state: 'LINKED', relevance: v.relevance, reason: v.reason })
    if (v.reason) keep(reasons('Link', p.id), v.reason, 3)
    const body = {
      sender: end('sender'),
      receiver: end('receiver'),
      amount: f.amount,
      asset: f.asset,
      chain: f.chain,
      txid: f.txid,
      note: f.note,
      // A browser leaves the seconds out when there are none.
      paid_at: f.day ? f.day + 'T' + (f.time || '00:00') + (f.time.length > 5 ? 'Z' : ':00Z') : null,
      precision: f.time ? 'TIME' : 'DAY',
      item_ids: chosen,
    }
    if (now) return request('/payments/' + now.id, body, 'PATCH')
    return request(root + '/payments', {
      ...body,
      ...(saveText && { text, relevance: v.relevance || undefined, reason: v.reason }),
    })
  }
  const side = (s: Side, title: string) => {
    const e = known[s]?.value === f[s].trim() ? known[s] : null
    return (
      <div className="stack">
        <label>
          {title}
          <input
            className="mono"
            value={f[s]}
            placeholder="Address, or Cardano: addr1..."
            onChange={(x) => put({ [s]: x.target.value })}
            onBlur={() => void look(s)}
          />
        </label>
        {e && (e.profiles.length || e.belongs_to) ? (
          <div className="row">
            <small>{e.type_label}</small>
            {e.profiles.map((x) => (
              <ProfileLink key={x.id} p={x} />
            ))}
            {!e.profiles.length && <span>{e.belongs_to}</span>}
          </div>
        ) : (
          e && (
            <>
              <small>{e.type_label}, not on any profile</small>
              <Whose
                label="Whose is it?"
                none="Not known"
                value={whose[s]}
                on={(v) => say((x) => ({ ...x, [s]: v }))}
              />
            </>
          )
        )}
      </div>
    )
  }
  const field = (k: keyof Fields, title: string, more: Record<string, string> = {}) => (
    <label>
      {title}
      <input value={f[k]} onChange={(x) => put({ [k]: x.target.value })} {...more} />
    </label>
  )
  return (
    <Form label={now ? 'Save payment' : 'Record payment'} save={save} done={close}>
      {!now && (
        <label>
          Paste the payment
          <textarea
            className="mono"
            rows={3}
            value={text}
            placeholder="A transaction id and two addresses, or the sentence they are in"
            onPaste={() => (timer.current = -1)}
            onChange={(e) => paste(e.target.value, timer.current === -1 ? 0 : 500)}
          />
        </label>
      )}
      {act.note}
      {draft?.recorded.map((r) => (
        <div className="warning row" key={r.id}>
          That transaction is on record already, on <ProfileLink p={r.profile} />
        </div>
      ))}
      {draft?.notes.map((n) => <small key={n}>{n}</small>)}
      <div className="grid">
        {side('sender', 'From')}
        {side('receiver', 'To')}
      </div>
      <div className="grid">
        {field('amount', 'Amount', { inputMode: 'decimal', placeholder: '0.4821' })}
        {field('asset', 'Asset', { list: 'assets', placeholder: 'USDT', maxLength: '40' })}
        {field('chain', 'Chain', { list: 'chains', placeholder: 'Tron', maxLength: '40' })}
        {field('txid', 'Transaction ID', { className: 'mono' })}
        {field('day', 'Date', { type: 'date' })}
        {field('time', 'Time (UTC)', { type: 'time', step: '1' })}
      </div>
      <datalist id="assets">
        {['BTC', 'ETH', 'USDT', 'USDC', 'TRX', 'SOL', 'XMR', 'LTC', 'BCH', 'EUR', 'USD'].map((x) => (
          <option key={x} value={x} />
        ))}
      </datalist>
      <datalist id="chains">
        {['Bitcoin', 'Ethereum', 'Tron', 'Solana', 'Monero', 'Litecoin', 'Bitcoin Cash', 'Lightning'].map((x) => (
          <option key={x} value={x} />
        ))}
      </datalist>
      {field('note', 'Note')}
      <fieldset className="stack evidence-of">
        <legend>Evidence</legend>
        {!now && text.trim() && (
          <label>
            <input type="checkbox" checked={saveText} onChange={(e) => keepText(e.target.checked)} />
            Keep the pasted text as evidence
          </label>
        )}
        {items.length > 0 && (
          <div className="attach" role="group" aria-label="Evidence on this profile">
            <ul>
              {items.map((i) => (
                <li key={i.id} className={chosen.includes(i.id) ? 'on' : ''}>
                  <label>
                    <input
                      type="checkbox"
                      checked={chosen.includes(i.id)}
                      onChange={(e) => choose(e.target.checked ? [...chosen, i.id] : chosen.filter((x) => x !== i.id))}
                    />
                    <span>
                      <strong>
                        <ItemTitle title={i.title} />
                      </strong>
                      <small>{possible(i) ? 'Possible, not accepted yet' : date(i.occurred_at ?? i.created_at)}</small>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          </div>
        )}
        {(saveText || waiting.length > 0) && (
          <div className="grid">
            <Judge p={p} />
          </div>
        )}
        <small>It counts once something accepted shows it.</small>
      </fieldset>
    </Form>
  )
}
