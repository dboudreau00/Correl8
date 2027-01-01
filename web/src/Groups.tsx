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
  filled,
  Form,
  Heading,
  Identifier,
  Panel,
  Popup,
  ProfileLink,
  ProfileSelect,
  refresh,
  request,
  StateChip,
  Table,
  TlpChip,
  urlFor,
  useAction,
  useSession,
} from './core'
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
      {e.suggested ? 'Suggested · ' : ''}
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
        {n.edges.some((e) => e.suggested && !notes.has(e.id)) && <span className="suggested">Suggested</span>}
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
function Import({ p }: { p: T.ProfileCard }) {
  const [source, set] = useState('ROSTER'),
    [text, write] = useState(''),
    { meta, label } = useSession(),
    nav = useNavigate()
  async function start(body: Record<string, string>) {
    const batch = await request<T.ImportBatch>('/profiles/' + p.id + '/imports', body)
    nav('/imports/' + batch.id)
  }
  return (
    <Popup label="Import" title="Import group map" primary step="groups">
      {(close) => (
        <Form
          label="Review import"
          done={close}
          save={(v) => start(filled(v))}
          after={(e) =>
            source === 'ROSTER' &&
            p.kind === 'GROUP' &&
            /no names were found/i.test(e.message) && (
              <Action
                doIt={async () => {
                  await start({ source: 'STAFF_LIST', text })
                  close()
                }}
              >
                Read it as a staff list
              </Action>
            )
          }
        >
          <label>
            Source
            <select name="source" value={source} onChange={(e) => set(e.target.value)}>
              {Object.keys(meta.labels.source)
                // A chat is started from its own item, where the speakers are.
                .filter((k) => k !== 'CHAT' && (k !== 'STAFF_LIST' || p.kind === 'GROUP'))
                .map((k) => (
                  <option key={k} value={k}>
                    {label('source', k)}
                  </option>
                ))}
            </select>
          </label>
          {source === 'CONTACT_BLOCK' && p.kind === 'GROUP' && (
            <label>
              Whose contacts are they?
              <input name="person" maxLength={200} />
            </label>
          )}
          <label>
            Text
            <textarea
              name="text"
              rows={8}
              value={text}
              onChange={(e) => write(e.target.value)}
              required
              className="mono"
              placeholder={source === 'ROSTER' ? 'name,role,jabber' : undefined}
            />
          </label>
          <small>The text is kept as evidence. Nothing is created until you have reviewed it.</small>
        </Form>
      )}
    </Popup>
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
          <Panel title={k + ' ' + sections.get(k)!.length} key={k}>
            {sections
              .get(k)!
              .sort((x, y) => (k === 'Roster' ? x.role.localeCompare(y.role) : 0))
              .map((r) => (
                <div className={'line ' + (r.suggested ? 'suggested' : '')} key={r.id}>
                  {r.suggested && <small>Suggested</small>}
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
                  {!r.suggested && <Confidence value={r.claim?.confidence ?? null} />}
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
const choices = { NAME_ONLY: 'Name only', MATCH: 'Match', NEW: 'New profile', IGNORE: 'Ignore' }
function Decisions({ batch: b, write }: { batch: T.ImportBatch; write: boolean }) {
  const nav = useNavigate(),
    root = '/imports/' + b.id,
    act = useAction(),
    [selected, select] = useState<string[]>([])
  const [parties, set] = useState(() =>
    b.parties.map((p) => ({
      id: p.id,
      decision:
        p.decision ||
        (p.match && p.identifiers.some((i) => i.strong && i.also_on.some((x) => x.id === p.match?.id))
          ? 'MATCH'
          : 'NAME_ONLY'),
      profile_id: p.decided?.id || p.match?.id,
    })),
  )
  const [ties, record] = useState(() => b.ties.map((t) => ({ id: t.id, decision: t.decision || '' }))),
    ignored = new Set(b.parties.filter((_, i) => parties[i].decision === 'IGNORE').map((p) => p.name)),
    without = (t: { source_name: string; target_name: string }) =>
      ignored.has(t.source_name) || ignored.has(t.target_name)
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
    set(parties.map((p) => (ids.includes(p.id) ? { ...p, decision: decision as keyof typeof choices } : p)))
  }
  const options = Object.entries(choices).map(([k, v]) => (
    <option key={k} value={k}>
      {v}
    </option>
  ))
  const count = (s: string) => parties.filter((p) => p.decision === s).length
  return (
    <>
      <Heading actions={<TlpChip value={b.profile.classification} />}>Import review</Heading>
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
                          on={(id) =>
                            set(parties.map((row) => (row.id === p.id ? { ...row, profile_id: id } : row)))
                          }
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
                  <button onClick={() => record(ties.map((t) => ({ ...t, decision: 'ACCEPT' })))}>
                    Accept all ties
                  </button>
                  <button onClick={() => record(ties.map((t) => ({ ...t, decision: 'IGNORE' })))}>
                    Ignore all ties
                  </button>
                </div>
              )
            }
          >
            {b.ties.map((t, i) => (
              <div key={t.id} className="line suggested">
                <div className="grow">
                  Suggested · <code>{t.source_name}</code> {t.label} <code>{t.target_name}</code>
                  {t.role && ', ' + t.role}
                  {(t.valid_from || t.valid_to) && <small> {dates(t.valid_from, t.valid_to)}</small>}
                  {t.evidence && <p>{t.evidence}</p>}
                </div>
                {enabled && without(t) ? (
                  <small>Left out with an ignored name</small>
                ) : enabled ? (
                  <select
                    className="auto"
                    aria-label={'Tie for ' + t.source_name}
                    value={ties[i].decision}
                    onChange={(e) =>
                      record(ties.map((r) => (r.id === t.id ? { ...r, decision: e.target.value } : r)))
                    }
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
          {enabled && (
            <div className="row">
              <button
                disabled={!ready}
                className="primary"
                onClick={() =>
                  act.run(async () => {
                    await decisions()
                    await request(root + '/apply', {})
                    nav(urlFor(b.profile) + '?tab=groups')
                  })
                }
              >
                {ready
                  ? 'Create ' +
                    count('NEW') +
                    ' profiles, match ' +
                    count('MATCH') +
                    ', add ' +
                    ties.filter((t, i) => t.decision === 'ACCEPT' && !without(b.ties[i])).length +
                    ' ties'
                  : 'Apply'}
              </button>
              <button onClick={() => act.run(async () => announce((await decisions()) ? 'Saved' : ''))}>
                Save for later
              </button>
              <Confirm
                label="Discard"
                title="Discard import"
                doIt={async () => {
                  await request(root + '/discard', {})
                  nav(urlFor(b.profile) + '?tab=groups')
                }}
              >
                Nothing is created, and this review cannot be opened again. The text stays as evidence.
              </Confirm>
              {act.note}
            </div>
          )}
        </fieldset>
      </div>
    </>
  )
}
export function ImportPage() {
  const { id } = useParams()
  return (
    <Data<T.ImportBatch> path={'/imports/' + id}>
      {(b) => (
        <Data<T.ProfilePage> path={'/profiles/' + b.profile.id}>
          {(a) => <Decisions batch={b} key={b.id} write={a.profile.can_write} />}
        </Data>
      )}
    </Data>
  )
}
