import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import type * as T from '../contract/types'
import {
  Action,
  Age,
  announce,
  base,
  Confidence,
  Confirm,
  Data,
  date,
  Empty,
  Form,
  Heading,
  Options,
  Paged,
  Panel,
  Popup,
  ProfileLink,
  ProfileSelect,
  refresh,
  request,
  Table,
  Tabs,
  TlpChip,
  useAction,
  useData,
  useParamsState,
  useSession,
  Why,
  type Slot,
} from './core'
import { Console } from './Partners'
import './sharing.css'
type Thread = T.SharePage['threads'][number]
const kinds: Record<T.ShareType, string> = {
  alias: 'Names',
  id: 'Identifiers',
  forum: 'Forums',
  status: 'About them',
  summary: 'About them',
  role: 'About them',
  language: 'About them',
  claim: 'Claims',
  event: 'Events',
  tie: 'Groups and people',
  picture: 'Pictures',
}
const states: Record<T.ShareStatus, string> = {
  DRAFT: 'Not sent',
  SENDING: 'On its way',
  UP_TO_DATE: 'Up to date',
  TO_PLACE: 'Which profile is it?',
  TO_DECIDE: 'To decide',
  WITHDRAWN: 'Withdrawn by them',
  WITHDRAWN_BY_US: 'Withdrawn by you',
  CLOSED: 'Closed',
}
const order = ['CLEAR', 'GREEN', 'AMBER', 'AMBER_STRICT', 'RED']
const above = (label: T.Tlp, most: T.MayLeave) => !most || order.indexOf(label) > order.indexOf(most)
const at = (t: { id: string }) => '/sharing/' + t.id
const many = (n: number, one: string, more: string) => n + ' ' + (n === 1 ? one : more)
// A reason of theirs or ours before more words: with one full stop, whatever they wrote.
const ended = (s: string) => s.replace(/[.\s]+$/, '') + '.'
const stopped: Partial<Record<T.PartnerState, string>> = {
  PAUSED: 'The connection is paused. Nothing is sent or received.',
  ENDED: 'The connection has ended. Nothing more is sent or received.',
}
const verdicts = { ADEQUATE: 'Adequate', NOT_ADEQUATE: 'Not adequate' }

// A decision is made on what was on the screen. When that moved on, the page is fetched again with the refusal.
const decide = <X,>(path: string, body: unknown) =>
  request<X>(path, body).catch(async (e: unknown) => {
    await refresh()
    throw e
  })
const More = ({ of }: { of: { name: string; text: string }[] | undefined }) =>
  of?.map((m) => (
    <small className="words" key={m.name}>
      {m.name}: {m.text}
    </small>
  ))

// ---------------------------------------------------------------- what is sent

