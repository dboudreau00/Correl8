import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import type * as T from '../contract/types'
import {
  Action,
  Download,
  Choice,
  Data,
  date,
  Empty,
  filled,
  Form,
  Heading,
  Paged,
  Panel,
  Popup,
  ProfileLink,
  request,
  SearchBox,
  type Slot,
  stamp,
  StateChip,
  Tabs,
  TlpChip,
  urlFor,
  useParamsState,
  useSession,
} from './core'
import { ClaimRow } from './Claims'
import { bad } from './Items'
import { sealCited, SealCited } from './Kept'
import { CustomReport, WorkingCopy } from './ReportBuilder'
// The review comes after submitting, so it is the one thing that cannot be finished before it.
export const later = (g: T.Gate) => g.key === 'reviewed'
export function Gates({
  gates,
  children,
  skipped = [],
  name = (g) => <strong>{g.label}</strong>,
}: {
  gates: T.Gate[]
  children?: (g: T.Gate) => Slot
  skipped?: string[]
  name?: (g: T.Gate) => Slot
}) {
  const done = gates.filter((g) => g.ok)
  return (
    <div className="gates">
      {gates
        .filter((g) => !g.ok)
        .map((g) => (
          <div className="gate" key={g.key}>
            <div>
              {name(g)} <span>{g.detail}</span>
            </div>
            {children?.(g)}
          </div>
        ))}
      {!!done.length && (
        <p className="gatesdone">
          <span>Done</span>
          {done.map((g) => (
            <span key={g.key}>{skipped.includes(g.key) ? `${g.label}: not assessed` : `✓ ${g.label}`}</span>
          ))}
        </p>
      )}
    </div>
  )
}
// The sections somebody said were not assessed, by the requirement each of them answers.
const sectionGate = { GROUPS: 'groups', STYLE: 'typing_signature', BEHAVIOUR: 'behaviour', IDEOLOGY: 'ideology' }
export const notAssessed = (a: T.ProfilePage) =>
  a.assessments.filter((s) => !s.assessed).map((s) => sectionGate[s.section])
