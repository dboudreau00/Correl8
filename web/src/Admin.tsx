import { useState } from 'react'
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
  filled,
  Form,
  Heading,
  Panel,
  Popup,
  ProfileSelect,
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
import { KeysAndChecks } from './Kept'
import { Ledger } from './Profile'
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
  const { label } = useSession(),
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
              <code>{u.email}</code>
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
export function Users() {
  const { label } = useSession(),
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
          <section className="panel">
            {rows.length ? (
              <Table
                cols={['Name', 'Email', 'Role', 'Clearance', 'Status', 'Last sign-in', 'Action']}
                rows={rows.map((u) => [
                  u.name,
                  <code>{u.email}</code>,
                  label('role', u.role),
                  <TlpChip value={u.clearance} />,
                  u.is_active ? 'Active' : 'Inactive',
                  date(u.last_sign_in, 'Never'),
                  <button onClick={() => set(u.id)}>Edit</button>,
                ])}
              />
            ) : (
              <Empty>No users</Empty>
            )}
          </section>
          {id && <UserDrawer u={rows.find((u) => u.id === id)} close={() => set('')} />}
        </>
      )}
    </Data>
  )
}
export function Activity() {
  const [verdict, set] = useState<T.LedgerVerdict>(),
    [query, filter] = useState('')
  // The actions that occur, by the names the ledger gives them.
  const recent = useData<T.Page<T.LedgerRow>>('/ledger?limit=200'),
    actions = new Map(recent.data?.rows.map((l) => [l.action, l.label]))
  return (
    <>
      <Heading
        actions={
          <Action doIt={async () => set(await request<T.LedgerVerdict>('/ledger/verify', {}))}>
            Check integrity
          </Action>
        }
      >
        Activity
      </Heading>
      <div className="stack">
        {verdict && (
          <div role="status" className={verdict.intact ? 'success' : 'problem'}>
            <strong>{verdict.intact ? 'The ledger is intact' : 'The ledger was changed'}</strong>
            <p>
              {verdict.rows.toLocaleString('en-US')} rows checked against {verdict.anchors} locked{' '}
              {verdict.anchors === 1 ? 'copy' : 'copies'}, {stamp(verdict.checked_at)}
            </p>
            {!!verdict.problems.length && (
              <ul>
                {verdict.problems.map((s) => (
                  <li key={s}>{s}</li>
                ))}
              </ul>
            )}
          </div>
        )}
        <form
          className="row filters"
          onSubmit={(e) => {
            e.preventDefault()
            const v = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
            filter(new URLSearchParams(filled(v)).toString())
          }}
        >
          <label>
            Action
            <select name="action">
              <option value="">All</option>
              {[...actions]
                .sort((a, b) => a[1].localeCompare(b[1]))
                .map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
            </select>
          </label>
          <label>
            User
            <input name="actor" />
          </label>
          <label>
            Profile
            <ProfileSelect key={query ? 'set' : 'clear'} label="Profile" name="profile_id" empty="All" />
          </label>
          <label>
            From
            <input type="date" name="from" />
          </label>
          <label>
            To
            <input type="date" name="to" />
          </label>
          <button>Apply</button>
          <button type="reset" onClick={() => filter('')}>
            Clear filters
          </button>
        </form>
        <section className="panel">
          <Ledger path={'/ledger?' + query} />
        </section>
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
            <>
            <Panel title="Health">
              {s.health.map((h) => (
                <div key={h.key} className="line">
                  <strong>{h.label}</strong>
                  <span className={h.ok ? '' : 'due'}>{h.ok ? 'Working' : 'Problem'}</span>
                  <span>{h.detail}</span>
                </div>
              ))}
            </Panel>
            <KeysAndChecks />
            </>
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
