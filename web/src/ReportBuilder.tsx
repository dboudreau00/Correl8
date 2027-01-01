import { useContext, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, UNSAFE_NavigationContext, useNavigate, useParams } from 'react-router'
import type * as T from '../contract/types'
import {
  Action,
  announce,
  Data,
  date,
  defang,
  Dialog,
  Download,
  Empty,
  failure,
  Form,
  Heading,
  Icon,
  ItemLink,
  ItemTitle,
  KindIcon,
  Loading,
  Panel,
  Popup,
  ProblemNote,
  ProfileLink,
  request,
  type Slot,
  stamp,
  TlpChip,
  urlFor,
  useAction,
  useData,
  useSession,
} from './core'
import { Shot } from './Items'
import './report-builder.css'
const mostAppendices = 40,
  mostMessages = 500,
  pageOf = 100
const levels: T.Tlp[] = ['CLEAR', 'GREEN', 'AMBER', 'AMBER_STRICT', 'RED']
const many = (n: number, one: string, more = one + 's') =>
  n.toLocaleString('en-GB') + ' ' + (n === 1 ? one : more)
// A to Z, then AA. There are never more than forty.
const letterOf = (n: number) => (n < 26 ? '' : 'A') + String.fromCharCode(65 + (n % 26))
const listed = (words: string[]) =>
  words.length < 2 ? words.join() : words.slice(0, -1).join(', ') + ' and ' + words.at(-1)
/** One end of a range: the number it is sent with, and its place in the chat, which is what can be counted. */
type End = { seq: number; at: number }
type Range = { from: End; to: End }
type Chosen = T.CustomAppendix & { range: Range | null; count: number }
// The report's own words for those it does not name.
const masks = (c: T.AppendixChoice) => new Map(c.chat?.speakers.flatMap((s) => (s.mask ? [[s.key, s.mask]] : [])))

// ------------------------------------------------------------------ leaving

type Go = { go: () => void }
// A window calls its listeners in the order they came, so this one is added before the router adds its own.
let stepped: ((e: PopStateEvent) => void) | undefined
window.addEventListener('popstate', (e) => stepped?.(e))
function AskToLeave({ stay, leave }: { stay: () => void; leave: () => void }) {
  const text = useRef<HTMLParagraphElement>(null)
  // Not on a button: the Enter that brought this up is still on its way, and would press it.
  useEffect(() => text.current?.focus(), [])
  return (
    <Dialog title="Leave without a report?" close={stay}>
      <p ref={text} tabIndex={-1}>
        What you chose here will be lost.
      </p>
      <div className="row">
        <button className="primary" onClick={stay}>
          Stay
        </button>
        <button onClick={leave}>Leave</button>
      </div>
    </Dialog>
  )
}
/** Asks before the page is left by a link, by Back or by anything else that moves the portal. */
function useLeaving(unsaved: boolean) {
  const { navigator } = useContext(UNSAFE_NavigationContext),
    [wanted, want] = useState<Go>(),
    sure = useRef(false)
  useEffect(() => {
    if (!unsaved) return
    sure.current = false
    const here = location.pathname,
      { push, replace } = navigator,
      place = () => Number(window.history.state?.idx ?? 0)
    let at = place(),
      returning = false
    const guard =
      (move: typeof push): typeof push =>
      (to, state, options) => {
        const go = () => move.call(navigator, to, state, options),
          path = typeof to === 'string' ? new URL(to, location.href).pathname : (to.pathname ?? here)
        if (path !== here && !sure.current) return want({ go })
        go()
        at = place()
      }
    navigator.push = guard(push)
    navigator.replace = guard(replace)
    const back = (e: PopStateEvent) => {
      if (returning) {
        returning = false
        e.stopImmediatePropagation()
        return
      }
      const steps = place() - at
      if (sure.current || location.pathname === here || !steps) {
        at = place()
        return
      }
      // The address has changed already. It is put back, and the question is asked from here.
      e.stopImmediatePropagation()
      returning = true
      window.history.go(-steps)
      want({ go: () => window.history.go(steps) })
    }
    const unload = (e: BeforeUnloadEvent) => e.preventDefault()
    stepped = back
    window.addEventListener('beforeunload', unload)
    return () => {
      navigator.push = push
      navigator.replace = replace
      stepped = undefined
      window.removeEventListener('beforeunload', unload)
    }
  }, [unsaved, navigator])
  return (
    wanted && (
      <AskToLeave
        stay={() => want(undefined)}
        leave={() => {
          sure.current = true
          want(undefined)
          wanted.go()
        }}
      />
    )
  )
}

// ------------------------------------------------------------------ a chat

type Reading = {
  c: T.AppendixChoice
  was?: Chosen
  reason: Slot
  reasoned: boolean
  close: () => void
  save: (chat: NonNullable<T.CustomAppendix['chat']>, range: Range | null, count: number) => void
}
const messagesOf = (id: string, offset: number, limit: number) =>
  '/items/' + id + '/messages?' + new URLSearchParams({ limit: String(limit), offset: String(offset) })
