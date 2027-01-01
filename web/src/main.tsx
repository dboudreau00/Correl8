import { useEffect, useMemo, useState, useRef } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Link, NavLink, Route, Routes, useNavigate, useLocation } from 'react-router'
import { QueryClientProvider, useQuery } from '@tanstack/react-query'
import type * as T from '../contract/types'
import {
  Action,
  cache,
  Context,
  Data,
  Dialog,
  Empty,
  Form,
  Heading,
  Icon,
  Loading,
  Panel,
  ProblemNote,
  request,
  TlpChip,
  ItemTitle,
  plain,
  refresh,
  useData,
  useDebounce,
  useParamsState,
  useSession,
  urlFor,
  ProfileLink,
  ItemLink,
  date,
  Identifier,
  KindIcon,
  type Slot,
  failure,
  kept,
  type Next,
  Age,
  useTitle,
  type Problem,
} from './core'
import './style.css'
import { Registry, CreateProfile } from './Registry'
import { AddToProfile } from './Money'
import { Profile } from './Profile'
import { Intake, useIntake } from './Intake'
import { excerpt, ItemDrawer, Line, typing, uncounted, Undoing } from './Items'
import { ExpiringSoon } from './Kept'
import { Events, EventPage, NewEvent, Evidence } from './Queues'
import { Reports, Review } from './Reports'
import { ReportBuilder } from './ReportBuilder'
import { ImportPage } from './Groups'
import { ComparePage } from './Analysis'
import { Users, Activity, Settings } from './Admin'
import { AlertLink, LedgerNotice } from './Audit'
import { Password, Theme } from './Account'
import { FirstSteps, useFirstSteps, useLanding } from './FirstSteps'
import { Help } from './Help'
import { SharedPage, Sharing } from './Sharing'
// A file that misses its place must never take the page away. What can take it says so after this.
for (const name of ['dragover', 'drop'] as const)
  window.addEventListener(
    name,
    (e) => {
      if (!e.dataTransfer?.types.includes('Files')) return
      e.preventDefault()
      e.dataTransfer.dropEffect = 'none'
    },
    true,
  )
// Words that start with a letter, two at most: "Ana Moss (demo)" is AM.
const initials = (name: string) =>
  (name.match(/(?<=^|\s)\p{L}/gu) ?? ['?']).slice(0, 2).join('').toUpperCase()
