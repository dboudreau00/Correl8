import { useRef, useState, type DragEvent, type FormEvent } from 'react'
import type * as T from '../contract/types'
import {
  Action,
  announce,
  Choice,
  Confidence,
  Confirm,
  date,
  Dialog,
  Empty,
  Flag,
  Form,
  ItemLink,
  ItemTitle,
  keep,
  kept,
  KindIcon,
  Options,
  Panel,
  Popup,
  type Problem,
  ProblemNote,
  problemOf,
  reasons,
  refresh,
  request,
  short,
  type Slot,
  split,
  StateChip,
  TlpChip,
  useSession,
  Why,
} from './core'
import { useIntake } from './Intake'
import { dragged, excerpt, possible, Shot, usable } from './Items'
const levels = ['LOW', 'MODERATE', 'HIGH']
type Grade = Pick<T.Claim, 'confidence' | 'reliability' | 'credibility' | 'rationale'> & {
  basis?: T.Basis | null
}
type Source = Pick<Grade, 'reliability' | 'credibility' | 'basis'>
export function GradeForm({
  now,
  cap,
  path,
  done,
  about = path,
  aside,
}: {
  now: Grade
  cap?: Pick<T.Claim, 'cap' | 'cap_reasons' | 'to_raise'>
  path: string
  done: () => void
  about?: string
  aside?: Slot
}) {
  const { label } = useSession(),
    top = cap ? levels.indexOf(cap.cap || '') : 2,
    // The same source gets the same grade, so the last ones are a click away. How sure somebody is, is never filled in.
    [past] = useState(() => kept<Source>('graded ' + about)),
    [source, take] = useState<Source & { n: number }>({ ...now, n: 0 }),
    based = 'basis' in now
  return (
    <Form
      label="Save grade"
      save={async (v) => {
        await request(path, v)
        const { reliability, credibility, basis } = v
        keep('graded ' + about, { reliability, credibility, basis }, 3, (a, b) => JSON.stringify(a) === JSON.stringify(b))
        keep(reasons('Grade', about), v.rationale, 3)
      }}
      disabled={top < 0}
      done={done}
      aside={aside}
    >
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
          {!!cap.to_raise.length && (
            <>
              <strong>What would raise it</strong>
              {cap.to_raise.map((s) => (
                <p key={s}>{s}</p>
              ))}
            </>
          )}
        </div>
      )}
      {!!past.length && (
        <div className="why">
          <div className="row" role="group" aria-label="Sources graded before">
            {past.map((s) => {
              const words = s.reliability! + s.credibility! + (based && s.basis ? ' · ' + label('basis', s.basis) : '')
              return (
                <button key={words} type="button" title={words} onClick={() => take({ ...s, n: source.n + 1 })}>
                  {words}
                </button>
              )
            })}
          </div>
        </div>
      )}
      <div className="grid" key={source.n}>
        <Choice group="reliability" title="Reliability of the source" initial={source.reliability} codes />
        <Choice
          group="credibility"
          title="Credibility of the information"
          initial={source.credibility}
          codes
        />
        {based && (
          <div className="whole">
            <Choice group="basis" title="Basis" initial={source.basis} />
          </div>
        )}
      </div>
      <Why label="Reason" name="rationale" from={reasons('Grade', about)} first={now.rationale} />
    </Form>
  )
}
function Techniques({ now = [] }: { now?: string[] }) {
  return (
    <label>
      ATT&amp;CK techniques
      <input
        name="techniques"
        className="mono"
        defaultValue={now.join(', ')}
        placeholder="T1566.001, T1204"
        pattern="\s*([Tt]\d{4}(\.\d{3})?\s*(,\s*|$))*"
        title="Ids such as T1566, or T1566.001 for a sub-technique, with commas between them"
      />
    </label>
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
              {
                label: v.label,
                value: v.value,
                stance: v.stance || undefined,
                key_judgement: !!v.key,
                techniques: c.section === 'CAPABILITY' ? split(v.techniques) : undefined,
              },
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
          {c.section === 'CAPABILITY' && <Techniques now={c.techniques} />}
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
// Chosen from what the profile holds, several at once. What nobody has judged yet is judged here, each by itself.
function Attach({
  c,
  p,
  items,
  first,
  close,
}: {
  c: T.Claim
  p: T.ProfileRef
  items: T.ItemCard[]
  first?: string
  close: () => void
}) {
  const intake = useIntake(),
    free = items
      .filter((i) => (usable(i) || possible(i)) && !c.items.some((x) => x.id === i.id))
      .sort((x, y) => y.created_at.localeCompare(x.created_at)),
    ready = free.filter(usable),
    [chosen, choose] = useState(() =>
      first ? [first] : free.length === 1 && ready.length ? [ready[0].id] : [],
    ),
    [q, find] = useState(''),
    [errors, fail] = useState<Record<string, Problem>>({}),
    [busy, work] = useState(false),
    words = q.trim().toLowerCase(),
    match = (i: T.ItemCard) =>
      chosen.includes(i.id) || !words || (i.title + ' ' + i.excerpt).toLowerCase().includes(words),
    judged = free.filter((i) => possible(i) && chosen.includes(i.id))
  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    e.stopPropagation()
    const v = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>,
      left: Record<string, Problem> = {}
    work(true)
    for (const id of chosen) {
      const i = free.find((x) => x.id === id)
      if (!i) continue
      try {
        if (possible(i)) {
          const reason = v['reason ' + id]
          await request('/items/' + id + '/state', {
            state: 'LINKED',
            relevance: v['relevance ' + id],
            reason,
          })
          keep(reasons('Link', p.id), reason, 3)
        }
        await request('/claims/' + c.id + '/items/' + id, { role: v.role, note: v.note }, 'PUT')
      } catch (x) {
        left[id] = problemOf(x)
      }
    }
    fail(left)
    choose(Object.keys(left))
    await refresh()
    work(false)
    if (Object.keys(left).length) return
    announce('Attached to ' + short(c.label))
    close()
  }
  const add = () => {
    close()
    intake({ claim: c, profile: p })
  }
  if (!free.length)
    return (
      <>
        <p>
          {items.length
            ? 'Everything on this profile is attached already.'
            : 'Nothing has been added to this profile yet.'}
        </p>
        <button className="primary" onClick={add}>
          Add evidence
        </button>
      </>
    )
  const row = (i: T.ItemCard) => {
    const on = chosen.includes(i.id)
    return (
      <li key={i.id} className={on ? 'on' : ''}>
        <label>
          <input
            type="checkbox"
            checked={on}
            disabled={i.processing === 'PENDING'}
            onChange={() => choose(on ? chosen.filter((x) => x !== i.id) : [...chosen, i.id])}
          />
          <span>
            <strong>
              <ItemTitle title={i.title} />
            </strong>
            <span className="row metadata">
              <KindIcon kind={i.kind} branding={i.branding} />
              <small>{date(i.occurred_at ?? i.created_at)}</small>
              {i.state === 'SEALED' && <StateChip value={i.state} />}
              {i.processing === 'PENDING' && <small>Reading...</small>}
            </span>
            {i.excerpt && <span className={on ? 'pre' : 'one'}>{excerpt(i)}</span>}
          </span>
          {i.has_image && (
            <span className={on ? 'plate' : 'thumb'}>
              <Shot i={i} />
            </span>
          )}
        </label>
        {on && possible(i) && (
          <div className="grid">
            <label>
              <span>
                Is this about <bdi>{short(p.display_name)}</bdi>?
              </span>
              <select name={'relevance ' + i.id} required defaultValue="">
                <option value="">Choose confidence</option>
                <Options group="confidence" />
              </select>
            </label>
            <Why name={'reason ' + i.id} from={reasons('Link', p.id)} />
          </div>
        )}
        <ProblemNote error={errors[i.id]} />
      </li>
    )
  }
  return (
    <form onSubmit={(e) => void save(e)} className="stack">
      <fieldset disabled={busy} className="stack">
        <legend className="hidden">Evidence</legend>
        {free.length > 5 && (
          <input
            type="search"
            aria-label="Search evidence"
            placeholder="Search evidence"
            value={q}
            onChange={(e) => find(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') e.preventDefault()
            }}
          />
        )}
        <div className="attach" role="group" aria-label="Evidence to attach">
          {[ready, free.filter(possible)].map((rows, n) => {
            const shown = rows.filter(match)
            return (
              shown.length > 0 && (
                <div key={n}>
                  {(n > 0 || ready.length < free.length) && (
                    <h3>{n ? 'Possible, not accepted yet' : 'Linked or sealed'}</h3>
                  )}
                  <ul>{shown.map(row)}</ul>
                </div>
              )
            )
          })}
          {!free.some(match) && <Empty clear={() => find('')}>No results</Empty>}
        </div>
        <div className="grid">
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
        </div>
        <div className="row">
          <button className="primary" disabled={!chosen.length} aria-busy={busy}>
            {judged.length ? 'Accept and attach' : 'Attach evidence'}
          </button>
          <button type="button" onClick={add}>
            New file, text or link
          </button>
        </div>
      </fieldset>
    </form>
  )
}
function Support({ c, p, items }: { c: T.Claim; p: T.ProfileRef; items: T.ItemCard[] }) {
  return (
    <Popup roomy title={'Evidence for ' + short(c.label)} label="Add support">
      {(close) => <Attach c={c} p={p} items={items} close={close} />}
    </Popup>
  )
}
// For a reviewer who did not grade it.
function Second({ c, write }: { c: T.Claim; write: boolean }) {
  const { user, reviewer } = useSession()
  return (
    write &&
    reviewer &&
    c.confidence &&
    !c.second_review &&
    c.graded_by?.id !== user.id && (
      <div className="row">
        <Action doIt={() => request('/claims/' + c.id + '/review', {})}>Mark as reviewed</Action>
      </div>
    )
  )
}
// The grade, and everything behind it.
export function ClaimGrade({
  c,
  write = false,
  p,
  items,
  label: words,
  step,
}: {
  c: T.Claim
  write?: boolean
  p?: T.ProfileRef
  items?: T.ItemCard[]
  label?: string
  step?: string
}) {
  const { label } = useSession(),
    root = '/claims/' + c.id,
    // The form below says both beside the choice they limit.
    said = write && c.cap !== 'HIGH'
  return (
    <Popup title={c.label} step={step} label={words ?? <Confidence value={c.confidence} />}>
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
                {c.second_review
                  ? ' · Reviewed by ' + c.second_review.name
                  : ' · Not reviewed by a second person'}
              </small>
              <Second c={c} write={write} />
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
                      <ItemLink i={i} /> <StateChip value={i.state} />{' '}
                      <small>{[i.original_deleted && 'Original deleted', i.note].filter(Boolean).join(' · ')}</small>
                    </span>
                    {write && (
                      <Action doIt={() => request(root + '/items/' + i.id, undefined, 'DELETE')}>
                        Remove
                      </Action>
                    )}
                  </div>
                ))}
                {!rows.length && <p>Nothing supports this yet</p>}
                {role === 'SUPPORTS' && !!c.hidden_items && <p>and {c.hidden_items} items you cannot open</p>}
                {role === 'SUPPORTS' && write && p && items && <Support c={c} p={p} items={items} />}
              </div>
            ) : null
          })}
          {c.contradiction_note && (
            <div>
              <h3>How the contradiction was dealt with</h3>
              <p>{c.contradiction_note}</p>
            </div>
          )}
          {!said && !!c.cap_reasons.length && (
            <div>
              <h3>What is holding it here</h3>
              {c.cap_reasons.map((s) => (
                <p key={s}>{s}</p>
              ))}
            </div>
          )}
          {!said && !!c.to_raise.length && (
            <div>
              <h3>What would raise it</h3>
              {c.to_raise.map((s) => (
                <p key={s}>{s}</p>
              ))}
            </div>
          )}
          {write && (
            <GradeForm
              path={root + '/grade'}
              now={c}
              cap={c}
              done={close}
              about={p?.id}
              aside={
                <>
                  <Edit c={c} />
                  <Confirm
                    label="Withdraw"
                    title={'Withdraw ' + c.label}
                    reason="Why?"
                    look="danger"
                    doIt={(reason) => request(root + '/withdraw', { reason })}
                  >
                    The claim leaves the profile for good, and a report that used it is marked superseded. The
                    history keeps it.
                  </Confirm>
                </>
              }
            />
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
  first = false,
}: {
  c: T.Claim
  a: T.ProfileRef
  items?: T.ItemCard[]
  write?: boolean
  first?: boolean
}) {
  const { label } = useSession(),
    root = '/claims/' + c.id,
    intake = useIntake(),
    [over, hover] = useState(false),
    [card, take] = useState<string>(),
    supported = c.items.some((i) => i.role === 'SUPPORTS' && ['LINKED', 'SEALED'].includes(i.state))
  function drop(e: DragEvent) {
    e.preventDefault()
    hover(false)
    const files = [...e.dataTransfer.files],
      text = e.dataTransfer.getData('text'),
      id = e.dataTransfer.getData(dragged)
    if (items.some((i) => i.id === id)) take(id)
    else if (files.length || text) intake({ files, text: files.length ? '' : text, claim: c, profile: a })
  }
  return (
    // Evidence that is dropped here is asked about, accepted and attached in one go.
    <article
      className={over ? 'claim drag' : 'claim'}
      data-takes={write || undefined}
      onDragOver={
        write
          ? (e) => {
              e.preventDefault()
              e.dataTransfer.dropEffect = 'copy'
              hover(true)
            }
          : undefined
      }
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) hover(false)
      }}
      onDrop={write ? drop : undefined}
    >
      <div className="between">
        <strong>{c.label}</strong>
        <ClaimGrade c={c} write={write} p={a} items={items} step={first ? 'claims_graded' : undefined} />
      </div>
      <p className="pre">{c.value}</p>
      {(['SUPPORTS', 'CONTRADICTS'] as const).map((role) => {
        const rows = c.items.filter((i) => i.role === role)
        return (
          rows.length > 0 && (
            <div className="rests" key={role}>
              {role === 'SUPPORTS' ? 'Rests on' : 'Contradicted by'}{' '}
              {rows.slice(0, 3).map((i) => (
                <span key={i.id}>
                  <ItemLink i={i} /> <StateChip value={i.state} />
                </span>
              ))}
              {rows.length > 3 && <span>and {rows.length - 3} more</span>}
            </div>
          )
        )
      })}
      {card && (
        <Dialog roomy title={'Evidence for ' + short(c.label)} close={() => take(undefined)}>
          <Attach c={c} p={a} items={items} first={card} close={() => take(undefined)} />
        </Dialog>
      )}
      <div className="row">
        {c.techniques.map((t) => (
          <code key={t} title="MITRE ATT&CK technique">
            {t}
          </code>
        ))}
        {a.classification !== c.classification && <TlpChip value={c.classification} />}
        {c.stance && <span className="chip">{label('stance', c.stance)}</span>}
        {!supported && !c.hidden_items && <Flag>Nothing supports this yet</Flag>}
        {c.has_open_contradiction && <Flag tone="bad">Contradicted</Flag>}
        {c.stale && <Flag tone="warn">Stale</Flag>}
        {c.may_raise && <Flag>Could be raised</Flag>}
        {!!c.hidden_items && (
          <small>
            {c.items.length} visible and {c.hidden_items} items you cannot open
          </small>
        )}
        {write && (
          <>
            <Support c={c} p={a} items={items} />
            {supported && !c.confidence && <ClaimGrade c={c} write p={a} items={items} label="Grade" />}
            {c.section === 'IDENTITY' && <Second c={c} write />}
            {c.stale && <Action doIt={() => request(root + '/current', {})}>Mark current</Action>}
            {c.has_open_contradiction && (
              <Popup title="Contradiction" label="Address contradiction" step="contradictions">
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
            <Edit c={c} />
          </>
        )}
      </div>
    </article>
  )
}
function AddClaim({
  p,
  items,
  start,
  done,
}: {
  p: T.ProfileCard
  items: T.ItemCard[]
  start: boolean
  done: () => void
}) {
  const { user, meta } = useSession(),
    [section, set] = useState('OVERVIEW'),
    first = useRef<HTMLInputElement>(null),
    accepted = items.filter(usable).sort((x, y) => y.created_at.localeCompare(x.created_at))
  return (
    <Form
      label="Add claim"
      // Evidence comes before claims, so while nothing is accepted the one solid button on the page is Add evidence.
      secondary={!accepted.length}
      // The next claim is typed straight on, once the form is no longer saving.
      done={done}
      settled={() => first.current?.focus()}
      save={({ rests_on, ...v }) =>
        request('/profiles/' + p.id + '/claims', {
          ...v,
          key_judgement: !!v.key_judgement,
          techniques: split(v.techniques ?? ''),
          ...(rests_on && { item_ids: [rests_on] }),
        })
      }
    >
      <div className="grid">
        <label>
          Label
          <input
            ref={first}
            required
            name="label"
            maxLength={120}
            placeholder="Role"
            data-step="first_claim"
            autoFocus={start}
          />
        </label>
        <label>
          Value
          <input required name="value" placeholder="Sells panel access" />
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
        {section === 'CAPABILITY' && <Techniques />}
        {section === 'IDEOLOGY' && (
          <Choice group="stance" title="Stance" values={['STATED', 'INFERRED']} initial="STATED" />
        )}
        {!!accepted.length && (
          <label className="reston">
            Rests on
            <select name="rests_on">
              <option value="">Nothing yet</option>
              {accepted.map((i) => (
                <option key={i.id} value={i.id}>
                  {short(i.title)}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          <input type="checkbox" name="key_judgement" />
          Key judgement
        </label>
      </div>
    </Form>
  )
}
export function Claims({ a }: { a: T.ProfilePage }) {
  const p = a.profile,
    { label, meta } = useSession(),
    [adding, add] = useState(false),
    groups = Map.groupBy(a.claims, (c) => (c.key_judgement ? 'key' : c.section)) as Map<string, T.Claim[]>,
    order = ['key', ...Object.keys(meta.labels.section)],
    ungraded = order.flatMap((k) => groups.get(k) ?? []).find((c) => !c.confidence)
  return (
    <>
      {p.can_write ? (
        a.claims.length && !adding ? (
          <button onClick={() => add(true)}>Add claim</button>
        ) : (
          <Panel
            title="Add claim"
            action={a.claims.length > 0 && <button onClick={() => add(false)}>Cancel</button>}
          >
            <div className="pad">
              <AddClaim p={p} items={a.items} start={adding} done={() => add(true)} />
            </div>
          </Panel>
        )
      ) : (
        !a.claims.length && <Empty>No claims yet</Empty>
      )}
      {order.map(
        (k) =>
          groups.has(k) && (
            <Panel key={k} title={k === 'key' ? 'Key judgements' : label('section', k)}>
              {groups.get(k)!.map((c) => (
                <ClaimRow
                  key={c.id}
                  c={c}
                  a={p}
                  items={a.items}
                  write={p.can_write}
                  first={c === ungraded}
                />
              ))}
            </Panel>
          ),
      )}
    </>
  )
}
