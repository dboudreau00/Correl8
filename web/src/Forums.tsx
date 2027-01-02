import { useState } from 'react'
import type * as T from '../contract/types'
import {
  Action,
  announce,
  Confidence,
  Confirm,
  Copy,
  date,
  defang,
  Download,
  Empty,
  Form,
  ItemLink,
  ItemTitle,
  num,
  Options,
  Panel,
  Popup,
  ProfileLink,
  refang,
  request,
  stamp,
  TlpChip,
  useData,
  useSession,
  type Values,
  Why,
} from './core'
import { possible, usable } from './Items'
import './money.css'
import './forums.css'
// What whoever runs a forum cannot make up. The server holds the same list, and the database too.
const outside = ['SIGNED_KEY', 'WALLET', 'CONTACT', 'PROVIDER', 'SEIZED'],
  inside = ['CAPTURES', 'JOINED', 'POSTS', 'KEY_SHOWN', 'STYLE', 'STAFF']
const when = (s: Pick<T.ForumSighting, 'seen_at' | 'precision'>) => (s.precision === 'TIME' ? stamp(s.seen_at) : date(s.seen_at))
const who = (s: T.ForumSighting) => s.handle || (s.uid ? 'User ID ' + s.uid : defang(s.url))

// ---------------------------------------------------------------- what was seen