function Logo() {
  return (
    <span className="brand" role="img" aria-label="Correl8">
      <svg viewBox="0 0 64 64" aria-hidden="true">
        <use href="/logo.svg#mark" />
      </svg>
      <svg viewBox="64 0 256 64" aria-hidden="true">
        <use href="/logo.svg#name" />
      </svg>
    </span>
  )
}
function Credentials({ recover, email }: { recover: boolean; email?: string }) {
  const [shown, show] = useState(false)
  return (
    <>
      <label>
        Email
        <input
          name="email"
          type="email"
          autoComplete="username"
          required
          readOnly={!!email}
          defaultValue={email}
        />
      </label>
      <label>
        Password
        <input
          type={shown ? 'text' : 'password'}
          name="password"
          autoComplete="current-password"
          required
        />
      </label>
      <button type="button" className="text" onClick={() => show(!shown)}>
        {shown ? 'Hide password' : 'Show password'}
      </button>
      <label>
        {recover ? 'Recovery code' : 'Code'}
        <input
          name="code"
          key={String(recover)}
          required
          inputMode={recover ? 'text' : 'numeric'}
          pattern={recover ? undefined : '[0-9]{6}'}
          autoComplete="one-time-code"
          aria-describedby="code-help"
        />
      </label>
      <small id="code-help">
        {recover
          ? 'One of the codes you were given with your account'
          : '6 digits from your authenticator app'}
      </small>
    </>
  )
}
function Login({ forced = false }: { forced?: boolean }) {
  const [change, set] = useState(forced || sessionStorage.change === 'true'),
    [recover, toggle] = useState(false),
    // Typed a moment ago, so the change does not ask for it again. It is never kept anywhere else.
    [typed, type] = useState<string>(),
    nav = useNavigate()
  useTitle(change ? 'Choose a new password' : 'Sign in')
  const finish = () => {
    cache.clear()
    const dest = sessionStorage.returnTo
    sessionStorage.clear()
    nav(dest?.startsWith('/') && !dest.startsWith('//') ? dest : '/', { replace: true })
  }
  return (
    <main className="login">
      <section className="panel stack">
        <Logo />
        <h1>{change ? 'Choose a new password' : 'Sign in'}</h1>
        {change ? (
          <>
            <Password done={finish} current={typed} />
            <button
              className="text"
              onClick={() => {
                sessionStorage.removeItem('change')
                type(undefined)
                set(false)
              }}
            >
              Sign in again
            </button>
          </>
        ) : (
          <>
            <Form
              label="Sign in"
              quiet
              save={async (v) => {
                const me = await request<T.Me>('/auth/sign-in', v)
                if (me.user.must_change_password) {
                  type(v.password)
                  set(true)
                } else finish()
              }}
            >
              <Credentials recover={recover} />
            </Form>
            <button className="text" onClick={() => toggle(!recover)}>
              {recover ? 'Use a six-digit code' : 'Use a recovery code'}
            </button>
          </>
        )}
      </section>
    </main>
  )
}
type Asked = { resolve: () => void; reject: () => void }
// A question a request asks while the page stays as it is. Closing it gives the request its refusal.
function useAsked(name: string) {
  const [pending, set] = useState<Asked>()
  useEffect(() => {
    function listener(e: Event) {
      e.preventDefault()
      set((e as CustomEvent).detail)
    }
    window.addEventListener(name, listener)
    return () => window.removeEventListener(name, listener)
  }, [name])
  return (
    pending && {
      answered: () => {
        set(undefined)
        pending.resolve()
      },
      close: () => {
        set(undefined)
        pending.reject()
      },
    }
  )
}
function ConfirmCode() {
  const asked = useAsked('confirm-code')
  return (
    asked && (
      <Dialog title="Confirm with a code" close={asked.close}>
        <Form label="Confirm" quiet save={(v) => request('/auth/confirm', v)} done={asked.answered}>
          <label>
            Six-digit code
            <input
              required
              inputMode="numeric"
              name="code"
              pattern="[0-9]{6}"
              autoComplete="one-time-code"
            />
          </label>
        </Form>
      </Dialog>
    )
  )
}
// The session ended while somebody was working. What they typed is still on the page behind this.
function SignInAgain() {
  const asked = useAsked('sign-in-again'),
    { user } = useSession(),
    [recover, toggle] = useState(false)
  return (
    asked && (
      <Dialog title="Your session ended" close={asked.close}>
        <Form label="Sign in" quiet save={(v) => request('/auth/sign-in', v)} done={asked.answered}>
          <Credentials recover={recover} email={user.email} />
        </Form>
        <button className="text" onClick={() => toggle(!recover)}>
          {recover ? 'Use a six-digit code' : 'Use a recovery code'}
        </button>
      </Dialog>
    )
  )
}
// More than the search itself takes: several lines, or a long text. Only the identifiers in it are looked up.
const isPaste = (q: string) => q.includes('\n') || q.length > 200
function useHits(q: string) {
  return useData<T.SearchHits>('/search?q=' + encodeURIComponent(q), q.length >= 2 && !isPaste(q))
}
function Results({
  q,
  active = -1,
  full = false,
  close,
}: {
  q: string
  active?: number
  full?: boolean
  close?: () => void
}) {
  const r = useHits(q),
    { write } = useSession(),
    { change } = useParamsState()
  const long = isPaste(q)
  const ids = useQueryIds(q, long)
  if (r.isError || ids.error)
    return (
      <ProblemNote error={r.error || ids.error} retry={() => void (long ? ids.refetch() : r.refetch())} />
    )
  if (q.trim().length < 2) return <Empty>Enter at least two characters</Empty>
  if (long ? !ids.data : !r.data) return <Loading />
  const h = r.data,
    identifiers = ids.data ?? h?.identifiers ?? []
  const all = '/search?q=' + encodeURIComponent(q)
  let n = 0
  function copyOption() {
    if (full) return
    const i = n++
    return { id: 'hit' + i, selected: i === active }
  }
  function option(content: Slot, to?: string, click?: () => void) {
    const i = n++,
      shared = {
        id: full ? undefined : 'hit' + i,
        role: full ? undefined : 'option',
        'aria-selected': full ? undefined : i === active,
        className: 'hit',
      }
    return to ? (
      <Link key={i} {...shared} to={to} onClick={(e) => plain(e) && close?.()}>
        {content}
      </Link>
    ) : (
      <button
        key={i}
        {...shared}
        onClick={() => {
          close?.()
          click?.()
        }}
      >
        {content}
      </button>
    )
  }
  function group(title: string, rows: Slot[], href?: string, total = rows.length) {
    return rows.length ? (
      <div key={title} role={full ? undefined : 'group'} aria-label={full ? undefined : title}>
        <h3 aria-hidden={!full}>{title}</h3>
        {rows}
        {href &&
          total > rows.length &&
          option('See all ' + total.toLocaleString('en-US'), full ? href : all)}
      </div>
    ) : null
  }
  return (
    <>
      {group(
        'Identifiers',
        identifiers.flatMap((a) => [
          <div className="hitid" key={a.type + a.norm}>
            <Identifier
              a={{ ...a, value: a.norm, belongs_to: a.profiles.length ? '' : a.marked[0]?.belongs_to }}
              copyOption={copyOption()}
            />
            <small>
              {[
                a.unsure && 'Could be this',
                a.items > 0 && 'In ' + a.items + (a.items === 1 ? ' item' : ' items'),
                a.payments.length > 0 && 'In a payment',
                !a.profiles.length && !a.marked.length && !a.payments.length && 'Not on any profile',
              ]
                .filter(Boolean)
                .join(' · ')}
            </small>
          </div>,
          ...a.profiles.map((p) => option(<code>{p.display_name}</code>, urlFor(p))),
          ...a.marked.map((m) =>
            option(
              <>
                <code>{m.profile.display_name}</code>
                <small>{'Says it belongs to ' + m.belongs_to}</small>
              </>,
              urlFor(m.profile) + '?tab=accounts',
            ),
          ),
          ...a.payments.map((x) =>
            option(
              <>
                <code>{x.profile.display_name}</code>
                <small>Payment</small>
              </>,
              urlFor(x.profile) + '?tab=money',
            ),
          ),
          ...(!a.profiles.length && !a.marked.length && !a.payments.length && write
            ? [
                option('Create actor', undefined, () => change({ new: 'actor', identifier: a.value })),
                option('Add to an existing profile', undefined, () =>
                  change({ new: 'identifier', identifier: a.type + ' ' + a.value }),
                ),
              ]
            : []),
        ]),
      )}
      {h &&
        group(
          'Forums',
          h.forums.map((f) =>
            option(
              <>
                <code>{f.profile.display_name}</code>
                <small>{[f.handle, f.uid && 'user ID ' + f.uid].filter(Boolean).join(', ') + ' on ' + f.forum}</small>
              </>,
              urlFor(f.profile) + '?tab=accounts',
            ),
          ),
        )}
      {h && (
        <>
          {(['INDIVIDUAL', 'GROUP'] as const).map((k) => {
            const name = k === 'GROUP' ? 'Groups' : 'Actors'
            return group(
              name,
              h.profiles
                .filter((p) => p.kind === k)
                .map((p) =>
                  option(
                    <>
                      <code>{p.display_name}</code>
                      <TlpChip value={p.classification} />
                      <small>{p.match}</small>
                    </>,
                    urlFor(p),
                  ),
                ),
              '/' + name.toLowerCase() + '?q=' + encodeURIComponent(q),
              k === 'GROUP' ? h.totals.groups : h.totals.actors,
            )
          })}
          {group(
            'Events',
            h.events.map((e) =>
              option(
                <>
                  {e.title}
                  <TlpChip value={e.classification} />
                  <small>{e.summary}</small>
                </>,
                '/events/' + e.id,
              ),
            ),
            '/events?q=' + encodeURIComponent(q),
            h.totals.events,
          )}
          {group(
            'Evidence',
            h.items.map((i) =>
              option(
                <>
                  <ItemTitle title={i.title} />
                  <TlpChip value={i.classification} />
                  <small>{excerpt(i)}</small>
                </>,
                urlFor(i.profile) + '?item=' + i.id,
              ),
            ),
            '/evidence?tab=all&q=' + encodeURIComponent(q),
            h.totals.items,
          )}
        </>
      )}
      {!n && !identifiers.length && <Empty>{long ? 'No identifiers in this text' : 'No results'}</Empty>}
    </>
  )
}

