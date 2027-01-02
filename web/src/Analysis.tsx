import { useState } from 'react'
import { useNavigate } from 'react-router'
import type * as T from '../contract/types'
import {
  Action,
  Choice,
  Confirm,
  Data,
  date,
  Empty,
  failure,
  filled,
  Form,
  Heading,
  Identifier,
  ItemLink,
  num,
  Options,
  Panel,
  Popup,
  ProfileLink,
  ProfileSelect,
  request,
  StateChip,
  Suggested,
  TlpChip,
  urlFor,
  useAction,
  useParamsState,
  useSession,
} from './core'
import { ClaimGrade, ClaimRow } from './Claims'
import { Shot, usable } from './Items'
type Props = { a: T.ProfilePage }
const locked = (
  <div className="warning">
    <strong>Locked</strong>
    <p>You are not cleared for this section. Ask an administrator for access.</p>
  </div>
)
function Result({ c, write = false }: { c: T.StyleComparison; write?: boolean }) {
  const { label } = useSession(),
    m = c.calibration,
    band = c.band,
    answered = !['INSUFFICIENT_TEXT', 'NO_BACKGROUND'].includes(band)
  return (
    <div className="stack">
      <div className="between">
        <ProfileLink p={c.other} />
        <small>{date(c.created_at)}</small>
      </div>
      <div>
        <strong>{label('band', band)}</strong>
        {c.provisional && ' · Provisional'}
        {answered && (
          <p>
            {!m || m.synthetic
              ? 'Not measured on real accounts yet.'
              : band === 'CONSISTENT' || band === 'STRONGLY_CONSISTENT'
                ? 'When two different people were compared, this band came up ' +
                  Math.round(m.false_match[band] * m.different_pairs) +
                  ' times in ' +
                  m.different_pairs +
                  '.'
                : 'How often this band is wrong was not measured.'}
          </p>
        )}
        <small className="block">
          {c.language}, {num(c.words)} and {num(c.other_words)} words,{' '}
          {c.background} other writers
        </small>
      </div>
      {!!c.reasons.length && (
        <table className="habits">
          <thead>
            <tr>
              <th scope="col">Habit</th>
              <th scope="col">This profile</th>
              <th scope="col">The other</th>
              <th scope="col">Typical</th>
            </tr>
          </thead>
          <tbody>
            {c.reasons.map((r) => (
              <tr key={r.label}>
                <td data-label="Habit">{r.label}</td>
                <td data-label="This profile">{r.this_profile}</td>
                <td data-label="The other">{r.other_profile}</td>
                <td data-label="Typical">{r.typical}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {c.saved_item_id ? (
        <small>Saved as evidence</small>
      ) : (
        write &&
        answered && (
          <div>
            <Action doIt={() => request('/style/comparisons/' + c.id + '/save', {})}>
              Save as evidence
            </Action>
          </div>
        )
      )}
    </div>
  )
}
export function Writing({ a }: Props) {
  const { meta, label } = useSession(),
    root = '/profiles/' + a.profile.id + '/style'
  return (
    <Data<T.StyleReport> path={root}>
      {(s) => (
        <div className="stack">
          <Panel
            title="Typing signature"
            action={
              a.profile.can_write && (
                <Action step="typing_signature" doIt={() => request(root + '/fingerprint', {})}>
                  Run signature
                </Action>
              )
            }
          >
            <div className="pad stack">
              <div>
                <strong>
                  {num(s.sources.words)} words,{' '}
                  {num(meta.policy.minimum_words)} needed
                </strong>
                <p>
                  {s.sources.items} items written by this actor
                  {s.sources.words < meta.policy.minimum_words &&
                    '. ' + label('band', 'INSUFFICIENT_TEXT') + '.'}
                </p>
              </div>
              {!s.fingerprints.length && <Empty>Not run yet</Empty>}
              {s.fingerprints.map((f) => (
                <div key={f.id}>
                  <h3>
                    {f.language}, {num(f.words)} words in {f.messages} messages
                    {f.sufficiency === 'PROVISIONAL' && ' · Provisional'}
                  </h3>
                  <ul>
                    {f.habits.map((h) => (
                      <li key={h.label}>
                        {h.label}: {h.value} {h.example && <code>{h.example}</code>}
                      </li>
                    ))}
                  </ul>
                  <h3>Active hours (UTC), {f.rhythm.timed} dated messages</h3>
                  {f.rhythm.quiet_hours && <p>Quiet {f.rhythm.quiet_hours}</p>}
                  <svg viewBox="0 0 480 90" className="hours" role="img" aria-label="Messages in each hour">
                    {f.rhythm.hours_utc.map((x, i) => {
                      const h = (x / Math.max(1, ...f.rhythm.hours_utc)) * 70
                      return (
                        <rect key={i} x={20 * i} y={75 - h} width="16" height={h} fill="var(--ink-2)">
                          <title>
                            {i}:00 · {x}
                          </title>
                        </rect>
                      )
                    })}
                  </svg>
                  <div className="between">
                    <small>00:00</small>
                    <small>12:00</small>
                    <small>23:00</small>
                  </div>
                </div>
              ))}
            </div>
          </Panel>
          <Panel
            title="Comparisons"
            action={
              a.profile.can_write && (
                <Popup title="Compare writing" label="Compare">
                  {(close) => (
                    <Form
                      label="Run typing comparison"
                      save={(v) => request(root + '/compare', v)}
                      done={close}
                    >
                      <label>
                        Profile
                        <ProfileSelect
                          label="Profile"
                          name="other_id"
                          required
                          exclude={a.profile.id}
                          empty="Choose profile"
                        />
                      </label>
                    </Form>
                  )}
                </Popup>
              )
            }
          >
            {s.comparisons.length ? (
              s.comparisons.map((c) => (
                <div className="pad" key={c.id}>
                  <Result c={c} write={a.profile.can_write} />
                </div>
              ))
            ) : (
              <Empty>No comparisons yet</Empty>
            )}
          </Panel>
        </div>
      )}
    </Data>
  )
}
function SharedBranding({ c }: { c: T.Compare }) {
  const { label } = useSession()
  const shot = (i: T.ItemCard, whose: T.ProfileRef) => (
    <figure>
      <span className="plate">
        <Shot i={i} alt={i.title} />
      </span>
      <figcaption>
        <ItemLink i={i} />
        <small>
          {[i.branding && label('branding', i.branding), date(i.occurred_at ?? i.captured_at)]
            .filter(Boolean)
            .join(' · ')}{' '}
          · <bdi>{whose.display_name}</bdi>
        </small>
      </figcaption>
    </figure>
  )
  return (
    <Panel title="Shared branding">
      <div className="pad stack">
        {c.shared_branding.map((x) => (
          <div className="pair" key={x.a.id + x.b.id}>
            {shot(x.a, c.a)}
            <div>
              <strong>{x.same_file ? 'Same file' : 'Look alike'}</strong>
              <Suggested />
            </div>
            {shot(x.b, c.b)}
          </div>
        ))}
      </div>
    </Panel>
  )
}
function Comparison({ c, a, b }: { c: T.Compare; a: T.ProfilePage; b: T.ProfilePage }) {
  const nav = useNavigate(),
    [result, set] = useState(c.style),
    p = a.profile,
    q = b.profile
  const side = (x: T.ProfilePage) => (
    <section className="panel pad stack">
      <ProfileLink p={x.profile} />
      <TlpChip value={x.profile.classification} />
      <h3>Aliases</h3>
      <code>{x.profile.aliases.join(', ') || 'None'}</code>
      <h3>Identifiers</h3>
      {x.accounts.map((i) => (
        <Identifier a={i} key={i.id} />
      ))}
      <h3>Groups</h3>
      {x.profile.groups.map((g) => g.name).join(', ') || 'None'}
      <h3>Sources</h3>
      {x.items.filter(usable).map((i) => (
        <ItemLink key={i.id} i={i} />
      ))}
      {!x.items.some(usable) && 'None'}
    </section>
  )
  return (
    <>
      <Heading
        actions={
          <>
            {p.can_write && (
              <Action
                doIt={async () =>
                  set(
                    await request<T.StyleComparison>('/profiles/' + p.id + '/style/compare', {
                      other_id: q.id,
                    }),
                  )
                }
              >
                Run typing comparison
              </Action>
            )}
            {p.can_manage && q.can_manage && (
              <Popup label="Merge" title="Merge profiles">
                {(close) => (
                  <Form
                    label="Merge"
                    done={close}
                    save={async (v) => {
                      const keep = v.keep === p.id ? p : q
                      await request('/profiles/' + keep.id + '/merge', {
                        loser_id: keep === p ? q.id : p.id,
                        reason: v.reason,
                      })
                      nav(urlFor(keep))
                    }}
                  >
                    <label>
                      Which profile stays?
                      <select name="keep">
                        {[p, q].map((o) => (
                          <option key={o.id} value={o.id}>
                            {o.display_name}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Why?
                      <input name="reason" required />
                    </label>
                    <div className="warning">
                      Everything on the other profile moves to this one, and its page then points here. A
                      merge can be undone.
                    </div>
                  </Form>
                )}
              </Popup>
            )}
          </>
        }
      >
        Compare
      </Heading>
      {c.previous_merge && (
        <p className="warning before">
          {c.previous_merge.reversed ? 'Merged before, and undone' : 'Merged'}: {c.previous_merge.reason} (
          {c.previous_merge.by.name}, {date(c.previous_merge.at)})
        </p>
      )}
      {!!c.shared_branding.length && <SharedBranding c={c} />}
      <div className="compare">
        {side(a)}
        <Panel title="Shared">
          <div className="stack pad">
            <h3>Identifiers</h3>
            {c.shared_accounts.length
              ? c.shared_accounts.map((i) => <Identifier a={i} key={i.id} />)
              : 'None'}
            <h3>Aliases</h3>
            <code>{c.shared_aliases.join(', ') || 'None'}</code>
            {!!c.similar_aliases.length && (
              <p>
                Alike: <code>{c.similar_aliases.map((x) => x.a + ' / ' + x.b).join(', ')}</code>
              </p>
            )}
            <h3>Sources</h3>
            {c.shared_sources.length
              ? c.shared_sources.map((x) => <ItemLink key={x.a.id} i={x.a} />)
              : 'None'}
            <h3>Branding</h3>
            {c.shared_branding.length
              ? c.shared_branding.length + (c.shared_branding.length === 1 ? ' pair' : ' pairs')
              : 'None'}
            <h3>Groups</h3>
            {c.shared_groups.map((g) => g.name).join(', ') || 'None'}
            <h3>Typing signature</h3>
            {result ? <Result c={result} write={p.can_write} /> : 'No comparison'}
          </div>
        </Panel>
        {side(b)}
      </div>
    </>
  )
}
export function ComparePage() {
  const { params, change } = useParamsState()
  // One profile against itself is no comparison, so the second is asked for again.
  if (!params.a || !params.b || params.a === params.b)
    return (
      <>
        <Heading>Compare</Heading>
        <section className="panel pad grid">
          {['a', 'b'].map((k) => (
            <label key={k}>
              {k === 'a' ? 'First profile' : 'Second profile'}
              <ProfileSelect
                key={params[k]}
                label={k === 'a' ? 'First profile' : 'Second profile'}
                initial={params[k] ? { id: params[k], name: 'Chosen' } : null}
                exclude={params[k === 'a' ? 'b' : 'a']}
                on={(id) => change({ [k]: id })}
              />
            </label>
          ))}
        </section>
      </>
    )
  return (
    <Data<T.Compare> path={'/compare?' + new URLSearchParams({ a: params.a, b: params.b })}>
      {(c) => (
        <Data<T.ProfilePage> path={'/profiles/' + c.a.id}>
          {(a) => (
            <Data<T.ProfilePage> path={'/profiles/' + c.b.id}>
              {(b) => <Comparison a={a} b={b} c={c} />}
            </Data>
          )}
        </Data>
      )}
    </Data>
  )
}
export function Behaviour({ a }: Props) {
  const { meta } = useSession(),
    items = a.items.filter(usable),
    [count, more] = useState(3)
  if (!a.behaviour) return locked
  return (
    <div className="stack">
      {/* What adds to the tab stands first in a row on its left, as on Accounts, Groups and Money. */}
      <div className="row">
        {a.profile.can_write && (
          <Popup title="Add indicator" label="Add indicator" step="behaviour">
            {(close) =>
              items.length ? (
                <Form
                  label="Add indicator"
                  done={close}
                  save={(v) =>
                    request('/profiles/' + a.profile.id + '/indicators', {
                      dimension: v.dimension,
                      mode: v.mode,
                      statement: v.statement,
                      counter_evidence: v.counter,
                      excerpts: Array.from({ length: count }, (_, i) => i + 1).map((n) => ({
                        item_id: v['item' + n],
                        quote: v['quote' + n],
                        said_at: v['date' + n] + 'T12:00:00Z',
                      })),
                    })
                  }
                >
                  <label>
                    Dimension
                    <select name="dimension" required>
                      <option value="">Choose</option>
                      {meta.behaviour_dimensions.map((d) => (
                        <option key={d.key} value={d.key}>
                          {d.label}: {d.examples}
                        </option>
                      ))}
                    </select>
                  </label>
                  <Choice
                    group="stance"
                    name="mode"
                    title="How is it known?"
                    values={['OBSERVED', 'INFERRED']}
                  />
                  <label>
                    Statement
                    <input name="statement" required minLength={5} />
                  </label>
                  {Array.from({ length: count }, (_, i) => i + 1).map((n) => (
                    <div className="stack" key={n}>
                      <label>
                        Excerpt {n}, word for word
                        <textarea name={'quote' + n} required />
                      </label>
                      <div className="grid">
                        <label>
                          Source
                          <select name={'item' + n} required>
                            {items.length > 1 && <option value="">Choose</option>}
                            {items.map((i) => (
                              <option key={i.id} value={i.id}>
                                {i.title}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label>
                          Date
                          <input type="date" name={'date' + n} required />
                        </label>
                      </div>
                    </div>
                  ))}
                  <button type="button" onClick={() => more(count + 1)}>
                    Add excerpt
                  </button>
                  <label>
                    Evidence against
                    <textarea name="counter" required minLength={3} />
                  </label>
                </Form>
              ) : (
                <p>Link or seal evidence first.</p>
              )
            }
          </Popup>
        )}
        <small>Observations, not a diagnosis</small>
      </div>
      {a.behaviour.length ? (
        a.behaviour.map((x) => (
          <Panel
            key={x.id}
            title={meta.behaviour_dimensions.find((d) => d.key === x.dimension)?.label || x.dimension}
            action={
              <div className="row">
                <StateChip group="stance" value={x.mode} />
                <ClaimGrade c={x.claim} write={a.profile.can_write} />
                {a.profile.can_write && (
                  <Confirm
                    label="Remove"
                    title="Remove indicator"
                    doIt={() => request('/indicators/' + x.id, undefined, 'DELETE')}
                  >
                    The indicator leaves the profile and its claim is withdrawn. The history keeps both.
                  </Confirm>
                )}
              </div>
            }
          >
            <div className="pad stack">
              <strong>{x.statement}</strong>
              <div className="grid">
                <div className="stack">
                  <h3>Evidence for</h3>
                  {x.excerpts.map((e, i) => (
                    <blockquote key={i}>
                      “{e.quote}” <small>{date(e.said_at)}</small>{' '}
                      <ItemLink i={{ id: e.item_id, title: e.item_title }} />
                    </blockquote>
                  ))}
                </div>
                <div className="stack">
                  <h3>Evidence against</h3>
                  {x.counter_evidence}
                </div>
              </div>
            </div>
          </Panel>
        ))
      ) : (
        <Empty>No observations yet</Empty>
      )}
    </div>
  )
}
export function Ideology({ a }: Props) {
  const { meta, label } = useSession(),
    [stance, set] = useState('STATED')
  if (!a.ideology) return locked
  // A motivation has a claim of its own, shown with it above.
  const motives = new Set(a.ideology.motivations.map((m) => m.claim.id)),
    beliefs = a.claims.filter((c) => c.section === 'IDEOLOGY' && !motives.has(c.id))
  return (
    <div className="stack">
      <Panel
        title="Motivations"
        action={
          a.profile.can_write && (
            <Popup label="Add motivation" title="Add motivation" step="ideology">
              {(close) => (
                <Form
                  label="Add motivation"
                  done={close}
                  save={(v, f) => {
                    const item_ids = f.getAll('item').map(String).filter(Boolean)
                    if (v.stance === 'STATED' && !item_ids.length)
                      throw failure('Choose the item the words are in.')
                    return request('/profiles/' + a.profile.id + '/motivations', {
                      ...filled({ value: v.value, rank: v.rank, stance: v.stance, quote: v.quote }),
                      item_ids,
                    })
                  }}
                >
                  <label>
                    Motivation
                    <select name="value" required>
                      <option value="">Choose</option>
                      {meta.motivations.map((m) => (
                        <option key={m.key} value={m.key}>
                          {m.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <Choice title="Rank" group="rank" />
                  <label>
                    Stance
                    <select name="stance" value={stance} onChange={(e) => set(e.target.value)}>
                      <Options group="stance" values={['STATED', 'INFERRED']} />
                    </select>
                  </label>
                  {stance === 'STATED' && (
                    <label>
                      Their words, exactly
                      <textarea required name="quote" />
                    </label>
                  )}
                  <label>
                    Evidence
                    <select name="item" required={stance === 'STATED'}>
                      <option value="">Choose evidence</option>
                      {a.items.filter(usable).map((i) => (
                        <option key={i.id} value={i.id}>
                          {i.title}
                        </option>
                      ))}
                    </select>
                  </label>
                </Form>
              )}
            </Popup>
          )
        }
      >
        {a.ideology.motivations.length ? (
          a.ideology.motivations.map((m) => (
            <div className="line" key={m.id}>
              <strong>{m.label}</strong>
              {m.claim.value !== m.label && <p className="full">{m.claim.value}</p>}
              <small>{label('rank', m.rank)}</small>
              {m.claim.stance && <StateChip group="stance" value={m.claim.stance} />}
              <span className="row end">
                <ClaimGrade c={m.claim} write={a.profile.can_write} />
                {a.profile.can_write && (
                  <Confirm
                    label="Remove"
                    title="Remove motivation"
                    doIt={() => request('/motivations/' + m.id, undefined, 'DELETE')}
                  >
                    The motivation leaves the profile and its claim is withdrawn. The history keeps both.
                  </Confirm>
                )}
              </span>
            </div>
          ))
        ) : (
          <Empty>No motivations yet</Empty>
        )}
      </Panel>
      {['STATED', 'INFERRED', 'OBSERVED', ''].map((s) => {
        const rows = beliefs.filter((c) => (c.stance ?? '') === s)
        return (
          (rows.length > 0 || s === 'STATED' || s === 'INFERRED') && (
            <Panel key={s} title={s ? label('stance', s) : 'Neither stated nor inferred yet'}>
              {rows.length ? (
                rows.map((c) => (
                  <ClaimRow
                    key={c.id}
                    // A stated belief is the actor's own words.
                    c={s === 'STATED' && !c.value.includes('“') ? { ...c, value: '“' + c.value + '”' } : c}
                    a={a.profile}
                    items={a.items}
                    write={a.profile.can_write}
                  />
                ))
              ) : (
                <Empty>No claims</Empty>
              )}
            </Panel>
          )
        )
      })}
    </div>
  )
}
function Cell({ h, i, write }: { h: T.Hypothesis; i: T.ItemCard; write: boolean }) {
  const { label } = useSession(),
    v = h.stances[i.id],
    a = useAction()
  const sign = v ? { CONSISTENT: '✓', INCONSISTENT: '×', NOT_APPLICABLE: '−' }[v] : '?'
  return (
    <>
      <div className={'judgement ' + (v || 'unjudged')}>
        <span aria-hidden="true">{sign}</span>
        {write ? (
          <select
            disabled={a.busy}
            aria-label={h.statement + ' · ' + i.title}
            value={v || ''}
            onChange={(e) =>
              a.run(() =>
                request(
                  '/hypotheses/' + h.id + '/items/' + i.id,
                  { stance: e.target.value || null },
                  'PUT',
                ),
              )
            }
          >
            <option value="">Not judged</option>
            <Options group="judgement" />
          </select>
        ) : v ? (
          label('judgement', v)
        ) : (
          'Not judged'
        )}
      </div>
      {a.note}
    </>
  )
}
function EditHypothesis({ h }: { h: T.Hypothesis }) {
  const [status, set] = useState<string>(h.status),
    path = '/hypotheses/' + h.id
  return (
    <div className="row">
      <Popup label="Edit" title="Edit hypothesis">
        {(close) => (
          <Form label="Save hypothesis" done={close} save={(v) => request(path, v, 'PATCH')}>
            <label>
              Statement
              <textarea name="statement" required minLength={5} defaultValue={h.statement} />
            </label>
            <label>
              Status
              <select name="status" value={status} onChange={(e) => set(e.target.value)}>
                <Options group="hypothesis_status" />
              </select>
            </label>
            <label>
              Reason
              <textarea name="reason" required={status === 'REJECTED'} defaultValue={h.reason} />
              {status === 'REJECTED' && <small>Printed in the attribution report.</small>}
            </label>
          </Form>
        )}
      </Popup>
      <Confirm label="Remove" title="Remove hypothesis" doIt={() => request(path, undefined, 'DELETE')}>
        The hypothesis and its judgements leave the matrix. To keep it on record as tested, reject it with a
        reason instead.
      </Confirm>
    </div>
  )
}
export function Attribution({ a }: Props) {
  const { label } = useSession()
  const p = a.profile,
    hs = [...a.attribution.hypotheses].sort((x, y) => x.inconsistent - y.inconsistent),
    identity = a.claims.filter((c) => c.section === 'IDENTITY')
  return (
    <div className="stack">
      <Panel
        title="Hypotheses"
        action={
          p.can_write && (
            <Popup label="Add hypothesis" title="Add hypothesis" step="hypotheses">
              {(close) => (
                <Form
                  label="Add hypothesis"
                  done={close}
                  save={(v) =>
                    request('/profiles/' + p.id + '/hypotheses', {
                      statement: v.statement,
                      names_person: !!v.named,
                    })
                  }
                >
                  <label>
                    Statement
                    <textarea name="statement" required minLength={5} />
                  </label>
                  {!a.attribution.identity_locked && (
                    <label>
                      <input name="named" type="checkbox" />
                      Names a person
                    </label>
                  )}
                </Form>
              )}
            </Popup>
          )
        }
      >
        {hs.length ? (
          <div
            className="scroll"
            onFocus={(event) => {
              const cell = event.target.closest('td, th')
              if (cell && cell !== cell.parentElement?.firstElementChild)
                cell.scrollIntoView({ block: 'nearest', inline: 'nearest' })
            }}
          >
            <table className="matrix">
              <thead>
                <tr>
                  <th scope="col">Evidence</th>
                  {hs.map((h) => (
                    <th key={h.id} scope="col">
                      <strong>{h.statement}</strong>
                      <p>
                        {h.inconsistent} inconsistent, {h.unanswered} not judged
                      </p>
                      <p>
                        {label('hypothesis_status', h.status)}
                        {h.names_person && ' · Names a person'}
                      </p>
                      {h.reason && <p>{h.reason}</p>}
                      {p.can_write && <EditHypothesis h={h} />}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {a.items.filter(usable).map((i) => (
                  <tr key={i.id}>
                    <th scope="row">
                      <ItemLink i={i} />
                    </th>
                    {hs.map((h) => (
                      <td key={h.id}>
                        <Cell h={h} i={i} write={p.can_write} />
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty>No hypotheses yet</Empty>
        )}
      </Panel>
      <Panel title="Identity">
        {a.attribution.identity_locked ? (
          locked
        ) : identity.length ? (
          identity.map((c) => <ClaimRow key={c.id} c={c} a={p} items={a.items} write={p.can_write} />)
        ) : (
          <Empty>No identity claims</Empty>
        )}
      </Panel>
    </div>
  )
}
