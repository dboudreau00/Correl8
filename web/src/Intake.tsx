import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react'
import type * as T from '../contract/types'
import {
  announce,
  Dialog,
  failure,
  filled,
  Icon,
  keep,
  kept,
  Options,
  type Problem,
  ProblemNote,
  problemOf,
  ProfileSelect,
  reasons,
  refang,
  refresh,
  request,
  short,
  stamp,
  urlFor,
  useParamsState,
  useSession,
  Why,
} from './core'
import { Blocked, brandKinds, guess, needDeclaration } from './Items'
import { occurred, offsetField } from './Kept'
import { CreateProfile } from './Registry'
type Kind = T.ItemKind | T.BrandingKind | ''
type Entry = {
  key: number
  what: 'file' | 'link' | 'text'
  file?: File
  title: string
  body: string // the text, or the address
  note: string
  kind: Kind
  shape?: T.BrandingKind // what a picture would be as branding, by its shape
  date: string
  time: string // of day, when it is known, and the clock it was read on
  offset: string
  origin: string
  authority: string
  password: string
  written: boolean
  many: boolean // a box that takes one address on each line
  open: boolean // what is rarely filled in is in view
  fresh?: boolean // asked for by its button, so the typing starts in it
  force: boolean
  step: '' | 'Sending...' | 'Reading...' | 'Saved'
  item?: string // set once it has arrived: another try goes on from here and does not send it again
  judged?: boolean // it was accepted already, so only the claim is left
  error?: Problem
}
type Change = Partial<Omit<Entry, 'key' | 'what' | 'file'>>
type Got = { files: File[]; text: string; pasted: boolean }
type Ask = Partial<Got> & {
  branding?: boolean
  profile?: T.ProfileRef
  claim?: Pick<T.Claim, 'id' | 'label'>
  rows?: Entry[]
}
const Asking = createContext<(ask: Ask) => void>(() => {})
/** Opens the one dialog that takes evidence in, from wherever it is asked for. */
export const useIntake = () => useContext(Asking)
let last = 0
const isPicture = (f: File) =>
  f.type.startsWith('image/') || /\.(png|jpe?g|webp|gif|bmp|tiff?)$/i.test(f.name)
const isBranding = (k: Kind): k is T.BrandingKind => brandKinds.some((b) => b === k)
const count = (n: number, one: string) => n + ' ' + one + (n === 1 ? '' : 's')
const entry = (x: Partial<Entry> & Pick<Entry, 'what'>): Entry => ({
  key: ++last,
  title: '',
  body: '',
  note: '',
  kind: '',
  date: '',
  time: '',
  offset: '',
  origin: '',
  authority: '',
  password: '',
  written: false,
  many: false,
  open: false,
  force: false,
  step: '',
  ...x,
})
const address = /^https?:\/\/\S+$/i
// Each once, in the order they were given.
const addresses = (text: string) => [
  ...new Set(
    text
      .split(/\s+/)
      .map((l) => refang(l))
      .filter(Boolean),
  ),
]
const sizeOf = (x: Entry) => (x.many ? Math.max(1, addresses(x.body).length) : 1)
function fromFile(file: File, pasted: boolean, branding: boolean): Entry {
  const bare = branding ? file.name.replace(/\.[a-z0-9]{1,5}$/i, '') || file.name : file.name,
    // A picture from the clipboard is always called image.png, which says nothing.
    title = pasted && file.name === 'image.png' ? 'Screenshot ' + stamp(new Date().toISOString()) : bare
  return entry({
    what: 'file',
    file,
    title: title.slice(0, 300),
    kind: isPicture(file)
      ? branding
        ? ''
        : 'IMAGE'
      : /\.(zip|7z|rar|sql|csv|tgz|tar|gz|bz2|xz)$/i.test(file.name)
        ? 'DUMP'
        : 'FILE',
  })
}
function fromText(text: string): Entry[] {
  const lines = text
    .split(/\r?\n/)
    .map((l) => refang(l.trim()))
    .filter(Boolean)
  if (!lines.length) return []
  return lines.every((l) => address.test(l))
    ? [...new Set(lines)].map((body) => entry({ what: 'link', body }))
    : [entry({ what: 'text', body: text })]
}