export function Submit({ a, label: words = 'Submit', primary }: { a: T.ProfilePage; label?: string; primary?: boolean }) {
  const [purpose, set] = useState('ACTOR'),
    [identity, include] = useState(false),
    root = '/profiles/' + a.profile.id,
    nav = useNavigate(),
    { label } = useSession()
  return (
    a.profile.can_write && (
      <Popup label={words} title="Submit" primary={primary}>
        {(close) => (
          <>
            <label>
              Purpose
              <select value={purpose} onChange={(e) => set(e.target.value)}>
                {['ACTOR', 'ATTRIBUTION'].map((v) => (
                  <option key={v} value={v}>
                    {label('report', v)}
                  </option>
                ))}
              </select>
            </label>
            {!a.attribution.identity_locked && (
              <label>
                <input type="checkbox" checked={identity} onChange={(e) => include(e.target.checked)} />
                Include the identity section
              </label>
            )}
            {identity && <p className="warning">A named person needs an independent reviewer.</p>}
            <Data<T.Gate[]> path={root + '/gates?purpose=' + purpose + '&include_identity=' + identity}>
              {(gates) => (
                <Form
                  label={gates.some(later) ? 'Submit for review' : 'Submit version'}
                  disabled={gates.some((g) => !g.ok && !g.can_override && !later(g))}
                  done={close}
                  save={async (v) => {
                    const version = await request<T.Version>(root + '/versions', {
                      purpose,
                      include_identity: identity,
                      overrides: Object.entries(filled(v)).map(([gate, reason]) => ({ gate, reason })),
                    })
                    nav('/versions/' + version.id)
                  }}
                >
                  <Gates
                    gates={gates}
                    skipped={notAssessed(a)}
                    name={(g) => (
                      <button
                        type="button"
                        className="text"
                        onClick={() => {
                          close()
                          nav(urlFor(a.profile) + '?tab=' + g.tab + (g.key === 'sealed_exhibit' ? '&state=LINKED' : ''))
                        }}
                      >
                        {g.label}
                      </button>
                    )}
                  >
                    {(g) =>
                      g.can_override && (
                        <details>
                          <summary>{later(g) ? 'Go without a reviewer, because...' : 'Submit without this, because...'}</summary>
                          <label>
                            Why
                            <input name={g.key} />
                          </label>
                        </details>
                      )
                    }
                  </Gates>
                  {gates.some((g) => !g.ok && g.can_override) && (
                    <small>Override reasons are printed in the report.</small>
                  )}
                </Form>
              )}
            </Data>
          </>
        )}
      </Popup>
    )
  )
}
function Generate({ v, close }: { v: T.VersionDetail; close: () => void }) {
  const { user, label } = useSession(),
    [include, set] = useState<string[]>([]),
    nav = useNavigate(),
    types = v.can_report.filter((t) => t !== 'CUSTOM') // put together on a page of its own
  return types.length ? (
    <Form
      label="Create report"
      done={close}
      save={async (values) => {
        await request('/versions/' + v.id + '/reports', {
          type: values.type,
          include,
          include_reason: values.include_reason,
        })
        nav(urlFor(v.profile) + '?tab=reports')
      }}
    >
      <Choice
        title="Type"
        group="report"
        name="type"
        values={types}
        initial={types.length === 1 ? types[0] : undefined}
      />
      <div>
        Classification <TlpChip value={v.classification} />
      </div>
      {(['BEHAVIOUR', 'IDEOLOGY'] as const)
        .filter((s) => user.sections.includes(s) && v.sections.includes(s))
        .map((s) => (
          <label key={s}>
            <input
              type="checkbox"
              checked={include.includes(s)}
              onChange={(e) => set(e.target.checked ? [...include, s] : include.filter((x) => x !== s))}
            />
            Include {label('section', s).toLowerCase()}
          </label>
        ))}
      {!!include.length && (
        <label>
          Why include {include.length === 1 ? 'this section' : 'these sections'}?
          <textarea name="include_reason" required />
        </label>
      )}
    </Form>
  ) : (
    <p>{v.review.why || 'No report can be made from this version.'}</p>
  )
}
export function ReportActions({ a }: { a: T.ProfilePage }) {
  const version = a.versions.find((v) => v.state === 'COMPLETE'),
    nav = useNavigate()
  return (
    a.profile.can_write && (
      <>
        <Submit a={a} />
        {bad(a) ? (
          <button disabled title="Exports are off while a file does not match its hash">
            Report
          </button>
        ) : (
          <Popup title="Report" label="Report">
            {(close) => (
              <>
                {version ? (
                  <>
                    <h3>From version {version.number}</h3>
                    <Data<T.VersionDetail> path={'/versions/' + version.id}>
                      {(v) => <Generate v={v} close={close} />}
                    </Data>
                    <CustomReport a={a} />
                    <hr />
                  </>
                ) : (
                  <p>A report needs a completed version. Submit one first.</p>
                )}
                <h3>Working copy</h3>
                <p>The page as it stands, with a watermark.</p>
                <div className="row">
                  <Action
                    doIt={async () => {
                      await request('/profiles/' + a.profile.id + '/reports/working', {})
                      close()
                      nav(urlFor(a.profile) + '?tab=reports')
                    }}
                  >
                    Create working copy
                  </Action>
                  <WorkingCopy p={a.profile}>Custom report{version && ' from it'}</WorkingCopy>
                </div>
              </>
            )}
          </Popup>
        )}
      </>
    )
  )
}
function Versions({ rows, none }: { rows: T.Version[]; none: string }) {
  return rows.length ? (
    rows.map((v) => (
      <div key={v.id} className="line report-row">
        <ProfileLink p={v.profile} />
        <Link to={'/versions/' + v.id}>Version {v.number}</Link>
        <StateChip group="version_state" value={v.state} />
        <TlpChip value={v.classification} />
        <small className="end">
          {v.author.name}, {date(v.created_at)}
        </small>
      </div>
    ))
  ) : (
    <Empty>{none}</Empty>
  )
}
function Files({ rows, off = false }: { rows: T.ReportRow[]; off?: boolean }) {
  const { label } = useSession()
  return rows.map((r) => (
    <div key={r.id} className="line report-row">
      <ProfileLink p={r.profile} />
      <TlpChip value={r.classification} />
      {label('report', r.type)}
      {r.superseded_at ? <s className="mono">{r.filename}</s> : <code>{r.filename}</code>}
      {r.superseded_at && (
        <span className="due">
          Superseded {date(r.superseded_at)}. {r.superseded_reason}
        </span>
      )}
      <span className="end row">
        <small>
          Version {r.version}, {date(r.created_at)}
        </small>
        {!off && (
          <Download path={'/reports/' + r.id + '/download'} filename={r.filename}>
            Download
          </Download>
        )}
      </span>
    </div>
  ))
}
export function ProfileReports({ a }: { a: T.ProfilePage }) {
  return (
    <div className="stack">
      <Panel title="Versions" action={<Submit a={a} />}>
        <Versions rows={a.versions} none="No versions yet" />
      </Panel>
      <Panel title="Reports" action={a.profile.can_write && !bad(a) && <CustomReport a={a} />}>
        {a.reports.length ? <Files rows={a.reports} off={bad(a)} /> : <Empty>No reports yet</Empty>}
      </Panel>
    </div>
  )
}
export function Reports() {
  const { params, change } = useParamsState(),
    { reviewer, me } = useSession(),
    queue = reviewer || me.counts.reviews > 0
  return (
    <>
      <Heading>Reports</Heading>
      {queue && (
        <Tabs
          items={{ all: 'All', review: 'To review' + (me.counts.reviews ? ' ' + me.counts.reviews : '') }}
          current={params.tab || 'all'}
          on={(tab) => change({ tab, q: '' })}
        />
      )}
      {params.tab === 'review' && queue ? (
        <section className="panel">
          <Data<T.Home> path="/home">
            {(h) => <Versions rows={h.reviews} none="No versions waiting for you" />}
          </Data>
        </section>
      ) : (
        <div className="stack">
          <div className="row">
            <SearchBox label="Search reports" value={params.q || ''} on={(q) => change({ q }, true)} />
          </div>
          <section className="panel">
            <Paged<T.ReportRow> path={'/reports?' + new URLSearchParams(filled({ q: params.q }))}>
              {(rows) =>
                rows.length ? (
                  <Files rows={rows} />
                ) : params.q ? (
                  <Empty clear={() => change({ q: '' })}>No results</Empty>
                ) : (
                  <Empty>
                    No reports yet. <Link to="/actors">Open a profile</Link>
                  </Empty>
                )
              }
            </Paged>
          </section>
        </div>
      )}
    </>
  )
}
export function Review() {
  const { id } = useParams(),
    { write, label } = useSession()
  return (
    <Data<T.VersionDetail> path={'/versions/' + id}>
      {(v) => (
        <>
          <Heading
            actions={
              <>
                <StateChip group="version_state" value={v.state} />
                <TlpChip value={v.classification} />
              </>
            }
          >
            Version {v.number}
          </Heading>
          <div className="stack">
            <div className="row">
              <ProfileLink p={v.profile} />
              {label('report', v.purpose)} · {v.author.name} · {stamp(v.created_at)} · Policy{' '}
              {v.policy_version}
            </div>
            {v.names_person && <p className="warning">This version names a person.</p>}
            {!!v.withheld.length && <p className="warning">Not shown to you: {v.withheld.join(', ')}</p>}
            <Panel title="Claims">
              {v.claims.length ? (
                v.claims.map((c) => <ClaimRow c={c} a={v.profile} key={c.id} />)
              ) : (
                <Empty>No claims</Empty>
              )}
            </Panel>
            <Panel title="Requirements">
              <div className="pad">
                <Gates gates={v.gates} />
              </div>
            </Panel>
            {!!v.overrides.length && (
              <Panel title="Overrides">
                {v.overrides.map((o) => (
                  <div className="line" key={o.gate}>
                    <strong>{o.label}</strong> {o.reason}
                    <small className="end">{o.by.name}</small>
                  </div>
                ))}
              </Panel>
            )}
            {!!v.reviews.length && (
              <Panel title="Reviews">
                {v.reviews.map((r) => (
                  <div className="line" key={r.at}>
                    <strong>{r.decision === 'APPROVED' ? 'Approved' : 'Returned'}</strong> {r.note}
                    <small className="end">
                      {r.by.name}
                      {r.kind === 'SELF' && ', own work'}, {date(r.at)}
                    </small>
                  </div>
                ))}
              </Panel>
            )}
            {v.state === 'IN_REVIEW' && (
              <>
                {v.review.why && <p className="warning">{v.review.why}</p>}
                {v.review.allowed && (
                  <div className="row">
                    {['APPROVED', 'RETURNED'].map((decision, i) => (
                      <Popup
                        key={decision}
                        primary={!i}
                        label={i ? 'Return' : 'Approve'}
                        title={(i ? 'Return' : 'Approve') + ' version ' + v.number}
                      >
                        {(close) => (
                          <Form
                            label={i ? 'Return' : 'Approve'}
                            done={close}
                            save={async (values) => {
                              await request('/versions/' + v.id + '/review', { decision, note: values.note })
                              if (!i && values.seal) await sealCited(v.id)
                            }}
                          >
                            <label>
                              {i ? 'What has to change?' : 'Note'}
                              <textarea name="note" required={!!i} />
                            </label>
                            {!i && (
                              <label>
                                <input name="seal" type="checkbox" defaultChecked />
                                Seal the linked evidence this version cites
                              </label>
                            )}
                          </Form>
                        )}
                      </Popup>
                    ))}
                  </div>
                )}
              </>
            )}
            {write && !!v.can_report.length && (
              <div className="row">
                <SealCited version={v.id} />
                <Popup label="Report" title="Report" primary>
                  {(close) => <Generate v={v} close={close} />}
                </Popup>
                <Link className="button" to={'/versions/' + v.id + '/report'}>
                  Custom report
                </Link>
              </div>
            )}
          </div>
        </>
      )}
    </Data>
  )
}
