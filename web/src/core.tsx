import {
  createContext,
  useContext,
  useEffect,
  useState,
  useRef,
  type ReactNode,
  type FormEvent,
  type MouseEvent as ReactMouseEvent,
} from 'react'
import { createPortal } from 'react-dom'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router'
import { keepPreviousData, QueryClient, useQuery } from '@tanstack/react-query'
import type * as T from '../contract/types'
export type Slot = ReactNode
export type Problem = T.ApiError['error']
export type Values = Record<string, string>
export const cache = new QueryClient({
  defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false, staleTime: 5000 } },
})
export const base = '/api/v1'
// Control and direction-changing characters are shown as a mark. A joiner inside an emoji is part of the picture.
// The mark carries a word joiner, which nobody types and which draws nothing. A word joiner of the text's own is a
// hidden character and is marked like the others, so no text from outside can pass for a mark of ours.
const hidden =
  /(?<!\p{Extended_Pictographic}\uFE0F?)\u200D|\u200D(?!\p{Extended_Pictographic})|(?!\u200D)[\p{Cc}\p{Cf}]/gu
export const clean = (text: string) =>
  text
    .replace(/\r\n?/g, '\n')
    .replace(hidden, (c) =>
      c === '\n' || c === '\t'
        ? c
        : '⟦\u2060U+' + c.codePointAt(0)!.toString(16).toUpperCase().padStart(4, '0') + '⟧',
    )
// Our marks turned back into what they stand for, so that editing or copying a text does not change it. Only ours:
// what somebody wrote that merely looks like a mark stays as they wrote it.
export const restore = (text: string) =>
  text.replace(/⟦\u2060U\+(10[0-9A-F]{4}|[0-9A-F]{4,5})⟧/g, (_, hex) => String.fromCodePoint(parseInt(hex, 16)))