// Files, text and links that are dropped or pasted anywhere on the page, unless something on it takes them itself.
function useIncoming(on: boolean, take: (got: Got) => void) {
  const [over, set] = useState(false)
  useEffect(() => {
    if (!on) return
    let ours = false // a drag that began on this page is somebody moving text about, not evidence arriving
    const own = (e: Event) => e.target instanceof Element && !!e.target.closest('[data-takes]'),
      field = (e: Event) =>
        e.target instanceof Element && !!e.target.closest('input:not([type=file]),textarea'),
      wanted = (e: DragEvent) => {
        if (own(e)) return false
        const types = e.dataTransfer?.types ?? []
        return types.includes('Files') || (!ours && !field(e) && types.includes('text/plain'))
      }
    const begin = () => void (ours = true),
      end = () => void (ours = false)
    const drag = (e: DragEvent) => {
      const yes = wanted(e)
      if (yes) {
        e.preventDefault()
        e.dataTransfer!.dropEffect = 'copy'
      }
      set(yes)
    }
    const leave = (e: DragEvent) => {
      if (!e.relatedTarget) set(false)
    }
    const drop = (e: DragEvent) => {
      const yes = wanted(e)
      set(false)
      ours = false
      if (!yes) return
      e.preventDefault()
      const files = [...e.dataTransfer!.files]
      take({ files, text: files.length ? '' : e.dataTransfer!.getData('text'), pasted: false })
    }
    const paste = (e: ClipboardEvent) => {
      const text = e.clipboardData?.getData('text') ?? '',
        found = [...(e.clipboardData?.files ?? [])],
        // A spreadsheet puts a picture of the cells beside their words. The words are what was copied.
        files = text && found.every((f) => f.name === 'image.png') ? [] : found
      if (e.defaultPrevented || (!files.length && !text.trim()) || (field(e) && text)) return
      e.preventDefault()
      take({ files, text: files.length ? '' : text, pasted: true })
    }
    const all = { dragstart: begin, dragend: end, dragover: drag, dragleave: leave, drop, paste }
    for (const [k, f] of Object.entries(all)) window.addEventListener(k, f as EventListener)
    return () => {
      for (const [k, f] of Object.entries(all)) window.removeEventListener(k, f as EventListener)
    }
  }, [on, take])
  return on && over
}
/** Only the underlined words open the chooser. */
export function Browse({
  take,
  pictures = false,
  children,
}: {
  take: (files: File[]) => void
  pictures?: boolean
  children: string
}) {
  const words = pictures ? 'Browse pictures' : 'Browse files'
  return (
    <div className="drop">
      {children}
      <label className="browse">
        <span aria-hidden="true">{words}</span>
        <input
          aria-label={words}
          type="file"
          accept={pictures ? 'image/*' : undefined}
          multiple
          onChange={(e) => {
            if (e.target.files?.length) take([...e.target.files])
            e.target.value = ''
          }}
        />
      </label>
    </div>
  )
}
// One at a time: thirty photographs opened together would take all the memory there is.
let drawing: Promise<unknown> = Promise.resolve()
function Preview({
  id,
  file,
  seen,
}: {
  id: number
  file: File
  seen: (key: number, shape: T.BrandingKind) => void
}) {
  const canvas = useRef<HTMLCanvasElement>(null),
    [failed, set] = useState(false)
  useEffect(() => {
    let here = true
    drawing = drawing.then(async () => {
      if (!here) return
      try {
        const picture = await createImageBitmap(file),
          { width, height } = picture,
          scale = Math.min(1, 480 / Math.max(width, height)),
          c = canvas.current
        if (here && c) {
          c.width = Math.max(1, Math.round(width * scale))
          c.height = Math.max(1, Math.round(height * scale))
          c.getContext('2d')?.drawImage(picture, 0, 0, c.width, c.height)
          seen(id, guess(width, height))
        }
        picture.close()
      } catch {
        if (!here) return
        set(true)
        seen(id, 'OTHER')
      }
    })
    return () => {
      here = false
    }
  }, [id, file, seen])
  return (
    <span className="plate">
      {failed ? (
        <span className="noshot">
          <Icon name="IMAGE" />
          No preview
        </span>
      ) : (
        <canvas ref={canvas} role="img" aria-label={'Preview of ' + file.name} width="1" height="1" />
      )}
    </span>
  )
}
function Row({
  x,
  branding,
  running,
  waiting,
  others,
  patch,
  seen,
  remove,
  share,
  use,
}: {
  x: Entry
  branding: boolean
  running: boolean
  waiting: boolean
  others: boolean
  patch: (key: number, change: Change) => void
  seen: (key: number, shape: T.BrandingKind) => void
  remove: () => void
  share: () => void
  use?: () => Promise<void>
}) {
  const { admin } = useSession(),
    set = (change: Change) => patch(x.key, change),
    picture = !!x.file && isPicture(x.file),
    sourced = x.kind === 'CHAT' || x.kind === 'DUMP',
    name = x.file?.name ?? (x.what === 'link' ? (x.many ? 'Links' : 'Link') : 'Text'),
    called = x.title || x.body.trim().split('\n')[0].slice(0, 80) || name,
    // When the material is from is asked for on request, and stays once there is something in it.
    [asked, ask] = useState(false),
    dated = asked || !!x.date || !!x.time || !!x.offset.trim()
  if (dated && !asked) ask(true)
  return (
    <li>
      {picture ? (
        <Preview id={x.key} file={x.file!} seen={seen} />
      ) : (
        <span className="plate">
          <Icon name={x.what === 'link' ? 'LINK' : x.kind || 'FILE'} />
        </span>
      )}
      <fieldset className="stack" disabled={!!x.item}>
        <legend className={x.file ? 'mono' : ''}>{name}</legend>
        {x.what === 'text' && (
          <label>
            Text
            <textarea
              required
              autoFocus={x.fresh}
              value={x.body}
              onChange={(e) => set({ body: e.target.value })}
            />
          </label>
        )}
        <div className={'grid' + (x.what === 'link' ? ' address' : '')}>
          {x.many && (
            <label className="addresses">
              Addresses, one per line
              <textarea
                required
                autoFocus={x.fresh}
                className="mono"
                rows={Math.min(10, Math.max(3, x.body.split('\n').length + 1))}
                value={x.body}
                spellCheck={false}
                placeholder="https://"
                onChange={(e) => {
                  const body = e.target.value
                      .split('\n')
                      .map((l) => refang(l))
                      .join('\n'),
                    wrong = addresses(body).find((l) => !address.test(l))
                  e.target.setCustomValidity(
                    wrong ? 'This is not an address that starts with http:// or https://: ' + wrong : '',
                  )
                  set({ body })
                }}
              />
            </label>
          )}
          {x.what === 'link' && !x.many && (
            <label>
              Address
              <input
                type="url"
                required
                className="mono"
                value={x.body}
                onChange={(e) => set({ body: refang(e.target.value), force: false })}
              />
            </label>
          )}
          {sizeOf(x) === 1 && (
            <label>
              Title
              <input
                maxLength={300}
                value={x.title}
                placeholder={x.what === 'text' ? 'The first line' : undefined}
                onChange={(e) => set({ title: e.target.value })}
              />
            </label>
          )}
          {x.file && (
            <label>
              Kind
              <select
                name="kind"
                required
                value={x.kind}
                onChange={(e) => set({ kind: e.target.value as Kind })}
              >
                {!x.kind && <option value="">Choose</option>}
                {picture && (
                  <optgroup label="Branding">
                    <Options group="branding" values={brandKinds} />
                  </optgroup>
                )}
                <optgroup label={picture ? 'Not branding' : 'Kind'}>
                  <Options group="kind" values={['IMAGE', 'CHAT', 'DUMP', 'FILE']} />
                </optgroup>
              </select>
            </label>
          )}
        </div>
        {x.what !== 'link' && dated && (
          <div className="grid times">
            <label>
              Date of the material
              <input
                type="date"
                required={!!x.time}
                autoFocus={asked && !x.date && !x.time}
                value={x.date}
                onChange={(e) => set({ date: e.target.value })}
              />
            </label>
            <label>
              Time of day
              <input
                type="time"
                required={!!x.offset.trim()}
                value={x.time}
                onChange={(e) => set({ time: e.target.value })}
              />
            </label>
            <label>
              UTC offset
              <input {...offsetField} value={x.offset} onChange={(e) => set({ offset: e.target.value })} />
            </label>
          </div>
        )}
        {sourced && (
          <div className="grid">
            <label>
              Origin
              <select
                name="provenance_class"
                required={x.kind === 'CHAT'}
                value={x.origin}
                onChange={(e) => set({ origin: e.target.value })}
              >
                <option value="">{x.kind === 'CHAT' ? 'Choose origin' : 'Not recorded'}</option>
                <Options group="provenance" />
              </select>
            </label>
            {['SEIZED', 'DISCLOSED'].includes(x.origin) && (
              <label>
                Authority
                <input required value={x.authority} onChange={(e) => set({ authority: e.target.value })} />
              </label>
            )}
            {x.kind === 'DUMP' && (
              <label>
                Archive password
                <input
                  autoComplete="off"
                  value={x.password}
                  onChange={(e) => set({ password: e.target.value })}
                />
              </label>
            )}
          </div>
        )}
        {x.what === 'text' && (
          <label>
            <input type="checkbox" checked={x.written} onChange={(e) => set({ written: e.target.checked })} />
            Written by this actor
          </label>
        )}
        {(picture && x.kind === 'IMAGE' && x.shape) ||
        (sourced && x.origin && others) ||
        x.what !== 'text' ||
        !dated ? (
          <div className="row extras">
            {picture && !branding && x.kind === 'IMAGE' && x.shape && (
              <button type="button" className="text" onClick={() => set({ kind: x.shape })}>
                Add to branding
              </button>
            )}
            {sourced && x.origin && others && (
              <button type="button" className="text" onClick={share}>
                Same origin for the others
              </button>
            )}
            {x.what !== 'link' && !dated && (
              <button type="button" className="text" onClick={() => ask(true)}>
                Add a date
              </button>
            )}
            {x.what !== 'text' && !x.open && (
              <button type="button" className="text" onClick={() => set({ open: true })}>
                {x.file ? 'Add a description' : 'Add a note'}
              </button>
            )}
          </div>
        ) : null}
        {x.open && (
          <label>
            {x.file ? 'Description' : sizeOf(x) > 1 ? 'Note for each of them' : 'Note'}
            <textarea value={x.note} onChange={(e) => set({ note: e.target.value })} />
          </label>
        )}
      </fieldset>
      {running ? (
        <small className="step">{x.step || (x.error || !waiting ? '' : 'Waiting')}</small>
      ) : (
        <button
          type="button"
          className="icon"
          aria-label={'Remove ' + called}
          title="Remove"
          onClick={remove}
        >
          <Icon name="close" />
        </button>
      )}
      {x.error && (
        <div className="full">
          <ProblemNote error={x.error} />
          {needDeclaration(x.error, admin)}
          {!running && x.error.existing && (
            <div className="row">
              {x.what === 'link' && !use && (
                <label>
                  <input
                    type="checkbox"
                    checked={x.force}
                    onChange={(e) => set({ force: e.target.checked })}
                  />
                  Add it again
                </label>
              )}
              {use && (
                <button type="button" onClick={() => void use()}>
                  {isBranding(x.kind) ? 'Add that one to branding' : 'Use that one'}
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </li>
  )
}
function AddEvidence({
  ask,
  here,
  close,
}: {
  ask: Ask
  here?: T.ProfileRef
  close: (left: Entry[], who?: T.ProfileRef) => void
}) {
  const { meta, label } = useSession(),
    { claim, branding = false } = ask,
    accepted = meta.files_accepted
  const read = useCallback(
    ({ files, text, pasted }: Got): Entry[] => [
      ...(accepted ? files.filter((f) => !branding || isPicture(f)) : []).map((f) =>
        fromFile(f, pasted, branding),
      ),
      ...fromText(text),
    ],
    [accepted, branding],
  )
  const wrong = useCallback(
    (files: File[]) => (branding ? files.filter((f) => !isPicture(f)).map((f) => f.name) : []),
    [branding],
  )
  const [rows, setList] = useState(
      () => ask.rows ?? read({ files: ask.files ?? [], text: ask.text ?? '', pasted: !!ask.pasted }),
    ),
    [refused, refuse] = useState(() => wrong(ask.files ?? [])),
    // Opened from an address, the dialog is there before the page knows its own profile.
    [chosen, choose] = useState(ask.profile),
    // Once something of a batch is saved, the rest goes to the same profile, wherever the page has gone since. What is
    // saved cannot be judged for another, and one batch is not to be split between two by accident.
    [held, hold] = useState<T.ProfileRef>(),
    who = held ?? chosen ?? here,
    [making, make] = useState(false),
    [found, place] = useState(''),
    [places] = useState(() => kept<string>('found')),
    [linked, link] = useState(false),
    [run, setRun] = useState<{ n: number; of: number }>(),
    [after, tell] = useState(''),
    [stopping, halt] = useState(false),
    stop = useRef(false),
    form = useRef<HTMLFormElement>(null),
    judging = linked || !!claim,
    known = ask.profile ?? here
  useEffect(() => {
    stop.current = false
    return () => {
      stop.current = true
    }
  }, [])
  const patch = useCallback(
      (key: number, change: Change) =>
        setList((now) => now.map((x) => (x.key === key ? { ...x, ...change } : x))),
      [],
    ),
    seen = useCallback(
      (key: number, shape: T.BrandingKind) =>
        setList((now) => now.map((x) => (x.key === key ? { ...x, shape, kind: x.kind || shape } : x))),
      [],
    ),
    take = useCallback(
      (got: Got) => {
        const more = read(got)
        setList((now) => [...now, ...more])
        refuse(wrong(got.files))
      },
      [read, wrong],
    )
  // A conversation export says what it is in its first lines. The guess stays open to change.
  const peeked = useRef(new Set<number>())
  useEffect(() => {
    for (const x of rows) {
      if (!x.file || peeked.current.has(x.key)) continue
      peeked.current.add(x.key)
      if (x.kind === 'FILE' && /\.json$/i.test(x.file.name))
        void x.file
          .slice(0, 2048)
          .text()
          .then((t) => {
            if (/"messages"\s*:/.test(t))
              setList((now) =>
                now.map((y) => (y.key === x.key && y.kind === 'FILE' ? { ...y, kind: 'CHAT' } : y)),
              )
          })
    }
  }, [rows])
  const over = useIncoming(!run && !making, take)
  // True once the server has read it. False when the person stopped waiting. Another try has it read again.
  async function reading(id: string, again: boolean) {
    while (!stop.current) {
      const d = await request<Pick<T.ItemCard, 'processing' | 'processing_note'>>(
        '/items/' + id + '/processing',
      )
      if (d.processing === 'FAILED' && again) {
        again = false
        await request('/items/' + id + '/search-again', {})
        continue
      }
      if (d.processing === 'FAILED')
        throw failure('Saved as a possible, not linked. ' + (d.processing_note || 'It could not be read.'))
      if (d.processing === 'DONE') return true
      await new Promise((done) => setTimeout(done, 1000))
    }
    return false
  }
  async function send(x: Entry, root: string) {
    // A day alone, or the instant a time of day names on the clock it was read on.
    const { occurred_at, occurred_offset } = occurred({
      occurred: x.date,
      occurred_time: x.time,
      occurred_offset: x.offset.trim(),
    })
    if (x.what === 'link')
      return request<T.ItemCard>(root + 'link', {
        ...filled({ url: x.body, title: x.title, note: x.note }),
        ...(x.force && { force: true }),
      })
    if (x.what === 'text')
      return request<T.ItemCard>(root + 'text', {
        ...filled({ title: x.title, occurred_at: occurred_at ?? '', source_url: found }),
        ...(occurred_offset !== null && { occurred_offset }),
        body: x.body,
        written_by_subject: x.written,
      })
    const file = x.file!
    if (file.size > meta.max_upload_bytes)
      throw failure('It is larger than ' + Math.floor(meta.max_upload_bytes / 1048576) + ' MB.')
    const body = new FormData(),
      sourced = x.kind === 'CHAT' || x.kind === 'DUMP',
      fields = {
        kind: isBranding(x.kind) ? 'IMAGE' : x.kind,
        branding: isBranding(x.kind) ? x.kind : '',
        title: x.title,
        description: x.note,
        occurred_at: occurred_at ?? '',
        occurred_offset: occurred_offset === null ? '' : String(occurred_offset),
        source_url: found,
        provenance_class: sourced ? x.origin : '',
        authority: ['SEIZED', 'DISCLOSED'].includes(x.origin) && sourced ? x.authority : '',
        password: x.kind === 'DUMP' ? x.password : '',
      }
    for (const [k, v] of Object.entries(filled(fields))) body.set(k, v)
    body.set('file', file, file.name)
    return request<T.ItemCard>(root + 'upload', body)
  }
  async function save(v: Record<string, string>) {
    if (!who) return
    // A box of addresses becomes one row for each, so that each can succeed or fail by itself.
    const list = rows.flatMap((x) =>
      x.many
        ? addresses(x.body).map((body, _, { length }) =>
            entry({ what: 'link', body, note: x.note, title: length === 1 ? x.title : '', open: !!x.note }),
          )
        : [x],
    )
    setList(list)
    const left = new Map<number, string>(),
      done = new Set<number>()
    stop.current = false
    halt(false)
    tell('')
    refuse([])
    setRun({ n: 0, of: list.length })
    const finish = (key: number) => {
      done.add(key)
      patch(key, { step: 'Saved' })
      setRun({ n: done.size, of: list.length })
    }
    for (const x of list) patch(x.key, { error: undefined })
    for (const x of list) {
      if (stop.current) break
      if (x.item) {
        if (judging) left.set(x.key, x.item)
        else finish(x.key)
        continue
      }
      patch(x.key, { step: 'Sending...' })
      try {
        const { id } = await send(x, '/profiles/' + who.id + '/items/')
        hold(who)
        if (judging) {
          left.set(x.key, id)
          patch(x.key, { item: id, step: 'Reading...' })
        } else finish(x.key)
      } catch (e) {
        const error = problemOf(e)
        patch(x.key, { step: '', error })
        // The others would be refused for the same reason.
        if (error.code === 'declaration_needed') break
      }
    }
    if (found) keep('found', found, 3)
    void refresh()
    for (const [key, id] of left) {
      if (stop.current) break
      patch(key, { step: 'Reading...' })
      const x = list.find((y) => y.key === key)
      try {
        if (!x?.judged) {
          if (!(await reading(id, !!x?.item))) break
          await request('/items/' + id + '/state', {
            state: 'LINKED',
            relevance: v.relevance,
            reason: v.reason,
          })
          patch(key, { judged: true })
          keep(reasons('Link', who.id), v.reason, 3)
        }
        if (claim)
          await request('/claims/' + claim.id + '/items/' + id, { role: v.role, note: v.note }, 'PUT')
        finish(key)
      } catch (e) {
        patch(key, { step: '', error: problemOf(e) })
      }
    }
    if (left.size) void refresh()
    setRun(undefined)
    setList((now) => now.filter((x) => !done.has(x.key)).map((x) => ({ ...x, step: '' })))
    if (done.size < list.length) {
      tell((done.size ? done.size + ' saved, ' : '') + (list.length - done.size) + ' left')
      return
    }
    const elsewhere = who.id !== here?.id
    announce(
      claim
        ? 'Attached to ' + short(claim.label)
        : (branding ? count(done.size, 'picture') : String(done.size)) +
            ' added' +
            (elsewhere ? ' to ' + short(who.display_name) : ''),
      elsewhere ? { label: 'Open', to: urlFor(who) + '?tab=evidence&tray=open' } : undefined,
    )
    close([])
  }
  // The same file is on the profile already, so that item can do what the new one was for.
  async function use(x: Entry) {
    const there = x.error!.existing!
    hold(who)
    if (claim)
      return patch(x.key, {
        item: there.id,
        judged: ['LINKED', 'SEALED'].includes(there.state),
        error: undefined,
      })
    try {
      await request('/items/' + there.id, { branding: x.kind }, 'PATCH')
      setList((now) => now.filter((y) => y.key !== x.key))
      announce('Added to branding')
      void refresh()
    } catch (e) {
      patch(x.key, { error: problemOf(e) })
    }
  }
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    e.stopPropagation()
    void save(Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>)
  }
  function end() {
    stop.current = true
    halt(true)
    // A browser lets the second Escape through, and a dialog that is gone has nothing left to show.
    if (!form.current?.closest('dialog')?.open) close([])
  }
  const list = rows,
    n = list.reduce((sum, x) => sum + sizeOf(x), 0),
    add = (what: 'link' | 'text') =>
      setList([...list, entry({ what, open: what === 'link', many: what === 'link', fresh: true })]),
    spent = n > 0 && list.every((x) => x.error?.existing && !x.force && !x.item),
    everyone = list.every((x) => x.judged),
    sources = list.filter((x) => x.kind === 'CHAT' || x.kind === 'DUMP'),
    name = who && short(who.display_name)
  const intake = !run && (
    <>
      {accepted ? (
        <Browse pictures={branding} take={(files) => take({ files, text: '', pasted: false })}>
          {n
            ? 'Drop or paste more'
            : branding
              ? 'Drop pictures, or paste them'
              : 'Drop or paste files, text or links'}
        </Browse>
      ) : (
        <Blocked />
      )}
      {!branding && (
        <div className="row">
          <button type="button" onClick={() => add('text')}>
            Text
          </button>
          <button type="button" onClick={() => add('link')}>
            Link
          </button>
        </div>
      )}
    </>
  )
  return (
    // While it is saving, closing stops it first, so nobody loses sight of what was left behind.
    <Dialog
      roomy
      title={claim ? 'Evidence for ' + short(claim.label) : branding ? 'Add branding' : 'Add evidence'}
      close={run ? end : () => close(list, who)}
    >
      <form ref={form} onSubmit={submit} className={over ? 'stack over' : 'stack'}>
        <fieldset disabled={!!run} className="stack">
          <legend className="hidden">{branding ? 'Pictures' : 'Evidence'}</legend>
          {!known && held && (
            <div className="row whom">
              <label className="grow">
                Which actor or group?
                <select disabled value={held.id}>
                  <option value={held.id}>{held.display_name}</option>
                </select>
              </label>
            </div>
          )}
          {!known && !held && (
            <div className="row whom">
              <label className="grow">
                Which actor or group?
                <ProfileSelect
                  key={who?.id ?? ''}
                  label="Which actor or group?"
                  required
                  initial={who ? { id: who.id, name: who.display_name } : null}
                  choose={choose}
                />
              </label>
              <button type="button" onClick={() => make(true)}>
                New actor
              </button>
            </div>
          )}
          {!!refused.length && (
            <ProblemNote
              error={{
                ...failure(refused.length === 1 ? 'Not a picture' : 'Not pictures'),
                reasons: refused,
              }}
            />
          )}
          {!n && intake}
          {!!n && (
            <ul className={'newpictures' + (n > 3 || !list.some((x) => x.file) ? ' many' : '')}>
              {list.map((x) => (
                <Row
                  key={x.key}
                  x={x}
                  branding={branding}
                  running={!!run}
                  waiting={!stopping}
                  others={sources.some((y) => y !== x && !y.origin)}
                  patch={patch}
                  seen={seen}
                  remove={() => setList(list.filter((y) => y !== x))}
                  share={() =>
                    setList(
                      list.map((y) =>
                        sources.includes(y) && !y.origin
                          ? { ...y, origin: x.origin, authority: x.authority }
                          : y,
                      ),
                    )
                  }
                  use={claim || isBranding(x.kind) ? () => use(x) : undefined}
                />
              ))}
            </ul>
          )}
          {!!n && intake}
          {list.some((x) => x.what !== 'link' && !x.item) && (
            <div className="why">
              <label>
                Where it was found
                <input
                  type="url"
                  className="mono"
                  value={found}
                  placeholder="https://"
                  onChange={(e) => place(refang(e.target.value))}
                />
              </label>
              {!!places.length && (
                <div className="row" role="group" aria-label="Used before">
                  {places.map((p) => (
                    <button key={p} type="button" className="mono" title={p} onClick={() => place(p)}>
                      {p}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
          {!!n && who && !everyone && !spent && (
            <fieldset className="stack whose">
              <legend>
                {n === 1 ? 'Is this about ' : 'Are these about '}
                <bdi>{name}</bdi>?
              </legend>
              {!claim && (
                <div className="row">
                  {[false, true].map((v) => (
                    <label key={String(v)}>
                      <input type="radio" name="whose" checked={linked === v} onChange={() => link(v)} />
                      {v ? label('state', 'LINKED') : label('state', 'POSSIBLE') + ', to judge later'}
                    </label>
                  ))}
                </div>
              )}
              {judging && (
                <div className="grid">
                  <label>
                    How sure are you?
                    <select name="relevance" required defaultValue="">
                      <option value="">Choose confidence</option>
                      <Options group="confidence" />
                    </select>
                  </label>
                  <Why key={who.id} from={reasons('Link', who.id)} />
                </div>
              )}
            </fieldset>
          )}
          {!!n && claim && (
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
          )}
        </fieldset>
        {(!!n || !!run || !!after) && (
          <div className="row finish">
            {spent ? (
              <button type="button" className="primary" onClick={() => close([])}>
                Done
              </button>
            ) : (
              !!n && (
                <button className="primary" disabled={!!run} aria-busy={!!run}>
                  {claim
                    ? everyone
                      ? 'Attach'
                      : 'Accept and attach'
                    : branding
                      ? 'Add ' + count(n, 'picture')
                      : linked
                        ? 'Add and link' + (n > 1 ? ' ' + n : '')
                        : n === 1
                          ? 'Add possible'
                          : 'Add ' + n + ' possibles'}
                </button>
              )
            )}
            {run && (
              <button type="button" disabled={stopping} onClick={end}>
                {stopping ? 'Stopping...' : 'Stop'}
              </button>
            )}
            {/* As in every dialog: what goes on first, and leaving beside it. */}
            {!run && !spent && (
              <button type="button" className="quiet" onClick={() => close(list, who)}>
                Cancel
              </button>
            )}
            <div role="status" className="row">
              {run ? (
                <>
                  <progress max={run.of} value={run.n} aria-label="Saved" />
                  {run.n} of {run.of} saved
                </>
              ) : (
                after
              )}
            </div>
          </div>
        )}
      </form>
      {making && (
        <CreateProfile
          kind="INDIVIDUAL"
          close={() => make(false)}
          created={(p) => {
            choose(p)
            make(false)
          }}
        />
      )}
    </Dialog>
  )
}
/** Holds the dialog, and listens for what is dropped or pasted on any page. `here` is the open profile, if it can be changed. */
export function Intake({ here, children }: { here?: T.ProfileRef; children: ReactNode }) {
  const [ask, set] = useState<Ask & { n: number }>(),
    { params, change } = useParamsState(),
    { write } = useSession(),
    blank = params.new === 'evidence',
    now = ask ?? (blank ? { n: 0 } : undefined),
    onBranding = !!here && params.tab === 'branding'
  const open = useCallback((x: Ask) => set({ ...x, n: ++last }), []),
    take = useCallback(
      (got: Got) => {
        if (document.querySelector('dialog[open]:not(.drawer)')) return
        open({ ...got, branding: onBranding && got.files.some(isPicture) })
      },
      [open, onBranding],
    ),
    over = useIncoming(write && !now, take)
  return (
    <Asking.Provider value={open}>
      {children}
      {over && (
        <div className="dropping" aria-hidden="true">
          <strong>{here ? 'Drop to add to ' + short(here.display_name) : 'Drop to add evidence'}</strong>
        </div>
      )}
      {write && now && (
        <AddEvidence
          key={now.n}
          ask={now}
          here={here}
          close={(left, profile) => {
            set(undefined)
            if (blank) change({ new: '' })
            if (left.length)
              announce(left.length + ' not added', {
                label: 'Bring back',
                run: () => open({ ...now, profile, rows: left }),
              })
          }}
        />
      )}
    </Asking.Provider>
  )
}