function ChatReader({ c, was, reason, reasoned, close, save }: Reading) {
  const chat = c.chat!,
    [range, setRange] = useState(was?.range ?? null),
    [open, setOpen] = useState(false), // the first message is set and the last one is not
    [speakers, setSpeakers] = useState(() => new Set(was?.chat?.speakers ?? chat.speakers.map((s) => s.key))),
    [names, setNames] = useState(was?.chat?.show_incidental ?? false),
    [offset, go] = useState(() => Math.floor((was?.range?.from.at ?? 0) / pageOf) * pageOf),
    [cursor, setCursor] = useState(0),
    list = useRef<HTMLDivElement>(null),
    sought = useRef(false),
    act = useAction(),
    r = useData<T.Page<T.ChatMessage>>(messagesOf(c.item_id, offset, pageOf), true, { keep: true }),
    rows = r.data?.rows ?? [],
    total = r.data?.total ?? chat.messages,
    mask = masks(c),
    everyone = speakers.size === chat.speakers.length,
    wanted = [...speakers].sort().join('\n')
  // Who spoke between two messages is only known by reading them. It stops where the limit is passed.
  const counted = useQuery({
    queryKey: ['messages chosen', c.item_id, range?.from.at, range?.to.at, wanted],
    enabled: !!range && !everyone && !!speakers.size,
    queryFn: async () => {
      let n = 0
      for (let at = range!.from.at; at <= range!.to.at && n <= mostMessages; at += 200) {
        const part = await request<T.Page<T.ChatMessage>>(
          messagesOf(c.item_id, at, Math.min(200, range!.to.at - at + 1)),
        )
        n += part.rows.filter((m) => speakers.has(m.speaker_key)).length
        if (!part.rows.length) break
      }
      return n
    },
  })
  const count = !speakers.size
      ? 0
      : everyone
        ? range
          ? range.to.at - range.from.at + 1
          : chat.messages
        : range
          ? counted.data
          : chat.speakers.filter((s) => speakers.has(s.key)).reduce((n, s) => n + s.messages, 0),
    over = (count ?? 0) > mostMessages,
    stopped = over && !!range && !everyone,
    hidden = chat.speakers.filter((s) => s.mask && speakers.has(s.key)),
    shown = names && !!hidden.length
  const within = (at: number) => !range || (at >= range.from.at && at <= range.to.at)
  function pick(m: T.ChatMessage, at: number) {
    const end = { seq: m.seq, at }
    if (!range || !open) {
      setRange({ from: end, to: end })
      setOpen(true)
    } else {
      setRange(at < range.from.at ? { from: end, to: range.from } : { from: range.from, to: end })
      setOpen(false)
    }
  }
  function show(at: number) {
    go(at)
    setCursor(0)
    list.current?.scrollTo(0, 0)
  }
  function keys(e: KeyboardEvent<HTMLDivElement>) {
    const to = { ArrowDown: cursor + 1, ArrowUp: cursor - 1, Home: 0, End: rows.length - 1 }[e.key]
    if (to === undefined || !rows[to]) return
    e.preventDefault()
    setCursor(to)
    list.current?.querySelectorAll<HTMLElement>('[role=option]')[to]?.focus()
  }
  // Messages come in order, so the day is found by halving.
  async function jump(day: string) {
    let low = 0,
      high = Math.ceil(total / pageOf) - 1
    while (low < high) {
      const middle = Math.ceil((low + high) / 2),
        { rows } = await request<T.Page<T.ChatMessage>>(messagesOf(c.item_id, middle * pageOf, pageOf)),
        first = rows.find((m) => m.at)?.at
      if (first && first.slice(0, 10) < day) low = middle
      else high = middle - 1
    }
    const { rows } = await request<T.Page<T.ChatMessage>>(messagesOf(c.item_id, low * pageOf, pageOf)),
      on = rows.findIndex((m) => m.at && m.at.slice(0, 10) >= day)
    sought.current = true
    go(low * pageOf)
    setCursor(Math.max(0, on))
  }
  // The page that was jumped to may still be on its way.
  useEffect(() => {
    if (!sought.current || r.isPending || r.isPlaceholderData) return
    sought.current = false
    list.current?.querySelectorAll<HTMLElement>('[role=option]')[cursor]?.focus()
  })
  const text =
    count === undefined
      ? 'Counting...'
      : (stopped ? 'More than ' + mostMessages : count.toLocaleString('en-GB')) +
        ' of ' +
        many(chat.messages, 'message') +
        ' chosen. At most ' +
        mostMessages +
        '.'
  return (
    <Dialog roomy title={c.title} close={close}>
      <div className="row">
        <button
          aria-pressed={!range && everyone}
          onClick={() => {
            setRange(null)
            setOpen(false)
            setSpeakers(new Set(chat.speakers.map((s) => s.key)))
          }}
        >
          Everything
        </button>
        <label className="jump">
          Jump to date
          <input
            type="date"
            onChange={(e) => {
              const day = e.target.value
              if (day) void act.run(() => jump(day), false)
            }}
          />
        </label>
      </div>
      {act.note}
      <fieldset>
        <legend>Speakers</legend>
        <div className="picklist voices">
          {chat.speakers.map((s) => (
            <label key={s.key}>
              <input
                type="checkbox"
                checked={speakers.has(s.key)}
                onChange={(e) => {
                  const next = new Set(speakers)
                  if (e.target.checked) next.add(s.key)
                  else next.delete(s.key)
                  setSpeakers(next)
                }}
              />
              <code>{(!names && s.mask) || s.name}</code>
              {s.mask && <small>Not a subject</small>}
              <small className="end">{s.messages.toLocaleString('en-GB')}</small>
            </label>
          ))}
        </div>
      </fieldset>
      {!!mask.size && (
        <div className="stack asked">
          <label>
            <input type="checkbox" checked={names} onChange={(e) => setNames(e.target.checked)} />
            Show their names
          </label>
          {shown && reason}
        </div>
      )}
      <div>
        <div className="between">
          <h3 id="between">{open ? 'Now choose the last message' : 'Choose a first and a last message'}</h3>
          {range && (
            <button
              className="text"
              onClick={() => {
                setRange(null)
                setOpen(false)
              }}
            >
              Clear
            </button>
          )}
        </div>
        <ProblemNote error={r.error} retry={() => void r.refetch()} />
        {r.isPending && <Loading />}
        <div
          ref={list}
          role="listbox"
          aria-multiselectable="true"
          aria-labelledby="between"
          aria-busy={r.isPlaceholderData}
          className={'said' + (r.isPlaceholderData ? ' refreshing' : '')}
          onKeyDown={keys}
        >
          {rows.map((m, n) => {
            const at = offset + n,
              taken = within(at) && speakers.has(m.speaker_key),
              end = range && (at === range.from.at ? 'First' : at === range.to.at ? 'Last' : '')
            return (
              <div
                key={m.seq}
                role="option"
                aria-selected={taken}
                tabIndex={n === cursor ? 0 : -1}
                onClick={() => pick(m, at)}
                onFocus={() => setCursor(n)}
                onKeyDown={(e) => {
                  if (e.key !== 'Enter' && e.key !== ' ') return
                  e.preventDefault()
                  pick(m, at)
                }}
              >
                <code>
                  {names ? m.speaker : (mask.get(m.speaker_key) ?? (m.incidental ? 'Speaker' : m.speaker))}
                </code>
                <small>{m.at ? stamp(m.at) : 'No time'}</small>
                {end && <b>{end}</b>}
                <p>{m.body}</p>
              </div>
            )
          })}
        </div>
        {total > pageOf && (
          <div className="row pager">
            <button disabled={!offset} onClick={() => show(offset - pageOf)}>
              Previous
            </button>
            {offset + 1} to {Math.min(total, offset + pageOf)} of {total.toLocaleString('en-GB')}
            <button disabled={offset + pageOf >= total} onClick={() => show(offset + pageOf)}>
              Next
            </button>
          </div>
        )}
      </div>
      <div className="between readerfoot">
        <div>
          <p role="status" className={over ? 'due' : ''}>
            {text}
          </p>
          <ProblemNote error={counted.error ? failure('They could not be counted.') : null} />
        </div>
        <button
          className="primary"
          disabled={!count || over || (shown && !reasoned)}
          onClick={() =>
            save(
              {
                from_seq: range?.from.seq ?? null,
                to_seq: range?.to.seq ?? null,
                speakers: everyone ? null : chat.speakers.map((s) => s.key).filter((k) => speakers.has(k)),
                show_incidental: shown,
              },
              range,
              count!,
            )
          }
        >
          {was ? 'Change' : 'Add to the report'}
        </button>
      </div>
    </Dialog>
  )
}

