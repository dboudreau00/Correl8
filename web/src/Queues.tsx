import { useContext, useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import type * as T from '../contract/types'
import {
  Choice,
  Confidence,
  Confirm,
  Data,
  date,
  Dialog,
  Empty,
  failure,
  filled,
  Form,
  Heading,
  month,
  Options,
  Paged,
  Panel,
  Popup,
  ProfileLink,
  ProfileSelect,
  refresh,
  request,
  SearchBox,
  StateChip,
  Tabs,
  TlpChip,
  ItemTitle,
  kept,
  short,
  urlFor,
  useData,
  useParamsState,
  useSession,
} from './core'
import { useIntake } from './Intake'
import {
  allowed,
  BrandFilter,
  Decide,
  type Decision,
  ItemRow,
  judgingKeys,
  Line,
  possible,
  typing,
  uncounted,
} from './Items'
import { ExpiringSoon, fromOffset, toOffset, Trash } from './Kept'
import { GradeForm } from './Claims'
import { JudgeMany } from './Judge'
type Row = T.ItemCard & { profile: T.ProfileRef }
function Queue({ rows: all, judge, due }: { rows: Row[]; judge: boolean; due: boolean }) {
  const { write } = useSession(),
    { params, change } = useParamsState(),
    { set: line } = useContext(Line),
    // Judged a moment ago means gone from here, before the list has been asked for again.
    rows = useMemo(() => (judge || due ? all.filter(possible) : all), [all, judge, due]),
    // Held by id, so that a change somebody else makes does not move the choice to another item.
    [chosen, pick] = useState({ id: '', at: 0 }),
    [action, set] = useState<{ i: Row; what: Decision }>(),
    [ids, select] = useState<string[]>([]),
    [many, several] = useState<'Link' | 'Rule out'>(),
    picks = write && (judge || due)
  const found = rows.findIndex((r) => r.id === chosen.id),
    pos = found >= 0 ? found : Math.min(chosen.at, rows.length - 1),
    i = rows[pos],
    opened = params.item ? rows.findIndex((r) => r.id === params.item) : -1
  if (opened >= 0 && params.item !== chosen.id) pick({ id: params.item, at: opened })
  else if (found >= 0 && found !== chosen.at) pick({ id: chosen.id, at: found })
  useEffect(() => {
    line(judge ? rows.map((r) => r.id) : [])
    return () => line([])
  }, [judge, rows, line])
  const selected = rows.filter((i) => ids.includes(i.id)),
    tick = (id: string, on: boolean) => select(on ? [...ids, id] : ids.filter((x) => x !== id))
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (!judge || !i || typing(e) || document.querySelector('dialog[open]')) return
      const k = e.key.toLowerCase()
      if (['j', 'k'].includes(k)) {
        const next = Math.max(0, Math.min(rows.length - 1, pos + (k === 'j' ? 1 : -1)))
        pick({ id: rows[next].id, at: next })
        document.getElementById('row' + next)?.scrollIntoView({ block: 'center' })
      }
      const control = (e.target as Element).closest('a,button,input,summary')
      if (k === 'o' || (k === 'enter' && !control)) {
        e.preventDefault()
        change({ item: i.id })
      }
      if (write && k === 'x') tick(i.id, !ids.includes(i.id))
      const what = write ? judgingKeys[k] : undefined
      if (!what) return
      // Otherwise the letter would also land in the field the dialog opens on.
      e.preventDefault()
      // What is ticked is judged together. Sealing is always one at a time.
      if (selected.length && what !== 'Seal' && what !== 'Back to possible') several(what)
      else if (allowed(i, what)) set({ i, what })
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  })
  const filtered = ['q', 'state', 'kind', 'branding', 'profile_id', 'mine', 'added'].some((k) => params[k]),
    // Everything about one profile is judged: the work goes on there.
    came = judge && !due && !params.kind && !params.mine ? kept<T.ProfileRef>('opened') : [],
    back = came.find((p) => p.id === params.profile_id)
  return (
    <div className="stack">
      {judge && !!rows.length && (
        <p className="keys">
          <kbd>J</kbd> <kbd>K</kbd> move, <kbd>Enter</kbd> open
          {write && (
            <>
              , <kbd>X</kbd> tick, <kbd>L</kbd> link, <kbd>S</kbd> seal, <kbd>R</kbd> rule out
            </>
          )}
        </p>
      )}
      {picks && !!rows.length && (
        <div className={'row picking' + (selected.length ? ' on' : '')}>
          <label>
            <input
              type="checkbox"
              checked={selected.length === rows.length}
              onChange={(e) => select(e.target.checked ? rows.map((r) => r.id) : [])}
            />
            Select all
          </label>
          {judge && !!selected.length && (
            <>
              <button className="primary" onClick={() => several('Link')}>
                Link {selected.length}...
              </button>
              <button onClick={() => several('Rule out')}>Rule out {selected.length}...</button>
            </>
          )}
          {due && !!selected.length && (
            <Popup label={'Delete ' + selected.length + '...'} title="Delete possibles">
              {(close) => (
                <>
                  <ul className="terms" tabIndex={0}>
                    {selected.map((r) => (
                      <li key={r.id}>
                        <ItemTitle title={r.title} /> · <code>{r.profile.display_name}</code> ·{' '}
                        {date(r.retention_until)}
                      </li>
                    ))}
                  </ul>
                  <Form
                    label={'Delete ' + selected.length}
                    done={() => {
                      select([])
                      close()
                    }}
                    save={async (v) => {
                      const { refused } = await request<{ refused: { id: string; why: string }[] }>(
                        '/items/trash',
                        { ids: selected.map((i) => i.id), reason: v.reason },
                      )
                      if (!refused.length) return
                      const names = new Map(rows.map((r) => [r.id, r.title]))
                      select(refused.map((x) => x.id))
                      void refresh()
                      throw {
                        ...failure(refused.length + ' of ' + selected.length + ' were not deleted'),
                        reasons: refused.map((x) => names.get(x.id) + ': ' + x.why),
                      }
                    }}
                  >
                    <div className="warning">
                      They go to the trash and out of sight. They can be restored from there until they are purged.
                    </div>
                    <label>
                      Why?
                      <input required name="reason" pattern=".*\S.*" />
                    </label>
                  </Form>
                </>
              )}
            </Popup>
          )}
        </div>
      )}
      {rows.map((r, n) => (
        <div
          key={r.id}
          className={'panel queue ' + (judge && pos === n ? 'selected' : '')}
          aria-current={judge && pos === n ? 'true' : undefined}
          id={'row' + n}
          onFocus={() => pick({ id: r.id, at: n })}
          onClick={() => pick({ id: r.id, at: n })}
        >
          <div className="line">
            {picks && (
              <input
                aria-label={'Select ' + r.title}
                checked={ids.includes(r.id)}
                onChange={(e) => tick(r.id, e.target.checked)}
                type="checkbox"
              />
            )}
            <ProfileLink p={r.profile} />
          </div>
          <ItemRow write={write} i={r} />
        </div>
      ))}
      {action && <Decide i={action.i} action={action.what} close={() => set(undefined)} />}
      {many && <JudgeMany rows={selected} action={many} judged={select} close={() => several(undefined)} />}
      {!rows.length &&
        (back ? (
          <Empty>
            No possibles waiting <Link to={urlFor(back)}>Back to {short(back.display_name)}</Link>
          </Empty>
        ) : filtered || due ? (
          <Empty clear={() => change(none)}>
            {due && !filtered ? 'Nothing is due for deletion' : 'No results'}
          </Empty>
        ) : (
          <Empty>{judge ? 'No possibles waiting' : 'No evidence yet'}</Empty>
        ))}
    </div>
  )
}
const none = {
  q: '',
  expiring: '',
  state: '',
  kind: '',
  branding: '',
  profile_id: '',
  mine: '',
  added: '',
  from: '',
  to: '',
}
const ago = (days: number) => new Date(Date.now() - days * 86400000).toISOString().slice(0, 10)
export function Evidence() {
  const { params, change } = useParamsState(),
    { write } = useSession(),
    intake = useIntake(),
    judge = params.tab !== 'all',
    due = !!params.expiring
  const path =
    '/items?' +
    new URLSearchParams(
      filled({
        state: judge || due ? 'POSSIBLE' : params.state,
        kind: params.kind,
        profile_id: params.profile_id,
        mine: params.mine,
        branding: judge ? '' : params.branding,
        added_from: judge
          ? ''
          : params.added === 'between'
            ? params.from
            : params.added && ago(+params.added),
        added_to: !judge && params.added === 'between' ? params.to : '',
        expiring: due ? 'true' : '',
        q: judge ? '' : params.q,
      }),
    )
  return (
    <>
      <Heading
        actions={
          write && (
            <button className="primary" onClick={() => intake({})}>
              Add evidence
            </button>
          )
        }
      >
        Evidence
      </Heading>
      <Tabs
        current={params.tab === 'trash' ? 'trash' : judge ? 'judge' : 'all'}
        items={{ judge: 'To judge', all: 'All', trash: 'Trash' }}
        on={(tab) => change({ ...none, tab, profile_id: params.profile_id, expiring: params.expiring })}
      />
      {params.tab === 'trash' ? (
        <Trash />
      ) : (
      <div className="stack">
        <ExpiringSoon />
        {judge && <p className="muted">{uncounted}</p>}
        <div className="row narrowed">
          {!judge && (
            <SearchBox label="Search evidence" value={params.q || ''} on={(q) => change({ q }, true)} />
          )}
          {(['state', 'kind'] as const).map(
            (k) =>
              !(k === 'state' && (due || judge)) && (
                <select
                  key={k}
                  className="auto"
                  aria-label={k === 'state' ? 'State' : 'Kind'}
                  value={params[k] || ''}
                  onChange={(e) => change({ [k]: e.target.value })}
                >
                  <option value="">{k === 'state' ? 'All states' : 'All kinds'}</option>
                  <Options group={k} />
                </select>
              ),
          )}
          {!judge && (
            <>
              <select
                className="auto"
                aria-label="Branding"
                value={params.branding || ''}
                onChange={(e) => change({ branding: e.target.value })}
              >
                <BrandFilter />
              </select>
              <select
                className="auto"
                aria-label="Added"
                value={params.added || ''}
                onChange={(e) => change({ added: e.target.value, from: '', to: '' })}
              >
                <option value="">Added any time</option>
                <option value="7">Last 7 days</option>
                <option value="30">Last 30 days</option>
                <option value="between">Between two days</option>
              </select>
              {params.added === 'between' &&
                ['from', 'to'].map((k) => (
                  <label key={k} className="inline">
                    {k === 'from' ? 'From' : 'To'}
                    <input
                      type="date"
                      value={params[k] || ''}
                      onChange={(e) => change({ [k]: e.target.value })}
                    />
                  </label>
                ))}
            </>
          )}
          <span className="whose-evidence">
            <ProfileSelect
              key={params.profile_id || ''}
              label="Profile"
              empty="All profiles"
              initial={params.profile_id ? { id: params.profile_id, name: 'This profile' } : null}
              on={(profile_id) => change({ profile_id })}
            />
          </span>
          <label>
            <input
              type="checkbox"
              checked={!!params.mine}
              onChange={() => change({ mine: params.mine ? '' : 'true' })}
            />
            Added by me
          </label>
          <label>
            <input type="checkbox" checked={due} onChange={() => change({ expiring: due ? '' : 'true' })} />
            Due for deletion
          </label>
        </div>
        <Paged<Row> path={path} key={judge + ' ' + due}>
          {(r) => <Queue rows={r} judge={judge} due={due} />}
        </Paged>
      </div>
      )}
    </>
  )
}
const when = (e: T.EventCard) => {
  const one = (s: string) =>
    e.precision === 'DAY' ? date(s) : e.precision === 'MONTH' ? month(s) : s.slice(0, 4)
  if (e.when) return e.when // a time of day, as it was entered and in UTC
  return one(e.starts_on) + (e.ends_on && e.ends_on !== e.starts_on ? ' to ' + one(e.ends_on) : '')
}
type Who = { profile_id: string; name: string; part: string; known?: string }
function EventForm({ e, done }: { e?: T.EventDetail; done: (e: T.EventDetail) => void }) {
  const [who, set] = useState<Who[]>(
    e?.participants.map((p) => ({
      profile_id: p.profile?.id ?? '',
      name: p.name,
      part: p.part,
      known: p.profile?.display_name,
    })) ?? [{ profile_id: '', name: '', part: '' }],
  )
  const [items, choose] = useState(e?.evidence.map((i) => i.id) ?? [])
  const found = useData<T.Page<Row>>('/items?limit=200&state=LINKED'),
    sealed = useData<T.Page<Row>>('/items?limit=200&state=SEALED')
  // Two profiles can hold items of the same name, so each says whose it is. Those of the participants come first.
  const usable = new Map<string, T.ItemCard & { profile?: T.ProfileRef }>(
      [...(e?.evidence ?? []), ...(sealed.data?.rows ?? []), ...(found.data?.rows ?? [])].map((i) => [
        i.id,
        i,
      ]),
    ),
    near = (i: T.ItemCard) => items.includes(i.id) || who.some((w) => w.profile_id === i.profile_id),
    offered = [...usable.values()].sort((a, b) => Number(near(b)) - Number(near(a)))
  const change = (n: number, v: Partial<Who>) => set(who.map((w, i) => (i === n ? { ...w, ...v } : w)))
  return (
    <Form
      label={e ? 'Save event' : 'Create event'}
      save={async (v) => {
        const body = {
          kind: v.kind,
          title: v.title,
          starts_on: v.starts_on,
          ends_on: v.ends_on || null,
          starts_time: v.starts_time || null,
          ends_time: (v.starts_time && v.ends_time) || null,
          utc_offset: v.starts_time ? toOffset(v.utc_offset || '+00:00') : null,
          precision: v.precision,
          summary: v.summary,
          location: v.location,
          classification: v.classification,
          participants: who
            .filter((w) => w.profile_id || w.name.trim())
            .map((w) => ({ ...filled({ profile_id: w.profile_id, name: w.name }), part: w.part })),
          item_ids: items,
        }
        done(
          e
            ? await request<T.EventDetail>('/events/' + e.id, body, 'PATCH')
            : await request<T.EventDetail>('/events', body),
        )
      }}
    >
      {e?.confidence && <div className="warning">A change to what happened clears the grade.</div>}
      <label>
        Title
        <input name="title" required maxLength={300} defaultValue={e?.title} />
      </label>
      <div className="grid">
        <Choice group="event" name="kind" title="Kind" initial={e?.kind} />
        <Choice group="classification" title="Classification" initial={e?.classification ?? 'AMBER'} />
        <label>
          Date
          <input name="starts_on" type="date" required defaultValue={e?.starts_on} />
        </label>
        <label>
          Ended
          <input name="ends_on" type="date" defaultValue={e?.ends_on ?? ''} />
        </label>
        <Choice group="precision" title="The date is exact to the" initial={e?.precision ?? 'DAY'} />
        <label>
          Time of day
          <input name="starts_time" type="time" defaultValue={e?.starts_time ?? ''} />
        </label>
        <label>
          Ended at
          <input name="ends_time" type="time" defaultValue={e?.ends_time ?? ''} />
        </label>
        <label>
          UTC offset
          <input
            name="utc_offset"
            className="mono"
            pattern="[+\-](0\d|1[0-4]):[0-5]\d"
            placeholder="+00:00"
            defaultValue={e?.starts_time ? fromOffset(e.utc_offset) : ''}
            title="The clock the times were read on, such as +02:00. Leave it empty for UTC."
          />
        </label>
        <label>
          Place
          <input name="location" maxLength={300} defaultValue={e?.location} />
        </label>
      </div>
      <label>
        Summary
        <textarea name="summary" defaultValue={e?.summary} />
      </label>
      {who.map((w, n) => (
        <fieldset className="participant" key={n}>
          <legend>Participant {n + 1}</legend>
          <ProfileSelect
            label={'Profile of participant ' + (n + 1)}
            empty="Name only"
            initial={w.known ? { id: w.profile_id, name: w.known } : null}
            on={(profile_id) => change(n, { profile_id, name: '' })}
          />
          <div className="grid">
            {!w.profile_id && (
              <label>
                Name
                <input value={w.name} maxLength={200} onChange={(x) => change(n, { name: x.target.value })} />
              </label>
            )}
            <label>
              Part
              <input
                value={w.part}
                maxLength={100}
                placeholder="attacker, victim, witness"
                onChange={(x) => change(n, { part: x.target.value })}
              />
            </label>
          </div>
        </fieldset>
      ))}
      <button type="button" onClick={() => set([...who, { profile_id: '', name: '', part: '' }])}>
        Add participant
      </button>
      <fieldset className="stack">
        <legend>Evidence</legend>
        <div className="picklist">
          {offered.map(({ id, title, profile }) => (
            <label key={id}>
              <input
                type="checkbox"
                checked={items.includes(id)}
                onChange={(x) => choose(x.target.checked ? [...items, id] : items.filter((k) => k !== id))}
              />
              <ItemTitle title={title} />
              {profile && <small>{profile.display_name}</small>}
            </label>
          ))}
          {!usable.size && <small>Link or seal evidence first</small>}
        </div>
      </fieldset>
    </Form>
  )
}
export function NewEvent() {
  const nav = useNavigate(),
    { change } = useParamsState()
  return (
    <Dialog title="New event" close={() => change({ new: '' })}>
      <EventForm done={(e) => nav('/events/' + e.id)} />
    </Dialog>
  )
}
export function Events() {
  const { params, change } = useParamsState(),
    { write } = useSession(),
    timeline = params.tab === 'timeline'
  const path =
    '/events?' +
    new URLSearchParams(
      Object.fromEntries(
        Object.entries(params).filter(([k]) => ['kind', 'from', 'to', 'profile_id', 'q'].includes(k)),
      ),
    )
  const create = write && (
    <button className="primary" onClick={() => change({ new: 'event' })}>
      New event
    </button>
  )
  return (
    <>
      <Heading actions={create}>Events</Heading>
      <Tabs
        current={timeline ? 'timeline' : 'list'}
        on={(tab) => change({ tab })}
        items={{ list: 'List', timeline: 'Timeline' }}
      />
      <div className="stack">
        <div className="row filters">
          <SearchBox label="Search events" value={params.q || ''} on={(q) => change({ q }, true)} />
          <label>
            Kind
            <select value={params.kind || ''} onChange={(e) => change({ kind: e.target.value })}>
              <option value="">All</option>
              <Options group="event" />
            </select>
          </label>
          {['from', 'to'].map((k) => (
            <label key={k}>
              {k === 'from' ? 'From' : 'To'}
              <input type="date" value={params[k] || ''} onChange={(e) => change({ [k]: e.target.value })} />
            </label>
          ))}
          <label>
            Participant
            <ProfileSelect
              key={params.profile_id || ''}
              label="Participant"
              empty="Anyone"
              initial={params.profile_id ? { id: params.profile_id, name: 'This participant' } : null}
              on={(profile_id) => change({ profile_id })}
            />
          </label>
        </div>
        <Paged<T.EventCard> path={path}>
          {(rows) =>
            rows.length ? (
              <section className={timeline ? 'timeline' : 'panel'}>
                {rows.map((e, n) => (
                  <div key={e.id}>
                    {timeline && rows[n - 1]?.starts_on.slice(0, 7) !== e.starts_on.slice(0, 7) && (
                      <h2>{month(e.starts_on)}</h2>
                    )}
                    <div className="line event-row">
                      <time>{when(e)}</time>
                      <StateChip value={e.kind} group="event" />
                      <Link to={'/events/' + e.id}>{e.title}</Link>
                      <TlpChip value={e.classification} />
                      <small>{e.participants.map((p) => p.name).join(', ')}</small>
                      <span className="end">
                        <Confidence value={e.confidence} />
                      </span>
                    </div>
                  </div>
                ))}
              </section>
            ) : (
              <Empty
                clear={
                  path === '/events?'
                    ? undefined
                    : () => change({ kind: '', from: '', to: '', profile_id: '', q: '' })
                }
              >
                {path === '/events?' ? <>No events yet {create}</> : 'No results'}
              </Empty>
            )
          }
        </Paged>
      </div>
    </>
  )
}
export function EventPage() {
  const { id } = useParams(),
    nav = useNavigate(),
    { label } = useSession()
  return (
    <Data<T.EventDetail> path={'/events/' + id}>
      {(e) => (
        <>
          <Heading
            actions={
              <>
                <TlpChip value={e.classification} />
                {e.can_write && (
                  <>
                    <Popup label="Edit event" title="Edit event">
                      {(close) => <EventForm e={e} done={close} />}
                    </Popup>
                    <Confirm
                      label="Delete event"
                      title="Delete event"
                      doIt={async () => {
                        await request('/events/' + e.id, undefined, 'DELETE')
                        nav('/events')
                      }}
                    >
                      The event leaves every profile that took part. Its evidence and the history stay.
                    </Confirm>
                  </>
                )}
              </>
            }
          >
            {e.title}
          </Heading>
          <div className="stack">
            <div className="row">
              <StateChip value={e.kind} group="event" />
              {when(e)}
              {e.location && <span>{e.location}</span>}
              <Confidence value={e.confidence} />
              {e.can_write && (
                <Popup label="Grade" title="Grade event">
                  {(close) => <GradeForm now={e} cap={e} path={'/events/' + id + '/grade'} done={close} />}
                </Popup>
              )}
            </div>
            {e.summary && <p className="pre">{e.summary}</p>}
            {e.confidence && (
              <p>
                <strong>
                  {e.reliability}
                  {e.credibility}, {label('credibility', e.credibility!).toLowerCase()}
                </strong>{' '}
                {e.rationale}
              </p>
            )}
            <Panel title="Participants">
              {e.participants.map((p, i) => (
                <div className="line" key={i}>
                  {p.profile ? <ProfileLink p={p.profile} /> : <code>{p.name}</code>}
                  <small>{p.part}</small>
                </div>
              ))}
              {!e.participants.length && <Empty>No participants</Empty>}
            </Panel>
            <h2>Evidence</h2>
            {e.evidence.length ? (
              e.evidence.map((i) => <ItemRow key={i.id} i={i} write={false} />)
            ) : (
              <Empty>No evidence</Empty>
            )}
          </div>
        </>
      )}
    </Data>
  )
}
