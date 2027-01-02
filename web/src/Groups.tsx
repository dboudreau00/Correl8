import { useMemo, useState, useRef, useLayoutEffect } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { layout } from './network'
import type * as T from '../contract/types'
import {
  Action,
  announce,
  Confidence,
  Confirm,
  Data,
  date,
  Empty,
  failure,
  filled,
  Form,
  Heading,
  Identifier,
  keep,
  Options,
  Panel,
  Popup,
  ProfileLink,
  ProfileSelect,
  reasons,
  refresh,
  request,
  short,
  StateChip,
  Suggested,
  Table,
  TlpChip,
  urlFor,
  useAction,
  useSession,
  type Values,
  Why,
} from './core'
import { ClaimGrade } from './Claims'
import { possible } from './Items'
import { CreateProfile } from './Registry'
function dates(from: string | null, to: string | null) {
  return from || to ? (from ? date(from) : 'Unknown') + ' to ' + (to ? date(to) : 'present') : 'No dates'
}
type Point = { x: number; y: number }
// The outline around some points, a little way outside them, so that it does not run through a stranger.
function outline(points: Point[]) {
  const ring = points
    .flatMap((p) =>
      Array.from({ length: 12 }, (_, i) => ({
        x: p.x + 24 * Math.cos((i * Math.PI) / 6),
        y: p.y + 24 * Math.sin((i * Math.PI) / 6),
      })),
    )
    .sort((a, b) => a.x - b.x || a.y - b.y)
  const half = (list: Point[]) => {
    const out: Point[] = []
    for (const p of list) {
      while (out.length > 1) {
        const [a, b] = out.slice(-2)
        if ((b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x) > 0) break
        out.pop()
      }
      out.push(p)
    }
    return out.slice(0, -1)
  }
  return 'M' + [...half(ring), ...half(ring.reverse())].map((p) => p.x + ' ' + p.y).join('L') + 'Z'
}
function Graph({ network: n }: { network: T.Network }) {
  const [selected, set] = useState(''),
    nav = useNavigate(),
    graph = useRef<SVGSVGElement>(null),
    [width, resize] = useState(720),
    height = n.nodes.length > 12 ? 480 : 320
  useLayoutEffect(() => {
    const svg = graph.current
    if (!svg) return
    const measure = () => resize(svg.clientWidth)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(svg)
    return () => observer.disconnect()
  }, [n])
  const { points, labels, notes, clusters, lines } = useMemo(
    () => layout(n, width, height),
    [n, width, height],
  )
  const edge = n.edges.find((e) => e.id === selected)
  if (!n.edges.length) return <Empty>No ties yet</Empty>
  const describe = (e: T.Network['edges'][number]) => (
    <span>
      {e.suggested && <Suggested />}{' '}
      {e.sign < 0 ? 'Hostile · ' : ''}
      {e.label}
      {(e.kind === 'TIE' || e.from) &&
        ' · ' + (e.kind === 'PAYMENT' && e.from === e.to ? date(e.from) : dates(e.from, e.to))}{' '}
      {e.kind === 'TIE' && !e.suggested && <Confidence value={e.confidence} />}
    </span>
  )
  const profile = (node: T.Network['nodes'][number]) =>
    (node.kind === 'GROUP' ? '/groups/' : '/actors/') + node.id
  return (
    <div className="stack pad">
      <svg
        ref={graph}
        className="graph"
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        aria-hidden="true"
      >
        {clusters.map(
          (cluster, i) =>
            cluster && (
              <g key={i}>
                <path d={outline(cluster.members)} fill="none" stroke="var(--edge)" strokeDasharray="5 4" />
                <text x={cluster.label.x} y={cluster.label.y + 4} textAnchor="middle">
                  Suggested cluster
                </text>
              </g>
            ),
        )}
        {n.edges.map((e) => {
          const [p, q] = lines.get(e.id)!,
            x = (p.x + q.x) / 2,
            y = (p.y + q.y) / 2,
            note = notes.get(e.id)
          return (
            <g
              key={e.id}
              onClick={() => set(e.id)}
              stroke={e.sign < 0 ? 'var(--danger)' : e.id === selected ? 'var(--accent)' : 'var(--edge)'}
              strokeWidth={e.id === selected ? 3 : 1.6}
            >
              <line x1={p.x} y1={p.y} x2={q.x} y2={q.y} stroke="transparent" strokeWidth="24" />
              <line x1={p.x} y1={p.y} x2={q.x} y2={q.y} strokeDasharray={e.suggested ? '5 4' : undefined} />
              {e.sign < 0 && <path d={'M' + (x - 5) + ' ' + (y - 5) + 'l10 10m-10 0 10-10'} />}
              {e.kind === 'PAYMENT' && (
                <path
                  d="M-12 -5 -4 0 -12 5"
                  fill="none"
                  transform={`translate(${q.x} ${q.y}) rotate(${(Math.atan2(q.y - p.y, q.x - p.x) * 180) / Math.PI}) translate(-14 0)`}
                />
              )}
              {note && (
                <text
                  stroke="var(--surface)"
                  strokeWidth="5"
                  paintOrder="stroke"
                  className={note.hover ? 'on-hover' : ''}
                  x={note.x}
                  y={note.y + 4}
                  textAnchor="middle"
                >
                  {note.text}
                </text>
              )}
            </g>
          )
        })}
        {[...points.values()].map((p) => {
          const label = labels.get(p.id)!
          const r = p.centre ? 14 : 10
          return (
            <g
              className="node"
              key={p.id}
              onClick={() => set(n.edges.find((e) => e.target === p.id || e.source === p.id)?.id || '')}
              onDoubleClick={() => {
                if (p.profiled) nav(profile(p))
              }}
            >
              <title>{p.name}</title>
              <circle cx={p.x} cy={p.y} r={16} fill="transparent" />
              <g
                fill={p.profiled ? 'var(--accent)' : 'var(--surface)'}
                stroke="var(--accent)"
                strokeWidth="2"
              >
                {p.kind === 'GROUP' ? (
                  <rect x={p.x - r} y={p.y - r} width={2 * r} height={2 * r} rx="3" />
                ) : (
                  <circle cx={p.x} cy={p.y} r={r} />
                )}
              </g>
              <text
                className={label.hover ? 'on-hover' : ''}
                x={label.x}
                y={label.y + 4}
                textAnchor="middle"
              >
                {label.text}
              </text>
            </g>
          )
        })}
      </svg>
      {n.clusters.map((c, i) => (
        <p className="suggested pad" key={i}>
          Suggested cluster · {c.explanation}{' '}
          <code>{c.ids.map((k) => points.get(k)?.name).join(', ')}</code>
        </p>
      ))}
      {edge && (
        <div className="line">
          <code>{points.get(edge.source)?.name}</code>
          {describe(edge)}
          <code>{points.get(edge.target)?.name}</code>
        </div>
      )}
      <div className="row graph-key">
        <span>● Actor</span>
        <span>■ Group</span>
        {n.edges.some((e) => e.kind === 'PAYMENT') && <span>→ Paid</span>}
        {n.edges.some((e) => e.suggested && !notes.has(e.id)) && <Suggested />}
      </div>
      <details>
        <summary>Network table</summary>
        <Table
          cols={['From', 'To', 'Tie']}
          rows={n.edges.map((e) => [
            ...[e.source, e.target].map((k) => {
              const p = points.get(k)!
              return p.profiled ? (
                <Link className="mono" to={profile(p)}>
                  {p.name}
                </Link>
              ) : (
                <code>{p.name}</code>
              )
            }),
            <button className={e.suggested ? 'suggested' : ''} onClick={() => set(e.id)}>
              {describe(e)}
            </button>,
          ])}
        />
      </details>
    </div>
  )
}
// A tie can start at either end, so both readings of each kind are offered, if the two ends allow it.
function useTies(kind: T.ProfileKind) {
  return useSession().meta.relationship_types.flatMap((t) => [
    ...(t.from.includes(kind)
      ? [{ key: t.key + '|' + (t.label === t.inverse ? 'BOTH' : 'OUT'), label: t.label, kinds: t.to }]
      : []),
    ...(t.to.includes(kind) && t.label !== t.inverse
      ? [{ key: t.key + '|IN', label: t.inverse, kinds: t.from }]
      : []),
  ])
}
function AddTie({ p }: { p: T.ProfileCard }) {
  const ties = useTies(p.kind),
    [key, set] = useState(''),
    [other, pick] = useState(''),
    tie = ties.find((t) => t.key === key)
  return (
    <Popup label="Add tie" title="Add tie">
      {(close) => (
        <Form
          label="Add tie"
          done={close}
          save={(v) => {
            const [type, direction] = v.tie.split('|')
            return request('/profiles/' + p.id + '/relationships', {
              ...filled({
                other_id: v.other_id,
                other_name: v.other_name,
                role: v.role,
                valid_from: v.valid_from,
                valid_to: v.valid_to,
              }),
              type,
              direction,
            })
          }}
        >
          <label>
            Tie
            <select name="tie" required value={key} onChange={(e) => set(e.target.value)}>
              <option value="">Choose</option>
              {ties.map((t) => (
                <option key={t.key} value={t.key}>
                  {p.display_name} {t.label}
                </option>
              ))}
            </select>
          </label>
          {tie && (
            <label>
              {tie.kinds.length === 1 ? (tie.kinds[0] === 'GROUP' ? 'Group' : 'Actor') : 'Profile'}
              <ProfileSelect
                key={key}
                label="Profile"
                name="other_id"
                empty="Name only"
                kind={tie.kinds.length === 1 ? tie.kinds[0] : undefined}
                exclude={p.id}
                on={pick}
              />
            </label>
          )}
          {tie && !other && (
            <label>
              Name
              <input name="other_name" required maxLength={200} className="mono" />
            </label>
          )}
          <label>
            Role
            <input name="role" maxLength={80} />
          </label>
          <div className="grid">
            <label>
              From
              <input name="valid_from" type="date" />
            </label>
            <label>
              To
              <input name="valid_to" type="date" />
            </label>
          </div>
        </Form>
      )}
    </Popup>
  )
}
// A name that turns out to have a profile, or gets one. The tie keeps its claim and its evidence.
function Connect({ r, close }: { r: T.Relationship; close: () => void }) {
  const [making, make] = useState(false),
    kind = r.other.kind ?? undefined,
    join = (other_id: string) => request('/relationships/' + r.id, { other_id }, 'PATCH')
  return (
    <>
      <Form label="Connect" done={close} save={(v) => join(v.other_id)}>
        <p>
          Which profile is <code>{r.other.name}</code>?
        </p>
        <label>
          Profile
          <ProfileSelect label="Profile" name="other_id" kind={kind} required />
        </label>
      </Form>
      <button onClick={() => make(true)}>New {kind === 'GROUP' ? 'group' : 'actor'}</button>
      {making && (
        <CreateProfile
          kind={kind ?? 'INDIVIDUAL'}
          name={r.other.name}
          close={() => make(false)}
          created={async (p) => {
            await join(p.id)
            close()
            await refresh()
          }}
        />
      )}
    </>
  )
}
function EditTie({ r }: { r: T.Relationship }) {
  const path = '/relationships/' + r.id
  return (
    <>
      <Popup label="Edit" title="Edit tie">
        {(close) => (
          <Form
            label="Save tie"
            done={close}
            save={(v) =>
              request(
                path,
                { role: v.role, valid_from: v.valid_from || null, valid_to: v.valid_to || null },
                'PATCH',
              )
            }
          >
            <p>
              {r.label} <code>{r.other.name}</code>
            </p>
            <label>
              Role
              <input name="role" defaultValue={r.role} maxLength={80} />
            </label>
            <div className="grid">
              <label>
                From
                <input name="valid_from" type="date" defaultValue={r.valid_from ?? ''} />
              </label>
              <label>
                To
                <input name="valid_to" type="date" defaultValue={r.valid_to ?? ''} />
              </label>
            </div>
          </Form>
        )}
      </Popup>
      {!r.other.id && (
        <Popup label="Connect to a profile" title="Connect to a profile">
          {(close) => <Connect r={r} close={close} />}
        </Popup>
      )}
      <Confirm label="Remove" title="Remove tie" doIt={() => request(path, undefined, 'DELETE')}>
        The tie to <code>{r.other.name}</code> goes, and its claim is withdrawn. If it has only ended, give
        it an end date instead.
      </Confirm>
    </>
  )
}
// What each source looks like, and which one a pasted text is most likely to be. The choice stays open to change.
const samples: Record<string, string> = {
  STAFF_LIST: 'umber__lark - owner\nquartz__vole - money, cash-out\nSupport: fescue__oak, larch__ten',
  ROSTER: 'name,role,since,jabber\number__lark,owner,2026-03-01,lark@jabber.example.test',
  CONTACT_BLOCK: 'Jabber: lark@jabber.example.test\nTelegram: @umber__lark\nEscrow: judge@example.test',
  STIX: '{"type": "bundle", "objects": [{"type": "threat-actor", "name": "umber__lark", ...}]}',
}
function guessSource(text: string) {
  const first = text.trim().split('\n')[0]
  return /^\{[\s\S]*"objects"\s*:/.test(text.trim())
    ? 'STIX'
    : /^[[{]/.test(first) || /(^|[,;\t])\s*"?(name|handle|nick|nickname|alias|member|user|username|actor)"?\s*([,;\t]|$)/i.test(first)
      ? 'ROSTER'
      : 'STAFF_LIST'
}
function Import({ p }: { p: T.ProfileCard }) {
  const [chosen, set] = useState(''),
    [text, write] = useState(''),
    { meta, label } = useSession(),
    nav = useNavigate(),
    group = p.kind === 'GROUP',
    source = chosen || (text.trim() ? guessSource(text) : 'STAFF_LIST'),
    listed = source === 'STAFF_LIST' || source === 'ROSTER'
  return (
    <Popup label="Import" title="Import group map" step="groups">
      {(close) => (
        <Form
          label="Review import"
          done={close}
          save={async (v) => {
            const batch = await request<T.ImportBatch>('/profiles/' + p.id + '/imports', filled(v))
            nav('/imports/' + batch.id)
          }}
        >
          <label>
            Text
            <textarea
              name="text"
              rows={8}
              value={text}
              onChange={(e) => write(e.target.value)}
              required
              className="mono"
            />
          </label>
          <label>
            Source
            <select name="source" value={source} onChange={(e) => set(e.target.value)}>
              {Object.keys(meta.labels.source)
                // A chat is started from its own item, where the speakers are.
                .filter((k) => k !== 'CHAT')
                .map((k) => (
                  <option key={k} value={k}>
                    {label('source', k)}
                  </option>
                ))}
            </select>
          </label>
          <figure className="sample">
            <figcaption>Example</figcaption>
            <pre tabIndex={0} aria-label={'Example of a ' + label('source', source).toLowerCase()}>
              {samples[source]}
            </pre>
          </figure>
          {listed && !group && (
            <label>
              Group name
              <input
                name="group"
                maxLength={200}
                required={source === 'STAFF_LIST'}
                defaultValue={p.groups[0]?.name}
              />
            </label>
          )}
          {source === 'CONTACT_BLOCK' && group && (
            <label>
              Whose contacts are they?
              <input name="person" maxLength={200} />
            </label>
          )}
          <small>The text is kept as evidence. Nothing is created until you have reviewed it.</small>
        </Form>
      )}
    </Popup>
  )
}
// The claim of a tie is graded where the tie is, unless it was recorded from the other side.
function TieGrade({ r, a }: { r: T.Relationship; a: T.ProfilePage }) {
  const c = a.claims.find((x) => x.id === r.claim?.id)
  return c && a.profile.can_write ? (
    <ClaimGrade c={c} write p={a.profile} items={a.items} />
  ) : (
    <Confidence value={r.claim?.confidence ?? null} />
  )
}
export function Groups({ a }: { a: T.ProfilePage }) {
  const p = a.profile,
    root = '/profiles/' + p.id,
    group = p.kind === 'GROUP'
  const sections = Map.groupBy(a.relationships, (r) =>
    r.sign < 0
      ? group
        ? 'Rivals'
        : 'Hostile ties'
      : ['REBRAND_OF', 'SPLINTER_OF'].includes(r.type)
        ? 'Brand history'
        : ['MEMBER_OF', 'LEADS', 'AFFILIATE_OF'].includes(r.type)
          ? group && r.direction === 'IN'
            ? 'Roster'
            : 'Memberships'
          : 'Other ties',
  )
  const order = ['Memberships', 'Roster', 'Brand history', 'Other ties', 'Rivals', 'Hostile ties'] as const
  return (
    <div className="stack">
      <div className="row">
        {p.can_write && (
          <>
            <Import p={p} />
            <AddTie p={p} />
          </>
        )}
        {a.imports.map((b) => (
          <Link key={b.id} to={'/imports/' + b.id}>
            Import, {date(b.created_at)}
          </Link>
        ))}
      </div>
      <Panel title="Network">
        <Data<T.Network> path={root + '/network?depth=1'}>{(n) => <Graph network={n} />}</Data>
      </Panel>
      {order
        .filter((k) => sections.has(k))
        .map((k) => (
          <Panel
            title={
              <>
                {k} <span className="chip">{sections.get(k)!.length}</span>
              </>
            }
            key={k}
          >
            {sections
              .get(k)!
              .sort((x, y) => (k === 'Roster' ? x.role.localeCompare(y.role) : 0))
              .map((r) => (
                <div className={'line ' + (r.suggested ? 'suggested' : '')} key={r.id}>
                  {r.suggested && <Suggested />}
                  {k !== 'Roster' && <span>{r.label}</span>}
                  {r.other.id ? (
                    <Link
                      className="mono"
                      to={(r.other.kind === 'GROUP' ? '/groups/' : '/actors/') + r.other.id}
                    >
                      {r.other.name}
                    </Link>
                  ) : (
                    <code>{r.other.name}</code>
                  )}
                  {r.role || (k === 'Roster' && r.label)}
                  <small>{dates(r.valid_from, r.valid_to)}</small>
                  {!r.suggested && <TieGrade r={r} a={a} />}
                  {p.can_write && (
                    <span className="row end">
                      {r.suggested ? (
                        <>
                          <Action
                            doIt={() => request('/relationships/' + r.id, { suggested: false }, 'PATCH')}
                          >
                            Accept
                          </Action>
                          <Action doIt={() => request('/relationships/' + r.id, undefined, 'DELETE')}>
                            Remove
                          </Action>
                        </>
                      ) : (
                        <EditTie r={r} />
                      )}
                    </span>
                  )}
                  {r.suggested && <p className="full">{r.explanation}</p>}
                </div>
              ))}
          </Panel>
        ))}
    </div>
  )
}
const many = (n: number, one: string) => n + ' ' + one + (n === 1 ? '' : 's')
const choices = { NAME_ONLY: 'Name only', MATCH: 'Match', NEW: 'New profile', IGNORE: 'Ignore' }
function Decisions({ batch: b, write, item }: { batch: T.ImportBatch; write: boolean; item?: T.ItemCard }) {
  const nav = useNavigate(),
    { label } = useSession(),
    root = '/imports/' + b.id,
    act = useAction(),
    [selected, select] = useState<string[]>([]),
    [linked, link] = useState(false),
    form = useRef<HTMLFormElement>(null)
  // Held by id: a corrected line adds a name and its tie while the others are being decided.
  const [picked, pick] = useState<Record<string, { decision?: string; profile_id?: string }>>({}),
    [tied, tieUp] = useState<Values>({}),
    parties = b.parties.map((p) => ({
      id: p.id,
      decision:
        p.decision ||
        (p.match && p.identifiers.some((i) => i.strong && i.also_on.some((x) => x.id === p.match?.id))
          ? 'MATCH'
          : 'NAME_ONLY'),
      profile_id: p.decided?.id || p.match?.id,
      ...picked[p.id],
    })),
    ties = b.ties.map((t) => ({ id: t.id, decision: tied[t.id] ?? t.decision ?? '' })),
    record = (ids: string[], decision: string) =>
      tieUp({ ...tied, ...Object.fromEntries(ids.map((id) => [id, decision])) }),
    ignored = new Set(b.parties.filter((_, i) => parties[i].decision === 'IGNORE').map((p) => p.name)),
    without = (t: { source_name: string; target_name: string }) =>
      ignored.has(t.source_name) || ignored.has(t.target_name)
  // Why it cannot be applied yet, said beside the button that is greyed.
  const some = (n: number, one: string, more: string) => (n === 1 ? 'the ' + one : 'the ' + n + ' ' + more),
    undecided = parties.filter((p) => !p.decision).length,
    unmatched = parties.filter((p) => p.decision === 'MATCH' && !p.profile_id).length,
    loose = ties.filter((t, i) => !t.decision && !without(b.ties[i])).length,
    waiting = [
      undecided && 'Say what to do with ' + some(undecided, 'party that has', 'parties that have') + ' no decision.',
      unmatched && 'Choose the profile for ' + some(unmatched, 'match that has', 'matches that have') + ' none.',
      loose && 'Accept or ignore ' + some(loose, 'tie', 'ties') + ' still marked Decide.',
    ]
      .filter(Boolean)
      .join(' ')
  const enabled = write && b.state === 'REVIEW',
    ready =
      parties.every((p) => p.decision && (p.decision !== 'MATCH' || p.profile_id)) &&
      ties.every((t, i) => t.decision || without(b.ties[i])),
    decisions = () =>
      request(
        root + '/decisions',
        {
          parties: parties.map((p) => ({
            ...p,
            profile_id: p.decision === 'MATCH' ? p.profile_id : undefined,
          })),
          ties: ties.map((t, i) => ({
            id: t.id,
            decision: without(b.ties[i]) ? 'IGNORE' : t.decision || null,
          })),
        },
        'PUT',
      )
  function decide(ids: string[], decision: string) {
    pick({ ...picked, ...Object.fromEntries(ids.map((id) => [id, { ...picked[id], decision }])) })
  }
  const options = Object.entries(choices).map(([k, v]) => (
    <option key={k} value={k}>
      {v}
    </option>
  ))
  const count = (s: string) => parties.filter((p) => p.decision === s).length
  return (
    <>
      <Heading beside={<TlpChip value={b.profile.classification} />}>Import review</Heading>
      <div className="stack">
        <div className="row">
          <ProfileLink p={b.profile} />
          <StateChip group="source" value={b.source} />
          <small>
            {b.created_by.name}, {date(b.created_at)}
          </small>
          {b.state !== 'REVIEW' && <strong>{b.state === 'APPLIED' ? 'Applied' : 'Discarded'}</strong>}
        </div>
        {b.notes.map((n, i) => (
          <p key={i}>{n}</p>
        ))}
        {!!b.unread.length && (
          <Panel
            title={b.unread.length === 1 ? '1 line was not read' : b.unread.length + ' lines were not read'}
          >
            {b.unread.map((line, n) =>
              enabled ? (
                <Unread key={line + n} batch={b} line={line} word={handleIn(line)} />
              ) : (
                <div className="line" key={line + n}>
                  <code>{line}</code>
                </div>
              ),
            )}
          </Panel>
        )}
        <fieldset disabled={act.busy} className="stack">
          <Panel
            title="Parties"
            action={
              enabled && (
                <div className="row">
                  <label>
                    <input
                      type="checkbox"
                      checked={!!selected.length && selected.length === parties.length}
                      onChange={(e) => select(e.target.checked ? parties.map((p) => p.id) : [])}
                    />
                    All
                  </label>
                  <select
                    className="auto"
                    value=""
                    aria-label="Bulk decision"
                    disabled={!selected.length}
                    onChange={(e) => decide(selected, e.target.value)}
                  >
                    <option value="" disabled>
                      Selected ({selected.length})
                    </option>
                    {options}
                  </select>
                </div>
              )
            }
          >
            {b.parties.map((p, i) => (
              <div className="line" key={p.id}>
                {enabled && (
                  <input
                    type="checkbox"
                    aria-label={'Select ' + p.name}
                    checked={selected.includes(p.id)}
                    onChange={(e) =>
                      select(e.target.checked ? [...selected, p.id] : selected.filter((id) => id !== p.id))
                    }
                  />
                )}
                <div className="grow">
                  <strong className="mono">{p.name}</strong> {p.kind === 'GROUP' && <small>Group</small>}
                  <p>{p.evidence}</p>
                  {p.identifiers.map((x) => (
                    <div className="row" key={x.type + x.norm}>
                      <Identifier a={x} />
                    </div>
                  ))}
                  {p.match && (
                    <div className="row suggested">
                      Suggested <ProfileLink p={p.match} />
                      {p.match_reason}
                    </div>
                  )}
                </div>
                {enabled ? (
                  <>
                    <select
                      className="auto"
                      value={parties[i].decision}
                      aria-label={'Decision for ' + p.name}
                      onChange={(e) => decide([p.id], e.target.value)}
                    >
                      {options}
                    </select>
                    {parties[i].decision === 'MATCH' && (
                      <span className="match">
                        <ProfileSelect
                          label={'Match ' + p.name}
                          kind={p.kind}
                          initial={
                            (p.decided ?? p.match) && {
                              id: (p.decided ?? p.match)!.id,
                              name: (p.decided ?? p.match)!.display_name,
                            }
                          }
                          empty="Choose profile"
                          on={(id) => pick({ ...picked, [p.id]: { ...picked[p.id], profile_id: id } })}
                        />
                      </span>
                    )}
                  </>
                ) : (
                  <span>
                    {p.decision && choices[p.decision]} {p.decided && <ProfileLink p={p.decided} />}
                  </span>
                )}
              </div>
            ))}
          </Panel>
          <Panel
            title="Ties"
            action={
              enabled && (
                <div className="row">
                  <button onClick={() => record(ties.map((t) => t.id), 'ACCEPT')}>
                    Accept all ties
                  </button>
                  <button onClick={() => record(ties.map((t) => t.id), 'IGNORE')}>
                    Ignore all ties
                  </button>
                </div>
              )
            }
          >
            {b.ties.map((t, i) => (
              <div key={t.id} className="line suggested">
                <div className="grow">
                  <Suggested /> <code>{t.source_name}</code> {t.label} <code>{t.target_name}</code>
                  {t.role && ', ' + t.role}
                  {(t.valid_from || t.valid_to) && <small> {dates(t.valid_from, t.valid_to)}</small>}
                  {t.evidence && <p>{t.evidence}</p>}
                </div>
                {enabled && without(t) ? (
                  <small>Left out with an ignored name.</small>
                ) : enabled ? (
                  <select
                    className="auto"
                    aria-label={'Tie for ' + t.source_name}
                    value={ties[i].decision}
                    onChange={(e) => record([t.id], e.target.value)}
                  >
                    <option value="">Decide</option>
                    <option value="ACCEPT">Accept</option>
                    <option value="IGNORE">Ignore</option>
                  </select>
                ) : (
                  t.decision && (t.decision === 'ACCEPT' ? 'Accepted' : 'Ignored')
                )}
              </div>
            ))}
            {!b.ties.length && <Empty>No ties</Empty>}
          </Panel>
          {/* The ties rest on this text. Judged here, they can be graded at once. */}
          {enabled && item && possible(item) && (
            <form ref={form} className="panel pad stack whose" onSubmit={(e) => e.preventDefault()}>
              <fieldset className="stack">
                <legend>
                  Is this text about <bdi>{short(b.profile.display_name)}</bdi>?
                </legend>
                <div className="row">
                  {[false, true].map((v) => (
                    <label key={String(v)}>
                      <input type="radio" name="whose" checked={linked === v} onChange={() => link(v)} />
                      {v ? label('state', 'LINKED') : label('state', 'POSSIBLE') + ', to judge later'}
                    </label>
                  ))}
                </div>
                {linked && (
                  <div className="grid">
                    <label>
                      How sure are you?
                      <select name="relevance" required defaultValue="">
                        <option value="">Choose confidence</option>
                        <Options group="confidence" />
                      </select>
                    </label>
                    <Why from={reasons('Link', b.profile.id)} />
                  </div>
                )}
              </fieldset>
            </form>
          )}
          {enabled && (
            <div className="row">
              <button
                disabled={!ready}
                aria-describedby={ready ? undefined : 'apply-waits'}
                className="primary"
                onClick={() =>
                  act.run(async () => {
                    if (linked && form.current) {
                      if (!form.current.reportValidity())
                        throw failure('Say how sure you are that the text is about them, and why.')
                      const v = Object.fromEntries(new FormData(form.current)) as Values
                      await request('/items/' + b.item_id + '/state', {
                        state: 'LINKED',
                        relevance: v.relevance,
                        reason: v.reason,
                      })
                      keep(reasons('Link', b.profile.id), v.reason, 3)
                    }
                    await decisions()
                    await request(root + '/apply', {})
                    nav(urlFor(b.profile) + '?tab=groups')
                  })
                }
              >
                {ready
                  ? 'Create ' +
                    many(count('NEW'), 'profile') +
                    ', match ' +
                    count('MATCH') +
                    ', add ' +
                    many(ties.filter((t, i) => t.decision === 'ACCEPT' && !without(b.ties[i])).length, 'tie')
                  : 'Apply'}
              </button>
              <button onClick={() => act.run(async () => announce((await decisions()) ? 'Saved' : ''))}>
                Save for later
              </button>
              <Confirm
                label="Discard"
                title="Discard import"
                final
                doIt={async () => {
                  await request(root + '/discard', {})
                  nav(urlFor(b.profile) + '?tab=groups')
                }}
              >
                Nothing is created, and this review cannot be opened again. The text stays as evidence.
              </Confirm>
              {!ready && <small id="apply-waits">{waiting}</small>}
              {act.note}
            </div>
          )}
        </fieldset>
      </div>
    </>
  )
}
// A line nobody could be read from. Somebody has to see it, or a member of the crew is missing from the map.
function Unread({ batch: b, line, word }: { batch: T.ImportBatch; line: string; word: string }) {
  const act = useAction(),
    send = (name: string | null, role = '') =>
      act.run(() => request('/imports/' + b.id + '/lines', { line, name, role }))
  return (
    <form
      className="line misread"
      onSubmit={(e) => {
        e.preventDefault()
        const v = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
        void send(v.name, v.role)
      }}
    >
      <code className="full">{line}</code>
      <label className="grow">
        Name
        <input name="name" required maxLength={200} className="mono" defaultValue={word} />
      </label>
      <label className="grow">
        Role
        <input name="role" maxLength={80} />
      </label>
      <span className="row">
        <button disabled={act.busy}>Add</button>
        <button type="button" disabled={act.busy} onClick={() => void send(null)}>
          Leave out
        </button>
      </span>
      {act.note}
    </form>
  )
}
// The word of a line that looks most like a handle, if one does.
const handleIn = (line: string) => line.split(/[\s,;:]+/).find((w) => /^@?\w+[_.\d-]+\w+$/.test(w) && /[a-z]/i.test(w)) ?? ''
export function ImportPage() {
  const { id } = useParams()
  return (
    <Data<T.ImportBatch> path={'/imports/' + id}>
      {(b) => (
        <Data<T.ProfilePage> path={'/profiles/' + b.profile.id}>
          {(a) => (
            <Decisions
              batch={b}
              key={b.id}
              write={a.profile.can_write}
              item={a.items.find((i) => i.id === b.item_id)}
            />
          )}
        </Data>
      )}
    </Data>
  )
}