// ------------------------------------------------------------------ what can be added

const groups = {
  pictures: 'Pictures and branding',
  chats: 'Chats',
  texts: 'Texts and files',
  matches: 'Dump matches',
}
type Group = keyof typeof groups
const groupOf = (c: T.AppendixChoice): Group =>
  c.kind === 'IMAGE'
    ? 'pictures'
    : c.kind === 'CHAT'
      ? 'chats'
      : c.kind === 'DUMP_MATCH'
        ? 'matches'
        : 'texts'
const gist = (c: T.AppendixChoice) => (c.kind === 'LINK' ? defang(c.excerpt) : c.excerpt)
const first = 60
function Card({
  c,
  letter,
  full,
  usual,
  on,
}: {
  c: T.AppendixChoice
  letter?: string
  full: boolean
  usual: T.Tlp
  on: () => void
}) {
  const picture = groupOf(c) === 'pictures'
  return (
    <li className={letter ? 'choice taken' : 'choice'}>
      <button
        aria-label={c.title}
        aria-pressed={c.chat ? undefined : !!letter}
        aria-haspopup={c.chat ? 'dialog' : undefined}
        disabled={full && !letter}
        onClick={on}
      >
        {picture && (
          <span className="plate">
            <Shot i={{ id: c.item_id, has_image: c.has_image, processing: 'DONE' }} />
          </span>
        )}
        <strong>
          <ItemTitle title={c.title} />
        </strong>
        {c.chat ? (
          <span className="gist">
            {many(c.chat.messages, 'message')}, {many(c.chat.speakers.length, 'speaker')}
          </span>
        ) : (
          !picture && !!c.excerpt && <span className="gist">{gist(c)}</span>
        )}
        {letter && (
          <b className="letter" aria-hidden="true">
            {letter}
          </b>
        )}
      </button>
      <div className="row metadata">
        <KindIcon kind={c.kind} branding={c.branding} />
        <small>{date(c.occurred_at ?? c.captured_at)}</small>
        {c.classification !== usual && <TlpChip value={c.classification} />}
        {c.cited && <small>Used by a claim</small>}
      </div>
    </li>
  )
}
function Picker({
  choices,
  letters,
  usual,
  on,
}: {
  choices: T.AppendixChoice[]
  letters: Map<string, string>
  usual: T.Tlp
  on: (c: T.AppendixChoice) => void
}) {
  const { label } = useSession(),
    [words, find] = useState(''),
    [cited, only] = useState(false),
    [wanted, want] = useState<Group | ''>(''),
    [more, all] = useState<Partial<Record<Group, number>>>({}),
    full = letters.size >= mostAppendices,
    q = words.trim().toLowerCase()
  const found = choices.filter(
      (c) =>
        (!cited || c.cited) &&
        (!q ||
          [
            c.title,
            gist(c),
            label('kind', c.kind),
            c.branding ? label('branding', c.branding) : '',
            ...(c.chat?.speakers ?? []).filter((s) => !s.mask).map((s) => s.name),
          ].some((s) => s.toLowerCase().includes(q))),
    ),
    by = Map.groupBy(found, groupOf),
    here = (Object.keys(groups) as Group[]).filter((g) => choices.some((c) => groupOf(c) === g))
  if (!choices.length) return <Empty>No accepted evidence in this version</Empty>
  return (
    <div className="stack">
      <div className="row">
        <input
          type="search"
          className="grow"
          aria-label="Search the evidence"
          placeholder="Search the evidence"
          value={words}
          onChange={(e) => find(e.target.value)}
        />
        <button aria-pressed={cited} onClick={() => only(!cited)}>
          Used by a claim
        </button>
      </div>
      {here.length > 1 && (
        <div className="row kinds" role="group" aria-label="Kind">
          <button aria-pressed={!wanted} onClick={() => want('')}>
            All {found.length}
          </button>
          {here.map((g) => (
            <button key={g} aria-pressed={wanted === g} onClick={() => want(g)}>
              {groups[g]} {by.get(g)?.length ?? 0}
            </button>
          ))}
        </div>
      )}
      {full && <p className="warning">{mostAppendices} appendices are the most a report can hold.</p>}
      <div className="shelf" tabIndex={0} role="group" aria-label="Evidence">
        {here
          .filter((g) => (!wanted || g === wanted) && by.has(g))
          .map((g) => {
            const rows = by.get(g)!,
              n = more[g] ?? first
            return (
              <section key={g}>
                <h3>{groups[g]}</h3>
                <ul className={'choices ' + g}>
                  {rows.slice(0, n).map((c) => (
                    <Card
                      key={c.item_id}
                      c={c}
                      letter={letters.get(c.item_id)}
                      full={full}
                      usual={usual}
                      on={() => on(c)}
                    />
                  ))}
                </ul>
                {rows.length > n && (
                  <button onClick={() => all({ ...more, [g]: n + first })}>
                    Show {Math.min(first, rows.length - n)} more
                  </button>
                )}
              </section>
            )
          })}
        {!(wanted ? by.has(wanted) : found.length) && (
          <Empty
            clear={() => {
              find('')
              only(false)
              want('')
            }}
          >
            No results
          </Empty>
        )}
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ what was added

type Row = Chosen & { c: T.AppendixChoice }
const told = (x: Row) =>
  x.chat
    ? many(x.count, 'message') +
      (x.count < x.c.chat!.messages ? ' of ' + x.c.chat!.messages.toLocaleString('en-GB') : '') +
      (x.chat.show_incidental ? ', all names shown' : '')
    : ''
function ChosenList({
  rows,
  set,
  remove,
  edit,
}: {
  rows: Row[]
  set: (change: (now: Chosen[]) => Chosen[]) => void
  remove: (id: string) => void
  edit: (c: T.AppendixChoice) => void
}) {
  const [held, hold] = useState<string>(),
    [said, say] = useState(''),
    list = useRef<HTMLOListElement>(null),
    shown = rows.map((x) => x.item_id).join()
  // `to` is a place among the rows that are shown.
  function move(id: string, to: number) {
    const next = rows[to]?.item_id
    if (!next || next === id) return
    set((now) => {
      const rest = now.filter((x) => x.item_id !== id),
        at = now.findIndex((x) => x.item_id === next)
      return [...rest.slice(0, at), now.find((x) => x.item_id === id)!, ...rest.slice(at)]
    })
    say(rows.find((x) => x.item_id === id)!.c.title + ' is now appendix ' + letterOf(to))
  }
  const focus = useRef<string>('')
  // A button that has nowhere left to go hands the keyboard to the other one.
  useEffect(() => {
    if (!focus.current) return
    const [id, way] = focus.current.split(' '),
      own = [...(list.current?.children ?? [])].find((x) => (x as HTMLElement).dataset.id === id),
      button = own?.querySelector<HTMLButtonElement>('[data-way=' + way + ']')
    focus.current = ''
    ;(button?.disabled ? own?.querySelector<HTMLButtonElement>('[data-way]:not(:disabled)') : button)?.focus()
  }, [shown])
  return (
    <>
      <ol className="chosen" ref={list} aria-label="Chosen appendices">
        {rows.map((x, n) => {
          const { c } = x,
            letter = letterOf(n)
          return (
            <li
              key={x.item_id}
              data-id={x.item_id}
              className={held === x.item_id ? 'held' : ''}
              onDragOver={(e) => {
                if (!held) return
                e.preventDefault()
                const from = rows.findIndex((y) => y.item_id === held),
                  box = e.currentTarget.getBoundingClientRect(),
                  low = e.clientY > box.top + box.height / 2
                if (from < n ? low : from > n && !low) move(held, n)
              }}
              onDrop={(e) => e.preventDefault()}
            >
              <span
                className="grip"
                title="Drag to order"
                aria-hidden="true"
                draggable
                onDragStart={(e) => {
                  e.dataTransfer.effectAllowed = 'move'
                  e.dataTransfer.setData('text/plain', c.title)
                  e.dataTransfer.setDragImage(e.currentTarget.parentElement!, 12, 24)
                  hold(x.item_id)
                }}
                onDragEnd={() => hold(undefined)}
              >
                ⠿
              </span>
              <b className="letter">{letter}</b>
              <div className="what">
                <ItemLink i={{ id: x.item_id, title: c.title }} />
                <small>{told(x) || <KindIcon kind={c.kind} branding={c.branding} />}</small>
              </div>
              <input
                aria-label={'Note for appendix ' + letter}
                placeholder="Note"
                value={x.note}
                onChange={(e) => {
                  const note = e.target.value
                  set((now) => now.map((y) => (y.item_id === x.item_id ? { ...y, note } : y)))
                }}
              />
              <div className="row">
                {c.chat && (
                  <button className="text" aria-label={'Choose messages, ' + c.title} onClick={() => edit(c)}>
                    Messages
                  </button>
                )}
                {(['Up', 'Down'] as const).map((way) => (
                  <button
                    key={way}
                    data-way={way}
                    aria-label={way + ', ' + c.title}
                    disabled={way === 'Up' ? !n : n === rows.length - 1}
                    onClick={() => {
                      focus.current = x.item_id + ' ' + way
                      move(x.item_id, n + (way === 'Up' ? -1 : 1))
                    }}
                  >
                    {way}
                  </button>
                ))}
                <button
                  className="icon"
                  aria-label={'Remove ' + c.title}
                  title="Remove"
                  onClick={() => remove(x.item_id)}
                >
                  <Icon name="close" />
                </button>
              </div>
            </li>
          )
        })}
      </ol>
      <span role="status" className="hidden">
        {said}
      </span>
    </>
  )
}

// ------------------------------------------------------------------ templates

// What two kinds of reader usually need. A restricted section is never ticked by either: somebody has to say why it is in.
// A court follows the money, so its bundle has the payments. A SOC matches on the wallets, which are among the identifiers,
// and is not handed who paid whom.
const starting: { name: string; parts: T.ReportPart[]; cited: boolean }[] = [
  {
    name: 'Court bundle',
    parts: [
      'SUMMARY',
      'KEY_JUDGEMENTS',
      'IDENTIFIERS',
      'TIMELINE',
      'PAYMENTS',
      'GROUPS',
      'CAPABILITY',
      'ATTRIBUTION',
      'GAPS',
      'REASONING',
      'SOURCES',
      'IMAGE_DETAILS',
      'REJECTED',
      'CUSTODY',
    ],
    cited: true,
  },
  {
    name: 'SOC handover',
    parts: ['SUMMARY', 'KEY_JUDGEMENTS', 'IDENTIFIERS', 'TIMELINE', 'CAPABILITY', 'GAPS'],
    cited: false,
  },
]
type Words = Pick<T.ReportTemplate, 'recipient' | 'introduction'>
/** What a saved choice keeps besides its parts. Shared with everyone, it keeps them only when they are ticked again. */
function Kept({ words }: { words: Words }) {
  const [shared, share] = useState(false),
    [keep, set] = useState<boolean>()
  return (
    <>
      <label>
        <input
          type="checkbox"
          name="shared"
          checked={shared}
          onChange={(e) => {
            share(e.target.checked)
            set(undefined)
          }}
        />
        Share with everyone
      </label>
      {(words.recipient || words.introduction) && (
        <div className="stack">
          <label>
            <input
              type="checkbox"
              name="words"
              checked={keep ?? !shared}
              onChange={(e) => set(e.target.checked)}
            />
            {shared ? 'Everyone may read this too' : 'Keep this too'}
          </label>
          <dl className="kept" tabIndex={0}>
            {words.recipient && (
              <>
                <dt>Who it is for</dt>
                <dd>{words.recipient}</dd>
              </>
            )}
            {words.introduction && (
              <>
                <dt>Introduction</dt>
                <dd>{words.introduction}</dd>
              </>
            )}
          </dl>
        </div>
      )}
    </>
  )
}
function Templates({
  rows,
  begin,
  apply,
  save,
  holds,
  words,
}: {
  rows: T.ReportTemplate[]
  begin: (s: (typeof starting)[number]) => void
  apply: (t: T.ReportTemplate) => void
  save: (name: string, shared: boolean, words: boolean) => Promise<unknown>
  holds: string
  words: Words
}) {
  return (
    <div className="between templates">
      <div className="row" role="group" aria-label="Starting points">
        {starting.map((s) => (
          <span key={s.name}>
            <button onClick={() => begin(s)}>{s.name}</button>
          </span>
        ))}
      </div>
      <div className="row" role="group" aria-label="Templates">
        {rows.map((t) => (
          <span key={t.id}>
            <button onClick={() => apply(t)}>{t.name}</button>
            {t.shared && <small>Shared</small>}
            {t.mine && (
              <Popup
                title={'Delete ' + t.name}
                label={
                  <>
                    <Icon name="close" />
                    <span className="hidden">Delete {t.name}</span>
                  </>
                }
              >
                {(close) => (
                  <Form
                    label="Delete"
                    done={close}
                    save={() => request('/report-templates/' + t.id, undefined, 'DELETE')}
                  >
                    <p>
                      {t.shared
                        ? 'Nobody can use this template after that.'
                        : 'This template cannot be brought back.'}
                    </p>
                  </Form>
                )}
              </Popup>
            )}
          </span>
        ))}
      </div>
      <Popup label="Save this choice" title="Save this choice">
        {(close) => (
          <Form
            label="Save"
            done={() => {
              announce('Template saved')
              close()
            }}
            save={(v) => save(v.name.trim(), v.shared === 'on', v.words === 'on')}
          >
            <label>
              Name
              <input name="name" required pattern=".*\S.*" maxLength={80} />
            </label>
            <small>{holds}</small>
            <Kept words={words} />
          </Form>
        )}
      </Popup>
    </div>
  )
}

// ------------------------------------------------------------------ the page

const Step = ({ n, children }: { n: number; children: Slot }) => (
  <>
    <span className="stepno">{n}</span> {children}
  </>
)
function Parts({
  rows,
  chosen,
  on,
  reason,
}: {
  rows: T.ReportOptions['parts']
  chosen: Set<T.ReportPart>
  on: (key: T.ReportPart, v: boolean) => void
  reason: Slot
}) {
  const id = useId(),
    asks = rows.find((p) => p.needs_reason && chosen.has(p.key))
  return rows.map((p) => (
    <div key={p.key} className={p.available ? 'part' : 'part off'}>
      <label>
        <input
          type="checkbox"
          checked={chosen.has(p.key)}
          disabled={!p.available}
          aria-describedby={id + p.key}
          onChange={(e) => on(p.key, e.target.checked)}
        />
        {p.label}
      </label>
      <small id={id + p.key}>
        {[
          p.count?.toLocaleString('en-GB'),
          p.available ? p.needs_reason && 'Needs a reason' : p.why || 'Not available',
        ]
          .filter(Boolean)
          .join(' · ')}
      </small>
      {p === asks && reason}
    </div>
  ))
}
// The policy's number of days is not in the contract yet. Until it is, the length of the lock is told once it is known.
function lockOf(meta: T.Meta) {
  const days = (meta.policy as { report_days?: number }).report_days
  return !days
    ? 'It is locked once it is made.'
    : 'It is locked for ' + (days % 365 ? many(days, 'day') : many(days / 365, 'year')) + '.'
}
function Builder({ v, o }: { v: T.VersionDetail; o: T.ReportOptions }) {
  const { meta, label } = useSession(),
    [title, setTitle] = useState(() => v.profile.display_name.slice(0, 120).replace(/⟦[^⟧]*$/, '')),
    [recipient, setRecipient] = useState(''),
    [introduction, setIntroduction] = useState(''),
    [keys, setKeys] = useState(() => o.parts.filter((p) => p.on).map((p) => p.key)),
    [reason, setReason] = useState(''),
    [picked, setPicked] = useState<Chosen[]>([]),
    [reading, read] = useState<T.AppendixChoice>(),
    [unfolded, unfold] = useState(false),
    [made, done] = useState<T.ReportRow>(),
    [news, tell] = useState(''),
    act = useAction(),
    titleField = useRef<HTMLInputElement>(null),
    page = useRef<HTMLDivElement>(null),
    result = useRef<HTMLDivElement>(null)
  const byId = useMemo(() => new Map(o.appendices.map((c) => [c.item_id, c])), [o]),
    rows = picked.flatMap((x): Row[] => {
      const c = byId.get(x.item_id)
      return c ? [{ ...x, c }] : []
    }),
    letters = new Map(rows.map((x, n) => [x.item_id, letterOf(n)])),
    parts = o.parts.filter((p) => p.available && keys.includes(p.key)),
    left = o.parts.filter((p) => p.available && !keys.includes(p.key) && p.count !== 0),
    restricted = parts.filter((p) => p.needs_reason).map((p) => p.label.toLowerCase()),
    named = rows.some((x) => x.chat?.show_incidental),
    asked = [...restricted, ...(named ? ['the names'] : [])],
    tlp =
      levels[
        Math.max(...[o.classification, ...rows.map((x) => x.c.classification)].map((c) => levels.indexOf(c)))
      ],
    working = v.state === 'WORKING'
  const body: T.CustomReport = {
      title: title.trim(),
      recipient: recipient.trim(),
      introduction: introduction.trim(),
      parts: parts.map((p) => p.key),
      reason: restricted.length || named ? reason.trim() : null,
      appendices: rows.map(({ item_id, note, chat }) => ({ item_id, note: note.trim(), chat })),
    },
    now = JSON.stringify(body),
    [kept, keep] = useState(now),
    leaving = useLeaving(now !== kept)
  const why = (things: string[]) => (
    <label className="why">
      Why include {listed(things)}?
      <textarea value={reason} onChange={(e) => setReason(e.target.value)} required />
    </label>
  )
  const missing =
    body.title.length < 3
      ? { text: 'Write a title', go: () => titleField.current?.focus() }
      : body.reason === ''
        ? {
            text: 'Say why ' + listed(asked) + (asked.length > 1 || named ? ' are' : ' is') + ' included',
            go: () => page.current?.querySelector<HTMLElement>('.why textarea')?.focus(),
          }
        : !parts.length && !rows.length
          ? {
              text: 'Choose a part or an appendix',
              go: () => page.current?.querySelector<HTMLElement>('.part input:enabled')?.focus(),
            }
          : undefined
  useEffect(() => {
    if (made) result.current?.focus({ preventScroll: true })
  }, [made])
  const add = (c: T.AppendixChoice, chat: Chosen['chat'], range: Range | null, count: number) =>
    setPicked((now) =>
      now.some((x) => x.item_id === c.item_id)
        ? now.map((x) => (x.item_id === c.item_id ? { ...x, chat, range, count } : x))
        : [...now, { item_id: c.item_id, note: '', chat, range, count }],
    )
  const remove = (id: string) => setPicked((now) => now.filter((x) => x.item_id !== id))
  function choose(c: T.AppendixChoice) {
    if (c.chat) read(c)
    else if (letters.has(c.item_id)) remove(c.item_id)
    else add(c, null, null, 0)
  }
  // The kinds a template holds bring what the profile's claims rest on, and for branding every picture. It can all be taken out again.
  function apply(t: T.ReportTemplate) {
    const fits = o.appendices.filter(
        (c) =>
          !letters.has(c.item_id) &&
          (c.branding
            ? t.appendix_kinds.includes('BRANDING')
            : c.cited && t.appendix_kinds.includes(c.kind) && (c.chat?.messages ?? 0) <= mostMessages),
      ),
      fresh = fits.slice(0, mostAppendices - rows.length)
    setKeys(t.parts.filter((k) => o.parts.find((p) => p.key === k)?.available))
    if (t.recipient) setRecipient(t.recipient)
    if (t.introduction) setIntroduction(t.introduction)
    for (const c of fresh)
      add(
        c,
        c.chat ? { from_seq: null, to_seq: null, speakers: null, show_incidental: false } : null,
        null,
        c.chat?.messages ?? 0,
      )
    tell(
      t.name + ' applied. ' + (fresh.length ? many(fresh.length, 'appendix', 'appendices') + ' added.' : ''),
    )
  }
  // Everything the claims rest on, or nothing. What was chosen by hand, with a note or a stretch of a chat, stays.
  function begin(s: (typeof starting)[number]) {
    const mine = picked.filter((x) => x.note.trim() || x.range || x.chat?.show_incidental),
      fits = s.cited
        ? o.appendices.filter((c) => c.cited && !mine.some((x) => x.item_id === c.item_id))
        : [],
      long = fits.filter((c) => (c.chat?.messages ?? 0) > mostMessages),
      fresh = fits.filter((c) => !long.includes(c)).slice(0, mostAppendices - mine.length)
    setKeys(s.parts.filter((k) => o.parts.find((p) => p.key === k)?.available))
    setPicked([
      ...mine,
      ...fresh.map((c) => ({
        item_id: c.item_id,
        note: '',
        chat: c.chat ? { from_seq: null, to_seq: null, speakers: null, show_incidental: false } : null,
        range: null,
        count: c.chat?.messages ?? 0,
      })),
    ])
    tell(
      s.name +
        ' chosen. ' +
        many(mine.length + fresh.length, 'appendix', 'appendices') +
        '.' +
        (long.length
          ? ' Too long to attach whole: ' + long.map((c) => c.title).join(', ') + '. Choose a part of it below.'
          : ''),
    )
  }
  const kinds = [...new Set(rows.map(({ c }) => (c.branding ? 'BRANDING' : c.kind)))]
  const summary = [many(parts.length, 'part'), many(rows.length, 'appendix', 'appendices')].join(', ')
  return (
    <div className="builder" ref={page}>
      <div className="stack">
        {working && <p className="warning">A working copy. Every page is watermarked.</p>}
        <Templates
          rows={o.templates}
          begin={begin}
          apply={apply}
          holds={
            many(parts.length, 'part') +
            (kinds.length
              ? '. Appendices: ' +
                kinds.map((k) => (k === 'BRANDING' ? 'Branding' : label('kind', k))).join(', ')
              : '')
          }
          words={body}
          save={(name, shared, words) =>
            request('/report-templates', {
              name,
              shared,
              parts: body.parts,
              recipient: words ? body.recipient : '',
              introduction: words ? body.introduction : '',
              share_words: shared && words,
              appendix_kinds: kinds,
            })
          }
        />
        <p role="status" className={news ? 'applied' : 'hidden'}>
          {news}
        </p>
        <Panel title={<Step n={1}>Title</Step>}>
          <div className="pad stack">
            <div className="grid">
              <label>
                Title
                <input
                  ref={titleField}
                  required
                  minLength={3}
                  maxLength={120}
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </label>
              <label>
                <span>
                  Who is it for? <small>Optional</small>
                </span>
                <input value={recipient} onChange={(e) => setRecipient(e.target.value)} />
              </label>
            </div>
            <label>
              <span>
                Introduction <small>Optional</small>
              </span>
              <textarea value={introduction} onChange={(e) => setIntroduction(e.target.value)} />
            </label>
          </div>
        </Panel>
        <Panel title={<Step n={2}>Information</Step>}>
          <div className="pad parts">
            {(['STANDARD', 'EXTRA'] as const).map((group) => (
              <fieldset key={group}>
                <legend>{group === 'EXTRA' ? 'Extra' : 'Standard'}</legend>
                <Parts
                  rows={o.parts.filter((p) => p.group === group)}
                  chosen={new Set(parts.map((p) => p.key))}
                  on={(key, v) => setKeys((now) => (v ? [...now, key] : now.filter((k) => k !== key)))}
                  reason={why(asked)}
                />
              </fieldset>
            ))}
          </div>
        </Panel>
        <Panel title={<Step n={3}>Appendices</Step>}>
          <div className="pad stack">
            <Picker choices={o.appendices} letters={letters} usual={o.classification} on={choose} />
            {!!rows.length && (
              <div>
                <h3>In this order</h3>
                <ChosenList rows={rows} set={setPicked} remove={remove} edit={read} />
                {named && !restricted.length && why(asked)}
              </div>
            )}
          </div>
        </Panel>
      </div>
      <section className={unfolded ? 'outline unfolded' : 'outline'} aria-label="Outline">
        <button className="fold" aria-expanded={unfolded} onClick={() => unfold(!unfolded)}>
          <TlpChip value={tlp} /> {summary}
          <Icon name="down" />
        </button>
        <div className="sheets" role="group" aria-label="What it holds" tabIndex={0}>
          <div className="cover">
            <div className="between">
              <TlpChip value={tlp} />
              {working && <span className="chip">Working copy</span>}
            </div>
            <strong>{body.title || 'No title'}</strong>
            {body.recipient && <small>For {body.recipient}</small>}
            <small>
              <bdi>{v.profile.display_name}</bdi>, version {v.number}
            </small>
          </div>
          <h3>Parts</h3>
          {body.introduction || parts.length ? (
            <ol>
              {body.introduction && (
                <li>
                  Introduction <small>Your words</small>
                </li>
              )}
              {parts.map((p) => (
                <li key={p.key}>
                  {p.label} {p.count !== null && <small>{p.count.toLocaleString('en-GB')}</small>}
                </li>
              ))}
            </ol>
          ) : (
            <p className="muted">None</p>
          )}
          <h3>Appendices</h3>
          {rows.length ? (
            <ul className="lettered">
              {rows.map((x) => (
                <li key={x.item_id}>
                  <b>{letters.get(x.item_id)}</b>
                  <span>
                    <ItemTitle title={x.c.title} /> {x.chat && <small>{told(x)}</small>}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">None</p>
          )}
          <h3>Always in it</h3>
          <p className="muted">{o.fixed.join(', ')}</p>
          {!!left.length && (
            <>
              <h3>Printed as left out</h3>
              <p className="muted">{left.map((p) => p.label).join(', ')}</p>
            </>
          )}
        </div>
        <div className="stack make">
          {made && now === kept ? (
            <div className="success stack" ref={result} tabIndex={-1}>
              <strong>Report made</strong>
              <code>{made.filename}</code>
              <span>
                <TlpChip value={made.classification} /> Locked until {date(made.locked_until)}
              </span>
              <div className="row">
                <Download path={'/reports/' + made.id + '/download'} filename={made.filename}>
                  Download
                </Download>
                <Link to={urlFor(v.profile) + '?tab=reports'}>All reports</Link>
              </div>
            </div>
          ) : (
            <>
              <p className="does">
                <span>
                  PDF, {label('classification', tlp)}, {summary}.
                </span>{' '}
                {lockOf(meta)}
              </p>
              {missing && (
                <button
                  className="text"
                  onClick={() => {
                    unfold(false)
                    missing.go()
                  }}
                >
                  {missing.text}
                </button>
              )}
              {act.note}
              <div className="row">
                <button
                  className="primary"
                  disabled={!!missing || act.busy}
                  aria-busy={act.busy}
                  onClick={() =>
                    act.run(async () => {
                      const row = await request<T.ReportRow>('/versions/' + v.id + '/reports/custom', body)
                      keep(now)
                      done(row)
                    })
                  }
                >
                  Make report
                </button>
                <span role="status" className="row">
                  {act.busy && (
                    <>
                      <progress aria-label="Making the report" /> Making it...
                    </>
                  )}
                </span>
              </div>
            </>
          )}
        </div>
      </section>
      {reading && (
        <ChatReader
          c={reading}
          was={picked.find((x) => x.item_id === reading.item_id)}
          reason={why([...restricted, 'the names'])}
          reasoned={!!reason.trim()}
          close={() => read(undefined)}
          save={(chat, range, count) => {
            add(reading, chat, range, count)
            read(undefined)
          }}
        />
      )}
      {leaving}
    </div>
  )
}
/** Freezes the page as it stands and opens the builder on that. The result carries a watermark. */
export function WorkingCopy({ p, children }: { p: T.ProfileRef; children: Slot }) {
  const nav = useNavigate()
  return (
    <Action
      doIt={async () => {
        const v = await request<T.Version>('/profiles/' + p.id + '/versions/working', {})
        nav('/versions/' + v.id + '/report')
      }}
    >
      {children}
    </Action>
  )
}
/** The way in from a profile: its finished version, or a working copy when there is none. */
export function CustomReport({ a }: { a: T.ProfilePage }) {
  const version = a.versions.find((v) => v.state === 'COMPLETE')
  if (version)
    return (
      <Link className="button" to={'/versions/' + version.id + '/report'}>
        Custom report
      </Link>
    )
  return (
    <Popup label="Custom report" title="Custom report">
      {() => (
        <>
          <p>There is no finished version. A working copy can be used, and every page is watermarked.</p>
          <WorkingCopy p={a.profile}>Use a working copy</WorkingCopy>
        </>
      )}
    </Popup>
  )
}
export function ReportBuilder() {
  const { id } = useParams(),
    { write } = useSession()
  if (!write) return <ProblemNote error={failure('There is nothing here, or it is not yours to open')} />
  return (
    <Data<T.VersionDetail> path={'/versions/' + id}>
      {(v) => (
        <>
          <Heading>Custom report</Heading>
          <div className="row under">
            <ProfileLink p={v.profile} />
            <Link to={'/versions/' + v.id}>Version {v.number}</Link>
            <small>{stamp(v.created_at)}</small>
          </div>
          {v.state === 'COMPLETE' || v.state === 'WORKING' ? (
            <Data<T.ReportOptions> path={'/versions/' + v.id + '/report-options'}>
              {(o) => <Builder key={v.id} v={v} o={o} />}
            </Data>
          ) : (
            <div className="stack">
              <p className="warning">
                This version is not finished. A working copy can be used, and every page is watermarked.
              </p>
              <div>
                <WorkingCopy p={v.profile}>Use a working copy</WorkingCopy>
              </div>
            </div>
          )}
        </>
      )}
    </Data>
  )
}