function Send({ t, start }: { t: Thread; start?: boolean }) {
  return (
    <Popup label="Review and send" title={'Send to ' + t.partner.name} primary roomy start={start} step="send">
      {(close) => (
        <Data<T.SharePreview> path={at(t) + '/preview'}>
          {(p) => (
            <div className="stack">
              <div className="row">
                {p.title && <strong className="mono">{p.title}</strong>}
                <TlpChip value={p.label} />
              </div>
              {p.withdrawn !== null && <div className="warning">Withdrawn: {p.withdrawn}</div>}
              {p.closed !== null && <div className="warning">Closed: {p.closed}</div>}
              {p.verdict && (
                <p>
                  <strong>{verdicts[p.verdict.value]}.</strong> {p.verdict.reason}
                </p>
              )}
              {p.note && <p className="words">{p.note}</p>}
              {!!p.entries.length && (
                <section>
                  <h3>{many(p.entries.length, 'entry', 'entries')}</h3>
                  <ul className="leaving">
                    {p.entries.map((e, i) => (
                      <li key={i}>
                        <span className="words">{e.words}</span>
                        {!!t.ours && e.new && <span className="chip">New</span>}
                        <Graded e={e} />
                        <More of={e.more} />
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              {!!p.dropped.length && (
                <section>
                  <h3>No longer shared</h3>
                  <ul className="leaving">
                    {p.dropped.map((w, i) => (
                      <li key={i}>
                        <span className="words">{w}</span>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              {!!p.answers.length && (
                <section>
                  <h3>Our answers</h3>
                  <ul className="leaving">
                    {p.answers.map((a, i) => (
                      <li key={i}>
                        <span className="words">{a.words}</span>
                        <small>{a.decision === 'TAKEN' ? 'Added' : 'Denied: ' + a.reason}</small>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              {!!p.kept.length && (
                <section>
                  <h3>We keep ours</h3>
                  <ul className="leaving">
                    {p.kept.map((k, i) => (
                      <li key={i}>
                        <span className="words">{k.words}</span>
                        {k.reason && <small>{k.reason}</small>}
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              {!!p.held.length && (
                <section>
                  <h3>Stays here</h3>
                  <ul className="leaving">
                    {p.held.map((h) => (
                      <li key={h.key}>
                        <span className="words">{h.what}</span>
                        <small>{h.why}</small>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              {!!p.hidden && (
                <small>{many(p.hidden, 'entry', 'entries')} you cannot open, or that are gone, stay here.</small>
              )}
              {p.why_not && <div className="warning">{p.why_not}</div>}
              <Form
                label={'Send to ' + p.partner}
                disabled={!!p.why_not}
                done={() => {
                  announce('Sent to ' + p.partner)
                  close()
                }}
                save={() => request(at(t) + '/release', { mark: p.mark })}
              >
                {!t.ours && <small>Once sent, you can withdraw it. You cannot have it deleted there.</small>}
              </Form>
            </div>
          )}
        </Data>
      )}
    </Popup>
  )
}
function Graded({ e }: { e: { type?: string; confidence?: T.Confidence | null; sources?: number | null } }) {
  // What a forum showed has no grade: it has evidence, or nobody can check it.
  if (e.type === 'forum')
    return typeof e.sources === 'number' ? <small>{e.sources ? many(e.sources, 'source', 'sources') : 'No accepted evidence'}</small> : null
  return e.confidence || e.sources ? (
    <small>
      <Confidence value={e.confidence ?? null} />, {many(e.sources ?? 0, 'source', 'sources')}
    </small>
  ) : null
}
function Word({ t }: { t: Thread }) {
  return (
    <Popup label="Our verdict" title={'Our verdict for ' + t.partner.name}>
      {(close) => <WordForm t={t} close={close} />}
    </Popup>
  )
}
// Its own state, so that a choice left unsaved is gone when the dialog is closed.
function WordForm({ t, close }: { t: Thread; close: () => void }) {
  const [verdict, set] = useState<string>(t.draft.verdict ?? '')
  return (
        <Form
          label="Keep for sending"
          done={() => {
            announce('Kept. ' + t.partner.name + ' is told when you send it')
            close()
          }}
          save={(v) =>
            request(
              at(t),
              { verdict: v.verdict || null, verdict_reason: v.verdict_reason ?? '', note: v.note },
              'PATCH',
            )
          }
        >
          <fieldset className="row">
            <legend>The profile as a whole</legend>
            {Object.entries({ '': 'No word', ...verdicts }).map(([k, v]) => (
              <label key={k} className="check">
                <input
                  type="radio"
                  name="verdict"
                  value={k}
                  checked={verdict === k}
                  onChange={() => set(k)}
                />{' '}
                {v}
              </label>
            ))}
          </fieldset>
          {verdict && (
            <label>
              Why
              <textarea
                name="verdict_reason"
                rows={3}
                maxLength={4000}
                required={verdict === 'NOT_ADEQUATE'}
                defaultValue={t.draft.verdict_reason}
              />
            </label>
          )}
          <label>
            Note to them
            <textarea name="note" rows={3} maxLength={4000} defaultValue={t.draft.note} />
          </label>
        </Form>
  )
}

// ---------------------------------------------------------------- one firm

function Keep({ t, k, name }: { t: Thread; k: string; name: string }) {
  return (
    <Popup label="Keep ours" title="Keep ours">
      {(close) => (
        <Form
          label="Keep ours"
          done={() => {
            announce('We keep ours: ' + name)
            close()
          }}
          save={(v) => decide(at(t) + '/keep', { key: k, reason: v.reason, number: t.theirs!.number })}
        >
          <p className="words">{name}</p>
          <label>
            <span>
              Why <small>Optional</small>
            </span>
            <input name="reason" maxLength={2000} />
          </label>
        </Form>
      )}
    </Popup>
  )
}
function Place({ t }: { t: Thread }) {
  const nav = useNavigate(),
    act = useAction(),
    put = (id: string) => act.run(() => request(at(t) + '/place', { profile_id: id }))
  return (
    <div className="stack">
      {!!t.similar.length && (
        <div>
          {t.similar.map((p) => (
            <div className="line" key={p.id}>
              <ProfileLink p={p} />
              <small className="grow">{p.match}</small>
              <button className="primary" onClick={() => put(p.id)}>
                This one
              </button>
            </div>
          ))}
        </div>
      )}
      {act.note}
      <div className="row">
        <Popup label="Another profile" title="Which profile is it?">
          {(close) => (
            <Form
              label="This one"
              done={close}
              save={(v) => request(at(t) + '/place', { profile_id: v.profile_id })}
            >
              <ProfileSelect label="Profile" name="profile_id" kind={t.kind} required />
            </Form>
          )}
        </Popup>
        <Popup label="New profile from it" title="New profile" primary={!t.similar.length}>
          {() => <NewFrom t={t} done={(id) => nav((t.kind === 'GROUP' ? '/groups/' : '/actors/') + id)} />}
        </Popup>
      </div>
    </div>
  )
}
function NewFrom({ t, done }: { t: Thread; done: (id: string) => void }) {
  const r = useData<T.SharePage>(at(t)),
    [force, set] = useState(false),
    theirs = (r.data?.rows ?? []).filter((x) => x.cells[0].entry && !x.cells[0].from_us)
  return (
    <Form
      label={force ? 'Create it anyway' : 'Create'}
      after={(e) =>
        e.code === 'duplicate' && !force ? (
          <button type="button" onClick={() => set(true)}>
            It is somebody else
          </button>
        ) : null
      }
      save={async (v, f) => {
        const made = await request<{ profile_id: string } & T.ShareTaken>(at(t) + '/profile', {
          display_name: v.display_name,
          subject_basis: v.subject_basis,
          classification: v.classification,
          keys: f.getAll('key'),
          number: t.theirs!.number,
          force,
        })
        if (made.refused.length)
          announce(many(made.refused.length, 'entry was', 'entries were') + ' not added: ' + made.refused[0].why)
        done(made.profile_id)
      }}
    >
      <label>
        Name
        <input name="display_name" required maxLength={200} defaultValue={t.title} />
      </label>
      <label>
        Why do you keep a profile on them?
        <input name="subject_basis" required maxLength={2000} />
      </label>
      <label>
        Label
        <select name="classification" defaultValue={t.classification}>
          <Options
            group="classification"
            values={order.slice(order.indexOf(t.classification))}
          />
        </select>
      </label>
      <fieldset className="stack tight">
        <legend>Begin with</legend>
        {theirs.map((x) => (
          <label className="check" key={x.key}>
            <input type="checkbox" name="key" value={x.key} defaultChecked />{' '}
            <span className="words">{x.cells[0].entry!.words}</span>
          </label>
        ))}
      </fieldset>
    </Form>
  )
}
function Firm({ t, here, write }: { t: Thread; here?: string; write: boolean }) {
  const { label } = useSession(),
    s = t.theirs,
    open = !t.closed_at
  return (
    <Panel
      look="firm"
      title={
        here === t.id ? (
          t.partner.name
        ) : (
          <Link to={'/sharing/' + t.id}>{t.partner.name}</Link>
        )
      }
      action={<State t={t} />}
    >
      <div className="pad stack">
        {stopped[t.partner.state] && <div className="warning">{stopped[t.partner.state]}</div>}
        {t.partner.problem && t.partner.state !== 'ENDED' && <div className="problem">{t.partner.problem}</div>}
        {s?.withdrawn && (
          <div className="warning">
            They withdrew it: {s.withdrawn}
          </div>
        )}
        {s?.closed && <div className="warning">They go on with it no more: {s.closed}</div>}
        {t.closed_at && <div className="warning">Closed: {t.closed_reason}</div>}
        {s?.verdict && (
          <div className={s.verdict.value === 'NOT_ADEQUATE' ? 'warning' : 'success'}>
            <strong>{verdicts[s.verdict.value]}</strong>
            {s.verdict.reason && <p className="words">{s.verdict.reason}</p>}
            {t.verdict_to_answer && write && open && (
              <Keep t={t} k="verdict" name={'They call the profile not adequate: ' + s.verdict.reason} />
            )}
            {t.verdict_kept && !t.verdict_to_answer && (
              <small>
                {ended('We keep ours' + (t.verdict_kept.reason && ': ' + t.verdict_kept.reason))} {t.verdict_kept.by.name},{' '}
                {date(t.verdict_kept.at)}
              </small>
            )}
            {t.verdict_kept && !t.verdict_to_answer && write && open && (
              <Undo t={t} k="objection:verdict" name="the profile as a whole" />
            )}
          </div>
        )}
        {s?.kept_whole !== null && s?.kept_whole !== undefined && (
          <p>They keep theirs{s.kept_whole && ': ' + s.kept_whole}</p>
        )}
        {s?.note && <p className="words">{s.note}</p>}
        <div className="about">
          <small>
            {t.partner.covers === false
              ? 'This profile was not chosen for them'
              : 'May get ' + (t.partner.most ? 'up to ' + label('classification', t.partner.most) : 'nothing yet')}
          </small>
          {s && (
            <small>
              Theirs: {many(s.entries, 'entry', 'entries')}, {date(s.at ?? s.written)}
              {!!s.unread && '. ' + many(s.unread, 'entry', 'entries') + ' could not be read'}
            </small>
          )}
          {t.ours && (
            <small>
              Ours: {many(t.ours.entries, 'entry', 'entries')}, {date(t.ours.written)}, {t.ours.by?.name}.{' '}
              {t.delivered ? 'They have it' : 'On its way'}
            </small>
          )}
          {t.draft.verdict && (
            <small>
              Our verdict: {verdicts[t.draft.verdict].toLowerCase()}
              {t.draft.verdict_reason && '. ' + t.draft.verdict_reason}
            </small>
          )}
        </div>
        {write && open && s && !t.profile && !s.withdrawn && <Place t={t} />}
        {write && open && s && t.profile && !t.started_by_us && (
          <div className="row">
            <Popup label="Wrong profile?" title="Which profile is it?">
              {(close) => (
                <Form
                  label="Move it there"
                  done={close}
                  save={(v) => request(at(t) + '/place', { profile_id: v.profile_id })}
                >
                  <ProfileSelect label="Profile" name="profile_id" kind={t.kind} required />
                </Form>
              )}
            </Popup>
          </div>
        )}
        {write && (
          <div className="row">
            {open && <Word t={t} />}
            {open && !!t.ours && !t.draft.withdrawn && (
              <Confirm
                label="Withdraw"
                title="Withdraw what we shared"
                look="danger"
                reason="Why? They read this"
                doIt={(reason) => request(at(t) + '/withdraw', { reason })}
              >
                They are told when you send it. What they added to their own profile stays with them.
              </Confirm>
            )}
            {open ? (
              <Close t={t} />
            ) : (
              <Action doIt={() => request(at(t) + '/reopen', {})}>Open again</Action>
            )}
          </div>
        )}
      </div>
    </Panel>
  )
}
function Close({ t }: { t: Thread }) {
  const nav = useNavigate(),
    draft = !t.ours && !t.theirs
  return draft ? (
    <Action
      doIt={async () => {
        await request(at(t) + '/close', { reason: '' })
        nav('/sharing')
      }}
    >
      Discard draft
    </Action>
  ) : (
    <Confirm
      label={t.profile ? 'Close sharing' : 'Decline'}
      look={t.profile ? 'danger' : ''}
      title={t.profile ? 'Close sharing with ' + t.partner.name : 'Decline this'}
      reason="Why? They read this"
      doIt={async (reason) => {
        await request(at(t) + '/close', { reason })
        nav(at(t)) // where it still waits to be sent, and not the page of another firm
      }}
    >
      They are told when you send it. It stays closed until you open it again.
    </Confirm>
  )
}

// ---------------------------------------------------------------- side by side

function Said({ e, t, cell }: { e: T.ShareEntry; t?: Thread; cell?: T.ShareCell }) {
  const from = e.origin.filter((o) => o !== (t ? t.partner.name : 'us'))
  return (
    <div className="stated">
      {cell?.picture &&
        (cell.picture.shown ? (
          <img
            alt={e.title ?? ''}
            src={base + '/sharing/' + cell.thread_id + '/pictures/' + e.sha256}
            className="sharedpicture"
          />
        ) : (
          <small>{cell.picture.note || 'Being read'}</small>
        ))}
      <span className={['id', 'alias'].includes(e.type) ? 'words mono' : 'words'}>
        {e.type === 'claim' || e.type === 'alias' ? e.value : e.words}
      </span>
      <Graded e={e} />
      <More of={e.more} />
      {!!from.length && <small>Began with {from.map((o) => (o === 'us' ? 'you' : o)).join(', ')}</small>}
    </div>
  )
}
function Cell({ r, c, t, write }: { r: T.ShareRow; c: T.ShareCell; t: Thread; write: boolean }) {
  const e = c.entry,
    may = write && !t.closed_at,
    words = (e ?? r.ours)?.words ?? '' // theirs first: it is what a decision is about
  return (
    <div className={c.to_do ? 'cell todo' : 'cell'} role="group" aria-label={words + ', ' + t.partner.name}>
      {e && (c.same ? <span className="chip">Same</span> : <Said e={e} t={t} cell={c} />)}
      {e && c.same && (
        <>
          <Graded e={e} />
          <More of={e.more?.filter((m) => !r.ours?.more?.some((o) => o.name === m.name && o.text === m.text))} />
        </>
      )}
      {c.decision && (
        <small>
          {c.decision.decision === 'TAKEN' ? 'Added.' : ended('Denied: ' + c.decision.reason)} {c.decision.by.name},{' '}
          {date(c.decision.at)}
          {c.decision.changed && '. They changed it since'}
        </small>
      )}
      {c.they_keep !== null && <small>They keep theirs{c.they_keep && ': ' + c.they_keep}</small>}
      {may && c.to_do === 'DECIDE' && (
        <div className="row">
          <Take
            t={t}
            keys={[r.key]}
            name={words}
            replace={!!r.ours && ['status', 'summary', 'id'].includes(r.type)}
            label={r.ours && ['status', 'summary', 'id'].includes(r.type) ? 'Use theirs' : 'Add to ours'}
          />
          <Deny t={t} keys={[r.key]} words={words} />
        </div>
      )}
      {may && c.decision?.decision === 'DENIED' && !c.decision.changed && (
        <Undo t={t} k={r.key} name={words} />
      )}
      {c.answer && (
        <small>{c.answer.decision === 'TAKEN' ? 'They added ours' : 'They deny ours: ' + c.answer.reason}</small>
      )}
      {c.kept && c.to_do !== 'ANSWER' && <small>We keep ours{c.kept.reason && ': ' + c.kept.reason}</small>}
      {may && c.kept && c.to_do !== 'ANSWER' && <Undo t={t} k={'objection:' + r.key} name={words} />}
      {may && c.to_do === 'ANSWER' && <Keep t={t} k={r.key} name={words} />}
      {r.ours &&
        (!e || c.offered || c.sent) &&
        (c.stays ? (
          // The limit of a firm is said once, on its card. Any other reason is said here.
          <small>{t.partner.covers === false || above(r.ours.label, t.partner.most) ? 'Stays here: ' + (t.partner.covers === false ? 'not chosen for them' : 'above their limit') : c.stays}</small>
        ) : (
          may && t.profile && <Offer t={t} r={r} c={c} />
        ))}
    </div>
  )
}
function Offer({ t, r, c }: { t: Thread; r: T.ShareRow; c: T.ShareCell }) {
  const act = useAction()
  return (
    <>
      <label className="check">
        <input
          type="checkbox"
          checked={c.offered}
          disabled={act.busy}
          onChange={() =>
            act.run(() => request(at(t) + '/offer', c.offered ? { drop: [r.key] } : { add: [r.key] }))
          }
        />{' '}
        {c.offered ? (c.sent ? 'Shared' : 'Share, not sent yet') : c.sent ? 'Comes off with the next send' : 'Share'}
      </label>
      {act.note}
    </>
  )
}
function Take({
  t,
  keys,
  label,
  name,
  replace = false,
}: {
  t: Thread
  keys: string[]
  label: string
  name?: string
  replace?: boolean
}) {
  return (
    <Action
      doIt={async () => {
        // A hundred at a time: everybody else's work waits while they are written.
        const got: T.ShareTaken = { taken: [], refused: [] }
        for (let i = 0; i < keys.length; i += 100) {
          const body = { keys: keys.slice(i, i + 100), number: t.theirs!.number, replace }
          const part = await decide<T.ShareTaken>(at(t) + '/take', body)
          got.taken.push(...part.taken)
          got.refused.push(...part.refused)
        }
        announce(
          (keys.length === 1 && got.taken.length ? 'Added: ' + name : many(got.taken.length, 'entry', 'entries') + ' added') +
            (got.refused.length
              ? '. ' + got.refused.length + ' not added: ' + got.refused[0].what + '. ' + got.refused[0].why
              : ''),
        )
      }}
    >
      {label}
    </Action>
  )
}
function Deny({ t, keys, words }: { t: Thread; keys: string[]; words: string }) {
  return (
    <Popup label={keys.length > 1 ? 'Deny all ' + keys.length : 'Deny'} title="Deny">
      {(close) => (
        <Form
          label="Deny"
          done={() => {
            announce('Denied: ' + words)
            close()
          }}
          save={(v) => decide(at(t) + '/deny', { keys, reason: v.reason, number: t.theirs!.number })}
        >
          <p className="words">{words}</p>
          <Why label="Why? They read this" />
        </Form>
      )}
    </Popup>
  )
}
function Undo({ t, k, name }: { t: Thread; k: string; name: string }) {
  return (
    <Action
      doIt={async () => {
        await request(at(t) + '/undecide', { keys: [k] })
        announce('Taken back: ' + name)
      }}
    >
      Take back
    </Action>
  )
}
function State({ t }: { t: T.ShareThread }) {
  return (
    <div className="row states">
      {t.partner.state !== 'ACTIVE' && <span className="chip">{t.partner.state === 'PAUSED' ? 'Paused' : 'Ended'}</span>}
      {!(t.unsent && ['UP_TO_DATE', 'DRAFT'].includes(t.status)) && (
        <span className="chip">{t.status === 'TO_DECIDE' ? t.attention + ' to decide' : states[t.status]}</span>
      )}
      {t.unsent && t.partner.state !== 'ENDED' && <span className="chip">Not sent</span>}
    </div>
  )
}
function Rows({ a, rows, write }: { a: T.SharePage; rows: T.ShareRow[]; write: boolean }) {
  return [...Map.groupBy(rows, (r) => kinds[r.type])].map(([title, list]) => (
    <Panel key={title} title={title}>
      <table className="board">
        <thead>
          <tr>
            {list[0].type === 'claim' && <th scope="col">Question</th>}
            <th scope="col">Ours</th>
            {a.threads.map((t) => (
              <th scope="col" key={t.id}>
                {t.partner.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {list.map((r, i) => (
            <tr key={r.key} className={i && list[i - 1].group === r.group && r.type === 'claim' ? 'again' : ''}>
              {r.type === 'claim' && (
                <td data-label="Question">
                  <span>{(r.ours ?? r.cells.find((c) => c.entry)!.entry!).about}</span>
                </td>
              )}
              <td data-label="Ours">
                {r.ours ? (
                  <>
                    <Said e={r.ours} />
                    {r.ours.label !== a.profile?.classification && <TlpChip value={r.ours.label} />}
                  </>
                ) : (
                  <span className="quiet">Not here</span>
                )}
              </td>
              {r.cells.map((c, n) => (
                <td
                  key={c.thread_id}
                  data-label={a.threads[n].partner.name}
                  className={r.ours || c.entry || c.decision ? '' : 'silent'}
                >
                  <Cell r={r} c={c} t={a.threads[n]} write={write} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  ))
}
function Board({ a, here }: { a: T.SharePage; here?: string }) {
  const todo = a.rows.filter((r) => r.cells.some((c) => c.to_do)),
    differ = a.rows.filter((r) => r.cells.some((c) => c.answer || (c.entry && !c.same))),
    decide = a.threads.reduce((n, t) => n + t.attention, 0),
    { state } = useLocation() as { state: { send?: string } | null },
    { params, change } = useParamsState(),
    show = params.show || (todo.length ? 'todo' : 'all'),
    rows = show === 'todo' ? todo : show === 'differ' ? differ : a.rows,
    waiting = a.threads.filter((t) => t.draft.changed && t.partner.state !== 'ENDED'),
    board = useRef<HTMLDivElement>(null),
    last = useRef(-1),
    bar = a.can_write && !!waiting.length && (
      // A profile has a bar of its own at the bottom, so this one stands in the page there.
      <footer className={here ? 'complete sendbar' : 'panel pad sendbar'}>
        {waiting.map((t) => (
          <div className="row" key={t.id}>
            <span className="grow">{(t.ours ? 'Changes not sent to ' : 'Not sent to ') + t.partner.name}</span>
            <Send t={t} start={state?.send === t.id} />
          </div>
        ))}
      </footer>
    )
  // A decision takes its own row away. Whoever works with the keyboard goes on at the next one.
  useEffect(() => {
    if (last.current < 0 || document.activeElement !== document.body) return
    const left = [...board.current!.querySelectorAll('.board tbody tr')],
      next = left[Math.min(last.current, left.length - 1)]
    next?.querySelector<HTMLElement>('button, input')?.focus({ preventScroll: true })
  }, [a.rows])
  return (
    <div
      ref={board}
      onFocus={(e) => {
        const at = (e.target as HTMLElement).closest('.board tbody tr')
        last.current = at ? [...board.current!.querySelectorAll('.board tbody tr')].indexOf(at) : -1
      }}
      className={here && bar ? 'stack sharing waits' : 'stack sharing'}
    >
      {!here && bar}
      <div className="firms">
        {a.threads.map((t) => (
          <Firm key={t.id} t={t} here={here} write={a.can_write} />
        ))}
      </div>
      {!!a.rows.length && (
        <div className="between strip">
          <Tabs
            items={{ todo: 'To decide ' + decide, differ: 'Differs ' + differ.length, all: 'All ' + a.rows.length }}
            current={show}
            on={(k) => change({ show: k })}
          />
          {a.can_write && (
            <div className="row">
              {a.threads.map((t, n) => {
                // What would replace something of ours is chosen one by one, never with the rest.
                const keys = a.rows
                  .filter((r) => r.cells[n].to_do === 'DECIDE' && !(r.ours && ['status', 'summary', 'id'].includes(r.type)))
                  .map((r) => r.key)
                return (
                  keys.length > 1 &&
                  !t.closed_at && (
                    <div className="row" key={t.id} role="group" aria-label={t.partner.name}>
                      {a.threads.length > 1 && <small>{t.partner.name}</small>}
                      <Take t={t} keys={keys} label={'Add all ' + keys.length} />
                      <Deny t={t} keys={keys} words={many(keys.length, 'entry', 'entries') + ' of ' + t.partner.name} />
                    </div>
                  )
                )
              })}
            </div>
          )}
        </div>
      )}
      {rows.length ? (
        <Rows a={a} rows={rows} write={a.can_write} />
      ) : (
        !!a.rows.length && <Empty>{show === 'todo' ? 'No entry waits for you here' : 'You say the same'}</Empty>
      )}
      {here && bar}
    </div>
  )
}

// ---------------------------------------------------------------- pages

function Share({ a }: { a: T.SharePage }) {
  const nav = useNavigate(),
    [firm, pick] = useState(
      (a.partners.find((p) => p.state === 'ACTIVE' && p.most && p.covers) ?? a.partners.find((p) => p.state === 'ACTIVE') ?? a.partners[0])?.id,
    ),
    mine = a.rows.filter((r) => r.ours)
  return (
    <Popup label="Share with a firm" title={'Share ' + a.profile!.display_name} roomy step="share">
      {() => <Chosen mine={mine} a={a} firm={firm} pick={pick} go={(id) => nav('/sharing/' + id, { state: { send: id } })} />}
    </Popup>
  )
}
function Chosen({
  mine,
  a,
  firm,
  pick,
  go,
}: {
  mine: T.ShareRow[]
  a: T.SharePage
  firm?: string
  pick: (id: string) => void
  go: (id: string) => void
}) {
  const { label, user } = useSession(),
    to = a.partners.find((p) => p.id === firm),
    most = to?.covers && to.state === 'ACTIVE' ? to.most : null,
    nth = a.threads.findIndex((t) => t.partner.id === firm && !t.closed_at),
    has = (r: T.ShareRow) => nth >= 0 && r.cells[nth].offered,
    fits = (r: T.ShareRow) => !above(r.ours!.label, most),
    may = (r: T.ShareRow) => fits(r) && !has(r),
    [on, set] = useState<string[]>([]),
    chosen = on.filter((k) => mine.some((r) => r.key === k && may(r)))
  return (
    <Form
      label={'Review ' + many(chosen.length, 'entry', 'entries')}
      disabled={!chosen.length}
      pinned
      save={async () =>
        go(
          (await request<{ id: string }>('/profiles/' + a.profile!.id + '/sharing', { partner_id: firm, keys: chosen }))
            .id,
        )
      }
    >
      <label>
        Firm
        <select value={firm} onChange={(e) => pick(e.target.value)}>
          {a.partners.map((p) => (
            <option key={p.id} value={p.id} disabled={p.state !== 'ACTIVE'}>
              {p.name}
              {p.state === 'PAUSED'
                ? ', paused'
                : !p.covers
                ? ', not chosen for them'
                : p.most
                  ? ', up to ' + label('classification', p.most)
                  : ', nothing may leave'}
            </option>
          ))}
        </select>
      </label>
      {most && mine.some(fits) ? (
        <div className="row">
          <button type="button" disabled={!mine.some(may)} onClick={() => set(mine.filter(may).map((r) => r.key))}>
            All that may leave
          </button>
          <button type="button" disabled={!chosen.length} onClick={() => set([])}>
            None
          </button>
        </div>
      ) : (
        <div className="warning">
          {to?.state === 'PAUSED'
            ? 'The connection with this firm is paused.'
            : !to?.covers
              ? 'This profile was not chosen for this firm.'
              : most
                ? 'Everything here is above ' + label('classification', most) + '.'
                : 'Nothing may leave for this firm yet.'}{' '}
          {user.role === 'ADMIN' ? (
            <Link to="/sharing?tab=access">Change it under API access</Link>
          ) : (
            'An administrator changes that under API access.'
          )}
        </div>
      )}
      {[...Map.groupBy(mine, (r) => kinds[r.type])].map(([title, list]) => (
        <fieldset key={title} className="stack tight">
          <legend>{title}</legend>
          {list.map((r) => (
            <label key={r.key} className="check">
              <input
                type="checkbox"
                disabled={!may(r)}
                checked={has(r) || chosen.includes(r.key)}
                onChange={(e) => set(e.target.checked ? [...on, r.key] : on.filter((k) => k !== r.key))}
              />{' '}
              <span className="words">{r.ours!.words}</span>{' '}
              {has(r) ? (
                <span className="chip">{r.cells[nth].sent ? 'Shared' : 'Chosen'}</span>
              ) : (
                !fits(r) && most && <TlpChip value={r.ours!.label} />
              )}
            </label>
          ))}
        </fieldset>
      ))}
    </Form>
  )
}
export function SharingTab({ p }: { p: T.ProfilePage['profile'] }) {
  return (
    <Data<T.SharePage> path={'/profiles/' + p.id + '/sharing'}>
      {(a) => (
        <div className="stack">
          {a.can_write && a.allowed && !!a.partners.length && (
            <div className="row">
              <Share a={a} />
            </div>
          )}
          {a.threads.length ? (
            <Board a={a} />
          ) : (
            <Empty>{a.allowed ? (a.partners.length ? 'Shared with nobody' : 'No firm is connected') : 'Sharing is off'}</Empty>
          )}
        </div>
      )}
    </Data>
  )
}
export function SharedPage() {
  const { id } = useParams()
  return (
    <Data<T.SharePage> path={'/sharing/' + id}>
      {(a) => {
        const t = a.threads[0]
        return (
          <>
            <Heading
              mono
              beside={<TlpChip value={t.classification} />}
              actions={a.profile && <ProfileLink p={a.profile} />}
            >
              {t.title}
            </Heading>
            {!a.allowed && <div className="warning">Sharing with other firms is off.</div>}
            <Board key={id} a={a} here={t.id} />
          </>
        )
      }}
    </Data>
  )
}
function Threads({ which }: { which: string }) {
  return (
    <Paged<T.ShareThread> path={'/sharing?which=' + which}>
      {(rows) =>
        rows.length ? (
          <section className="panel clip">
            <Table
              look="threads"
              cols={['Subject', 'Firm', 'State', 'Our profile', 'Changed']}
              rows={rows.map((t): Slot[] => [
                <div className="row">
                  <Link className="mono" to={'/sharing/' + t.id}>
                    {t.title}
                  </Link>
                  <TlpChip value={t.classification} />
                </div>,
                t.partner.name,
                <State t={t} />,
                t.profile ? (
                  <ProfileLink p={t.profile} />
                ) : (
                  t.similar.slice(0, 3).map((p) => (
                    <div key={p.id} className="suggestion">
                      Looks like <ProfileLink p={p} /> <small>{p.match}</small>
                    </div>
                  ))
                ),
                <Age at={t.updated_at} />,
              ])}
            />
          </section>
        ) : (
          <Empty>{which === 'todo' ? 'Nothing waits for you' : 'Nothing is shared yet'}</Empty>
        )
      }
    </Paged>
  )
}
export function Sharing() {
  const { me, user } = useSession(),
    { params, change } = useParamsState(),
    admin = user.role === 'ADMIN',
    tab = params.tab || (me.sharing || !admin ? 'todo' : 'access'),
    tabs: Record<string, Slot> = {
      ...(me.sharing && { todo: 'To do ' + me.counts.sharing, all: 'All' }),
      ...(admin && { access: 'API access' }),
    }
  return (
    <>
      <Heading>Sharing</Heading>
      {Object.keys(tabs).length > 1 && <Tabs items={tabs} current={tab} on={(k) => change({ tab: k })} />}
      <div className="stack">
        {tab === 'access' && admin ? (
          <Console />
        ) : me.sharing ? (
          <Threads key={tab} which={tab} />
        ) : (
          <Empty>Sharing with other firms is off. A master administrator can allow it.</Empty>
        )}
      </div>
    </>
  )
}