function Seen({ a, x, close }: { a: T.ProfilePage; x?: T.ForumAccount; close: () => void }) {
  const root = '/profiles/' + a.profile.id,
    known = useData<string[]>('/forums'),
    last = x?.sightings[0],
    [item, choose] = useState(''),
    [text, write] = useState(''),
    items = a.items.filter((i) => usable(i) || possible(i)),
    waits = item ? items.some((i) => i.id === item && possible(i)) : !!text.trim()
  async function save(v: Values) {
    if (item && v.relevance) await request('/items/' + item + '/state', { state: 'LINKED', relevance: v.relevance, reason: v.reason })
    const body = {
      seen_at: v.day + 'T' + (v.time || '00:00') + (v.time?.length > 5 ? 'Z' : ':00Z'),
      precision: v.time ? 'TIME' : 'DAY',
      uid: v.uid,
      handle: v.handle,
      url: refang(v.url?.trim() ?? ''),
      status: v.status,
      rank: v.rank,
      posts: v.posts ? Number(v.posts) : null,
      joined_on: v.joined_on || null,
      key_fpr: v.key_fpr,
      note: v.note,
      item_id: item || null,
      ...(!item && text.trim() && { text, relevance: v.relevance || undefined, reason: v.reason }),
    }
    await (x ? request('/forums/' + x.id + '/sightings', body) : request(root + '/forums', { ...body, forum: v.forum }))
    announce(x ? 'Added to ' + x.forum : 'Forum account added')
  }
  return (
    <Form label={x ? 'Add what was seen' : 'Add account'} save={save} done={close} pinned>
      {!x && (
        <label>
          Forum
          <input name="forum" required maxLength={100} list="forums" placeholder="Its name or address" autoComplete="off" />
          <datalist id="forums">
            {known.data?.map((f) => (
              <option key={f} value={f} />
            ))}
          </datalist>
        </label>
      )}
      <div className="grid">
        <label>
          User ID shown
          <input name="uid" maxLength={200} className="mono" defaultValue={last?.uid} autoComplete="off" />
        </label>
        <label>
          Name shown
          <input name="handle" maxLength={200} className="mono" defaultValue={last?.handle} autoComplete="off" />
        </label>
        <label>
          Seen on
          <input name="day" type="date" required max={new Date().toISOString().slice(0, 10)} />
        </label>
        <label>
          Time (UTC)
          <input name="time" type="time" step="1" />
        </label>
      </div>
      <label>
        Address of the page
        <input name="url" className="mono" maxLength={2000} defaultValue={last?.url} placeholder="https://" />
      </label>
      <details>
        <summary>More that the page showed</summary>
        <div className="stack">
          <div className="grid">
            <label>
              The forum says
              <select name="status" defaultValue="UNKNOWN">
                <Options group="forum_status" />
              </select>
            </label>
            <label>
              Join date
              <input name="joined_on" type="date" />
              {last?.joined_on && <small>Last time {date(last.joined_on)}</small>}
            </label>
            <label>
              Rank
              <input name="rank" maxLength={200} />
            </label>
            <label>
              Posts
              <input name="posts" type="number" min={0} />
            </label>
          </div>
          <label>
            PGP fingerprint
            <input name="key_fpr" className="mono" maxLength={200} />
            {last?.key_fpr && (
              <small>
                Last time <code className="break">{last.key_fpr}</code>
              </small>
            )}
          </label>
          <label>
            Note
            <textarea name="note" rows={2} maxLength={4000} />
          </label>
        </div>
      </details>
      <fieldset className="stack evidence-of">
        <legend>Evidence</legend>
        {items.length > 0 && (
          <div className="attach" role="group" aria-label="Evidence on this profile">
            <ul>
              {items.map((i) => (
                <li key={i.id} className={item === i.id ? 'on' : ''}>
                  <label>
                    <input
                      type="checkbox"
                      checked={item === i.id}
                      onChange={(e) => choose(e.target.checked ? i.id : '')}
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
        {!item && (
          <label className="stack">
            Or paste the page
            <textarea rows={3} value={text} onChange={(e) => write(e.target.value)} />
          </label>
        )}
        {waits ? (
          <>
            <label className="stack">
              Is it about them?
              <select name="relevance" defaultValue="">
                <option value="">Judge it later</option>
                <Options group="confidence" />
              </select>
            </label>
            <label className="stack">
              Why?
              <input name="reason" maxLength={2000} />
            </label>
          </>
        ) : (
          !item && <small>Without evidence it does not count, and stays out of reports.</small>
        )}
      </fieldset>
    </Form>
  )
}

// ---------------------------------------------------------------- why it is the same

function Same({ a, x, c, close }: { a: T.ProfilePage; x: T.ForumAccount; c: T.ForumChange; close: () => void }) {
  const [basis, set] = useState<string[]>(c.link?.basis ?? []),
    [sure, grade] = useState<string>(c.link?.given ?? 'LOW'),
    { label } = useSession(),
    items = a.items.filter(usable),
    firm = basis.some((b) => outside.includes(b))
  const group = (title: string, keys: string[]) => (
    <fieldset className="stack tight">
      <legend>{title}</legend>
      {keys.map((k) => (
        <label key={k} className="check">
          <input
            type="checkbox"
            checked={basis.includes(k)}
            onChange={(e) => set(e.target.checked ? [...basis, k] : basis.filter((b) => b !== k))}
          />{' '}
          {label('forum_basis', k)}
        </label>
      ))}
    </fieldset>
  )
  return (
    <Form
      label="Save"
      disabled={!basis.length}
      done={close}
      save={(v) =>
        request('/forums/' + x.id + '/links', {
          before: c.before,
          after: c.after,
          what: c.what.map((w) => w.name),
          basis,
          confidence: firm ? sure : 'LOW',
          reason: v.reason,
          item_id: v.item_id || null,
        })
      }
    >
      <What c={c} />
      {group('The forum cannot make this up', outside)}
      {group('The forum could have made this up', inside)}
      {firm ? (
        <label>
          How sure
          <select name="confidence" value={sure} onChange={(e) => grade(e.target.value)}>
            <Options group="confidence" values={['LOW', 'MODERATE', 'HIGH']} />
          </select>
        </label>
      ) : (
        !!basis.length && <div className="warning">Low confidence at most: whoever runs the forum could have made all of this.</div>
      )}
      <Why label="What shows it?" first={c.link?.reason} />
      <label>
        Evidence
        <select name="item_id" defaultValue={c.link?.item?.id ?? ''} required={firm && sure !== 'LOW'}>
          <option value="">None</option>
          {items.map((i) => (
            <option key={i.id} value={i.id}>
              {i.title}
            </option>
          ))}
        </select>
        {firm && sure !== 'LOW' && !items.length && <small>Above low needs accepted evidence, and this profile has none.</small>}
      </label>
    </Form>
  )
}
const What = ({ c }: { c: T.ForumChange }) => (
  <div className="stack tight">
    {c.what.map((w) => (
      <div key={w.name} className="changed">
        <span>{w.name[0].toUpperCase() + w.name.slice(1)}</span> <code>{w.was}</code>{' '}
        {c.ordered ? <span aria-label="became">→</span> : 'and'}{' '}
        <code>{w.now}</code>
      </div>
    ))}
  </div>
)
function Change({ a, x, c, write }: { a: T.ProfilePage; x: T.ForumAccount; c: T.ForumChange; write: boolean }) {
  const { label } = useSession(),
    words = (keys: string[]) =>
      c.link!.basis
        .filter((b) => keys.includes(b))
        .map((b) => label('forum_basis', b))
        .join(', ')
  return (
    <div className={'forumchange ' + (c.link ? '' : 'open')}>
      <div className="row">
        <strong>
          {c.ordered ? `Changed between ${date(c.from)} and ${date(c.to)}` : `Both on ${date(c.to)}, order not known`}
        </strong>
        {c.link && <Confidence value={c.link.confidence} />}
      </div>
      <What c={c} />
      {c.link ? (
        <>
          {words(outside) && <small>Outside the forum’s control: {words(outside)}</small>}
          {words(inside) && <small>Within the forum’s control: {words(inside)}</small>}
          <p className="pre">{c.link.reason}</p>
          <small>
            {c.link.by.name}, {date(c.link.at)}
          </small>
          {c.link.item && <ItemLink i={c.link.item} />}
          {c.link.given !== c.link.confidence && (
            <small>
              Given as {label('confidence', c.link.given).toLowerCase()}. It counts as low until accepted evidence shows it
            </small>
          )}
        </>
      ) : (
        <small>Nobody has said why this is still the same account</small>
      )}
      {write && (
        <div className="row">
          <Popup label={c.link ? 'Edit' : 'Why is it the same?'} title="Why is it the same?" primary={!c.link}>
            {(close) => <Same a={a} x={x} c={c} close={close} />}
          </Popup>
          {c.link && (
            <Confirm
              label="Take back"
              title="Take back the reason"
              doIt={() => request('/forums/links/' + c.link!.id, undefined, 'DELETE')}
            >
              The two stand apart again. The history keeps the reason.
            </Confirm>
          )}
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- one account

function Account({ a, x }: { a: T.ProfilePage; x: T.ForumAccount }) {
  const { label } = useSession(),
    write = a.profile.can_write
  return (
    <article className="forum" aria-label={x.forum + ', ' + who(x.sightings[0])}>
      <div className="between">
        <h3>
          {x.forum} <code>{who(x.sightings[0])}</code>
        </h3>
        {write && (
          <div className="row">
            <Popup label="Seen again" title={'Seen again on ' + x.forum} roomy>
              {(close) => <Seen a={a} x={x} close={close} />}
            </Popup>
            <Popup label="About its staff" title={'The staff of ' + x.forum}>
              {(close) => (
                <Form
                  label="Save"
                  done={close}
                  save={(v) => request('/forums/' + x.id + '/remarks', { reason: v.reason })}
                >
                  <Why label="What is known, and from where?" />
                  <small>Everybody cleared for {label('classification', a.profile.classification)} reads it beside every account on {x.forum}.</small>
                </Form>
              )}
            </Popup>
          </div>
        )}
      </div>
      {!!x.doubts.length && (
        <div className="warning">
          {x.doubts.map((d) => (
            <div key={d}>{d}</div>
          ))}
        </div>
      )}
      {x.remarks.map((r) => (
        <div key={r.id} className="between remark">
          <span>
            <span className="pre">{r.reason}</span>{' '}
            <small>
              {r.by.name}, {date(r.at)}
            </small>
          </span>
          {write && <Action doIt={() => request('/forums/remarks/' + r.id, undefined, 'DELETE')}>Take back</Action>}
        </div>
      ))}
      {x.possible.map((o) => (
        <div key={o.profile.id} className="row suggestion">
          Possible: <ProfileLink p={o.profile} /> was seen here with the same {o.what.join(' and ')}, {date(o.seen_at)}
        </div>
      ))}
      {x.changes.map((c) => (
        <Change key={c.before + c.after + c.what.map((w) => w.name)} a={a} x={x} c={c} write={write} />
      ))}
      <table className="sightings">
        <thead>
          <tr>
            {['Seen', 'User ID', 'Name', 'The forum says', 'Evidence', ...(write ? [''] : [])].map((h) => (
              <th scope="col" key={h}>
                {h || <span className="sr">Actions</span>}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {x.sightings.map((s) => (
            <tr key={s.id}>
              <td data-label="Seen">{when(s)}</td>
              <td data-label="User ID">{s.uid ? <code>{s.uid}</code> : <span className="quiet">Not shown</span>}</td>
              <td data-label="Name">{s.handle ? <code>{s.handle}</code> : <span className="quiet">Not shown</span>}</td>
              <td data-label="The forum says">
                <div className="stack tight">
                  {label('forum_status', s.status)}
                  {s.joined_on && <small>Joined {date(s.joined_on)}</small>}
                  {s.rank && <small>{s.rank}</small>}
                  {s.posts !== null && <small>{num(s.posts)} posts</small>}
                  {s.key_fpr && (
                    <small title={s.key_fpr}>
                      PGP key <code>{s.key_fpr.slice(-16)}</code>
                    </small>
                  )}
                  {s.url && (
                    <span className="row nowrap">
                      <code className="break">{defang(s.url)}</code>
                      <Copy text={s.url} />
                    </span>
                  )}
                  {s.note && <span className="pre">{s.note}</span>}
                </div>
              </td>
              <td data-label="Evidence">
                <div className="stack tight">
                  {s.item ? <ItemLink i={s.item} /> : <span className="quiet">None</span>}
                  {!s.counts && <span className="chip">Does not count yet</span>}
                  {s.classification !== a.profile.classification && <TlpChip value={s.classification} />}
                </div>
              </td>
              {write && (
                <td>
                  <Confirm
                    label="Take back"
                    title={'Take back what was seen on ' + date(s.seen_at)}
                    reason="What was wrong with it?"
                    doIt={(reason) => request('/forums/sightings/' + s.id + '/take-back', { reason })}
                  >
                    It leaves the page. The history keeps it, with the reason.
                  </Confirm>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {x.earlier > 0 && <small>{num(x.earlier)} earlier not listed</small>}
    </article>
  )
}
export function Forums({ a }: { a: T.ProfilePage }) {
  const p = a.profile
  return (
    <Panel
      title="Forum accounts"
      action={
        <div className="row">
          {a.forums.length > 0 && (
            <Download path={'/profiles/' + p.id + '/export.csv?table=forums'} filename={p.display_name + '-forums.csv'}>
              Export CSV
            </Download>
          )}
          {p.can_write && (
            <Popup label="Add forum account" title="Add forum account" roomy>
              {(close) => <Seen a={a} close={close} />}
            </Popup>
          )}
        </div>
      }
    >
      {a.forums.map((x) => (
        <Account key={x.id} a={a} x={x} />
      ))}
      {!a.forums.length && <Empty>No forum accounts yet</Empty>}
    </Panel>
  )
}

// ---------------------------------------------------------------- whether a saved page is still there

export function StillThere({ d }: { d: T.ItemDetail }) {
  const { label } = useSession(),
    path = '/items/' + d.id + '/checks',
    say = (result: string, title: string, asks?: string) => (
      <Popup label={label('link_result', result)} title={title}>
        {(close) => (
          <Form label="Save" done={close} save={(v) => request(path, { result, note: v.note })}>
            <label>
              {asks ?? 'Note'}
              <textarea name="note" rows={3} maxLength={2000} required={!!asks} />
            </label>
          </Form>
        )}
      </Popup>
    )
  return (
    <Panel
      title="Is the page still there?"
      action={d.can_write && <Action doIt={() => request(path + '/ask', {})}>Ask the address</Action>}
    >
      {d.can_write && (
        <div className="row pad">
          <Action doIt={() => request(path, { result: 'THERE' })}>{label('link_result', 'THERE')}</Action>
          {say('CHANGED', 'The page changed', 'What changed?')}
          {say('GONE', 'The page is gone')}
        </div>
      )}
      {d.checks.map((c) => (
        <div className="line" key={c.id}>
          <div className="grow">
            <strong>{label('link_result', c.result)}</strong>
            {c.status !== null && <small> with {c.status}</small>}
            {c.note && <p className="pre">{c.note}</p>}
          </div>
          <small>
            {c.by_person ? c.by.name + ' looked' : 'Correl8 asked for ' + c.by.name}, {stamp(c.at)}
          </small>
        </div>
      ))}
      {!d.checks.length && <Empty>Nobody has looked since it was saved</Empty>}
    </Panel>
  )
}
