import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import type * as T from '../contract/types'
import {
  Action,
  Age,
  arrive,
  Avatar,
  Choice,
  Confidence,
  Confirm,
  Cut,
  Data,
  date,
  defang,
  Empty,
  filled,
  Form,
  Icon,
  Identifier,
  ItemLink,
  keep,
  month,
  num,
  Options,
  Paged,
  Panel,
  PersonSelect,
  Popup,
  ProfileLink,
  request,
  short,
  type Slot,
  split,
  stamp,
  StateChip,
  Suggested,
  Table,
  Tabs,
  TlpChip,
  useData,
  useParamsState,
  useSession,
  useTitle,
} from './core'
import { Forums } from './Forums'
import { useIntake } from './Intake'
import { bad, branded, EvidenceTab, excerpt, hashError, Tray } from './Items'
import { BrandingCard, BrandingTab } from './Branding'
import { Claims } from './Claims'
import { Gates, later, notAssessed, Report, ReportActions, ProfileReports, Submit, tabOf } from './Reports'
import { SharingTab } from './Sharing'
import { Groups } from './Groups'
import { Writing, Behaviour, Ideology, Attribution } from './Analysis'
import { AccountTools, Money, typed, Whose } from './Money'
type Props = { a: T.ProfilePage }
function ledgerSummary(d: T.LedgerRow['detail']) {
  const words = (value: unknown) =>
    typeof value === 'string' && /^[a-z_ ]+$/i.test(value)
      ? value
          .toLowerCase()
          .replaceAll('_', ' ')
          .replace(/^./, (c) => c.toUpperCase())
      : ''
  if (typeof d.intact === 'boolean') return d.intact ? 'Intact' : 'Changed'
  if (typeof d.matches === 'boolean') return d.matches ? 'Matches' : 'Does not match'
  if (typeof d.shared === 'boolean') return d.shared ? 'Shared' : 'Private'
  if (typeof d.grade === 'string' && /^[A-F][1-6]$/.test(d.grade))
    return [d.grade, words(d.confidence)].filter(Boolean).join(' · ')
  const parts = []
  if (typeof d.number === 'number' || typeof d.version === 'number')
    parts.push('Version ' + (typeof d.number === 'number' ? d.number : d.version))
  const subject = d.label || d.statement
  if (typeof subject === 'string') parts.push(defang(subject))
  else
    parts.push(
      words(d.stance || d.now || d.type || d.purpose || d.kind || d.role || d.table || d.dimension),
    )
  for (const key of ['shown', 'matched', 'created', 'messages', 'parties', 'depth', 'items', 'exhibits']) {
    const value = d[key]
    const count = Array.isArray(value) ? value.length : value
    if (typeof count === 'number') {
      const unit =
        count === 1
          ? { messages: 'message', parties: 'party', items: 'item', exhibits: 'exhibit' }[key] || key
          : key
      parts.push(key === 'depth' ? 'Depth ' + count : num(count) + ' ' + unit)
    }
  }
  return parts.filter(Boolean).slice(0, 2).join(' · ')
}
function LedgerDetail({ row, name }: { row: T.LedgerRow; name?: string }) {
  const text = [name && defang(name), ledgerSummary(row.detail)].filter(Boolean).join(' · ')
  return (
    <div className="record">
      <small title={text}>{text}</small>
      <details>
        <summary>Details</summary>
        <pre tabIndex={0}>
          {defang(
            JSON.stringify(
              {
                seq: row.seq,
                at: row.at,
                action: row.action,
                object_type: row.object_type,
                object_id: row.object_id,
                detail: row.detail,
              },
              null,
              2,
            ),
          )}
        </pre>
      </details>
    </div>
  )
}
export function Ledger({ path, profile }: { path: string; profile?: T.ProfilePage }) {
  const names = new Map([
    ...(profile?.items.map((i) => [i.id, i.title] as const) ?? []),
    ...(profile?.claims.map((c) => [c.id, c.label] as const) ?? []),
  ])
  return (
    <Paged<T.LedgerRow> path={path}>
      {(rows) =>
        rows.length ? (
          <Table
            look="ledger"
            cols={['Time (UTC)', 'Who', 'What', ...(profile ? [] : ['Profile']), 'Details']}
            rows={rows.map((l) => [
              l.at.slice(0, 19).replace('T', ' '),
              l.actor,
              l.label,
              ...(profile ? [] : [l.profile && <ProfileLink p={l.profile} />]),
              <LedgerDetail key={l.seq} row={l} name={names.get(l.object_id ?? '')} />,
            ])}
          />
        ) : (
          <Empty>No activity</Empty>
        )
      }
    </Paged>
  )
}
function Timeline({ a }: Props) {
  const [kind, pick] = useState(''),
    { label } = useSession(),
    links = new Map(a.items.filter((i) => i.kind === 'LINK').map((i) => [i.id, excerpt(i)])),
    // Material dated to a day has no time of day: the hour its date is kept at was never said by anybody.
    days = new Set(a.items.filter((i) => i.occurred_at && i.occurred_offset === null).map((i) => i.id)),
    timed = (r: T.TimelineEntry) => r.precision === 'time' && !(r.ref.type === 'item' && days.has(r.ref.id))
  return (
    <div className="stack">
      <label className="narrow">
        Entry kind
        <select value={kind} onChange={(e) => pick(e.target.value)}>
          <option value="">All</option>
          <Options group="timeline" />
        </select>
      </label>
      <Data<T.TimelineEntry[]> path={'/profiles/' + a.profile.id + '/timeline'}>
        {(rows) => {
          const entries = rows.filter((r) => !kind || r.kind === kind)
          return entries.length ? (
            [...Map.groupBy(entries, (r) => r.at.slice(0, 7))].map(([m, rows]) => (
              <Panel key={m} title={month(rows[0].at)}>
                {rows.map((r, i) => (
                  <article className={'line entry ' + (r.suggested ? 'suggested' : '')} key={i}>
                    <time>
                      {timed(r) ? stamp(r.at) : date(r.at)}
                    </time>
                    <div>
                      <div className="row">
                        <small>{label('timeline', r.kind)}</small>
                        {r.suggested && (
                          (r.kind === 'PAYMENT' ? <span className="chip">Does not count yet</span> : <Suggested />)
                        )}
                        {r.ref.type === 'item' ? (
                          <ItemLink i={{ id: r.ref.id, title: r.title }} />
                        ) : r.ref.type === 'event' ? (
                          <Link to={'/events/' + r.ref.id}>{r.title}</Link>
                        ) : (
                          <strong>{r.title}</strong>
                        )}
                        {r.confidence && (
                          <span>
                            {r.kind === 'EVIDENCE' &&
                              'Is this about ' + short(a.profile.display_name) + '? '}
                            <Confidence value={r.confidence} />
                          </span>
                        )}
                      </div>
                      {r.detail && <p>{links.get(r.ref.id) || defang(r.detail)}</p>}
                    </div>
                  </article>
                ))}
              </Panel>
            ))
          ) : (
            <Empty clear={kind ? () => pick('') : undefined}>
              {kind ? 'No results' : 'No entries yet'}
            </Empty>
          )
        }}
      </Data>
    </div>
  )
}
function AddAccount({ a, step }: Props & { step?: string }) {
  const { meta } = useSession(),
    [type, choose] = useState('')
  return (
    a.profile.can_write && (
      <Popup title="Add identifier" label="Add" step={step}>
        {(close) => (
          <Form
            label="Add identifier"
            done={close}
            save={(v) => request('/profiles/' + a.profile.id + '/accounts', filled(typed(v)))}
          >
            <label>
              Type
              <select name="type" required value={type} onChange={(e) => choose(e.target.value)}>
                <option value="">Choose type</option>
                {meta.identifier_types.map((t) => (
                  <option key={t.key} value={t.key}>
                    {t.label}
                  </option>
                ))}
              </select>
            </label>
            {type === 'WALLET' && (
              <label>
                Chain
                <input required name="chain" maxLength={30} pattern="[^\s\d_:][^:]*" placeholder="Cardano" />
              </label>
            )}
            <label>
              Value
              <input required name="value" className="mono" />
            </label>
            <Whose />
            <label>
              Platform
              <input name="platform" />
            </label>
          </Form>
        )}
      </Popup>
    )
  )
}
function EditAccount({ x, clusters }: { x: T.Account; clusters: string[] }) {
  const path = '/accounts/' + x.id
  return (
    <>
      <Popup label="Edit" title="Edit identifier">
        {(close) => (
          <Form
            label="Save identifier"
            done={close}
            save={(v) =>
              request(
                path,
                { ...v, first_seen: v.first_seen || null, last_seen: v.last_seen || null },
                'PATCH',
              )
            }
          >
            <code>{x.value}</code>
            <label>
              Platform
              <input name="platform" defaultValue={x.platform} />
            </label>
            <Whose initial={x} />
            <Choice group="control" title="How is that known?" initial={x.control} />
            <label>
              Cluster
              <input name="cluster" defaultValue={x.cluster} maxLength={80} list={'clusters ' + x.id} />
              <datalist id={'clusters ' + x.id}>
                {clusters.map((c) => (
                  <option key={c} value={c} />
                ))}
              </datalist>
            </label>
            <div className="grid">
              <label>
                First seen
                <input type="date" name="first_seen" defaultValue={x.first_seen ?? ''} />
              </label>
              <label>
                Last seen
                <input type="date" name="last_seen" defaultValue={x.last_seen ?? ''} />
              </label>
            </div>
            <label>
              Note
              <textarea name="note" defaultValue={x.note} />
            </label>
          </Form>
        )}
      </Popup>
      <Confirm label="Remove" title="Remove identifier" doIt={() => request(path, undefined, 'DELETE')}>
        <code>{x.value}</code> leaves this profile. Evidence that holds it stays.
      </Confirm>
    </>
  )
}
function Names({ a }: Props) {
  const write = a.profile.can_write
  return (
    <Panel
      title="Other names"
      action={
        write && (
          <Popup label="Add" title="Add name">
            {(close) => (
              <Form
                label="Add name"
                done={close}
                save={(v) => request('/profiles/' + a.profile.id + '/aliases', filled(v))}
              >
                <label>
                  Name
                  <input name="value" required maxLength={200} className="mono" />
                </label>
                <label>
                  Note
                  <input name="note" />
                </label>
              </Form>
            )}
          </Popup>
        )
      }
    >
      {a.aliases.map((x) => (
        <div className="line" key={x.id}>
          <code>{x.value}</code>
          <small>{x.note}</small>
          {write && (
            <span className="end">
              <Confirm
                label="Remove"
                title="Remove name"
                doIt={() => request('/aliases/' + x.id, undefined, 'DELETE')}
              >
                <code>{x.value}</code> leaves the profile. The history keeps it.
              </Confirm>
            </span>
          )}
        </div>
      ))}
      {!a.aliases.length && <Empty>No other names yet</Empty>}
    </Panel>
  )
}
const shelves = ['Strong identifiers', 'Weak identifiers', 'Belonging to others']
const shelf = (x: T.Account) => (x.held_by !== 'ACTOR' ? 2 : x.strong ? 0 : 1)
function Accounts({ a }: Props) {
  const p = a.profile,
    { label } = useSession(),
    [cluster, pick] = useState(''),
    clusters = [...new Set(a.accounts.map((x) => x.cluster).filter(Boolean))].sort(),
    shown = a.accounts.filter((x) => !cluster || x.cluster === cluster)
  return (
    <div className="stack">
      <div className="row">
        {p.can_write && (
          <Action
            step="accounts_reviewed"
            doIt={() => request('/profiles/' + p.id + '/accounts/reviewed', {})}
          >
            Mark accounts as reviewed
          </Action>
        )}
        <small>
          {p.accounts_reviewed_at ? 'Reviewed ' + date(p.accounts_reviewed_at) : 'Not reviewed yet'}
        </small>
      </div>
      <AccountTools a={a} shown={shown} clusters={clusters} cluster={cluster} pick={pick} />
      <Forums a={a} />
      {shelves.map((title, n) => (
        <Panel title={title} key={title} action={n === 0 && <AddAccount a={a} step="primary_identifier" />}>
          {shown
            .filter((x) => shelf(x) === n)
            .map((x) => (
              <div className="line" key={x.id}>
                <div className="grow">
                  <small>
                    {[x.platform, label('control', x.control), x.cluster && 'Cluster ' + x.cluster]
                      .filter(Boolean)
                      .join(' · ')}
                  </small>
                  <Identifier a={x} />
                  {(x.first_seen || x.last_seen) && (
                    <small>
                      Seen {date(x.first_seen)} to {date(x.last_seen)}
                    </small>
                  )}
                  {x.note && <p>{x.note}</p>}
                  {x.shared_with.map((o) => (
                    <div key={o.id} className="row">
                      Also on <ProfileLink p={o} />
                      <Link to={'/compare?a=' + p.id + '&b=' + o.id}>Compare</Link>
                    </div>
                  ))}
                </div>
                {p.can_write && <EditAccount x={x} clusters={clusters} />}
              </div>
            ))}
          {!shown.some((x) => shelf(x) === n) && <Empty>No identifiers</Empty>}
        </Panel>
      ))}
      <Names a={a} />
    </div>
  )
}
function Side({ a }: Props) {
  const p = a.profile,
    { user } = useSession(),
    root = '/profiles/' + p.id
  return (
    <div className="stack">
      {(p.case_reference || p.officer_in_case || p.legal_basis) && (
        <Panel title="Case file">
          {(
            [
              ['Case reference', p.case_reference],
              ['Officer in the case', p.officer_in_case],
              ['Legal basis', p.legal_basis],
            ] as const
          ).map(
            ([name, said]) =>
              said && (
                <div className="line" key={name}>
                  <small>{name}</small>
                  <span>{said}</span>
                </div>
              ),
          )}
        </Panel>
      )}
      <BrandingCard a={a} />
      <Panel title="Identifiers" action={<AddAccount a={a} />}>
        {a.accounts.length ? (
          a.accounts.map((x) => (
            <div className="line" key={x.id}>
              <Identifier a={x} />
            </div>
          ))
        ) : (
          <Empty>No identifiers</Empty>
        )}
      </Panel>
      <Panel title="Groups" action={<Link to="?tab=groups">View</Link>}>
        {p.groups.length ? (
          p.groups.map((g) => (
            <div className="line" key={g.name}>
              {g.id ? (
                <Link className="mono" to={'/groups/' + g.id}>
                  {g.name}
                </Link>
              ) : (
                <code>{g.name}</code>
              )}{' '}
              {g.role}
            </div>
          ))
        ) : (
          <Empty>No group ties</Empty>
        )}
      </Panel>
      {['Tasks', 'Notes'].map((title) => {
        const tasks = title === 'Tasks'
        return (
          <Panel
            key={title}
            title={title}
            action={
              p.can_write && (
                <Popup label="Add" title={tasks ? 'Add task' : 'Add note'}>
                  {(close) => (
                    <Form
                      label={tasks ? 'Add task' : 'Add note'}
                      done={close}
                      save={(v) => request(root + '/' + title.toLowerCase(), filled(v))}
                    >
                      {tasks ? (
                        <>
                          <label>
                            Task
                            <input name="title" required />
                          </label>
                          <label>
                            Due
                            <input type="date" name="due" />
                          </label>
                          <label>
                            Assignee
                            <PersonSelect
                              label="Assignee"
                              name="assignee_id"
                              initial={user}
                              empty="Nobody"
                            />
                          </label>
                        </>
                      ) : (
                        <label>
                          Note
                          <textarea name="body" required />
                        </label>
                      )}
                    </Form>
                  )}
                </Popup>
              )
            }
          >
            {tasks ? (
              a.tasks.length ? (
                a.tasks.map((t) => (
                  <div className="line" key={t.id}>
                    <div className="grow">
                      {t.done_at ? <s>{t.title}</s> : t.title}
                      <div>
                        <small>
                          {[t.assignee?.name, t.due && !t.done_at && 'due ' + date(t.due)]
                            .filter(Boolean)
                            .join(', ')}
                        </small>
                      </div>
                    </div>
                    {p.can_write && !t.done_at && (
                      <Action doIt={() => request('/tasks/' + t.id, { done: true }, 'PATCH')}>Done</Action>
                    )}
                  </div>
                ))
              ) : (
                <Empty>No tasks yet</Empty>
              )
            ) : a.notes.length ? (
              a.notes.map((n) => (
                <div className="line" key={n.id}>
                  <p className="pre">{n.body}</p>
                  <small>
                    {n.by.name}, <Age at={n.at} />
                  </small>
                  {p.can_write && (
                    <span className="end">
                      <Action doIt={() => request('/notes/' + n.id, undefined, 'DELETE')}>Remove</Action>
                    </span>
                  )}
                </div>
              ))
            ) : (
              <Empty>No notes yet</Empty>
            )}
          </Panel>
        )
      })}
    </div>
  )
}
function Overview({ a }: Props) {
  const p = a.profile,
    [edit, set] = useState(false)
  return (
    <div className="overview">
      <div className="stack">
        <Panel
          title="Summary"
          action={
            p.can_write && (
              <button onClick={() => set(!edit)}>
                {edit ? 'Cancel' : 'Edit'}
              </button>
            )
          }
        >
          <div className="pad">
            {edit ? (
              <Form
                label="Save summary"
                done={() => set(false)}
                save={(v) => request('/profiles/' + p.id, v, 'PATCH')}
              >
                <textarea aria-label="Summary" name="summary" defaultValue={p.summary} />
              </Form>
            ) : (
              <p className="pre">{p.summary || 'No summary yet'}</p>
            )}
          </div>
        </Panel>
        <Claims a={a} />
      </div>
      <Side a={a} />
    </div>
  )
}
const seen = (v: string) => v || null
function Edit({ a }: Props) {
  const p = a.profile,
    { user, meta } = useSession(),
    [visibility, see] = useState<string>(p.visibility)
  return (
    <Popup label="Edit profile" title="Edit profile" look="quiet">
      {(close) => (
        <Form
          label="Save profile"
          done={close}
          save={(v) =>
            request(
              '/profiles/' + p.id,
              {
                ...v,
                roles: split(v.roles),
                languages: split(v.languages),
                tags: split(v.tags),
                first_seen: seen(v.first_seen),
                last_seen: seen(v.last_seen),
              },
              'PATCH',
            )
          }
        >
          <label>
            Name
            <input name="display_name" defaultValue={p.display_name} required maxLength={200} />
          </label>
          <label>
            Why is this a subject?
            <textarea name="subject_basis" minLength={10} required defaultValue={p.subject_basis} />
          </label>
          <div className="grid">
            <label>
              Case reference
              <input name="case_reference" defaultValue={p.case_reference} maxLength={200} />
            </label>
            <label>
              Officer in the case
              <input name="officer_in_case" defaultValue={p.officer_in_case} maxLength={200} />
            </label>
          </div>
          <label>
            Legal basis
            <input name="legal_basis" defaultValue={p.legal_basis} maxLength={2000} />
          </label>
          <div className="grid">
            <Choice group="status" title="Status" initial={p.status} />
            <Choice group="classification" title="Classification" initial={p.classification} />
            {(['roles', 'languages', 'tags'] as const).map((k) => (
              <label key={k}>
                {k[0].toUpperCase() + k.slice(1)}
                <input name={k} defaultValue={p[k].join(', ')} placeholder="Separate with commas" />
              </label>
            ))}
            {p.can_manage && (
              <label>
                Owner
                <PersonSelect label="Owner" name="owner_id" initial={p.owner} />
              </label>
            )}
            <label>
              First seen
              <input type="date" name="first_seen" defaultValue={p.first_seen?.slice(0, 10)} />
            </label>
            <label>
              Last seen
              <input type="date" name="last_seen" defaultValue={p.last_seen?.slice(0, 10)} />
            </label>
          </div>
          {p.can_manage && (
            <label>
              Who may open it
              <select name="visibility" value={visibility} onChange={(e) => see(e.target.value)}>
                {Object.keys(meta.labels.visibility).map((v) => (
                  <option key={v} value={v}>
                    {meta.labels.visibility[v]}
                  </option>
                ))}
              </select>
            </label>
          )}
          {visibility === 'RESTRICTED' && p.visibility !== 'RESTRICTED' && p.owner.id !== user.id && (
            <div className="warning">
              Only {p.owner.name} and the people under Access can open it after this. Add yourself there
              first, or you will lose it too.
            </div>
          )}
        </Form>
      )}
    </Popup>
  )
}
type Reader = T.PersonRef & { can_write: boolean }
function AddReader({ taken, add }: { taken: T.PersonRef[]; add: (x: Reader) => void }) {
  const r = useData<T.PersonRef[]>('/people')
  return (
    <label>
      Add a person
      <select
        value=""
        onChange={(e) => add({ ...r.data!.find((x) => x.id === e.target.value)!, can_write: false })}
      >
        <option value="">Choose</option>
        {r.data
          ?.filter((x) => !taken.some((y) => y.id === x.id))
          .map((x) => (
            <option key={x.id} value={x.id}>
              {x.name}
            </option>
          ))}
      </select>
    </label>
  )
}
function Readers({ p, now, close }: { p: T.ProfilePage['profile']; now: Reader[]; close: () => void }) {
  const [people, set] = useState(now)
  return (
    <Form
      label="Save access"
      done={close}
      save={() =>
        request(
          '/profiles/' + p.id + '/access',
          { people: people.map((x) => ({ user_id: x.id, can_write: x.can_write })) },
          'PUT',
        )
      }
    >
      {people.map((x) => (
        <div className="between" key={x.id}>
          {x.name}
          <span className="row">
            <select
              className="auto"
              aria-label={'Access for ' + x.name}
              value={x.can_write ? 'write' : 'read'}
              onChange={(e) =>
                set(people.map((y) => (y === x ? { ...x, can_write: e.target.value === 'write' } : y)))
              }
            >
              <option value="read">Can read</option>
              <option value="write">Can change</option>
            </select>
            <button type="button" onClick={() => set(people.filter((y) => y !== x))}>
              Remove
            </button>
          </span>
        </div>
      ))}
      <p>
        {p.visibility === 'TEAM'
          ? 'Everyone with clearance can open it now. This list counts once it is restricted.'
          : 'Only ' + p.owner.name + ' and the people listed can open it.'}
      </p>
      <AddReader taken={[...people, p.owner]} add={(x) => set([...people, x])} />
    </Form>
  )
}
function Access({ a }: Props) {
  return (
    <Popup label="Access" title="Access" look="quiet">
      {(close) => (
        <Data<{ people: Reader[] }> path={'/profiles/' + a.profile.id + '/access'}>
          {(d) => <Readers p={a.profile} now={d.people} close={close} />}
        </Data>
      )}
    </Popup>
  )
}
// What a tab keeps in the address, taken out when another one is opened.
const left = { state: '', kind: '', branding: '', q: '' }
const sections: Partial<Record<T.ProfileTab, T.Assessment['section']>> = {
  groups: 'GROUPS',
  writing: 'STYLE',
  behaviour: 'BEHAVIOUR',
  ideology: 'IDEOLOGY',
}
function Completion({ a }: Props) {
  const [expanded, toggle] = useState(false),
    missing = a.gates.filter((g) => !g.ok),
    ready = missing.every(later),
    { change } = useParamsState(),
    // A profile that is with its reviewer, or finished, has nothing new to submit: the bar says where it stands,
    // whatever was signed past on the way there.
    state = a.profile.work_state,
    version = a.versions.find((v) => (state === 'IN_REVIEW' || state === 'COMPLETE') && v.state === state)
  // To the place itself: the tab, what belongs in it, and the button that is the next step.
  function jump(g: T.Gate) {
    change({
      ...left,
      tab: tabOf(g),
      tray: '',
      state: g.key === 'sealed_exhibit' ? 'LINKED' : g.key === 'exhibits_verified' ? 'ALL' : '',
    })
    toggle(false)
    window.scrollTo(0, 0)
    let tries = 20
    const look = () => {
      const next = document.querySelector<HTMLElement>('main [data-step="' + g.key + '"]')
      if (next) arrive(next)
      else if (tries--) setTimeout(look, 50)
    }
    setTimeout(look)
  }
  return (
    <footer className="complete">
      <div className="row nowrap">
        <button className="text" aria-expanded={expanded} onClick={() => toggle(!expanded)}>
          {version
            ? state === 'IN_REVIEW'
              ? 'In review'
              : 'Version ' + version.number + ' complete'
            : ready
              ? 'Ready to submit'
              : 'To complete · ' + a.profile.completeness + '%'}{' '}
          {expanded ? '▾' : '▴'}
        </button>
        {version ? (
          state === 'IN_REVIEW' ? (
            <Link to={'/versions/' + version.id}>Open version {version.number}</Link>
          ) : (
            <Report a={a} primary />
          )
        ) : (
          ready && <Submit a={a} label="Submit this profile" primary />
        )}
        {!expanded && !version && (
          <Cut look="row nowrap rail">
            {missing.map((g) => (
              <button key={g.key} className="text" title={g.detail} onClick={() => jump(g)}>
                {g.label}
              </button>
            ))}
          </Cut>
        )}
      </div>
      {expanded && (
        <Gates
          skipped={notAssessed(a)}
          gates={a.gates}
          name={(g) => (
            <button className="text" onClick={() => jump(g)}>
              {g.label}
            </button>
          )}
        >
          {(g) =>
            g.requirement === 'or_reason' &&
            sections[g.tab] &&
            a.profile.can_write && (
              <Popup label="Not assessed, because..." title={g.label}>
                {(close) => (
                  <Form
                    label="Mark not assessed"
                    done={close}
                    save={(v) =>
                      request(
                        '/profiles/' + a.profile.id + '/assessments/' + sections[g.tab],
                        { assessed: false, reason: v.reason },
                        'PUT',
                      )
                    }
                  >
                    <label>
                      Why was it not assessed?
                      <input name="reason" required minLength={5} />
                      <small>The reason is printed in the report.</small>
                    </label>
                  </Form>
                )}
              </Popup>
            )
          }
        </Gates>
      )}
    </footer>
  )
}
function Workspace({ a }: Props) {
  const { params, change } = useParamsState(),
    intake = useIntake(),
    tab = params.tab || 'overview',
    p = a.profile,
    { label, me } = useSession(),
    open = sections[tab as T.ProfileTab],
    skipped = open && a.assessments.find((x) => x.section === open && !x.assessed),
    [small, set] = useState(false),
    head = useRef<HTMLDivElement>(null),
    full = useRef(0)
  useEffect(() => {
    // It shrinks past one place and grows back before another, so that a little scrolling to and fro changes nothing.
    const handler = () => set((was) => scrollY > (was ? 60 : 160))
    handler()
    window.addEventListener('scroll', handler)
    return () => window.removeEventListener('scroll', handler)
  }, [])
  // The shrunk header keeps the height it lost as room under it. The page is then as long with either header, so a
  // change of the header moves nothing, and it cannot flicker between the two at any width or with any name.
  useLayoutEffect(() => {
    const el = head.current
    if (!el) return
    const room = () => {
      if (small) el.style.marginBottom = Math.max(0, full.current - el.offsetHeight) + 'px'
      else {
        el.style.marginBottom = ''
        full.current = el.offsetHeight
      }
    }
    room()
    // What sticks under the header, and where a jump inside the page stops, follow the height it really has.
    const root = document.documentElement,
      measure = () => {
        room()
        root.style.setProperty('--stuck', (getComputedStyle(el).position === 'sticky' ? el.offsetHeight : 0) + 'px')
      },
      watch = new ResizeObserver(measure)
    watch.observe(el)
    measure()
    return () => {
      watch.disconnect()
      root.style.removeProperty('--stuck')
    }
  }, [small])
  useTitle(p.display_name)
  useEffect(() => {
    const { id, kind, display_name, classification } = p
    keep<T.ProfileRef>('opened', { id, kind, display_name, classification }, 8, (x, y) => x.id === y.id)
  }, [p])
  if (p.merged_into)
    return (
      <Panel title="Merged profile">
        <div className="line">
          <code>{p.display_name}</code> merged into <ProfileLink p={p.merged_into} />
        </div>
      </Panel>
    )
  // The reason a profile was reopened names its claim, which then needs no line of its own.
  const lowered = a.claims.filter(
    (c) =>
      c.lowered_from && !(p.work_state === 'REOPENED' && p.reopened_reason?.includes('“' + c.label + '”')),
  )
  // The name of a tab, and how much is in it as a quiet number.
  const counted = (name: string, n: number) => (
    <>
      {name} <small>{n}</small>
    </>
  )
  // What is gathered, then what is made of it, then what leaves.
  const tabs: Partial<Record<T.ProfileTab, Slot>> = {
    overview: 'Overview',
    branding: counted('Branding', a.items.filter(branded).length),
    evidence: counted('Evidence', a.items.length),
    accounts: counted('Accounts', a.accounts.length + a.forums.length),
    timeline: 'Timeline',
    money: counted('Money', a.payments.length),
    groups: counted('Groups', a.relationships.length),
    writing: 'Writing',
    behaviour: 'Behaviour',
    ideology: 'Ideology',
    attribution: 'Attribution',
    reports: 'Reports',
    ...(me.sharing && { sharing: a.sharing ? counted('Sharing', a.sharing) : 'Sharing' }),
    history: 'History',
  }
  const views: Record<string, Slot> = {
    overview: <Overview a={a} />,
    branding: <BrandingTab a={a} />,
    accounts: <Accounts a={a} />,
    money: <Money a={a} />,
    timeline: <Timeline a={a} />,
    evidence: <EvidenceTab a={a} />,
    history: (
      <section className="panel">
        <Ledger profile={a} path={'/profiles/' + p.id + '/history'} />
      </section>
    ),
    reports: <ProfileReports a={a} />,
    sharing: <SharingTab p={p} />,
    groups: <Groups a={a} />,
    writing: <Writing a={a} />,
    behaviour: <Behaviour a={a} />,
    ideology: <Ideology a={a} />,
    attribution: <Attribution a={a} />,
  }
  return (
    <div className="workspace">
      <div ref={head} className={'profilehead panel ' + (small ? 'small' : '')}>
        <div className="identity">
          <Avatar p={p} />
          <div className="grow">
            <div className="row">
              <h1 className="mono" title={p.display_name} tabIndex={-1}>
                {p.display_name}
              </h1>
              <TlpChip value={p.classification} />
              <StateChip value={p.status} group="status" />
            </div>
            <div className="extra">
              <code>
                {a.aliases
                  .slice(0, 3)
                  .map((x) => x.value)
                  .join(' · ')}
              </code>
              {a.aliases.length > 3 && ' · '}
              {a.aliases.length > 3 && (
                <button className="text" onClick={() => change({ ...left, tab: 'accounts' })}>
                  +{a.aliases.length - 3}
                </button>
              )}
              <p>{[...p.roles, ...p.languages].join(' · ')}</p>
            </div>
          </div>
          <div className="stack facts extra">
            <span>Owner · {p.owner.name}</span>
            <span>
              Attribution <Confidence value={p.attribution} />
            </span>
            <small>Last seen {p.last_seen ? <Age at={p.last_seen} /> : 'unknown'}</small>
          </div>
          {/* What moves the work on first, then what ends it, then what is about the profile itself. */}
          <Cut look="row profileactions">
            {p.can_write && (
              <button className="primary" onClick={() => intake({})}>
                <Icon name="plus" />
                Add evidence
              </button>
            )}
            <ReportActions a={a} />
            {p.can_write && <Edit a={a} />}
            {p.can_manage && <Access a={a} />}
            <Link className="button quiet" to={'/compare?a=' + p.id}>
              Compare
            </Link>
          </Cut>
        </div>
        <Tabs
          items={tabs}
          current={tab}
          breaks={['writing', 'reports']}
          on={(k) => {
            change({ ...left, tab: k, tray: '' })
            window.scrollTo(0, 0)
          }}
        />
      </div>
      {p.merges
        .filter((m) => !m.reversed)
        .map((m) => (
          <div className="row merged" key={m.id}>
            <span>
              Merged from <code>{m.loser.display_name}</code>. {m.reason}
            </span>
            <small>
              {m.by.name}, {date(m.at)}
            </small>
            {p.can_manage && (
              <Confirm
                label="Undo merge"
                title="Undo merge"
                doIt={() => request('/merges/' + m.id + '/undo', {})}
              >
                What came from <code>{m.loser.display_name}</code> goes back to it, and it opens as its own
                profile again.
              </Confirm>
            )}
          </div>
        ))}
      {bad(a) && hashError}
      {(lowered.length > 0 || p.work_state === 'REOPENED') && (
        <div role="status" className="warning">
          {p.work_state === 'REOPENED' && (
            <p>
              <strong>Profile reopened.</strong> {p.reopened_reason}
            </p>
          )}
          {lowered.map((c) => (
            <p key={c.id}>
              <strong>{c.label}</strong> went from {label('confidence', c.lowered_from!).toLowerCase()} to{' '}
              {c.confidence ? label('confidence', c.confidence).toLowerCase() : 'ungraded'}:{' '}
              {c.lowered_reason}
            </p>
          ))}
        </div>
      )}
      <button className="traytab" onClick={() => change({ tray: params.tray ? '' : 'open' })}>
        {params.tray ? 'Back to profile' : 'Possibles ' + p.possibles}
      </button>
      <div className={'workspacebody ' + (params.tray ? 'trayopen' : '')}>
        <div className="stack">
          {skipped && (
            <div className="skipped">
              <strong>Not assessed:</strong> {skipped.reason}{' '}
              <small>
                {skipped.by.name}, {date(skipped.at)}
              </small>
            </div>
          )}
          {views[tab] || views.overview}
        </div>
        <Tray a={a} />
      </div>
      <Completion a={a} />
    </div>
  )
}
export function Profile() {
  const { id } = useParams()
  return <Data<T.ProfilePage> path={'/profiles/' + id}>{(a) => <Workspace key={id} a={a} />}</Data>
}
