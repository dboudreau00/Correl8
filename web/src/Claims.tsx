import { useState } from 'react'
import type * as T from '../contract/types'
import {
  Action,
  Choice,
  Confidence,
  Confirm,
  date,
  Empty,
  Form,
  ItemLink,
  Options,
  Panel,
  Popup,
  request,
  TlpChip,
  useSession,
} from './core'
import { usable } from './Items'
const levels = ['LOW', 'MODERATE', 'HIGH']
type Grade = Pick<T.Claim, 'confidence' | 'reliability' | 'credibility' | 'rationale'> & {
  basis?: T.Basis | null
}
export function GradeForm({
  now,
  cap,
  path,
  done,
}: {
  now: Grade
  cap?: Pick<T.Claim, 'cap' | 'cap_reasons'>
  path: string
  done: () => void
}) {
  const { label } = useSession(),
    top = cap ? levels.indexOf(cap.cap || '') : 2
  return (
    <Form label="Save grade" save={(v) => request(path, v)} disabled={top < 0} done={done}>
      <label>
        Is this true?
        <select
          name="confidence"
          defaultValue={levels.indexOf(now.confidence || '') > top ? '' : now.confidence || ''}
          required
        >
          <option value="">Choose confidence</option>
          {levels.map((v, i) => (
            <option disabled={i > top} key={v} value={v}>
              {label('confidence', v)}
              {i > top ? ' · Above what the evidence allows' : ''}
            </option>
          ))}
        </select>
      </label>
      {cap && top < 2 && (
        <div className="warning">
          {cap.cap ? (
            <>
              Highest allowed: <Confidence value={cap.cap} />
            </>
          ) : (
            <strong>Cannot be graded yet</strong>
          )}
          {cap.cap_reasons.map((s) => (
            <p key={s}>{s}</p>
          ))}
        </div>
      )}
      <div className="grid">
        <Choice group="reliability" title="Reliability of the source" initial={now.reliability} codes />
        <Choice
          group="credibility"
          title="Credibility of the information"
          initial={now.credibility}
          codes
        />
      </div>
      {'basis' in now && <Choice group="basis" title="Basis" initial={now.basis} />}
      <label>
        Reason
        <input name="rationale" defaultValue={now.rationale} required pattern=".*\S.*" />
      </label>
    </Form>
  )
}
function Edit({ c }: { c: T.Claim }) {
  const { label } = useSession()
  return (
    <Popup label="Edit claim" title={'Edit ' + c.label}>
      {(close) => (
        <Form
          label="Save claim"
          done={close}
          save={(v) =>
            request(
              '/claims/' + c.id,
              { label: v.label, value: v.value, stance: v.stance || undefined, key_judgement: !!v.key },
              'PATCH',
            )
          }
        >
          {c.confidence && (
            <div className="warning">
              New words clear the {label('confidence', c.confidence).toLowerCase()} grade.
            </div>
          )}
          <label>
            Label
            <input name="label" required defaultValue={c.label} maxLength={120} />
          </label>
          <label>
            Value
            <textarea name="value" required defaultValue={c.value} />
          </label>
          <label>
            Stance
            <select name="stance" defaultValue={c.stance ?? ''}>
              {!c.stance && <option value="">Not set</option>}
              <Options group="stance" />
            </select>
          </label>
          <label>
            <input type="checkbox" name="key" defaultChecked={c.key_judgement} />
            Key judgement
          </label>
        </Form>
      )}
    </Popup>
  )
}
// The grade, and everything behind it.
export function ClaimGrade({ c, write = false }: { c: T.Claim; write?: boolean }) {
  const { label, user, reviewer } = useSession(),
    root = '/claims/' + c.id
  return (
    <Popup title={c.label} label={<Confidence value={c.confidence} />}>
      {(close) => (
        <>
          <p className="pre">{c.value}</p>
          {c.confidence && (
            <div>
              <strong>
                {c.reliability}
                {c.credibility}, {label('credibility', c.credibility!).toLowerCase()} ·{' '}
                {label('basis', c.basis!)}
              </strong>
              <p>{c.rationale}</p>
              <small>
                Graded by {c.graded_by?.name}, {date(c.graded_at)}
                {c.second_review && ' · Reviewed by ' + c.second_review.name}
              </small>
            </div>
          )}
          {(['SUPPORTS', 'CONTRADICTS'] as const).map((role) => {
            const rows = c.items.filter((i) => i.role === role)
            return role === 'SUPPORTS' || rows.length ? (
              <div key={role}>
                <h3>{role === 'SUPPORTS' ? 'Supporting evidence' : 'Contradicting evidence'}</h3>
                {rows.map((i) => (
                  <div className="between support" key={i.id}>
                    <span>
                      <ItemLink i={i} />{' '}
                      <small>{[label('state', i.state), i.note].filter(Boolean).join(' · ')}</small>
                    </span>
                    {write && (
                      <Action doIt={() => request(root + '/items/' + i.id, undefined, 'DELETE')}>
                        Remove
                      </Action>
                    )}
                  </div>
                ))}
                {!rows.length && <p>Nothing supports this yet</p>}
              </div>
            ) : null
          })}
          {!!c.hidden_items && <p>and {c.hidden_items} items you cannot open</p>}
          {c.contradiction_note && (
            <div>
              <h3>How the contradiction was dealt with</h3>
              <p>{c.contradiction_note}</p>
            </div>
          )}
          {!!c.cap_reasons.length && (
            <div>
              <h3>What is holding it here</h3>
              {c.cap_reasons.map((s) => (
                <p key={s}>{s}</p>
              ))}
            </div>
          )}
          {!!c.to_raise.length && (
            <div>
              <h3>What would raise it</h3>
              {c.to_raise.map((s) => (
                <p key={s}>{s}</p>
              ))}
            </div>
          )}
          {write && <GradeForm path={root + '/grade'} now={c} cap={c} done={close} />}
          {write && (
            <div className="row foot">
              <Edit c={c} />
              {reviewer && c.confidence && !c.second_review && c.graded_by?.id !== user.id && (
                <Action doIt={() => request(root + '/review', {})}>Mark as reviewed</Action>
              )}
              <Confirm
                label="Withdraw"
                title={'Withdraw ' + c.label}
                reason="Why?"
                doIt={(reason) => request(root + '/withdraw', { reason })}
              >
                The claim leaves the profile for good, and a report that used it is marked superseded. The
                history keeps it.
              </Confirm>
            </div>
          )}
        </>
      )}
    </Popup>
  )
}
export function ClaimRow({
  c,
  a,
  items = [],
  write = false,
}: {
  c: T.Claim
  a: T.ProfileRef
  items?: T.ItemCard[]
  write?: boolean
}) {
  const { label } = useSession(),
    root = '/claims/' + c.id,
    available = items.filter((i) => usable(i) && !c.items.some((x) => x.id === i.id))
  return (
    <article className="claim">
      <div className="between">
        <strong>{c.label}</strong>
        <ClaimGrade c={c} write={write} />
      </div>
      <p className="pre">{c.value}</p>
      <div className="row">
        {a.classification !== c.classification && <TlpChip value={c.classification} />}
        {c.stance && <span className="chip">{label('stance', c.stance)}</span>}
        {!c.items.some((i) => i.role === 'SUPPORTS' && ['LINKED', 'SEALED'].includes(i.state)) &&
          !c.hidden_items && <small>Nothing supports this yet</small>}
        {c.has_open_contradiction && <small className="due">Contradicted</small>}
        {c.stale && <small className="due">Stale</small>}
        {c.may_raise && <small>Could be raised</small>}
        {!!c.hidden_items && (
          <small>
            {c.items.length} visible and {c.hidden_items} items you cannot open
          </small>
        )}
        {write && (
          <>
            <Popup title={'Evidence for ' + c.label} label="Add support">
              {(close) =>
                available.length ? (
                  <Form
                    label="Attach evidence"
                    save={(v) => request(root + '/items/' + v.item, { role: v.role, note: v.note }, 'PUT')}
                    done={close}
                  >
                    <label>
                      Evidence
                      <select name="item" required>
                        {available.length > 1 && <option value="">Choose evidence</option>}
                        {available.map((i) => (
                          <option key={i.id} value={i.id}>
                            {i.title}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Role
                      <select name="role">
                        <option value="SUPPORTS">Supports</option>
                        <option value="CONTRADICTS">Contradicts</option>
                      </select>
                    </label>
                    <label>
                      Note
                      <input name="note" />
                    </label>
                  </Form>
                ) : (
                  <p>Link or seal another item first.</p>
                )
              }
            </Popup>
            {c.stale && <Action doIt={() => request(root + '/current', {})}>Mark current</Action>}
            {c.has_open_contradiction && (
              <Popup title="Contradiction" label="Address contradiction">
                {(close) => (
                  <Form label="Save note" done={close} save={(v) => request(root, v, 'PATCH')}>
                    <label>
                      How was it dealt with?
                      <input required name="contradiction_note" pattern=".*\S.*" />
                    </label>
                  </Form>
                )}
              </Popup>
            )}
          </>
        )}
      </div>
    </article>
  )
}
export function Claims({ a }: { a: T.ProfilePage }) {
  const p = a.profile,
    { label, user, meta } = useSession(),
    [section, set] = useState('OVERVIEW'),
    groups = Map.groupBy(a.claims, (c) => (c.key_judgement ? 'key' : c.section)) as Map<string, T.Claim[]>
  return (
    <>
      {['key', ...Object.keys(meta.labels.section)].map(
        (k) =>
          groups.has(k) && (
            <Panel key={k} title={k === 'key' ? 'Key judgements' : label('section', k)}>
              {groups.get(k)!.map((c) => (
                <ClaimRow key={c.id} c={c} a={p} items={a.items} write={p.can_write} />
              ))}
            </Panel>
          ),
      )}
      {p.can_write ? (
        <Panel title="Add claim">
          <div className="pad">
            <Form
              label="Add claim"
              save={(v) =>
                request('/profiles/' + p.id + '/claims', { ...v, key_judgement: !!v.key_judgement })
              }
            >
              <div className="grid">
                <label>
                  Label
                  <input required name="label" maxLength={120} />
                </label>
                <label>
                  Value
                  <input required name="value" />
                </label>
              </div>
              <div className="row">
                <label>
                  Section
                  <select name="section" value={section} onChange={(e) => set(e.target.value)}>
                    <Options
                      group="section"
                      values={Object.keys(meta.labels.section).filter(
                        (s) =>
                          !['BEHAVIOUR', 'IDEOLOGY', 'IDENTITY'].includes(s) ||
                          user.sections.some((mine) => mine === s),
                      )}
                    />
                  </select>
                </label>
                {section === 'IDEOLOGY' && (
                  <Choice group="stance" title="Stance" values={['STATED', 'INFERRED']} initial="STATED" />
                )}
                <label>
                  <input type="checkbox" name="key_judgement" />
                  Key judgement
                </label>
              </div>
            </Form>
          </div>
        </Panel>
      ) : (
        !a.claims.length && <Empty>No claims yet</Empty>
      )}
    </>
  )
}