const opened = () => kept<T.ProfileRef>('opened')
function Recent({ active, close }: { active: number; close: () => void }) {
  return (
    <div role="group" aria-label="Recently opened">
      <h3 aria-hidden="true">Recently opened</h3>
      {opened().map((p, i) => (
        <Link
          key={p.id}
          id={'hit' + i}
          role="option"
          aria-selected={i === active}
          className="hit"
          to={urlFor(p)}
          onClick={(e) => plain(e) && close()}
        >
          <code>{p.display_name}</code>
          <TlpChip value={p.classification} />
        </Link>
      ))}
    </div>
  )
}
function useQueryIds(q: string, long: boolean) {
  return useQuery<T.IdentifierHit[], Problem>({
    queryKey: ['identifiers', q],
    enabled: long,
    queryFn: () => request('/search/identifiers', { text: q }),
  })
}
function Search() {
  const [q, set] = useState(''),
    [open, toggle] = useState(false),
    [active, pick] = useState(-1),
    ref = useRef<HTMLInputElement>(null),
    s = useDebounce(q.trim()),
    recent = !q && open && opened().length > 0,
    show = (open && s.length >= 2) || recent,
    { params, change } = useParamsState()
  function input(v: string) {
    set(v)
    toggle(true)
    pick(-1)
  }
  useEffect(() => {
    function shortcut(e: KeyboardEvent) {
      const over = [...document.querySelectorAll('dialog[open]')]
      // From an item that stands open, searching on means leaving it.
      if (
        over.length === 1 &&
        over[0].matches('.drawer') &&
        params.item &&
        e.key === 'k' &&
        (e.ctrlKey || e.metaKey)
      ) {
        e.preventDefault()
        change({ item: '' })
        const wait = (n: number) =>
          setTimeout(() => {
            if (document.querySelector('dialog[open]') && n) wait(n - 1)
            else ref.current?.focus()
          }, 20)
        return void wait(25)
      }
      if (over.length) return
      if (
        (e.key === '/' && !(e.target as Element).matches('input,textarea,select,[contenteditable]')) ||
        (e.key === 'k' && (e.ctrlKey || e.metaKey))
      ) {
        e.preventDefault()
        ref.current?.focus()
        ref.current?.select()
      }
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  })
  const stale = q.trim() !== s.trim()
  const nav = useNavigate()
  // A whole name goes to its profile, if there is one of that name. Anything else goes to the results.
  async function submit() {
    const name = q.trim(),
      path = '/search?q=' + encodeURIComponent(name),
      hits = await cache
        .fetchQuery<T.SearchHits>({ queryKey: [path], queryFn: () => request(path), staleTime: 5000 })
        .catch(() => undefined),
      same = hits?.profiles.filter((p) => p.display_name.toLowerCase() === name.toLowerCase()) ?? []
    nav(same.length === 1 ? urlFor(same[0]) : path)
    if (same.length === 1) set('')
    toggle(false)
  }
  const [compact, size] = useState(innerWidth < 850)
  useEffect(() => {
    function resize() {
      size(innerWidth < 850)
    }
    window.addEventListener('resize', resize)
    return () => window.removeEventListener('resize', resize)
  }, [])
  return (
    <div
      className="search"
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) toggle(false)
      }}
    >
      <Icon name="search" />
      <input
        ref={ref}
        role="combobox"
        aria-label="Search"
        aria-expanded={show}
        aria-autocomplete="list"
        aria-controls={show ? 'hits' : undefined}
        aria-activedescendant={show && active >= 0 ? 'hit' + active : undefined}
        placeholder={compact ? 'Search' : 'Search actors, groups, events, evidence, or paste identifiers'}
        value={q.replace(/\s*\n\s*/g, ' ')}
        onChange={(e) => input(e.target.value)}
        onFocus={() => toggle(true)}
        onPaste={(e) => {
          const text = e.clipboardData.getData('text')
          if (!text.trim().includes('\n')) return
          // The field would run the lines together.
          e.preventDefault()
          input(text.trim())
        }}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            toggle(false)
            pick(-1)
            ref.current?.focus()
          }
          if (['ArrowUp', 'ArrowDown'].includes(e.key)) {
            e.preventDefault()
            toggle(true)
            // The list still answers the words before these. A key pressed now is not meant for it.
            if (stale) return
            const n = document.querySelectorAll('#hits [role=option]').length
            if (n) {
              const i = e.key === 'ArrowUp' ? (Math.max(active, 0) + n - 1) % n : (active + 1) % n
              pick(i)
              document.getElementById('hit' + i)?.scrollIntoView({ block: 'nearest' })
            }
          }
          if (e.key === 'Enter' && q.trim().length >= 2) {
            if (active >= 0 && show && !stale) document.getElementById('hit' + active)?.click()
            else if (!isPaste(q)) void submit()
          } else if (e.key === 'Enter' && recent && active >= 0)
            document.getElementById('hit' + active)?.click()
        }}
      />
      <kbd>Ctrl K</kbd>
      {show && (
        <div
          className="float"
          role="listbox"
          id="hits"
          aria-label="Results"
          onMouseDown={(e) => e.preventDefault()}
        >
          {recent ? (
            <Recent active={active} close={() => toggle(false)} />
          ) : (
            <Results
              q={s}
              active={active}
              close={() => {
                set('')
                toggle(false)
              }}
            />
          )}
        </div>
      )}
    </div>
  )
}
// Somebody has to put this on record before the first file, and nothing else on a new installation says so.
function Closed() {
  const { admin } = useSession()
  return (
    <div className="warning before closed">
      {admin
        ? 'Files are refused until two things are on record: the prohibited content policy and the person responsible.'
        : 'Files are refused until an administrator completes the declarations. Text and links work.'}{' '}
      {admin && <Link to="/settings?tab=declarations">Open Declarations</Link>}
    </div>
  )
}
function Home() {
  const { me, write, meta } = useSession(),
    intake = useIntake(),
    steps = useFirstSteps(write)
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
        Home
      </Heading>
      {!meta.files_accepted && write && <Closed />}
      <LedgerNotice />
      {steps && (
        <div className="before">
          <FirstSteps steps={steps} />
        </div>
      )}
      <Data<T.Home> path="/home">
        {(h) => {
          const known = new Map([...h.recent, ...h.reopened].map((p) => [p.id, p]))
          const queue = (title: string, { rows, total }: T.Page<T.ItemCard>, path: string) =>
            rows.length > 0 && (
              <Panel
                title={title}
                action={
                  <Link className="button primary" to={path}>
                    See all {total}
                  </Link>
                }
              >
                {path === '/evidence' && <p className="sub">{uncounted}</p>}
                {rows.map((i) => (
                  <div className="line inbox" key={i.id}>
                    <div>
                      <ItemLink i={i} />
                      <div className="row">
                        <KindIcon kind={i.kind} />
                        {known.has(i.profile_id) && <code>{known.get(i.profile_id)?.display_name}</code>}
                        <small className={path === '/evidence' ? '' : 'due'}>
                          {path === '/evidence' ? <Age at={i.created_at} /> : date(i.retention_until)}
                        </small>
                      </div>
                    </div>
                    <TlpChip value={i.classification} />
                  </div>
                ))}
              </Panel>
            )
          const profiles = (title: string, rows: T.ProfileCard[]) =>
            rows.length > 0 && (
              <Panel title={title}>
                {rows.map((p) => (
                  <div className="line" key={p.id}>
                    <ProfileLink p={p} />
                    {p.possibles > 0 && (
                      <Link to={urlFor(p) + '?tab=evidence&tray=open'}>Possibles {p.possibles}</Link>
                    )}
                    <TlpChip value={p.classification} />
                    <small className="end">
                      <Age at={p.updated_at} />
                    </small>
                  </div>
                ))}
              </Panel>
            )
          return (
            <div className="home">
              <div className="stack">
                {me.sharing && me.counts.sharing > 0 && (
                  <Panel title="Sharing">
                    <div className="line">
                      <Link to="/sharing">
                        {me.counts.sharing === 1 ? '1 shared profile' : me.counts.sharing + ' shared profiles'} to decide or
                        send
                      </Link>
                    </div>
                  </Panel>
                )}
                {profiles('Reopened profiles', h.reopened)}
                {!!h.reviews.length && (
                  <Panel title="Reviews waiting for me">
                    {h.reviews.map((v) => (
                      <div className="line" key={v.id}>
                        <Link className="mono" to={'/versions/' + v.id}>
                          {v.profile.display_name} · v{v.number}
                        </Link>
                        <TlpChip value={v.classification} />
                        <small className="end">{v.author.name}</small>
                      </div>
                    ))}
                  </Panel>
                )}
                {!!h.tasks.length && (
                  <Panel title="My tasks">
                    {h.tasks.map((t) => (
                      <div key={t.id} className="line">
                        {write && (
                          <Action doIt={() => request('/tasks/' + t.id, { done: true }, 'PATCH')}>
                            Done
                          </Action>
                        )}
                        <span className="grow">{t.title}</span>
                        <ProfileLink p={t.profile} />
                        <TlpChip value={t.profile.classification} />
                        <small className="end">{t.due && 'Due ' + date(t.due)}</small>
                      </div>
                    ))}
                  </Panel>
                )}
                {queue('Possibles', { rows: h.possibles.oldest, total: h.possibles.total }, '/evidence')}
                {queue('Due for deletion within 14 days', h.expiring, '/evidence?expiring=true')}
                <ExpiringSoon />
              </div>
              <div className="stack updates">
                {!!h.events.length && (
                  <Panel title="Recent events">
                    {h.events.map((e) => (
                      <div key={e.id} className="line">
                        <Link to={'/events/' + e.id}>{e.title}</Link>
                        <TlpChip value={e.classification} />
                        <small className="end">{date(e.starts_on)}</small>
                      </div>
                    ))}
                  </Panel>
                )}
                {profiles('Recently updated profiles', h.recent)}
              </div>
              {!steps && !(me.sharing && me.counts.sharing) && ![
                h.reviews,
                h.tasks,
                h.reopened,
                h.recent,
                h.events,
                h.possibles.oldest,
                h.expiring.rows,
              ].some((r) => r.length) && (
                <Empty>
                  Nothing is waiting for you. <Link to="/actors">Open the actors</Link>
                </Empty>
              )}
            </div>
          )
        }}
      </Data>
    </>
  )
}
function Alerts() {
  const { me } = useSession()
  // Following an alert is reading it.
  const read = (a: T.Alert) => {
    if (!a.read)
      void request('/alerts/read', { ids: [a.id] })
        .then(refresh)
        .catch(() => {})
  }
  return (
    <>
      {me.counts.alerts > 0 && (
        <Action doIt={() => request('/alerts/read', { all: true })}>Mark all as read</Action>
      )}
      <Data<T.Page<T.Alert>> path="/alerts">
        {(p) =>
          p.rows.length ? (
            p.rows.map((a) => (
              <div
                className={a.read ? 'alert' : 'alert unread'}
                key={a.id}
                onClickCapture={(e) => {
                  if ((e.target as Element).closest('a')) read(a)
                }}
              >
                <p>{a.message}</p>
                <div className="between">
                  <span className="row">
                    {a.profile && <ProfileLink p={a.profile} />}
                    {a.profile && a.other && (
                      <Link to={'/compare?a=' + a.profile.id + '&b=' + a.other.id}>Compare</Link>
                    )}
                    {a.item_id && (
                      <Link to={(a.profile ? urlFor(a.profile) : '/evidence') + '?item=' + a.item_id}>
                        Open evidence
                      </Link>
                    )}
                    <AlertLink a={a} />
                  </span>
                  <small>
                    {!a.read && 'Unread · '}
                    <Age at={a.at} />
                  </small>
                </div>
              </div>
            ))
          ) : (
            <Empty>No alerts</Empty>
          )
        }
      </Data>
    </>
  )
}
function Frame() {
  const { me, user, meta, admin, reviewer, write, label } = useSession(),
    [mini, set] = useState(localStorage.mini === 'true'),
    [panel, show] = useState(''),
    { params, change } = useParamsState(),
    loc = useLocation(),
    nav = useNavigate(),
    [ids, line] = useState<string[]>([]),
    queue = useMemo(() => ({ ids, set: line }), [ids])
  const editing = loc.pathname.match(/^\/(actors|groups)\/([^/]+)$/)
  const profile = useData<T.ProfilePage>('/profiles/' + editing?.[2], !!editing)
  const at = editing ? profile.data?.profile : undefined,
    here = at?.can_write && !at.merged_into ? at : undefined
  useLanding()
  useEffect(() => {
    show('')
  }, [loc])
  useEffect(() => {
    function help(e: KeyboardEvent) {
      if (e.key !== '?' || typing(e) || document.querySelector('dialog[open]')) return
      e.preventDefault()
      nav('/help')
    }
    window.addEventListener('keydown', help)
    return () => window.removeEventListener('keydown', help)
  }, [nav])
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [loc.pathname])
  function navlink(n: string, count?: number) {
    return (
      <NavLink
        title={n}
        aria-label={count ? n + ' ' + count : n}
        key={n}
        to={n === 'Home' ? '/' : '/' + n.toLowerCase()}
      >
        <Icon name={n} />
        <span>{n}</span> {!!count && <b>{count}</b>}
      </NavLink>
    )
  }
  const menu = (
    <nav aria-label="Main">
      {navlink('Home')}
      {navlink('Actors')}
      {navlink('Groups')}
      {navlink('Events')}
      {navlink('Evidence', me.counts.possibles)}
      {navlink('Reports', me.counts.reviews)}
      {(me.sharing || admin) && navlink('Sharing', me.counts.sharing)}
      <hr />
      {admin && navlink('Users')}
      {reviewer && navlink('Activity')}
      {navlink('Settings')}
    </nav>
  )
  function pop(n: string) {
    show(panel === n ? '' : n)
  }
  const page = (
    <div
      className={mini ? 'frame mini' : 'frame'}
      onKeyDown={(e) => {
        if (e.key === 'Escape') show('')
      }}
    >
      <a href="#main" className="skip">
        Skip to content
      </a>
      <header>
        <button className="mobile icon" aria-label="Menu" onClick={() => pop('menu')}>
          <Icon name="menu" />
        </button>
        <Search />
        {write && (
          <div className="relative">
            <button
              className="primary"
              aria-label="New"
              aria-expanded={panel === 'new'}
              onClick={() => pop('new')}
            >
              <Icon name="plus" />
              <span className="wide">New</span>
              <Icon name="down" />
            </button>
            {panel === 'new' && (
              <div className="float stack">
                {['Evidence', 'Actor', 'Group', 'Event'].map((s) => (
                  <button key={s} onClick={() => change({ new: s.toLowerCase() })}>
                    {s}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        <button className="icon" aria-label={'Alerts ' + me.counts.alerts} onClick={() => pop('alerts')}>
          <Icon name="bell" />
          {!!me.counts.alerts && <b>{me.counts.alerts}</b>}
        </button>
        <div className="relative">
          <button
            aria-label={'User menu ' + initials(user.name)}
            className="icon"
            onClick={() => pop('account')}
          >
            <span className="avatar">{initials(user.name)}</span>
            <Icon name="down" />
          </button>
          {panel === 'account' && (
            <div className="float stack">
              <strong>{user.name}</strong>
              <div className="row">
                {label('role', user.role)}
                <TlpChip value={user.clearance} />
              </div>
              <Theme />
              <Link to="/help">Help and shortcuts</Link>
              <Link to="/settings?tab=account">Change password</Link>
              <Action
                doIt={async () => {
                  await request('/auth/sign-out', {}).catch((e: Problem) => {
                    if (e.code !== 'unauthenticated') throw e
                  })
                  cache.clear()
                  sessionStorage.clear()
                  location.assign('/sign-in')
                }}
              >
                Sign out
              </Action>
              <small>
                Correl8 {meta.version}, AGPL-3.0.{' '}
                <a href={meta.source_url} target="_blank" rel="noreferrer">
                  Source
                </a>{' '}
                <a href="/licences.txt" target="_blank">
                  Licences
                </a>
              </small>
            </div>
          )}
        </div>
      </header>
      <aside>
        <div className="between">
          <Logo />
          <button
            className="icon"
            aria-label="Toggle menu"
            onClick={() => {
              set(!mini)
              localStorage.mini = String(!mini)
            }}
          >
            <Icon name={mini ? 'menu' : 'collapse'} />
          </button>
        </div>
        {menu}
      </aside>
      {['new', 'account'].includes(panel) && <div className="scrim" onClick={() => show('')} />}
      {panel === 'menu' && (
        <Dialog title="Correl8" close={() => show('')}>
          {menu}
        </Dialog>
      )}
      {panel === 'alerts' && (
        <Dialog drawer title="Alerts" close={() => show('')}>
          <Alerts />
        </Dialog>
      )}
      <main id="main" tabIndex={-1}>
        <Routes>
          <Route path="/" element={<Home />} />
          <Route
            path="/search"
            element={
              <>
                <Heading>Search results</Heading>
                <section className="panel pad">
                  <Results full q={params.q || ''} />
                </section>
              </>
            }
          />
          <Route path="/actors" element={<Registry key="actors" kind="INDIVIDUAL" />} />
          <Route path="/groups" element={<Registry key="groups" kind="GROUP" />} />
          <Route path="/actors/:id" element={<Profile />} />
          <Route path="/groups/:id" element={<Profile />} />
          <Route path="/evidence" element={<Evidence />} />
          <Route path="/events" element={<Events />} />
          <Route path="/events/:id" element={<EventPage />} />
          <Route path="/reports" element={<Reports />} />
          <Route path="/versions/:id" element={<Review />} />
          <Route path="/sharing" element={<Sharing />} />
          <Route path="/sharing/:id" element={<SharedPage />} />
          <Route path="/imports/:id" element={<ImportPage />} />
          <Route path="/compare" element={<ComparePage />} />
          {admin && <Route path="/users" element={<Users />} />}
          {reviewer && <Route path="/activity" element={<Activity />} />}
          <Route path="/versions/:id/report" element={<ReportBuilder />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="/help" element={<Help />} />
          <Route
            path="*"
            element={<ProblemNote error={failure('There is nothing here, or it is not yours to open')} />}
          />
        </Routes>
      </main>
      {write && params.new === 'identifier' && <AddToProfile />}
      {write && ['actor', 'group'].includes(params.new) && (
        <CreateProfile kind={params.new === 'actor' ? 'INDIVIDUAL' : 'GROUP'} />
      )}
      {params.item && <ItemDrawer id={params.item} />}
      {write && params.new === 'event' && <NewEvent />}

      <Undoing />
      <ConfirmCode />
      <SignInAgain />
      <small className="version">v{meta.version}</small>
    </div>
  )
  return (
    <Line.Provider value={queue}>
      <Intake here={here}>{page}</Intake>
    </Line.Provider>
  )
}
function Portal() {
  const r = useData<T.Me>('/auth/me')
  if (!r.data) return r.error ? <ProblemNote error={r.error} retry={() => void r.refetch()} /> : <Loading />
  const me = r.data
  if (me.user.must_change_password) return <Login forced />
  return (
    <Data<T.Meta> path="/meta">
      {(meta) => (
        <Context.Provider value={{ me, meta }}>
          <Frame />
        </Context.Provider>
      )}
    </Data>
  )
}
type Notice = { id: number; text: string; next?: Next }
function App() {
  const [notices, set] = useState<Notice[]>([]),
    nav = useNavigate(),
    drop = (id: number) => set((now) => now.filter((n) => n.id !== id))
  useEffect(() => {
    let last = 0
    const timers = new Set<number>()
    function listen(e: Event) {
      const id = ++last,
        detail: Omit<Notice, 'id'> = (e as CustomEvent).detail
      // The same item can be waited for in two places on a page. It is said once.
      set((now) => [...now.filter((n) => n.text !== detail.text), { ...detail, id }].slice(-3))
      // One that offers a way back stays long enough to take it.
      const t = window.setTimeout(
        () => {
          timers.delete(t)
          drop(id)
        },
        detail.next ? 9000 : 3500,
      )
      timers.add(t)
    }
    window.addEventListener('notice', listen)
    return () => {
      timers.forEach((t) => clearTimeout(t))
      window.removeEventListener('notice', listen)
    }
  }, [])
  return (
    <>
      <Routes>
        <Route path="/sign-in" element={<Login />} />
        <Route path="*" element={<Portal />} />
      </Routes>
      <div aria-live="polite" className="notices">
        {notices.map((n) => (
          <div key={n.id} className="notice">
            <span>{n.text}</span>
            {n.next && (
              <button
                onClick={() => {
                  drop(n.id)
                  if (n.next!.to) nav(n.next!.to)
                  n.next!.run?.()
                }}
              >
                {n.next.label}
              </button>
            )}
          </div>
        ))}
      </div>
    </>
  )
}
createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={cache}>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </QueryClientProvider>,
)
