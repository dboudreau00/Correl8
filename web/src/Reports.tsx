import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import type * as T from '../contract/types'
import {
  Action,
  Data,
  date,
  Download,
  Empty,
  failure,
  filled,
  Flag,
  Form,
  Heading,
  Paged,
  Panel,
  Popup,
  type Problem,
  problemOf,
  ProfileLink,
  refresh,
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
  type Values,
} from './core'
import { ClaimRow } from './Claims'
import { ActivityLink, FileHash } from './Audit'
import { bad } from './Items'
import { sealCited, SealCited } from './Kept'
import { CustomReport, WorkingCopy } from './ReportBuilder'
// The review comes after submitting, so it is the one thing that cannot be finished before it.
export const later = (g: T.Gate) => g.key === 'reviewed'
// Every claim can be graded on the overview, whatever section it is in.
export const tabOf = (g: T.Gate) => (['claims_graded', 'contradictions'].includes(g.key) ? 'overview' : g.tab)
export function Gates({
  gates,
  children,
  skipped = [],
  name = (g) => <strong>{g.label}</strong>,
  must = () => false,
}: {
  gates: T.Gate[]
  children?: (g: T.Gate) => Slot
  skipped?: string[]
  name?: (g: T.Gate) => Slot
  must?: (g: T.Gate) => boolean // what nobody can sign past stands first
}) {
  const done = gates.filter((g) => g.ok)
  return (
    <div className="gates">
      {gates
        .filter((g) => !g.ok)
        .sort((a, b) => Number(must(b)) - Number(must(a)))
        .map((g) => (
          <div className={must(g) ? 'gate must' : 'gate'} key={g.key}>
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
// Many teams have everything read twice. Who asked for that last time most likely wants it again.
const fourEyes = {
  get: () => localStorage.review === 'true',
  set: (on: boolean) => void (localStorage.review = String(on)),
}
export function Submit({
  a,
  label: words = 'Submit',
  primary,
  step,
}: {
  a: T.ProfilePage
  label?: string
  primary?: boolean
  step?: string
}) {
  const [purpose, set] = useState('ACTOR'),
    [identity, include] = useState(false),
    [review, ask] = useState(fourEyes.get),
    [same, repeat] = useState<Values>({}),
    root = '/profiles/' + a.profile.id,
    nav = useNavigate(),
    { label } = useSession()
  return (
    a.profile.can_write && (
      <Popup label={words} title="Submit" primary={primary} step={step}>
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
              {(gates) => {
                const asked = gates.some(later),
                  // What was not assessed may well have one reason. A requirement that is not met never shares it.
                  open = gates.filter((g) => !g.ok && g.can_override && g.requirement === 'or_reason'),
                  // What has to be done before anything is submitted. No reason signs past it.
                  first = (g: T.Gate) => !g.ok && !g.can_override && !later(g),
                  held = gates.filter(first)
                return (
                <Form
                  label={asked || review ? 'Submit for review' : 'Submit version'}
                  disabled={!!held.length}
                  done={close}
                  save={async (v) => {
                    const version = await request<T.Version>(root + '/versions', {
                      purpose,
                      include_identity: identity,
                      overrides: Object.entries(filled(v)).map(([gate, reason]) => ({ gate, reason })),
                      ...(!asked && review && { request_review: true }),
                    })
                    nav('/versions/' + version.id)
                  }}
                >
                  <Gates
                    gates={gates}
                    skipped={notAssessed(a)}
                    must={first}
                    name={(g) => (
                      <button
                        type="button"
                        className="text"
                        onClick={() => {
                          close()
                          nav(
                            urlFor(a.profile) +
                              '?tab=' +
                              tabOf(g) +
                              (g.key === 'sealed_exhibit' ? '&state=LINKED' : '') +
                              '#step-' +
                              g.key,
                          )
                        }}
                      >
                        {g.label}
                      </button>
                    )}
                  >
                    {(g) =>
                      first(g) ? (
                        <Flag tone="warn">Has to be done first</Flag>
                      ) : (
                      g.can_override &&
                      (!open.includes(g) ? (
                        <details>
                          <summary>
                            {later(g) ? 'Go without a reviewer, because...' : 'Submit although it is missing, because...'}
                          </summary>
                          <label>
                            Why
                            <input name={g.key} />
                          </label>
                        </details>
                      ) : (
                        <div className="stack without">
                          <label>
                            Submit without this, because...
                            <input
                              name={g.key}
                              value={same[g.key] ?? ''}
                              onChange={(e) => repeat({ ...same, [g.key]: e.target.value })}
                            />
                          </label>
                          {!!same[g.key]?.trim() && open.some((o) => !same[o.key]?.trim()) && (
                            <button
                              type="button"
                              className="text"
                              onClick={() =>
                                repeat({
                                  ...Object.fromEntries(open.map((o) => [o.key, same[g.key]])),
                                  ...filled(same),
                                })
                              }
                            >
                              Same reason for the others
                            </button>
                          )}
                        </div>
                      ))
                      )
                    }
                  </Gates>
                  {!asked && (
                    <label>
                      <input
                        type="checkbox"
                        checked={review}
                        onChange={(e) => {
                          ask(e.target.checked)
                          fourEyes.set(e.target.checked)
                        }}
                      />
                      Ask for a second reviewer
                    </label>
                  )}
                  {gates.some((g) => !g.ok && g.can_override) && (
                    <small>Override reasons are printed in the report.</small>
                  )}
                  {!!held.length && (
                    <p role="status" className="warning">
                      Cannot be submitted yet: {held.map((g) => g.label).join(', ')}.
                    </p>
                  )}
                </Form>
                )
              }}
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
    types = v.can_report.filter((t) => t !== 'CUSTOM'), // put together on a page of its own
    [wanted, want] = useState<string[]>(() => types.filter((t) => t === v.purpose || types.length === 1))
  return types.length ? (
    <Form
      label={wanted.length > 1 ? 'Create ' + wanted.length + ' reports' : 'Create report'}
      disabled={!wanted.length}
      done={close}
      save={async (values) => {
        // One after the other. What one of them cannot be made for does not stop the next.
        const left: { type: string; why: Problem }[] = []
        for (const type of wanted)
          try {
            await request('/versions/' + v.id + '/reports', {
              type,
              include,
              include_reason: values.include_reason,
            })
          } catch (e) {
            left.push({ type, why: problemOf(e) })
          }
        if (left.length) {
          const all = left.length === wanted.length
          want(left.map((x) => x.type))
          void refresh()
          throw all && left.length === 1
            ? left[0].why
            : {
                ...failure(left.length + ' of ' + wanted.length + ' could not be made.'),
                reasons: left.map(
                  (x) => label('report', x.type) + ': ' + [x.why.message, ...x.why.reasons].join(' '),
                ),
              }
        }
        nav(urlFor(v.profile) + '?tab=reports')
      }}
    >
      <fieldset className="stack types">
        <legend>Which reports?</legend>
        {types.map((t) => (
          <label key={t}>
            <input
              type="checkbox"
              checked={wanted.includes(t)}
              onChange={(e) => want(types.filter((x) => (x === t ? e.target.checked : wanted.includes(x))))}
            />
            {label('report', t)}
          </label>
        ))}
        {v.cannot_report.map(({ type, why }) => (
          <div key={type} className="off">
            <label>
              <input type="checkbox" disabled aria-describedby={'no-' + type} />
              {label('report', type)}
            </label>
            <small id={'no-' + type}>{why}</small>
          </div>
        ))}
      </fieldset>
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
  return (
    a.profile.can_write && (
      <>
        <Submit a={a} />
        <Report a={a} />
      </>
    )
  )
}
/** What leaves a profile: the reports of its finished version, or a working copy. */
export function Report({ a, primary }: { a: T.ProfilePage; primary?: boolean }) {
  const version = a.versions.find((v) => v.state === 'COMPLETE'),
    nav = useNavigate()
  return (
    a.profile.can_write && (
      <>
        {bad(a) ? (
          <button disabled title="Exports are off while a file does not match its hash">
            Report
          </button>
        ) : (
          <Popup title="Report" label="Report" primary={primary}>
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
    // Whose it is, what it is and its label on the first line. Under it what became of it, then the small print and the
    // one thing to do with it.
    <div key={r.id} className="line report-row filed">
      <div className="between nowrap">
        <span className="row">
          <ProfileLink p={r.profile} />
          <span>{label('report', r.type)}</span>
          {r.superseded_at ? <s className="mono">{r.filename}</s> : <code>{r.filename}</code>}
        </span>
        <TlpChip value={r.classification} />
      </div>
      {r.superseded_at && (
        <div className="row">
          <Flag tone="warn">Superseded {date(r.superseded_at)}</Flag>
          <span className="note">{r.superseded_reason}</span>
        </div>
      )}
      <div className="between">
        <span className="row">
          <small>
            Version {r.version}, {date(r.created_at)}
          </small>
          <FileHash value={r.sha256} />
          <ActivityLink id={r.id} />
        </span>
        {!off && (
          <Download look="small" path={'/reports/' + r.id + '/download'} filename={r.filename}>
            Download
          </Download>
        )}
      </div>
    </div>
  ))
}
export function ProfileReports({ a }: { a: T.ProfilePage }) {
  return (
    <div className="stack">
      <Panel title="Versions" action={<Submit a={a} step="submit" />}>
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
    queue = reviewer || me.counts.reviews > 0,
    // Somebody with versions waiting opens on them.
    tab = queue && (params.tab ? params.tab === 'review' : me.counts.reviews > 0) ? 'review' : 'all'
  return (
    <>
      <Heading>Reports</Heading>
      {queue && (
        <Tabs
          items={{ all: 'All', review: 'To review' + (me.counts.reviews ? ' ' + me.counts.reviews : '') }}
          current={tab}
          on={(tab) => change({ tab, q: '' })}
        />
      )}
      {tab === 'review' ? (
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
// A version is approved as a whole. That somebody else agrees with a single claim is said claim by claim, and a name that
// nobody else has looked at is printed as such.
function Unreviewed({ v }: { v: T.VersionDetail }) {
  const { label } = useSession(),
    // The author of all of them is told once why they can do nothing here.
    one = !v.unreviewed.some((c) => c.allowed) && new Set(v.unreviewed.map((c) => c.why)).size === 1,
    rows = v.unreviewed.map((c) => (
      <div className="line unreviewed" key={c.id}>
        <div className="grow">
          <strong>{c.label}</strong> <small>{label('section', c.section)}</small>
          <p className="pre">{c.value}</p>
        </div>
        {c.allowed ? (
          <Action doIt={() => request('/claims/' + c.id + '/review', {})}>
            Mark as reviewed<span className="hidden"> {c.label}</span>
          </Action>
        ) : (
          !one && <small>{c.why}</small>
        )}
      </div>
    )),
    names = v.unreviewed.filter((c) => c.section === 'IDENTITY').length,
    first = Math.max(names, 4)
  return (
    !!rows.length && (
      <Panel
        title={
          v.state === 'IN_REVIEW' || v.reviews.length ? 'Not covered by approval' : 'Not reviewed by a second person'
        }
      >
        <p className="sub">
          Nobody but their author has reviewed {rows.length === 1 ? 'this claim' : 'these claims'}.
          {names > 0 && ' A claim that names somebody is printed with that remark.'}
          {one && ' ' + v.unreviewed[0].why}
        </p>
        {rows.slice(0, first)}
        {rows.length > first && (
          <details className="pad">
            <summary>{rows.length - first} more</summary>
            {rows.slice(first)}
          </details>
        )}
      </Panel>
    )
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
            beside={
              <>
                <TlpChip value={v.classification} />
                <StateChip group="version_state" value={v.state} />
              </>
            }
          >
            Version {v.number}
          </Heading>
          <div className="stack underbar">
            <div className="row">
              <ProfileLink p={v.profile} />
              <span>{label('report', v.purpose)}</span>
              <small>
                {v.author.name}, {stamp(v.created_at)}
              </small>
              <small>Policy {v.policy_version}</small>
            </div>
            {/* Where it stands, and why nothing can be done about it here, is said where a status belongs. */}
            {v.state === 'IN_REVIEW' && v.review.why && <p className="warning">{v.review.why}</p>}
            {v.names_person && <p className="warning">This version names a person.</p>}
            {!!v.withheld.length && <p className="warning">Not shown to you: {v.withheld.join(', ')}</p>}
            <Panel title="Claims">
              {v.claims.length ? (
                v.claims.map((c) => <ClaimRow c={c} a={v.profile} key={c.id} />)
              ) : (
                <Empty>No claims</Empty>
              )}
            </Panel>
            <Unreviewed v={v} />
            <Panel title="Requirements">
              <div className="pad">
                {/* What was signed past is listed once, with the reason for it. */}
                {/* That somebody else has to approve it is what this page is for, so it is not listed as missing. */}
                <Gates
                  gates={v.gates.filter(
                    (g) => g.ok || !(v.overrides.some((o) => o.gate === g.key) || later(g)),
                  )}
                />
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
          </div>
          {/* The decision, and what leaves a finished version, stay in sight however long the version is. */}
          {((v.state === 'IN_REVIEW' && v.review.allowed) || (write && !!v.can_report.length)) && (
            <footer className="complete">
              <div className="row">
                {v.state === 'IN_REVIEW' && v.review.allowed && (
                  <>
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
                            {!i && v.unreviewed.some((c) => c.section === 'IDENTITY') && (
                              <p className="warning">
                                Printed as not reviewed by a second person:{' '}
                                {v.unreviewed
                                  .filter((c) => c.section === 'IDENTITY')
                                  .map((c) => c.label)
                                  .join(', ')}
                                . Mark it as reviewed on this page if you agree with it.
                              </p>
                            )}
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
                  </>
                )}
                {write && !!v.can_report.length && (
                  <>
                    <Popup label="Report" title="Report" primary={v.state !== 'IN_REVIEW'}>
                      {(close) => <Generate v={v} close={close} />}
                    </Popup>
                    <Link className="button" to={'/versions/' + v.id + '/report'}>
                      Custom report
                    </Link>
                    <SealCited version={v.id} />
                  </>
                )}
              </div>
            </footer>
          )}
        </>
      )}
    </Data>
  )
}