export const defang = (text: string) =>
  text.replace(/\bhttps?:\/\/[^\s<>"]+/gi, (url) => url.replace(/^http/i, 'hxxp').replaceAll('.', '[.]'))
// Copied out of a report, an address is often made harmless first.
export const refang = (s: string) =>
  /^hxxps?:/i.test(s) ? s.replace(/^hxxp/i, 'http').replaceAll('[.]', '.').replaceAll('[:]', ':') : s
// What a form leaves empty is left out of the request.
export const filled = (v: Values) => Object.fromEntries(Object.entries(v).filter(([, x]) => x)) as Values
function safe(_: string, v: unknown) {
  return typeof v === 'string' ? clean(v) : v
}
export function failure(message: string): Problem {
  return { code: 'invalid', message, reasons: [] }
}
const waiting = new Map<string, Promise<void>>()
// Ask the person something the request needs, once however many requests are waiting for it.
function ask(name: 'confirm-code' | 'sign-in-again') {
  const asked = waiting.get(name)
  if (asked) return asked
  let heard = false
  const answer = new Promise<void>((resolve, reject) => {
    heard = !window.dispatchEvent(new CustomEvent(name, { cancelable: true, detail: { resolve, reject } }))
  })
  if (!heard) return
  waiting.set(name, answer)
  const end = () => void waiting.delete(name)
  answer.then(end, end)
  return answer
}
export async function request<X = unknown>(
  path: string,
  body?: unknown,
  method = body === undefined ? 'GET' : 'POST',
  file = false,
): Promise<X> {
  const form = body instanceof FormData
  const sent = form
    ? body
    : JSON.stringify(body, (_, v: unknown) => (typeof v === 'string' ? restore(v) : v))
  const headers: Record<string, string> = {}
  if (method !== 'GET') {
    headers['X-CSRF-Token'] = document.cookie.match(/(?:^|; )__Host-c8-csrf=([^;]*)/)?.[1] || ''
    if (!form) headers['Content-Type'] = 'application/json'
  }
  let r: Response
  try {
    r = await fetch(base + path, { method, headers, body: sent })
  } catch {
    throw failure('Connection failed. Try again.')
  }
  if (r.ok && file) return (await r.blob()) as X
  const raw = await r.text()
  let data
  try {
    data = raw ? JSON.parse(raw, safe) : undefined
  } catch {
    throw failure('The server’s answer could not be read. Try again.')
  }
  if (r.ok) return data
  const error: Problem = data?.error ?? failure('The request failed. Try again.')
  const leave = () => {
    sessionStorage.returnTo = location.pathname + location.search
    location.assign('/sign-in')
  }
  const signingIn = path.startsWith('/auth/sign-') || location.pathname === '/sign-in'
  if (error.code === 'password_change' && !signingIn) {
    sessionStorage.change = 'true'
    leave()
  } else if ((r.status === 401 && !signingIn) || (r.status === 403 && error.code === 'confirm')) {
    const answer = ask(r.status === 401 ? 'sign-in-again' : 'confirm-code')
    if (answer) {
      await answer.catch(() => {
        throw error
      })
      return request(path, body, method, file)
    }
    if (r.status === 401) leave()
  }
  throw error
}
export const problemOf = (e: unknown): Problem =>
  e && typeof e === 'object' && 'message' in e
    ? { ...failure('That did not work. Try again.'), ...e, message: String(e.message) }
    : failure('That did not work. Try again.')
export const refresh = () => cache.invalidateQueries()
export type Next = { label: string; to?: string; run?: () => void }
export const announce = (text: string, next?: Next) =>
  window.dispatchEvent(new CustomEvent('notice', { detail: { text, next } }))
// Kept for this browser session only, and cleared when somebody signs in or out.
export function kept<X>(key: string): X[] {
  try {
    return JSON.parse(sessionStorage.getItem(key) ?? '[]')
  } catch {
    return []
  }
}
export const keep = <X,>(key: string, x: X, max: number, same = (a: X, b: X) => a === b) =>
  sessionStorage.setItem(key, JSON.stringify([x, ...kept<X>(key).filter((y) => !same(x, y))].slice(0, max)))
// What the server just said about an item, put in every list that shows it before those are asked for again.
// Without it the next key in a queue could act on the item that was judged a moment ago.
export function learned(item: T.ItemCard) {
  const swap = (i: T.ItemCard) => (i.id === item.id ? { ...i, ...item } : i)
  cache.setQueriesData<unknown>({}, (d: unknown) => {
    if (!d || typeof d !== 'object') return d
    if ('rows' in d && Array.isArray(d.rows)) return { ...d, rows: d.rows.map(swap) }
    if ('items' in d && Array.isArray(d.items) && 'profile' in d) return { ...d, items: d.items.map(swap) }
    return 'id' in d && d.id === item.id ? { ...d, ...item } : d
  })
}
export const short = (name: string, n = 60) =>
  Array.from(name).length > n ? Array.from(name).slice(0, n).join('') + '…' : name
export function useAction() {
  const [error, set] = useState<Problem>(),
    [busy, setBusy] = useState(false)
  async function run(fn: () => Promise<unknown>, invalidate = true) {
    if (busy) return
    setBusy(true)
    set(undefined)
    try {
      await fn()
      if (invalidate) await refresh()
    } catch (e) {
      set(problemOf(e))
    } finally {
      setBusy(false)
    }
  }
  return { run, error, busy, note: <ProblemNote error={error} /> }
}
export function ProblemNote({ error, retry }: { error?: Problem | null; retry?: () => void }) {
  return error ? (
    <div className="problem" role="alert">
      <strong>{error.message}</strong>
      {!!error.reasons.length && (
        <ul>
          {error.reasons.map((r, i) => (
            <li key={i}>{r}</li>
          ))}
        </ul>
      )}
      {error.existing && (
        <p>
          <ItemLink i={error.existing} /> <Existing state={error.existing.state} />
        </p>
      )}
      {retry && <button onClick={retry}>Try again</button>}
    </div>
  ) : null
}
function Existing({ state }: { state: T.ItemState }) {
  return <StateChip value={state} />
}
// A dialog says how it is left, so that the form in it can offer the same beside its button.
const Over = createContext<(() => void) | null>(null)
export function Form({
  children,
  save,
  label,
  done,
  disabled,
  secondary,
  after,
  quiet,
  pinned,
  cancel = true,
  aside,
  final,
  settled,
}: {
  children?: Slot
  save: (v: Values, f: FormData) => Promise<unknown>
  label: string
  done?: () => void
  disabled?: boolean
  secondary?: boolean
  after?: (e: Problem) => Slot
  quiet?: boolean
  pinned?: boolean // on a page, a long form keeps its button, and why it was refused, in view
  cancel?: boolean // in a dialog, whether leaving is offered beside the button. Not where closing is itself the refusal
  aside?: Slot // what else can be done here, at the far end of the row
  final?: boolean // nobody can undo it
  settled?: () => void // after a save, once the form can be typed in again
}) {
  const act = useAction(),
    here = useRef<HTMLFormElement>(null),
    leave = useContext(Over),
    saved = useRef(false)
  // While it saves, its fields are off and cannot take the focus. What wants to go on typing waits for that to end.
  useEffect(() => {
    if (act.busy || !saved.current) return
    saved.current = false
    settled?.()
  }, [act.busy, settled])
  // Why it was refused is said where the person is looking, however long the form. What holds it up gets the focus, and the
  // button gets back what it lost while the form was being saved.
  useEffect(() => {
    const form = here.current
    if (!act.error || !form) return
    const wrong = form.querySelector<HTMLElement>('[aria-invalid=true]')
    if (wrong) wrong.scrollIntoView({ block: 'center' })
    else [...form.querySelectorAll('[role=alert]')].at(-1)?.scrollIntoView({ block: 'nearest' })
    if (wrong || document.activeElement === document.body)
      (wrong ?? form.querySelector<HTMLElement>('button:not([type])'))?.focus({ preventScroll: true })
  }, [act.error])
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    e.stopPropagation()
    const el = e.currentTarget,
      f = new FormData(el)
    act.run(async () => {
      await save(Object.fromEntries(f) as Values, f)
      el.reset()
      done?.()
      saved.current = true
    }, !quiet)
  }
  // The end of a form is one row. In a dialog it stays in sight however long the form, with why it was refused above it.
  return (
    <form onSubmit={submit} className="stack" ref={here}>
      <fieldset disabled={act.busy} className="stack">
        {children}
        <div className={pinned ? 'stack formend finish' : 'stack formend'}>
          {act.note}
          {act.error && after?.(act.error)}
          <div className="row">
            <button
              className={secondary ? '' : final ? 'primary final' : 'primary'}
              disabled={disabled}
              aria-busy={act.busy}
            >
              {label}
            </button>
            {leave && cancel && (
              <button type="button" className="cancel" onClick={leave}>
                Cancel
              </button>
            )}
            {aside && <span className="row end">{aside}</span>}
          </div>
        </div>
      </fieldset>
    </form>
  )
}
export function Action({
  children,
  doIt,
  disabled,
  primary = false,
  step,
  look = '',
}: {
  children: Slot
  doIt: () => Promise<unknown>
  disabled?: boolean
  primary?: boolean
  step?: string
  look?: string
}) {
  const a = useAction()
  return (
    <>
      <button
        type="button"
        className={primary ? 'primary' : look}
        data-step={step}
        disabled={disabled || a.busy}
        onClick={() => a.run(doIt)}
      >
        {children}
      </button>
      {a.note}
    </>
  )
}
export function useData<X>(
  path: string,
  enabled = true,
  { poll, keep }: { poll?: (d?: X) => boolean; keep?: boolean } = {},
) {
  return useQuery<X, Problem>({
    queryKey: [path],
    queryFn: () => request<X>(path),
    enabled,
    // A failed answer ends the polling. Try again starts it once more.
    refetchInterval: (q) => (poll && q.state.status !== 'error' && poll(q.state.data) ? 2000 : false),
    placeholderData: keep ? keepPreviousData : undefined,
  })
}
export function Loading() {
  const [show, set] = useState(false)
  useEffect(() => {
    const t = setTimeout(() => set(true), 200)
    return () => clearTimeout(t)
  }, [])
  return show ? (
    <div aria-label="Loading" role="status" className="skeleton">
      <i />
      <i />
      <i />
    </div>
  ) : null
}
export function Data<X>({ path, children }: { path: string; children: (d: X) => Slot }) {
  const r = useData<X>(path)
  return (
    <>
      {r.isPending && <Loading />}
      <ProblemNote error={r.error} retry={() => void r.refetch()} />
      {r.error?.code !== 'not_found' && r.data !== undefined && children(r.data)}
    </>
  )
}
export function Paged<X>({
  path,
  children,
}: {
  path: string
  children: (rows: X[], total: number) => Slot
}) {
  const [at, set] = useState({ path, n: 0 }),
    n = at.path === path ? at.n : 0,
    go = (n: number) => set({ path, n }),
    r = useData<T.Page<X>>(path + (path.includes('?') ? '&' : '?') + 'limit=200&offset=' + n, true, {
      keep: true,
    }),
    p = r.data
  return (
    <>
      {r.isPending && <Loading />}
      <ProblemNote error={r.error} retry={() => void r.refetch()} />
      {p && !r.error && (
        <div aria-busy={r.isPlaceholderData} className={r.isPlaceholderData ? 'refreshing' : ''}>
          {children(p.rows, p.total)}
          {p.total > 200 && (
            <div className="row pager">
              <button disabled={!n} onClick={() => go(n - 200)}>
                Previous
              </button>
              {n + 1} to {n + p.rows.length} of {p.total}
              <button disabled={n + 200 >= p.total} onClick={() => go(n + 200)}>
                Next
              </button>
            </div>
          )}
        </div>
      )}
    </>
  )
}
// A search field that asks once the typing stops.
export function SearchBox({ label, value, on }: { label: string; value: string; on: (v: string) => void }) {
  const [text, set] = useState(value),
    [seen, see] = useState(value),
    [sent, send] = useState<string>()
  // A value that comes from elsewhere, such as Clear filters, replaces what was typed. The echo of our own does not.
  if (value !== seen) {
    see(value)
    if (value !== sent) {
      set(value)
      send(undefined)
    }
  }
  useEffect(() => {
    if (text === value || text === sent) return
    const t = setTimeout(() => {
      send(text)
      on(text)
    }, 250)
    return () => clearTimeout(t)
  }, [text, value, sent, on])
  return (
    <input
      type="search"
      className="grow"
      aria-label={label}
      placeholder={label}
      value={text}
      onChange={(e) => set(e.target.value)}
    />
  )
}
export const Context = createContext({} as { me: T.Me; meta: T.Meta })
export function useSession() {
  const { me, meta } = useContext(Context)
  const user = me.user
  return {
    me,
    meta,
    user,
    admin: user.role === 'ADMIN',
    write: user.role !== 'VIEWER',
    reviewer: ['ADMIN', 'REVIEWER'].includes(user.role),
    label: (k: string, v: string) => meta.labels[k]?.[v] ?? v,
  }
}
// Something open over the page is the only thing in the address that Back takes off again, so opening it adds a step and
// closing it goes back over that step. Tabs and filters change the address where it stands.
const over = (p: URLSearchParams) => ['item', 'new'].map((k) => p.get(k)).join(' ')
let leaving = false
window.addEventListener('popstate', () => (leaving = false))
export function useParamsState() {
  const [p] = useSearchParams(),
    nav = useNavigate(),
    { state } = useLocation(),
    depth: number = state?.over ?? 0
  return {
    params: Object.fromEntries(p),
    change: (v: Values, replace = false) => {
      // A second Escape while the first is on its way would leave the page.
      if (leaving) return
      const q = new URLSearchParams(p)
      for (const [k, x] of Object.entries(v))
        if (x) q.set(k, x)
        else q.delete(k)
      const shut = over(q) === ' ',
        rest = Object.keys(v).every((k) => ['item', 'new', 'identifier'].includes(k))
      if (shut && depth && rest) {
        leaving = true
        nav(-depth)
        return
      }
      const opens = !replace && !shut && over(q) !== over(p) && (over(p) === ' ' || depth > 0)
      nav('?' + q, {
        replace: !opens,
        state: shut ? null : opens ? { over: depth + 1 } : state,
        preventScrollReset: true,
      })
    },
  }
}
export function useTitle(title: string) {
  useEffect(() => {
    document.title = title + ', Correl8'
  }, [title])
}
export const urlFor = (p: T.ProfileRef) => (p.kind === 'GROUP' ? '/groups/' : '/actors/') + p.id
export function useDebounce(s: string) {
  const [v, set] = useState('')
  useEffect(() => {
    const t = setTimeout(() => set(s), 200)
    return () => clearTimeout(t)
  }, [s])
  return v
}
const show = (s: string, options: Intl.DateTimeFormatOptions) =>
  new Date(s).toLocaleDateString('en-GB', { timeZone: 'UTC', ...options })
export function date(s?: string | null, none = 'Unknown') {
  return s ? show(s, { day: 'numeric', month: 'short', year: 'numeric' }) : none
}
export const month = (s: string) => show(s, { month: 'long', year: 'numeric' })
export const stamp = (s: string) => date(s) + ', ' + s.slice(11, 16) + ' UTC'
// Days are counted for two months. After that the date says more.
export function age(s: string) {
  const d = Math.floor((Date.now() - Date.parse(s)) / 86400000)
  return d > 60 ? date(s) : d > 0 ? d + 'd ago' : 'Today'
}
// Every count on a screen is written one way.
export const num = (n: number) => n.toLocaleString('en-US')
// A link from the bar or from the first steps leads to one control. A click leaves no ring on it, so where it landed
// is shown for a moment.
export function arrive(at: HTMLElement) {
  at.scrollIntoView({ block: 'center' })
  at.focus({ preventScroll: true })
  at.classList.add('arrived')
  setTimeout(() => at.classList.remove('arrived'), 1600)
}
const reachable = 'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled)'
// When what had the focus leaves the page, the keyboard goes on from the nearest thing that is still there, and not
// from the top of the document.
function keepFocus(from: HTMLElement | null, around: HTMLElement[]) {
  if (!from) return
  if (from.isConnected) from.focus({ preventScroll: true })
  // Whether there is still something to wait for.
  const waiting = () => {
    const now = document.activeElement
    if (from.isConnected) return now === from
    if (now && now !== document.body) return false
    const near = around.find((x) => x.isConnected),
      next =
        [...(near?.querySelectorAll<HTMLElement>(reachable) ?? [])].find((x) => x.offsetParent) ??
        document.querySelector<HTMLElement>('main h1[tabindex]') ??
        document.querySelector<HTMLElement>('main')
    next?.focus({ preventScroll: true })
    return false
  }
  if (!waiting()) return
  // The page is asked for again after a save, and only then is the button gone.
  const watch = new MutationObserver(() => {
    if (!waiting()) watch.disconnect()
  })
  watch.observe(document.body, { childList: true, subtree: true })
  setTimeout(() => watch.disconnect(), 4000)
}
export const Age = ({ at }: { at: string }) => <span title={stamp(at)}>{age(at)}</span>
export function Dialog({
  title,
  close,
  children,
  drawer = false,
  roomy = false,
}: {
  title: string
  close: () => void
  children: Slot
  drawer?: boolean
  roomy?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null),
    open = useRef(false)
  useEffect(() => {
    const el = ref.current!,
      from = document.activeElement as HTMLElement | null,
      around: HTMLElement[] = []
    for (let x = from?.parentElement; x && x !== document.body; x = x.parentElement)
      if (x.matches('.item, .queue, .line, .claim, .tray, article, section, .panel, .stack')) around.push(x)
    el.showModal()
    open.current = true
    // A dialog that opens on a form starts in its first field when that is in sight, and one that is a list to tick in
    // its first box.
    const field = ':is(input:not([type=checkbox], [type=radio], [type=file], [type=hidden], [readonly]), select, textarea)',
      first =
        el.querySelector<HTMLElement>('.pad form ' + field + ':not(:disabled)') ??
        el.querySelector<HTMLElement>('.pad form input[type=checkbox]:not(:disabled)')
    if (first && first.getBoundingClientRect().bottom <= el.getBoundingClientRect().bottom)
      first.focus({ preventScroll: true })
    // What has the focus is kept clear of the foot, whatever the foot has grown to since.
    const clear = () => {
      const foot = el.querySelector<HTMLElement>('.pad > form:last-child > fieldset > .formend')
      el.style.setProperty('--foot', (foot?.offsetHeight ?? 0) + 'px')
      const at = document.activeElement
      if (foot && at instanceof HTMLElement && el.contains(at) && !at.closest('.formend, .dialoghead'))
        at.scrollIntoView({ block: 'nearest' })
    }
    const grown = new ResizeObserver(clear)
    grown.observe(el.querySelector('.pad')!)
    el.addEventListener('focusin', clear)
    return () => {
      grown.disconnect()
      el.removeEventListener('focusin', clear)
      open.current = false
      el.close()
      // Back to what opened it, so that the next Tab goes on from there.
      keepFocus(from, around)
    }
  }, [])
  // A dialog stands at the end of the document and not inside what opened it. Opened from a form, it would otherwise be
  // a form inside a form, and a browser sends such a form itself, past the portal, with what was typed in the address.
  return createPortal(
    <dialog
      aria-label={title}
      className={drawer ? 'drawer' : roomy ? 'roomy' : ''}
      ref={ref}
      onClose={(e) => {
        if (open.current && e.target === ref.current) close()
      }}
      onCancel={(e) => {
        e.preventDefault()
        // Escape closes the dialog it was pressed in. One opened from this one hands its event up to it.
        if (e.target === ref.current) close()
      }}
    >
      <div className="between dialoghead">
        <h2>{title}</h2>
        <button className="icon" aria-label="Close" onClick={close}>
          <Icon name="close" />
        </button>
      </div>
      <Over.Provider value={close}>
        <div className="stack pad">{children}</div>
      </Over.Provider>
    </dialog>,
    document.body,
  )
}
export function Popup({
  label,
  title,
  children,
  primary = false,
  drawer = false,
  roomy = false,
  start = false,
  step,
  look = '',
  hint,
}: {
  label: Slot
  title: string
  children: (close: () => void) => Slot
  primary?: boolean
  drawer?: boolean
  roomy?: boolean
  start?: boolean
  step?: string
  look?: string // quiet, danger, small: what the button that opens it looks like
  hint?: string
}) {
  const [open, set] = useState(start)
  return (
    <>
      <button
        type="button"
        className={primary ? 'primary' : look}
        data-step={step}
        title={hint}
        onClick={() => set(true)}
      >
        {label}
      </button>
      {open && (
        <Dialog drawer={drawer} roomy={roomy} title={title} close={() => set(false)}>
          {children(() => set(false))}
        </Dialog>
      )}
    </>
  )
}
export function Empty({ children, clear }: { children: Slot; clear?: () => void }) {
  return (
    <div className="empty">
      {children}
      {clear && <button onClick={clear}>Clear filters</button>}
    </div>
  )
}
export function Panel({
  title,
  action,
  children,
  look = '',
}: {
  title: Slot
  action?: Slot
  children?: Slot
  look?: string
}) {
  return (
    <section className={('panel ' + look).trim()}>
      <div className="between panelhead">
        <h2>{title}</h2>
        {action}
      </div>
      {children}
    </section>
  )
}
// The browser tab carries the words of the heading, without the controls that stand in it.
export function Heading({
  children,
  actions,
  beside,
  mono = false,
}: {
  children: Slot
  actions?: Slot
  beside?: Slot // its label and state, which stand beside a title and are no part of it
  mono?: boolean // the title is a handle
}) {
  const ref = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    const words = [...ref.current!.childNodes].filter((n) => n.nodeType === Node.TEXT_NODE)
    document.title =
      words
        .map((n) => n.textContent)
        .join('')
        .trim() + ', Correl8'
  })
  return (
    <div className="between heading">
      <div className="row">
        <h1 ref={ref} tabIndex={-1} className={mono ? 'mono' : undefined}>
          {children}
        </h1>
        {beside}
      </div>
      <div className="row">{actions}</div>
    </div>
  )
}
export function Options({ group, values }: { group: string; values?: readonly string[] }) {
  const { meta, label } = useSession()
  return (values ?? Object.keys(meta.labels[group] || {})).map((v) => (
    <option key={v} value={v}>
      {label(group, v)}
    </option>
  ))
}
export function TlpChip({ value }: { value: T.Tlp }) {
  const { label } = useSession()
  return <span className={'tlp ' + value}>{label('classification', value)}</span>
}
export function StateChip({ value, group = 'state' }: { value: string; group?: string }) {
  const { label } = useSession()
  return <span className="chip">{label(group, value)}</span>
}
// A flag on a row: amber asks for a look, red says something is wrong, green that it holds.
export function Flag({ tone, children }: { tone?: 'warn' | 'bad' | 'ok'; children: Slot }) {
  return <span className={tone ? 'chip ' + tone : 'chip'}>{children}</span>
}
// Found by a machine, and nobody has accepted it yet.
export const Suggested = () => <span className="chip suggested">Suggested</span>
export function Confidence({ value, none = 'Ungraded' }: { value: T.Confidence | null; none?: string }) {
  const { label } = useSession(),
    n = value ? ['LOW', 'MODERATE', 'HIGH'].indexOf(value) + 1 : 0
  return (
    <span className="confidence">
      <span aria-hidden="true">{'●'.repeat(n) + '○'.repeat(3 - n)}</span>{' '}
      {value ? label('confidence', value) : none}
    </span>
  )
}
export function Avatar({ p }: { p: T.ProfileRef }) {
  return (
    <span className="avatar" aria-hidden="true">
      {'avatar' in p && p.avatar ? (
        <img alt="" src={base + '/profiles/' + p.id + '/avatar'} />
      ) : (
        Array.from(p.display_name).slice(0, 2).join('').toUpperCase()
      )}
    </span>
  )
}
// The card comes from the list, because opening a profile is recorded and hovering is not opening.
function HoverCard({ p }: { p: T.ProfileRef }) {
  const known = 'status' in p ? (p as T.ProfileCard) : undefined
  const r = useData<T.Page<T.ProfileCard>>(
    '/profiles?' + new URLSearchParams({ kind: p.kind, q: restore(p.display_name), limit: '50' }),
    !known,
  )
  const c = known ?? r.data?.rows.find((x) => x.id === p.id)
  return c ? (
    <span className="float stack">
      <StateChip value={c.status} group="status" />
      {!!c.aliases.length && <code>{c.aliases.join(' · ')}</code>}
      {c.groups.map((g) => g.name).join(', ')}
    </span>
  ) : null
}
export function ProfileLink({ p }: { p: T.ProfileRef }) {
  const [hover, set] = useState(false),
    timer = useRef(0)
  function wait(on: boolean) {
    clearTimeout(timer.current)
    if (on) timer.current = window.setTimeout(() => set(true), 300)
    else set(false)
  }
  useEffect(() => () => clearTimeout(timer.current), [])
  return (
    <span
      className="profilelink"
      onMouseEnter={() => wait(true)}
      onMouseLeave={() => wait(false)}
      onFocus={() => wait(true)}
      onBlur={() => wait(false)}
      onKeyDown={(e) => {
        if (e.key === 'Escape') wait(false)
      }}
    >
      <Link to={urlFor(p)}>
        <Avatar p={p} />
        <bdi title={p.display_name}>{p.display_name}</bdi>
      </Link>
      {hover && <HoverCard p={p} />}
    </span>
  )
}
export function Download({
  path,
  filename,
  children,
  look = '',
}: {
  path: string
  filename: string
  children: Slot
  look?: string
}) {
  const a = useAction()
  return (
    <>
      <a
        className={('button ' + look).trim()}
        aria-disabled={a.busy}
        href={base + path}
        download={filename}
        onClick={(e) => {
          e.preventDefault()
          a.run(async () => {
            const blob = await request<Blob>(path, undefined, 'GET', true)
            if (!(blob instanceof Blob)) throw failure('Download failed.')
            const link = document.createElement('a')
            link.href = URL.createObjectURL(blob)
            link.download = filename
            link.click()
            setTimeout(() => URL.revokeObjectURL(link.href), 30000)
          }, false)
        }}
      >
        {children}
      </a>
      {a.note}
    </>
  )
}
type CopyOption = { id: string; selected: boolean }
export function Copy({ text, option }: { text: string; option?: CopyOption }) {
  const act = useAction()
  return (
    <>
      <button
        className="icon"
        type="button"
        title="Copy"
        id={option?.id}
        role={option ? 'option' : undefined}
        aria-selected={option?.selected}
        aria-label={option ? 'Copy ' + defang(text) : 'Copy'}
        onClick={() =>
          act.run(async () => {
            await navigator.clipboard.writeText(restore(text))
            announce('Copied')
          }, false)
        }
      >
        <Icon name="copy" />
      </button>
      {act.note}
    </>
  )
}
/** `whole`: every character of it, on as many lines as it takes, where it is there to be checked against its source. */
export function Identifier({
  a,
  copyOption,
  whole,
}: {
  a: Pick<T.Account, 'value' | 'strong'> & { type_label?: string; belongs_to?: string }
  copyOption?: CopyOption
  whole?: boolean
}) {
  const v = defang(a.value)
  return (
    <span className="row identifier">
      <span
        title={
          a.belongs_to
            ? 'Not their own, so it counts for nothing'
            : a.strong
              ? 'Strong identifier, suitable for matching'
              : 'Weak identifier, may be shared'
        }
      >
        {a.belongs_to ? 'Belongs to ' + a.belongs_to : a.strong ? '✓ Strong' : '○ Weak'}
        {a.type_label && ' · ' + a.type_label}
      </span>
      <code title={whole ? undefined : v}>{!whole && v.length > 28 ? v.slice(0, 14) + '…' + v.slice(-12) : v}</code>
      <Copy text={a.value} option={copyOption} />
    </span>
  )
}
export function ItemTitle({ title }: { title: string }) {
  return /^[^\s]+\.[a-z0-9]{1,8}$/i.test(title) ? <code>{title}</code> : <bdi>{title}</bdi>
}
export const plain = (e: ReactMouseEvent) =>
  e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey
