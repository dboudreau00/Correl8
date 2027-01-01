import { useState } from 'react'
import { Link } from 'react-router'
import type * as T from '../contract/types'
import {
  Action,
  Choice,
  Confirm,
  Copy,
  Data,
  date,
  Dialog,
  Empty,
  failure,
  filled,
  Form,
  Heading,
  Panel,
  PersonSelect,
  Popup,
  ProfileSelect,
  refresh,
  request,
  stamp,
  Table,
  Tabs,
  TlpChip,
  useData,
  useParamsState,
  useSession,
} from './core'
import { Password, Theme } from './Account'
import { ActivityLog, LedgerNotice, views } from './Audit'
function Codes({ codes }: { codes: string[] }) {
  return (
    <div className="stack credentials">
      <strong>This will not be shown again</strong>
      <h3>Recovery codes</h3>
      <pre>{codes.join('\n')}</pre>
      <Copy text={codes.join('\n')} />
      <button onClick={() => window.print()}>Print</button>
    </div>
  )
}
function UserDrawer({ u, close }: { u?: T.UserRow; close: () => void }) {
  const { label, user } = useSession(),
    [creds, set] = useState<T.NewCredentials>()
  return (
    <Dialog drawer title={creds ? 'New credentials' : u ? u.name : 'Add user'} close={close}>
      {creds ? (
        <div className="stack credentials">
          <h3>Password</h3>
          <div className="row">
            <code>{creds.password}</code>
            <Copy text={creds.password} />
          </div>
          <img
            width="180"
            alt="Setup QR code"
            src={'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(creds.qr_svg)}
          />
          <div>
            <h3>Setup key</h3>
            <div className="row">
              <code>{new URLSearchParams(creds.otpauth.split('?')[1]).get('secret') || creds.otpauth}</code>
              <Copy text={creds.otpauth} />
            </div>
          </div>
          <Codes codes={creds.recovery_codes} />
        </div>
      ) : (
        <>
          <Form
            label={u ? 'Save user' : 'Add user'}
            save={async (v, f) => {
              const body = { role: v.role, clearance: v.clearance, sections: f.getAll('sections') }
              if (u) {
                await request('/users/' + u.id, { ...body, is_active: !!v.active }, 'PATCH')
                close()
              } else
                set(await request<T.NewCredentials>('/users', { ...body, email: v.email, name: v.name }))
            }}
          >
            {!u ? (
              <>
                <label>
                  Name
                  <input required name="name" />
                </label>
                <label>
                  Email
                  <input type="email" required name="email" />
                </label>
              </>
            ) : (
              <>
                <code>{u.email}</code>
                {u.is_master && (
                  <p className="note">
                    Master administrator. Only the <code>correl8 master</code> command on the server changes that.
                  </p>
                )}
                {u.role === 'ADMIN' && !user.master && (
                  <p className="note">
                    Only a master administrator can demote, lower, switch off or reset an administrator.
                  </p>
                )}
                {u.id === user.id && <p className="note">Nobody raises their own clearance or sections.</p>}
              </>
            )}
            <Choice group="role" title="Role" initial={u?.role || 'VIEWER'} />
            <Choice
              group="classification"
              name="clearance"
              title="Clearance"
              initial={u?.clearance || 'CLEAR'}
            />
            {(['BEHAVIOUR', 'IDEOLOGY', 'IDENTITY'] as const).map((s) => (
              <label key={s}>
                <input name="sections" value={s} type="checkbox" defaultChecked={u?.sections.includes(s)} />
                May open {label('section', s).toLowerCase()}
              </label>
            ))}
            {u && (
              <label>
                <input type="checkbox" name="active" defaultChecked={u.is_active} />
                Active
              </label>
            )}
          </Form>
          {u && (
            <Confirm
              label="Reset credentials"
              title={'Reset ' + u.name}
              doIt={async () => set(await request<T.NewCredentials>('/users/' + u.id + '/reset', {}))}
            >
              The old password, authenticator and recovery codes stop working, and this person is signed
              out.
            </Confirm>
          )}
        </>
      )}
    </Dialog>
  )
}
function Ownerless() {
  const r = useData<T.OwnerlessProfile[]>('/profiles/ownerless')
  if (!r.data?.length) return null
  return (
    <Panel title="Profiles whose owner has left">
      {r.data.map((p) => (
        <div className="line" key={p.id}>
          <strong>{p.display_name}</strong>
          <TlpChip value={p.classification} />
          <span className="grow">
            Owned by {p.owner_name}, whose account is off.{' '}
            {p.visibility === 'RESTRICTED'
              ? p.listed + (p.listed === 1 ? ' active person is' : ' active people are') + ' on its access list.'
              : 'Open to everyone with clearance.'}
          </span>
          <Popup label="Give to a new owner" title={'New owner for ' + p.display_name}>
            {(close) => (
              <Form
                label="Give to a new owner"
                done={close}
                save={(v) => request('/profiles/' + p.id + '/owner', filled({ reason: v.reason, owner_id: v.owner_id }))}
              >
                <label>
                  New owner
                  <PersonSelect label="New owner" name="owner_id" empty="Me" />
                </label>
                <label>
                  Reason
                  <textarea name="reason" required minLength={10} />
                  <small>Recorded, and sent to the old owner, the new one, everybody on the access list and the administrators.</small>
                </label>
              </Form>
            )}
          </Popup>
        </div>
      ))}
    </Panel>
  )
}
export function Users() {
  const { label, user } = useSession(),
    [id, set] = useState('')
  return (
    <Data<T.UserRow[]> path="/users">
      {(rows) => (
        <>
          <Heading
            actions={
              <button className="primary" onClick={() => set('new')}>
                Add user
              </button>
            }
          >
            Users
          </Heading>
          <div className="stack">
            <section className="panel">
              {rows.length ? (
                <Table
                  look="users"
                  cols={['Name', 'Email', 'Role', 'Clearance', 'Status', 'Last sign-in', 'Action']}
                  rows={rows.map((u) => [
                    <>
                      {u.name}
                      {u.is_master && <span className="chip">Master</span>}
                    </>,
                    <code>{u.email}</code>,
                    label('role', u.role),
                    <TlpChip value={u.clearance} />,
                    <>
                      {u.is_active ? 'Active' : 'Inactive'}
                      {u.locked_until && (
                        <span className="due">
                          Sign-in locked until {u.locked_until.slice(11, 16)} UTC{' '}
                          <Action doIt={() => request('/users/' + u.id + '/unlock', {})}>Unlock</Action>
                        </span>
                      )}
                      {u.failed_day > 0 && (
                        <small>
                          {u.failed_day} wrong {u.failed_day === 1 ? 'sign-in' : 'sign-ins'} in the last day
                        </small>
                      )}
                    </>,
                    <>
                      {u.last_sign_in ? stamp(u.last_sign_in) : 'Never'}
                      {u.last_address && <small>from {u.last_address}</small>}
                    </>,
                    <span className="row">
                      <button onClick={() => set(u.id)}>Edit</button>
                      <Link to={'/activity?actor=' + u.id}>Activity</Link>
                    </span>,
                  ])}
                />
              ) : (
                <Empty>No users</Empty>
              )}
            </section>
            {user.master && <Ownerless />}
          </div>
          {id && <UserDrawer u={rows.find((u) => u.id === id)} close={() => set('')} />}
        </>
      )}
    </Data>
  )
}
const FILTERS = ['view', 'action', 'actor', 'profile_id', 'object_id', 'address', 'session', 'from', 'to']
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
function Protection({ state }: { state: T.LedgerState }) {
  const n = state.unanchored
  return (
    <p className={n ? 'protection open' : 'protection'}>
      {state.rows.toLocaleString('en-US')} rows.{' '}
      {n
        ? n.toLocaleString('en-US') +
          (n === 1 ? ' row' : ' rows') +
          ' since the last locked copy ' +
          (n === 1 ? 'is' : 'are') +
          ' not yet protected' +
          (state.unanchored_since ? ', the oldest from ' + stamp(state.unanchored_since) : '') +
          '. Cut or rewritten, those would pass the check.'
        : 'Every row is under a locked copy.'}
      {state.anchored_at && ' Last locked copy: row ' + state.anchor + ', ' + stamp(state.anchored_at) + '.'}
    </p>
  )
}
function Exports() {
  return (
    <Data<T.Page<T.LedgerExport>> path="/ledger/exports?limit=10">
      {(p) =>
        p.rows.length > 0 && (
          <Panel title="Exports made">
            {p.rows.map((x) => (
              <div className="line export-row" key={x.id}>
                <div className="grow">
                  <code>{x.filename}</code>
                  <div>
                    <small>
                      {x.rows.toLocaleString('en-US')} rows, {x.first_seq} to {x.last_seq},{' '}
                      {x.complete ? 'an unbroken run' : 'a chosen part'}. {x.by.name}, {stamp(x.at)}
                    </small>
                  </div>
                </div>
                <div className="hash">
                  <small>SHA-256 of the file</small>
                  <code>{x.sha256}</code>
                  <Copy text={x.sha256} />
                </div>
              </div>
            ))}
          </Panel>
        )
      }
    </Data>
  )
}
export function Activity() {
  const { admin, user, meta } = useSession(),
    { params, change } = useParamsState(),
    [verdict, set] = useState<T.LedgerVerdict>(),
    state = useData<T.LedgerState>('/ledger/state'),
    chosen = filled(Object.fromEntries(FILTERS.map((k) => [k, params[k] ?? '']))),
    query = new URLSearchParams(chosen).toString(),
    local = params.zone === 'local',
    none = Object.fromEntries(FILTERS.map((k) => [k, '']))
  const actions = Object.entries(meta.labels.action ?? {}).sort((a, b) => a[1].localeCompare(b[1]))
  // The file goes through `request`, so that a code is asked for when one is needed, and is saved under the name the server gave it.
  const exportLog = async (whole: boolean) => {
    const blob = await request<Blob>('/ledger/export' + (whole || !query ? '' : '?' + query), undefined, 'GET', true)
    if (!(blob instanceof Blob)) throw failure('The export failed.')
    const made = await request<T.Page<T.LedgerExport>>('/ledger/exports?limit=1')
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob)
    link.download = made.rows[0]?.filename ?? 'correl8-ledger.zip'
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    refresh()
  }
  return (
    <>
      <Heading
        actions={
          <>
            <Action doIt={async () => set(await request<T.LedgerVerdict>('/ledger/verify', {}))}>
              Check integrity
            </Action>
            {admin && <Action doIt={() => request('/ledger/anchor', {})}>Anchor now</Action>}
            {user.master && (
              <Popup label="Export" title="Export the activity log">
                {(close) => (
                  <Form label="Export" done={close} save={(v) => exportLog(v.rows !== 'chosen')}>
                    <fieldset>
                      <legend>Rows</legend>
                      <label>
                        <input type="radio" name="rows" value="all" defaultChecked={!query} /> The whole ledger
                      </label>
                      <label>
                        <input type="radio" name="rows" value="chosen" defaultChecked={!!query} disabled={!query} /> The rows
                        the filters choose
                      </label>
                    </fieldset>
                    <p className="note">
                      A signed ZIP with a script that checks it without Correl8. Only an unbroken run of rows shows that none
                      is missing. Give the recipient the file's SHA-256 and the signing key's fingerprint by another channel.
                    </p>
                  </Form>
                )}
              </Popup>
            )}
          </>
        }
      >
        Activity
      </Heading>
      <div className="stack">
        {!verdict && <LedgerNotice />}
        {verdict && (
          <div role="status" className={verdict.intact ? 'success' : 'problem'}>
            <strong>{verdict.intact ? 'The ledger is intact' : 'The ledger was changed'}</strong>
            <p>
              {verdict.rows.toLocaleString('en-US')} rows checked against {verdict.anchors} locked{' '}
              {verdict.anchors === 1 ? 'copy' : 'copies'}, {stamp(verdict.checked_at)}
            </p>
            {verdict.intact && verdict.unanchored > 0 && (
              <p>
                {verdict.unanchored.toLocaleString('en-US')} {verdict.unanchored === 1 ? 'row' : 'rows'} since the last
                locked copy {verdict.unanchored === 1 ? 'is' : 'are'} not yet protected. Cut or rewritten, those would pass
                this check.
              </p>
            )}
            {!!verdict.problems.length && (
              <ul>
                {verdict.problems.map((s) => (
                  <li key={s}>{s}</li>
                ))}
              </ul>
            )}
          </div>
        )}
        {state.data && <Protection state={state.data} />}
        <div className="row views" role="group" aria-label="Ready-made views">
          <button aria-pressed={!query} onClick={() => change(none)}>
            Everything
          </button>
          {views.map(([k, name]) => (
            <button key={k} aria-pressed={params.view === k} onClick={() => change({ ...none, view: k })}>
              {name}
            </button>
          ))}
        </div>
        <form
          key={query}
          className="row filters"
          onSubmit={(e) => {
            e.preventDefault()
            const v = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
            change({ ...none, ...v, view: params.view ?? '', session: params.session ?? '', actor: v.person || v.actor.trim(), person: '' })
          }}
        >
          <label>
            Action
            <select name="action" defaultValue={params.action ?? ''}>
              <option value="">All</option>
              {actions.map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label>
            Person
            <PersonSelect
              label="Person"
              name="person"
              empty="Anyone"
              initial={uuid.test(params.actor ?? '') ? { id: params.actor, name: 'The person chosen' } : null}
            />
          </label>
          <label>
            Name or email
            <input name="actor" defaultValue={uuid.test(params.actor ?? '') ? '' : (params.actor ?? '')} />
          </label>
          <label>
            Profile
            <ProfileSelect
              label="Profile"
              name="profile_id"
              empty="All"
              initial={params.profile_id ? { id: params.profile_id, name: 'The profile chosen' } : null}
            />
          </label>
          <label>
            Object id
            <input name="object_id" defaultValue={params.object_id ?? ''} pattern="[0-9a-fA-F-]{36}" title="The id of an item, a report or an account" />
          </label>
          <label>
            Address
            <input name="address" defaultValue={params.address ?? ''} />
          </label>
          <label>
            From (UTC)
            <input type="date" name="from" defaultValue={params.from ?? ''} />
          </label>
          <label>
            To (UTC)
            <input type="date" name="to" defaultValue={params.to ?? ''} />
          </label>
          <button>Apply</button>
          <button type="button" onClick={() => change(none)}>
            Clear filters
          </button>
          <button type="button" aria-pressed={local} onClick={() => change({ zone: local ? '' : 'local' })}>
            Local time
          </button>
        </form>
        {params.session && (
          <p className="note">
            Only session {params.session.slice(0, 8)}.{' '}
            <button className="link" onClick={() => change({ session: '' })}>
              Show every session
            </button>
          </p>
        )}
        <section className="panel">
          <ActivityLog path={'/ledger?' + query} local={local} filter={change} clear={query ? () => change(none) : undefined} />
        </section>
        {user.master && <Exports />}
      </div>
    </>
  )
}
function Account({ s }: { s: T.Settings }) {
  const [codes, set] = useState<string[]>(),
    [changed, update] = useState(false)
  return (
    <div className="grid">
      <div className="stack">
        <Panel title="Password">
          <div className="pad">
            <Password done={() => update(true)} />
            {changed && <p role="status">Password changed</p>}
          </div>
        </Panel>
        <Panel title="Recovery codes">
          <div className="pad">
            <Confirm
              label="New recovery codes"
              title="New recovery codes"
              doIt={async () => set((await request<{ codes: string[] }>('/auth/recovery-codes', {})).codes)}
            >
              The codes you have now stop working.
            </Confirm>
            {codes && (
              <Dialog title="Recovery codes" close={() => set(undefined)}>
                <Codes codes={codes} />
              </Dialog>
            )}
          </div>
        </Panel>
      </div>
      <div className="stack">
        <div className="panel pad">
          <Theme />
        </div>
        <Panel title="Sessions">
          {s.sessions.map((x) => (
            <div className="line" key={x.id}>
              <div className="grow">
                Signed in {stamp(x.created_at)}
                {x.address && ' from ' + x.address}
                <div>
                  <small>Last used {stamp(x.last_seen_at)}</small>
                </div>
              </div>
              {x.current ? (
                <strong>This one</strong>
              ) : (
                <Action doIt={() => request('/auth/sessions/' + x.id, undefined, 'DELETE')}>
                  End session
                </Action>
              )}
            </div>
          ))}
        </Panel>
      </div>
    </div>
  )
}
export function Settings() {
  const { admin, label } = useSession(),
    { params, change } = useParamsState(),
    tab = (admin && params.tab) || 'account'
  return (
    <>
      <Heading>Settings</Heading>
      <Tabs
        items={{
          account: 'My account',
          ...(admin
            ? {
                policy: 'Policy',
                declarations: 'Declarations',
                health: 'Health',
                calibration: 'Calibration',
              }
            : {}),
        }}
        current={tab}
        on={(tab) => change({ tab })}
      />
      <Data<T.Settings> path="/settings">
        {(s) =>
          tab === 'account' ? (
            <Account s={s} />
          ) : tab === 'policy' ? (
            <Panel
              title={
                <>
                  Policy {s.policy.version} <small>In force since {stamp(s.policy.activated_at)}</small>
                </>
              }
              action={
                <Popup title="Edit policy" label="Edit policy">
                  {(close) => (
                    <Form label="Save policy" done={close} save={(v) => request('/settings/policy', v)}>
                      <label>
                        Policy
                        <textarea
                          required
                          className="mono"
                          rows={18}
                          spellCheck={false}
                          name="text"
                          defaultValue={s.policy.text}
                        />
                      </label>
                    </Form>
                  )}
                </Popup>
              }
            >
              <pre className="pad">{s.policy.text}</pre>
            </Panel>
          ) : tab === 'declarations' ? (
            <div className="stack">
              {s.declarations.map((d) => (
                <Panel
                  key={d.key}
                  title={
                    <>
                      {d.label}{' '}
                      {d.key !== 'LAWFUL_BASIS' && !d.value && (
                        <small>Needed before files are accepted</small>
                      )}
                    </>
                  }
                  action={
                    <Popup title={d.label} label="Declare">
                      {(close) => (
                        <Form
                          label="Declare"
                          done={close}
                          save={(v) => request('/settings/declarations', { key: d.key, value: v.value })}
                        >
                          <label>
                            Declaration
                            <textarea required name="value" defaultValue={d.value || ''} />
                            <small>{d.help}</small>
                          </label>
                        </Form>
                      )}
                    </Popup>
                  }
                >
                  <div className="pad stack">
                    <p>{d.help}</p>
                    {d.value ? <p className="pre">{d.value}</p> : <strong>Not declared</strong>}
                    {d.by && (
                      <small>
                        {d.by.name}, {date(d.at)}
                      </small>
                    )}
                  </div>
                </Panel>
              ))}
            </div>
          ) : tab === 'health' ? (
            <div className="stack">
              <Panel title="Health">
                {s.health.map((h) => (
                  <div key={h.key} className="line">
                    <strong>{h.label}</strong>
                    <span className={h.ok ? '' : 'due'}>{h.ok ? 'Working' : 'Problem'}</span>
                    <span>{h.detail}</span>
                  </div>
                ))}
              </Panel>
              <Panel title="Signing key">
                {s.signing_keys.map((k) => (
                  <div key={k.fingerprint} className="line export-row">
                    <div className="grow">
                      {k.retired_at ? 'Retired ' + date(k.retired_at) : 'In use'}
                      <div>
                        <small>
                          Made {date(k.created_at)}.{' '}
                          {k.retired_at
                            ? 'Packs and exports made before then still verify with it.'
                            : 'Every evidence pack and ledger export is signed with it, and it is printed on the cover of every report.'}
                        </small>
                      </div>
                    </div>
                    <div className="hash">
                      <small>Fingerprint</small>
                      <code>{k.fingerprint}</code>
                      <Copy text={k.fingerprint} />
                    </div>
                  </div>
                ))}
                {!s.signing_keys.length && <Empty>Made with the first pack or export</Empty>}
              </Panel>
            </div>
          ) : (
            <Panel
              title="Calibration"
              action={
                <Popup label="Run calibration" title="Run calibration">
                  {(close) => (
                    <Form
                      label="Run calibration"
                      done={close}
                      save={(v) => request('/style/calibrations', v)}
                    >
                      <label>
                        Language
                        <input name="language" required />
                      </label>
                    </Form>
                  )}
                </Popup>
              }
            >
              {s.calibrations.map((c) => (
                <div className="line" key={c.id}>
                  <strong>{c.language}</strong>
                  <div className="grow">
                    {c.accounts} accounts, {c.different_pairs} pairs of different people, {c.same_pairs} of
                    the same
                    {(['CONSISTENT', 'STRONGLY_CONSISTENT'] as const).map((b) => (
                      <p key={b}>
                        {label('band', b)}: wrong {Math.round(c.false_match[b] * c.different_pairs)} times
                        in {c.different_pairs}, missed {Math.round(c.missed_match[b] * c.same_pairs)} in{' '}
                        {c.same_pairs}
                      </p>
                    ))}
                    {c.synthetic && <p className="due">Not measured on real accounts yet</p>}
                  </div>
                  <small>{date(c.created_at)}</small>
                </div>
              ))}
              {!s.calibrations.length && <Empty>Not run yet</Empty>}
            </Panel>
          )
        }
      </Data>
    </>
  )
}
