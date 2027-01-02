import { useState } from 'react'
import type * as T from '../contract/types'
import {
  Action,
  Age,
  announce,
  Confirm,
  Copy,
  Data,
  date,
  Empty,
  Form,
  Panel,
  Popup,
  ProfileSelect,
  request,
  stamp,
  Table,
  TlpChip,
  useSession,
} from './core'
const states: Record<T.PartnerState, string> = {
  INVITED: 'Invited',
  WAITING: 'To confirm',
  ACTIVE: 'Connected',
  PAUSED: 'Paused',
  ENDED: 'Ended',
}
// In groups of four, so that two people can read it to each other.
const Fingerprint = ({ value }: { value: string }) => (
  <code className="fingerprint">{value.match(/.{4}/g)!.join(' ')}</code>
)
function MayLeave({ first = null }: { first?: T.MayLeave }) {
  const { label } = useSession()
  return (
    <label>
      Up to which label
      <select name="most" defaultValue={first ?? ''}>
        <option value="">Nothing</option>
        {['CLEAR', 'GREEN', 'AMBER'].map((v) => (
          <option key={v} value={v}>
            {label('classification', v)}
          </option>
        ))}
      </select>
    </label>
  )
}
type Scope = Pick<T.Partner, 'everything' | 'scope'>
const nothing: Scope = { everything: false, scope: [] }
// What may be sent to this firm: actors and groups by name, or every profile, which somebody has to say.
function Choose({ value, on }: { value: Scope; on: (v: Scope) => void }) {
  const { scope, everything } = value,
    put = (scope: Scope['scope']) => on({ ...value, scope })
  return (
    <fieldset className="stack tight choose">
      <legend>What may be shared with this firm</legend>
      {[false, true].map((all) => (
        <label className="check" key={String(all)}>
          <input type="radio" name="which" checked={everything === all} onChange={() => on({ ...value, everything: all })} />{' '}
          {all ? 'Every profile, also new ones' : 'Only these actors and groups'}
        </label>
      ))}
      {!everything && (
        <>
          {scope.map((s) => (
            <div className="line" key={s.profile.id}>
              <bdi className="mono grow">{s.profile.display_name}</bdi>
              {s.profile.kind === 'GROUP' && (
                <label className="check">
                  <input
                    type="checkbox"
                    checked={s.members}
                    onChange={() => put(scope.map((x) => (x === s ? { ...s, members: !s.members } : x)))}
                  />{' '}
                  and its members, also later ones{s.count !== undefined && '. Now ' + s.count}
                </label>
              )}
              <button
                type="button"
                aria-label={'Take off ' + s.profile.display_name}
                onClick={() => put(scope.filter((x) => x !== s))}
              >
                Take off
              </button>
            </div>
          ))}
          {/* A new one each time, so that it is empty again after a choice. */}
          <label>
            {scope.length ? 'Add another' : 'Add an actor or a group'}
            <ProfileSelect
              key={scope.length}
              label={scope.length ? 'Add another' : 'Add an actor or a group'}
              empty="Choose"
              choose={(p) =>
                p && !scope.some((s) => s.profile.id === p.id) && put([...scope, { profile: p, members: false }])
              }
            />
          </label>
          {!scope.length && <small>Nothing can be shared until you add one.</small>}
        </>
      )}
    </fieldset>
  )
}
const chosen = (v: Scope) => ({
  everything: v.everything,
  scope: v.scope.map((s) => ({ profile_id: s.profile.id, members: s.members })),
})
function Secret({ title, text, way }: { title: string; text: string; way: string }) {
  return (
    <div className="stack tight">
      <div className="between">
        <strong>{title}</strong>
        <Copy text={text} />
      </div>
      <code className="break secret">{text}</code>
      <small>{way}</small>
    </div>
  )
}
function Made({ made, close }: { made: T.NewConnection; close: () => void }) {
  return (
    <div className="stack">
      <div className="warning" role="status">
        Shown once. Send the two by two different ways.
      </div>
      <Secret title="Invitation" text={made.invitation} way="By mail or chat" />
      <Secret title="Shared secret" text={made.secret} way="By telephone, or in person" />
      <small>Both lapse {date(made.partner.expires_at)}.</small>
      <button className="primary" onClick={close}>
        I have both
      </button>
    </div>
  )
}
function Invite() {
  const [opened, count] = useState(0)
  return <InviteOne key={opened} again={() => count((n) => n + 1)} />
}
function InviteOne({ again }: { again: () => void }) {
  const [made, set] = useState<T.NewConnection>(),
    [scope, choose] = useState(nothing)
  return (
    <Popup
      label="Connect a firm"
      title={made ? 'For ' + made.partner.name : 'Connect a firm'}
      primary
      roomy={!made}
      step="connect"
    >
      {(close) =>
        made ? (
          <Made
            made={made}
            close={() => {
              close()
              again()
            }}
          />
        ) : (
          <Form
            label="Make invitation"
            save={async (v) =>
              set(
                await request<T.NewConnection>('/partners', { name: v.name, most: v.most || null, ...chosen(scope) }),
              )
            }
          >
            <label>
              Firm
              <input name="name" required maxLength={120} autoComplete="off" />
            </label>
            <Choose value={scope} on={choose} />
            <MayLeave />
          </Form>
        )
      }
    </Popup>
  )
}
function Join() {
  const [scope, choose] = useState(nothing)
  return (
    <Popup label="Join with an invitation" title="Join with an invitation" roomy>
      {(close) => (
        <Form
          label="Join"
          done={close}
          save={(v) =>
            request('/partners/join', {
              invitation: v.invitation,
              secret: v.secret,
              name: v.name,
              most: v.most || null,
              ...chosen(scope),
            })
          }
        >
          <label>
            Invitation
            <textarea name="invitation" required rows={4} spellCheck={false} />
          </label>
          <label>
            Shared secret
            <input name="secret" required autoComplete="off" spellCheck={false} className="mono" />
          </label>
          <label>
            Name here
            <input name="name" maxLength={120} placeholder="As they call themselves" autoComplete="off" />
          </label>
          <Choose value={scope} on={choose} />
          <MayLeave />
        </Form>
      )}
    </Popup>
  )
}
function Compare({ p, self }: { p: T.Partner; self: T.PartnerSelf }) {
  const key = p.offered_fingerprint ?? p.fingerprint!
  return (
    <Popup label={p.offered_fingerprint ? 'Compare new key' : 'Compare and confirm'} title={'Confirm ' + p.name} primary>
      {(close) => (
        <Form
          label={'Confirm ' + p.name}
          done={close}
          save={() => request('/partners/' + p.id + '/confirm', { fingerprint: key })}
        >
          <div className="warning">
            Ask {p.name} by telephone for their fingerprint. It is on their API access page.
          </div>
          <Fingerprint value={key} />
          <label className="check">
            <input type="checkbox" required /> They read out the same
          </label>
          <div>If it differs, do not confirm. End the connection.</div>
          <div>
            <strong>Yours, when they ask</strong>
            <Fingerprint value={self.fingerprint} />
          </div>
          <div>
            <strong>May leave for them</strong>
            <May p={p} />
          </div>
        </Form>
      )}
    </Popup>
  )
}
function Renew({ p }: { p: T.Partner }) {
  const [opened, count] = useState(0)
  return <RenewOne key={opened} p={p} again={() => count((n) => n + 1)} />
}
function RenewOne({ p, again }: { p: T.Partner; again: () => void }) {
  const [made, set] = useState<T.NewConnection>()
  return (
    <Popup label="Renew" title={made ? 'For ' + p.name : 'New token and secret'}>
      {(close) =>
        made ? (
          <Made
            made={made}
            close={() => {
              close()
              again()
            }}
          />
        ) : (
          <Form
            label="Make new ones"
            save={async () => set(await request<T.NewConnection>('/partners/' + p.id + '/renew', {}))}
          >
            <div className="warning">The old ones stop working now. {p.name} has to join again.</div>
          </Form>
        )
      }
    </Popup>
  )
}
function Edit({ p }: { p: T.Partner }) {
  return (
    <Popup label="Edit" title={'Edit ' + p.name} roomy>
      {(close) => <EditForm p={p} close={close} />}
    </Popup>
  )
}
function EditForm({ p, close }: { p: T.Partner; close: () => void }) {
  const [scope, choose] = useState<Scope>({ everything: p.everything, scope: p.scope })
  return (
    <Form
      label="Save"
      done={close}
      save={(v) =>
        request('/partners/' + p.id, { name: v.name, most: v.most || null, ...chosen(scope), mark: p.mark }, 'PATCH')
      }
    >
      <label>
        Name here
        <input name="name" required maxLength={120} defaultValue={p.name} />
      </label>
      <Choose value={scope} on={choose} />
      <MayLeave first={p.most} />
    </Form>
  )
}
// A firm that lost its key comes back as a new connection. Only a person can say that it is the same one.
function SameFirm({ p, ended }: { p: T.Partner; ended: T.Partner[] }) {
  return (
    <Popup label="Was here before" title={p.name + ' was connected before'}>
      {(close) => (
        <Form
          label="They are the same firm"
          done={close}
          save={(v) => request('/partners/' + p.id + '/same', { partner_id: v.partner_id })}
        >
          <label>
            The connection that ended
            <select name="partner_id" required defaultValue="">
              <option value="" disabled>
                Choose
              </option>
              {ended.map((e) => (
                <option key={e.id} value={e.id}>
                  {e.name}, ended {date(e.ended_at!)}
                </option>
              ))}
            </select>
          </label>
          <div className="warning">
            What was shared there goes on with {p.name}, and what the two said counts as one source. This cannot be undone.
          </div>
        </Form>
      )}
    </Popup>
  )
}
// Both have to say yes: the label, and the choice of profiles.
function May({ p }: { p: T.Partner }) {
  if (p.state === 'ENDED' || (!p.most && !p.everything && !p.scope.length)) return 'Nothing'
  if (!p.everything && !p.scope.length) return 'Nothing, no profile chosen'
  return (
    <div className="stack tight">
      {p.most ? (
        <span>
          Up to <TlpChip value={p.most} />
        </span>
      ) : (
        'Nothing, no label chosen'
      )}
      <small>
        {p.everything
          ? 'Every profile'
          : p.scope
              .slice(0, 3)
              .map((s) => s.profile.display_name + (s.members ? ' and its members' + (s.count === undefined ? '' : ', now ' + s.count) : ''))
              .join(', ') + (p.scope.length > 3 ? ' and ' + (p.scope.length - 3) + ' more' : '')}
      </small>
    </div>
  )
}
function Buttons({ p, on, self, rows }: { p: T.Partner; on: boolean; self: T.PartnerSelf; rows: T.Partner[] }) {
  const at = '/partners/' + p.id,
    up = ['ACTIVE', 'PAUSED'].includes(p.state),
    ended = rows.filter((e) => e.state === 'ENDED' && !rows.some((o) => o.follows === e.id))
  return (
    <div className="row">
      {on && (p.state === 'WAITING' || p.offered_fingerprint) && <Compare p={p} self={self} />}
      {p.state !== 'ENDED' && <Edit p={p} />}
      {up && !p.follows && ended.length > 0 && <SameFirm p={p} ended={ended} />}
      {on && p.state === 'ACTIVE' && p.url && (
        <Action
          doIt={async () => {
            await request(at + '/call', {})
            announce('Calling ' + p.name)
          }}
        >
          Call now
        </Action>
      )}
      {p.state === 'ACTIVE' && (
        <Action
          doIt={async () => {
            await request(at + '/pause', {})
            announce(p.name + ' is paused')
          }}
        >
          Pause
        </Action>
      )}
      {on && p.state === 'PAUSED' && (
        <Action
          doIt={async () => {
            await request(at + '/resume', {})
            announce(p.name + ' is connected again')
          }}
        >
          Resume
        </Action>
      )}
      {on && (up || ['ENDED', 'INVITED'].includes(p.state) || p.expired) && <Renew p={p} />}
      {p.state !== 'ENDED' && (
        <Confirm
          label="End"
          final
          title={'End the connection with ' + p.name}
          reason="Why does it end?"
          doIt={(reason) => request(at + '/end', { reason })}
        >
          The token and the secret are destroyed. What was shared stays, here and there.
        </Confirm>
      )}
    </div>
  )
}
function next(p: T.Partner) {
  if (p.expired) return 'Renew it, and send the new one'
  if (p.state === 'INVITED') return 'They join, then you compare fingerprints'
  if (p.state === 'WAITING') return 'Compare fingerprints with them. Both firms confirm'
}
function Firms({ rows, self }: { rows: T.Partner[]; self: T.PartnerSelf }) {
  const on = self.sharing
  return (
    <Table
      look="partners"
      cols={['Firm', 'State', 'May leave', 'Last heard', 'Calls', 'Actions']}
      rows={rows.map((p) => [
        <div className="stack tight">
          <strong>{p.name}</strong>
          {p.their_name && p.their_name !== p.name && <small>Calls itself {p.their_name}</small>}
          {p.last_problem && <div className="problem">{p.last_problem}</div>}
        </div>,
        <div className="stack tight">
          <span className="chip">
            {p.expired ? 'Invitation lapsed' : !on && p.state === 'ACTIVE' ? 'Stopped' : states[p.state]}
          </span>
          {on && next(p) && <small>{next(p)}</small>}
        </div>,
        <May p={p} />,
        p.last_ok_at ? <Age at={p.last_ok_at} /> : 'Never',
        p.state === 'INVITED' ? '' : p.calls === 'WE' ? 'We call them' : 'They call us',
        <Buttons p={p} on={on} self={self} rows={rows} />,
      ])}
    />
  )
}
function Ours({ self, some }: { self: T.PartnerSelf; some: boolean }) {
  const { user } = useSession()
  return (
    <Panel
      title="This firm"
      action={
        self.sharing ? (
          user.master && (
            <Confirm
              label="Turn sharing off"
              title="Turn sharing off"
              doIt={() => request('/partners/self/sharing', { on: false })}
            >
              Every connection stops now, and none ends. Nothing is sent or received until it is on again.
            </Confirm>
          )
        ) : user.master ? (
          <Popup label="Allow sharing" title="Allow sharing with other firms" primary step="allow">
            {(close) => (
              <Form
                label="Allow sharing"
                done={close}
                save={async (v) => {
                  if (v.name.trim() !== self.name) await request('/partners/self', { name: v.name }, 'PATCH')
                  await request('/partners/self/sharing', { on: true })
                }}
              >
                <label>
                  What other firms call you
                  <input name="name" required maxLength={120} defaultValue={self.name} />
                </label>
                <ul>
                  {some && <li>Connections that were not ended or paused start again.</li>}
                  <li>Nothing is sent by this alone. Each firm is connected, and each profile sent, by hand.</li>
                  <li>TLP:AMBER+STRICT, TLP:RED and the restricted sections never leave.</li>
                </ul>
              </Form>
            )}
          </Popup>
        ) : undefined
      }
    >
      <dl className="pad facts-of">
        <dt>Sharing</dt>
        <dd>
          {self.sharing ? (
            <>
              On <small>{self.sharing_by + ', ' + stamp(self.sharing_at!)}</small>
            </>
          ) : (
            <>Off {!user.master && <small>A master administrator can allow it.</small>}</>
          )}
        </dd>
        <dt>Name</dt>
        <dd className="row">
          {self.name || 'None'}
          {!!self.name && (
            <Popup label="Edit" title="Edit this firm’s name">
              {(close) => (
                <Form
                  label="Save"
                  done={close}
                  save={(v) => request('/partners/self', { name: v.name }, 'PATCH')}
                >
                  <label>
                    Name
                    <input name="name" required maxLength={120} defaultValue={self.name} />
                  </label>
                </Form>
              )}
            </Popup>
          )}
        </dd>
        <dt>Address</dt>
        <dd>{self.url ? <code>{self.url}</code> : 'None. You can join other firms, and not invite them.'}</dd>
        <dt>Fingerprint</dt>
        <dd className="row">
          <Fingerprint value={self.fingerprint} />
          <Copy text={self.fingerprint} />
        </dd>
      </dl>
    </Panel>
  )
}
export function Console() {
  return (
    <Data<T.Partners> path="/partners">
      {({ self, partners }) => (
        <div className="stack">
          <Ours self={self} some={partners.some((p) => p.state === 'ACTIVE')} />
          <Panel
            title="Connections"
            action={
              self.sharing && (
                <div className="row">
                  <Join />
                  {self.url && <Invite />}
                </div>
              )
            }
          >
            {partners.length ? <Firms rows={partners} self={self} /> : <Empty>No firm is connected</Empty>}
          </Panel>
        </div>
      )}
    </Data>
  )
}