export function ItemLink({ i }: { i: Pick<T.ItemCard, 'id' | 'title'> }) {
  const { change, params } = useParamsState()
  return (
    <Link
      className="text item-title"
      to={'?' + new URLSearchParams({ ...params, item: i.id })}
      onClick={(e) => {
        if (!plain(e)) return
        e.preventDefault()
        change({ item: i.id })
      }}
    >
      <ItemTitle title={i.title} />
    </Link>
  )
}
// One line in a person's own words. Their last ones are a click away, and stay theirs to change.
export function Why({
  label = 'Why?',
  name = 'reason',
  from,
  first = '',
}: {
  label?: string
  name?: string
  from?: string
  first?: string
}) {
  const [text, set] = useState(first),
    [past] = useState(() => (from ? kept<string>(from) : [])),
    ref = useRef<HTMLInputElement>(null)
  return (
    <div className="why">
      <label>
        {label}
        <input
          ref={ref}
          name={name}
          required
          pattern=".*\S.*"
          value={text}
          onChange={(e) => set(e.target.value)}
        />
      </label>
      {!!past.length && (
        <div className="row" role="group" aria-label="Used before">
          {past.map((r) => (
            <button
              key={r}
              type="button"
              title={r}
              onClick={() => {
                set(r)
                ref.current?.focus()
              }}
            >
              {r}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
export const reasons = (what: string, profile: string) => 'why ' + what + ' ' + profile
const paths: Record<string, string> = {
  Home: 'M3 10 12 3l9 7v11h-6v-7H9v7H3Z',
  Actors: 'M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2',
  Groups:
    'M12 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M1 21v-2a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v2M16 4a4 4 0 0 1 0 8m1 2q6 0 6 7',
  Events: 'M3 5h18v16H3zM3 10h18M7 3v4m10-4v4M7 14h2m3 0h2m-7 3h2',
  Evidence: 'M2 5h8l2 3h10v12H2zM2 11h20',
  Reports: 'M5 3h10l4 4v14H5zM9 11h6m-6 4h6M14 3v5h5',
  Sharing: 'M8 7H3v14h12v-5M9 3h12v12H9zM12 9h6m-3-3 3 3-3 3',
  Users: 'M12 2 3 6v6q0 6 9 10 9-4 9-10V6zM8 12l3 3 5-6',
  Activity: 'M2 12h5l3-8 4 16 3-8h5',
  Settings: 'M3 6h5m4 0h9M3 18h9m4 0h5M8 4h4v4H8zM12 16h4v4h-4z',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
  bell: 'M4 17h16l-2-4V9a6 6 0 0 0-12 0v4zM10 20q2 2 4 0M12 3V2',
  down: 'M6 9l6 6 6-6',
  plus: 'M12 5v14M5 12h14',
  menu: 'M3 6h18M3 12h18M3 18h18',
  collapse: 'm11 6-6 6 6 6m7-12-6 6 6 6',
  close: 'M5 5l14 14M5 19 19 5',
  copy: 'M8 8h12v13H8zM4 16V3h12',
  table: 'M3 4h18v16H3zM3 9h18M3 14h18M9 9v11',
  cards: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  filter: 'M3 5h18M6 12h12M9 19h6',
  IMAGE: 'M3 4h18v16H3zM3 18l7-7 5 5 2-2 4 4M16 8h1',
  CHAT: 'M3 4h18v13H9l-6 4zM7 9h10m-10 4h6',
  LINK: 'M9 15l6-6m-5-2 3-3a5 5 0 0 1 7 7l-3 3M7 10l-3 3a5 5 0 0 0 7 7l3-3',
  DUMP: 'M3 4h18v5H3zM5 9v11h14V9m-9 4h4',
}
export function Icon({ name }: { name: string }) {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={paths[name] || paths.Reports} />
    </svg>
  )
}
// A branding picture says what it shows, which tells more than that it is a picture.
export function KindIcon({ kind, branding }: { kind: T.ItemKind; branding?: T.BrandingKind | null }) {
  const { label } = useSession()
  return (
    <span className="kind">
      <Icon name={kind} />
      {branding ? label('branding', branding) : label('kind', kind)}
    </span>
  )
}

export function Table({
  cols,
  rows,
  cards = false,
  look = '',
}: {
  cols: string[]
  rows: Slot[][]
  cards?: boolean
  look?: string
}) {
  return (
    <table className={cards ? 'cards' : look}>
      <thead>
        <tr>
          {cols.map((c) => (
            <th key={c} scope="col">
              {c}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={i}>
            {row.map((cell, j) => (
              <td key={j} data-label={cols[j] || undefined}>
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}
// A row that is cut where it does not fit says so: its cut edge fades, and scrolling it moves the fade.
function useMore<E extends HTMLElement>() {
  const ref = useRef<E>(null)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const see = () => {
      const more = [
        el.scrollLeft > 1 && 'start',
        el.scrollLeft + el.clientWidth < el.scrollWidth - 1 && 'end',
      ].filter(Boolean)
      if (more.length) el.dataset.more = more.join(' ')
      else delete el.dataset.more
    }
    see()
    el.addEventListener('scroll', see, { passive: true })
    const size = new ResizeObserver(see),
      content = new MutationObserver(see)
    size.observe(el)
    content.observe(el, { childList: true, subtree: true, characterData: true })
    return () => {
      el.removeEventListener('scroll', see)
      size.disconnect()
      content.disconnect()
    }
  }, [])
  return ref
}
export function Cut({ look, children }: { look: string; children: Slot }) {
  const ref = useMore<HTMLDivElement>()
  return (
    <div ref={ref} className={look}>
      {children}
    </div>
  )
}
export function Tabs({
  items,
  current,
  on,
  breaks = [],
}: {
  items: Record<string, Slot>
  current: string
  on: (k: string) => void
  breaks?: string[] // the tabs that start a group: a wider gap stands before each
}) {
  const row = useMore<HTMLDivElement>()
  useEffect(() => {
    const el = row.current,
      btn = el?.querySelector('button[aria-pressed=true]') as HTMLButtonElement | null
    // The edge where a row is cut fades over 40 px, and the current tab does not stand under that.
    const fade = 40
    if (el && btn) {
      const left = btn.getBoundingClientRect().left - el.getBoundingClientRect().left
      if (left < fade || left + btn.offsetWidth > el.clientWidth - fade)
        el.scrollLeft += left - Math.max(fade, (el.clientWidth - btn.offsetWidth) / 2)
    }
  }, [current, row])
  return (
    <div ref={row} className="tabs">
      {Object.entries(items).map(([k, v]) => (
        <button
          key={k}
          aria-pressed={k === current}
          data-break={breaks.includes(k) || undefined}
          onClick={() => on(k)}
        >
          {v}
        </button>
      ))}
    </div>
  )
}
type Field = {
  label: string
  name?: string
  initial?: { id: string; name: string } | null
  empty?: string
  required?: boolean
  on?: (id: string) => void
}
// These hold their own value: the list arrives after the field does, and a browser would then show the first name in it.
function Picker({
  rows,
  failed,
  ...p
}: Field & { rows: { id: string; name: string }[]; failed?: Problem | null }) {
  const [id, set] = useState(p.initial?.id ?? '')
  return (
    <>
      <select
        aria-label={p.label}
        name={p.name}
        required={p.required}
        value={id}
        onChange={(e) => {
          set(e.target.value)
          p.on?.(e.target.value)
        }}
      >
        {(p.empty !== undefined || !p.initial) && <option value="">{p.empty ?? 'Choose'}</option>}
        {p.initial && !rows.some((r) => r.id === p.initial!.id) && (
          <option value={p.initial.id}>{p.initial.name}</option>
        )}
        {rows.map((r) => (
          <option key={r.id} value={r.id}>
            {r.name}
          </option>
        ))}
      </select>
      <ProblemNote error={failed} />
    </>
  )
}
export function PersonSelect(p: Field) {
  const r = useData<T.PersonRef[]>('/people')
  return <Picker {...p} rows={r.data ?? []} failed={r.error} />
}
export function ProfileSelect({
  kind,
  exclude,
  choose,
  ...p
}: Field & { kind?: T.ProfileKind; exclude?: string; choose?: (p?: T.ProfileRef) => void }) {
  const [q, find] = useState(''),
    wanted = useDebounce(q.trim()),
    path = '/profiles?' + new URLSearchParams({ sort: 'name', limit: '200', ...(kind && { kind }) })
  const r = useData<T.Page<T.ProfileCard>>(
      path + (wanted ? '&q=' + encodeURIComponent(wanted) : ''),
      true,
      {
        keep: true,
      },
    ),
    rows = (r.data?.rows ?? [])
      .filter((x) => x.id !== exclude)
      .map((x) => ({ id: x.id, name: x.display_name + (!kind && x.kind === 'GROUP' ? ', group' : '') }))
  return (
    <>
      {(!!q || (r.data?.total ?? 0) > 200) && (
        <input
          type="search"
          aria-label={'Find ' + p.label.toLowerCase()}
          placeholder="Find a name"
          value={q}
          onChange={(e) => find(e.target.value)}
        />
      )}
      <Picker
        {...p}
        rows={rows}
        failed={r.error}
        on={(id) => {
          p.on?.(id)
          choose?.(r.data?.rows.find((x) => x.id === id))
        }}
      />
    </>
  )
}
export function Choice({
  group,
  name = group,
  title,
  values,
  initial,
  codes = false,
}: {
  group: string
  name?: string
  title: string
  values?: readonly string[]
  initial?: string | null
  codes?: boolean
}) {
  const { meta, label } = useSession()
  return (
    <label>
      {title}
      <select name={name} defaultValue={initial ?? ''} required>
        {!initial && <option value="">Choose</option>}
        {(values ?? Object.keys(meta.labels[group] || {})).map((v) => (
          <option key={v} value={v}>
            {codes && v + ' · '}
            {label(group, v)}
          </option>
        ))}
      </select>
    </label>
  )
}
// Something that cannot be taken back, or that others will notice: it says what it does before it does it.
export function Confirm({
  label,
  title,
  children,
  doIt,
  reason,
  go,
  before,
  final,
  look,
  disabled,
  from,
  done,
  after,
}: {
  label: Slot
  title: string
  children: Slot
  doIt: (reason: string) => Promise<unknown>
  reason?: string
  go?: string // the words of the button inside, where they name what really happens
  before?: Slot // what it concerns, above the warning
  final?: boolean // nobody can undo it: the button inside is red
  look?: string
  disabled?: boolean
  from?: string // reasons given before are offered again
  done?: () => void
  after?: (e: Problem) => Slot
}) {
  return (
    <Popup label={label} title={title} look={look ?? (final ? 'danger' : '')}>
      {(close) => (
        <Form
          label={go ?? (typeof label === 'string' ? label : title)}
          final={final}
          disabled={disabled}
          after={after}
          done={() => {
            close()
            done?.()
          }}
          save={(v) => doIt(v.reason)}
        >
          {before}
          <div className="warning">{children}</div>
          {reason &&
            (from ? (
              <Why label={reason} from={from} />
            ) : (
              <label>
                {reason}
                <input name="reason" required pattern=".*\S.*" />
              </label>
            ))}
        </Form>
      )}
    </Popup>
  )
}
export const split = (v: string) =>
  v
    .split(/[,\n]/)
    .map((s) => s.trim())
    .filter(Boolean)
