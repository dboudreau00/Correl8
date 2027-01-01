import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import type * as T from '../contract/types'
import {
  Action,
  announce,
  base,
  Choice,
  Confidence,
  Copy,
  Data,
  date,
  defang,
  Dialog,
  Download,
  Empty,
  failure,
  filled,
  Form,
  Identifier,
  ItemLink,
  KindIcon,
  Loading,
  Options,
  Panel,
  Popup,
  type Problem,
  ProblemNote,
  ProfileLink,
  ProfileSelect,
  refresh,
  request,
  stamp,
  StateChip,
  Table,
  TlpChip,
  ItemTitle,
  useAction,
  useData,
  useParamsState,
  useSession,
  age,
} from './core'
export const possible = (i: T.ItemCard) => i.state === 'POSSIBLE' && !i.purged_at
export const usable = (i: T.ItemCard) =>
  ['LINKED', 'SEALED'].includes(i.state) && !i.purged_at && !i.integrity_failed
export const bad = (a: T.ProfilePage) =>
  a.items.some((i) => i.integrity_failed && !i.purged_at && i.state !== 'RULED_OUT')
export const excerpt = (i: T.ItemCard) => (i.kind === 'LINK' ? defang(i.excerpt) : i.excerpt)
export const hashError = (
  <div className="problem" role="alert">
    <strong>A file no longer matches its hash</strong>
    <p>Exports are off for this profile. Restore the file, or rule the item out.</p>
  </div>
)
const noon = (day?: string) => (day ? day + 'T12:00:00Z' : undefined)
const actions = {
  Link: 'LINKED',
  Seal: 'SEALED',
  'Rule out': 'RULED_OUT',
  'Back to possible': 'POSSIBLE',
} as const
export type Decision = keyof typeof actions
const open: Record<T.ItemState, Decision[]> = {
  POSSIBLE: ['Link', 'Seal', 'Rule out'],
  LINKED: ['Seal', 'Rule out', 'Back to possible'],
  RULED_OUT: ['Link', 'Back to possible'],
  SEALED: ['Rule out'],
}
export const allowed = (i: T.ItemCard, action: Decision) =>
  open[i.state].includes(action) &&
  !i.purged_at &&
  i.processing !== 'PENDING' &&
  (!i.integrity_failed || action === 'Rule out')
export function Decide({ i, action, close }: { i: T.ItemCard; action: Decision; close: () => void }) {
  const seal = action === 'Seal',
    relevant = seal || action === 'Link',
    { meta } = useSession(),
    until = date(new Date(Date.now() + meta.policy.sealed_days * 86400000).toISOString())
  return (
    <Dialog title={action} close={close}>
      <strong>
        <ItemTitle title={i.title} />
      </strong>
      <Form
        label={action}
        done={close}
        save={async (v) => {
          const body = filled({ reason: v.reason, relevance: v.relevance })
          if (seal)
            await request('/items/' + i.id + '/seal', { ...body, accept_third_party_data: !!v.accept })
          else {
            const result = await request<{ lowered: string[] }>('/items/' + i.id + '/state', {
              ...body,
              state: actions[action],
            })
            if (result.lowered.length) announce('Confidence lowered for ' + result.lowered.join(', '))
          }
        }}
      >
        {relevant && (
          <label>
            Is this about this actor?
            <select required name="relevance" defaultValue={i.relevance || ''}>
              <option value="">Choose confidence</option>
              <Options group="confidence" />
            </select>
          </label>
        )}
        <label>
          Why?
          <input name="reason" required pattern=".*\S.*" />
        </label>
        {seal && (
          <>
            <div className="warning">
              <strong>Locked until {until}</strong>
              <p>Nobody, administrators included, can undo a seal or shorten the lock.</p>
            </div>
            {i.kind === 'DUMP' && (
              <label>
                <input name="accept" type="checkbox" required />
                Lock everything in this dump, other people&apos;s data included
              </label>
            )}
          </>
        )}
        {action === 'Rule out' && (
          <p>
            {i.state === 'SEALED'
              ? 'The locked copy stays until its lock ends. Claims lose its support.'
              : i.state === 'LINKED'
                ? 'Claims lose its support, and it becomes due for deletion.'
                : 'It stays on the list for deletion.'}
          </p>
        )}
      </Form>
    </Dialog>
  )
}
function Controls({ i, drawer = false }: { i: T.ItemCard; drawer?: boolean }) {
  const [action, set] = useState<Decision>()
  if (i.purged_at || (i.state === 'SEALED' && !drawer)) return null
  return (
    <div className="row controls">
      {open[i.state].map((k) => (
        <button
          key={k}
          className={k === 'Link' ? 'lead' : ''}
          disabled={!allowed(i, k)}
          onClick={() => set(k)}
        >
          {k}
        </button>
      ))}
      {action && <Decide action={action} i={i} close={() => set(undefined)} />}
    </div>
  )
}
function Reading({ id }: { id: string }) {
  const [since] = useState(() => Date.now()),
    r = useData<T.ItemDetail>('/items/' + id, true, { poll: (d) => !d || d.processing === 'PENDING' }),
    state = r.dataUpdatedAt >= since ? r.data?.processing : undefined,
    title = r.data?.title
  useEffect(() => {
    if (!state || state === 'PENDING') return
    announce(title + (state === 'DONE' ? ' finished reading' : ' could not be read'))
    void refresh()
  }, [state, title])
  return (
    <>
      <small>Reading...</small>
      <ProblemNote error={r.error} retry={() => void r.refetch()} />
    </>
  )
}
export function ItemRow({
  i,
  write,
  compact = false,
}: {
  i: T.ItemCard
  write: boolean
  compact?: boolean
}) {
  const days = i.retention_until ? Math.ceil((Date.parse(i.retention_until) - Date.now()) / 86400000) : 99
  return (
    <article className="item stack">
      {i.integrity_failed && <div className="problem">This file no longer matches its hash</div>}
      <div className="row metadata">
        <KindIcon kind={i.kind} />
        {!compact && <StateChip value={i.state} />}
        <small className="end">
          {i.pinned && 'Pinned · '}
          {age(i.created_at)}
        </small>
        <TlpChip value={i.classification} />
      </div>
      <ItemLink i={i} />
      {i.purged_at ? (
        <small>Deleted {date(i.purged_at)}</small>
      ) : (
        <>
          {i.processing === 'PENDING' ? (
            <Reading id={i.id} />
          ) : i.processing === 'FAILED' ? (
            <div className="problem">{i.processing_note || 'This file could not be read'}</div>
          ) : (
            i.excerpt && <p>{excerpt(i)}</p>
          )}
          {days <= 14 && (
            <small className="due">
              {days > 1
                ? days + ' days until deletion'
                : days === 1
                  ? '1 day until deletion'
                  : 'Due for deletion'}
            </small>
          )}
          {i.relevance && (
            <div>
              Is this about this actor? <Confidence value={i.relevance} />
            </div>
          )}
          {write && <Controls i={i} />}
        </>
      )}
    </article>
  )
}
const needDeclaration = (e: Problem, admin: boolean) =>
  e.code === 'declaration_needed' && admin && <Link to="/settings?tab=declarations">Declarations</Link>
function Intake({
  p,
  files,
  text,
  close,
}: {
  p: T.ProfileCard
  files: File[]
  text: string
  close: () => void
}) {
  const [left, setLeft] = useState(files),
    [mode, set] = useState(files.length ? 'File' : /^https?:\/\/\S+$/i.test(text.trim()) ? 'Link' : 'Text'),
    [kind, choose] = useState(
      files.every((f) => f.type.startsWith('image/')) && files.length ? 'IMAGE' : 'FILE',
    ),
    [origin, record] = useState(''),
    { meta, admin } = useSession(),
    many = left.length > 1,
    root = '/profiles/' + p.id + '/items/'
  async function upload(v: Record<string, string>, picked: FormDataEntryValue | null) {
    const list = left.length ? left : picked instanceof File ? [picked] : []
    for (const file of list) {
      if (file.size > meta.max_upload_bytes)
        throw failure(file.name + ' is larger than ' + Math.floor(meta.max_upload_bytes / 1048576) + ' MB')
      const body = new FormData()
      for (const [k, x] of Object.entries(filled(v))) body.set(k, x)
      body.set('file', file, file.name)
      await request(root + 'upload', body)
      // What arrived is not sent again when a later file is refused.
      setLeft((now) => now.filter((f) => f !== file))
    }
  }
  return (
    <Dialog title="Add evidence" close={close}>
      {!files.length && (
        <div className="row">
          {['Text', 'Link', 'File'].map((m) => (
            <button
              aria-pressed={m === mode}
              key={m}
              onClick={() => set(m)}
              disabled={m === 'File' && !meta.files_accepted}
            >
              {m}
            </button>
          ))}
        </div>
      )}
      <Form
        label={many ? 'Add ' + left.length + ' possibles' : 'Add possible'}
        done={close}
        after={(e) => needDeclaration(e, admin)}
        save={(v, f) => {
          const at = noon(v.occurred),
            written_by_subject = !!v.written
          if (mode === 'File') {
            const { title, provenance_class, authority, password } = v
            return upload(
              { title, provenance_class, authority, password, kind, occurred_at: at ?? '' },
              f.get('file'),
            )
          }
          if (mode === 'Link')
            return request(root + 'link', filled({ url: v.url, title: v.title, note: v.note }))
          return request(root + 'text', {
            title: v.title,
            body: v.body,
            occurred_at: at,
            written_by_subject,
          })
        }}
      >
        {mode === 'File' &&
          (many ? (
            <ul className="mono">
              {left.map((f, i) => (
                <li key={i}>{f.name}</li>
              ))}
            </ul>
          ) : (
            !files.length && (
              <label>
                File
                <input type="file" name="file" required />
              </label>
            )
          ))}
        {mode === 'Link' && (
          <label>
            Address
            <input name="url" required type="url" defaultValue={text.trim()} />
          </label>
        )}
        {!many && (
          <label>
            Title
            <input name="title" required={mode === 'Text'} defaultValue={files[0]?.name} maxLength={300} />
          </label>
        )}
        {mode === 'Text' && (
          <label>
            Text
            <textarea name="body" defaultValue={text} required />
          </label>
        )}
        {mode === 'Link' && (
          <>
            <label>
              Note
              <textarea name="note" />
            </label>
            {!meta.link_capture && <small>The address is kept. The page is not fetched.</small>}
          </>
        )}
        {mode === 'File' && (
          <>
            <label>
              Kind
              <select name="kind" value={kind} onChange={(e) => choose(e.target.value)}>
                <Options group="kind" values={['FILE', 'IMAGE', 'CHAT', 'DUMP']} />
              </select>
            </label>
            {(kind === 'CHAT' || kind === 'DUMP') && (
              <label>
                Origin
                <select
                  name="provenance_class"
                  required={kind === 'CHAT'}
                  value={origin}
                  onChange={(e) => record(e.target.value)}
                >
                  <option value="">{kind === 'CHAT' ? 'Choose origin' : 'Not recorded'}</option>
                  <Options group="provenance" />
                </select>
              </label>
            )}
            {['SEIZED', 'DISCLOSED'].includes(origin) && (
              <label>
                Authority
                <input required name="authority" />
              </label>
            )}
            {['DUMP', 'FILE'].includes(kind) && (
              <label>
                Archive password
                <input name="password" autoComplete="off" />
              </label>
            )}
          </>
        )}
        {mode !== 'Link' && (
          <label>
            Date of the material
            <input name="occurred" type="date" />
          </label>
        )}
        {mode === 'Text' && (
          <label>
            <input name="written" type="checkbox" />
            Written by this actor
          </label>
        )}
      </Form>
    </Dialog>
  )
}
export function Tray({ a }: { a: T.ProfilePage }) {
  const p = a.profile,
    { meta, admin } = useSession(),
    { params, change } = useParamsState(),
    [files, setFiles] = useState<File[]>([]),
    [text, setText] = useState(''),
    [drag, setDrag] = useState(false),
    items = a.items.filter(possible)
  function add(list: File[] = [], text = '') {
    if (!p.can_write || (list.length && !meta.files_accepted)) return
    setFiles(list)
    setText(text)
    change({ new: 'evidence' })
  }
  return (
    <section
      aria-label="Possibles"
      className={'tray stack ' + (drag ? 'drag' : '')}
      onDragOver={(e) => {
        if (!p.can_write) return
        e.preventDefault()
        setDrag(true)
      }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => {
        if (!p.can_write || (e.target as Element).closest('dialog')) return
        e.preventDefault()
        setDrag(false)
        add([...e.dataTransfer.files], e.dataTransfer.getData('text'))
      }}
      onPaste={(e) => {
        if (!p.can_write || (e.target as Element).closest('dialog,input:not([type=file]),textarea')) return
        e.preventDefault()
        add([...e.clipboardData.files], e.clipboardData.getData('text'))
      }}
    >
      <div className="between">
        <h2>
          Possibles <span className="chip">{items.length}</span>
        </h2>
        {p.can_write && (
          <button aria-label="Add evidence" onClick={() => add()}>
            +
          </button>
        )}
      </div>
      {p.can_write && (
        <>
          {!meta.files_accepted ? (
            <div className="warning">
              An administrator must complete the declarations before files are accepted.{' '}
              {admin && <Link to="/settings?tab=declarations">Declarations</Link>}
            </div>
          ) : (
            <label className="drop">
              Drop files, paste text or a link
              <input
                aria-label="Browse files"
                type="file"
                multiple
                onChange={(e) => {
                  if (e.target.files?.length) add([...e.target.files])
                  e.target.value = ''
                }}
              />
              <span>Browse files</span>
            </label>
          )}
          {params.new === 'evidence' && (
            <Intake
              p={p}
              files={files}
              text={text}
              close={() => {
                setFiles([])
                setText('')
                change({ new: '' })
              }}
            />
          )}
        </>
      )}
      {items.length ? (
        items.map((i) => <ItemRow key={i.id} i={i} write={p.can_write} compact />)
      ) : (
        <Empty>No possibles waiting</Empty>
      )}
    </section>
  )
}
export function EvidenceTab({ a }: { a: T.ProfilePage }) {
  const [state, set] = useState(''),
    [kind, pick] = useState('')
  const list = a.items
    .filter((i) => (!state || state === i.state) && (!kind || kind === i.kind))
    .sort((a, b) => Number(b.pinned) - Number(a.pinned))
  const row = (i: T.ItemCard) => <ItemRow i={i} key={i.id} write={a.profile.can_write} />
  const shown = new Set(list.map((i) => i.id)),
    under = Map.groupBy(list, (i) => (i.parent_id && shown.has(i.parent_id) ? i.parent_id : ''))
  return (
    <div className="stack">
      <div className="grid">
        <label>
          State
          <select value={state} onChange={(e) => set(e.target.value)}>
            <option value="">All states</option>
            <Options group="state" />
          </select>
        </label>
        <label>
          Kind
          <select value={kind} onChange={(e) => pick(e.target.value)}>
            <option value="">All kinds</option>
            <Options group="kind" />
          </select>
        </label>
      </div>
      {list.length ? (
        under.get('')?.map((i) => (
          <div key={i.id}>
            {row(i)}
            {under.has(i.id) && <div className="indent">{under.get(i.id)!.map(row)}</div>}
          </div>
        ))
      ) : state || kind ? (
        <Empty
          clear={() => {
            set('')
            pick('')
          }}
        >
          No results
        </Empty>
      ) : (
        <Empty>No evidence yet</Empty>
      )}
    </div>
  )
}
// One line for each speaker. The control shows what has been said so far, and choosing saves.
function SpeakerBadge({ speaker, subject }: { speaker: string; subject: boolean }) {
  return (
    <span aria-hidden="true" className={subject ? 'avatar subject' : 'avatar'}>
      {Array.from(speaker).slice(0, 2).join('').toUpperCase()}
    </span>
  )
}
function SpeakerRow({ s, d }: { s: T.Speaker; d: T.ItemDetail }) {
  const act = useAction(),
    [other, choose] = useState(false),
    now = s.incidental ? 'none' : (s.profile?.id ?? '')
  const save = (profile_id: string | null, incidental = false) =>
    act.run(async () => {
      await request('/items/' + d.id + '/speakers', { key: s.key, profile_id, incidental }, 'PUT')
      choose(false)
    })
  return (
    <li className="speaker">
      <span className="row nowrap">
        <SpeakerBadge speaker={s.name} subject={s.profile?.id === d.profile_id} />
        <code title={s.name}>{s.name}</code>
      </span>
      <small>{s.messages.toLocaleString('en-US')}</small>
      {d.can_write ? (
        <select
          aria-label={'Who is ' + s.name}
          disabled={act.busy}
          value={other ? 'other' : now}
          onChange={(e) => {
            const v = e.target.value
            choose(v === 'other')
            if (v !== 'other') void save(v === 'none' ? null : v || null, v === 'none')
          }}
        >
          <option value="">Not said yet</option>
          <option value={d.profile.id}>{d.profile.display_name}</option>
          {s.profile && s.profile.id !== d.profile.id && (
            <option value={s.profile.id}>{s.profile.display_name}</option>
          )}
          <option value="other">Another profile</option>
          <option value="none">Not a subject</option>
        </select>
      ) : s.incidental ? (
        'Not a subject'
      ) : s.profile ? (
        <ProfileLink p={s.profile} />
      ) : (
        'Not said yet'
      )}
      {other && (
        <div className="wide-cell">
          <ProfileSelect
            label={'Profile for ' + s.name}
            exclude={d.profile.id}
            on={(id) => id && void save(id)}
          />
        </div>
      )}
      {act.error && <div className="wide-cell">{act.note}</div>}
    </li>
  )
}
function Chat({ d }: { d: T.ItemDetail }) {
  const nav = useNavigate(),
    chat = d.chat!
  return (
    <>
      {chat.notes.map((n, i) => (
        <p key={i}>{n}</p>
      ))}
      <div className="between">
        <h2>Speakers</h2>
        {d.can_write && (
          <Action
            doIt={async () => {
              const batch = await request<T.ImportBatch>('/profiles/' + d.profile_id + '/imports', {
                source: 'CHAT',
                item_id: d.id,
              })
              nav('/imports/' + batch.id)
            }}
          >
            Start a group map from this
          </Action>
        )}
      </div>
      <ul className="speakers" aria-label="Speakers" tabIndex={0}>
        {chat.speakers.map((s) => (
          <SpeakerRow key={s.key} s={s} d={d} />
        ))}
      </ul>
      <Messages d={d} />
    </>
  )
}
const page = 100
function Messages({ d }: { d: T.ItemDetail }) {
  const [speaker, set] = useState(''),
    [words, find] = useState(''),
    [at, go] = useState(0),
    act = useAction(),
    path = (offset: number, limit = page) =>
      '/items/' +
      d.id +
      '/messages?' +
      new URLSearchParams({
        ...filled({ speaker, q: words }),
        limit: String(limit),
        offset: String(offset),
      }),
    r = useData<T.Page<T.ChatMessage>>(path(at), true, { keep: true }),
    total = r.data?.total ?? 0,
    subjects = new Set(d.chat!.speakers.filter((s) => s.profile?.id === d.profile_id).map((s) => s.key))
  // Messages come in order, so the day is found by halving instead of by reading everything before it.
  async function jump(day: string) {
    let low = 0,
      high = total
    while (low < high) {
      const middle = Math.floor((low + high) / 2 / page) * page,
        { rows } = await request<T.Page<T.ChatMessage>>(path(middle)),
        here = rows.findIndex((m) => m.at && m.at >= day)
      if (here > 0) {
        low = middle + here
        break
      }
      if (here === 0) high = middle
      else low = middle + rows.length
      if (!rows.length) break
    }
    go(Math.max(0, Math.min(low, total - 1)))
  }
  return (
    <>
      <div className="grid">
        <label>
          Speaker
          <select
            value={speaker}
            onChange={(e) => {
              set(e.target.value)
              go(0)
            }}
          >
            <option value="">Everyone</option>
            {d.chat!.speakers.map((s) => (
              <option key={s.key} value={s.key}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Jump to date
          <input
            type="date"
            onChange={(e) => e.target.value && act.run(() => jump(e.target.value), false)}
          />
        </label>
      </div>
      <form
        className="row nowrap"
        onSubmit={(e) => {
          e.preventDefault()
          find(String(new FormData(e.currentTarget).get('q')).trim())
          go(0)
        }}
      >
        <input name="q" type="search" aria-label="Search messages" placeholder="Search messages" />
        <button>Search</button>
      </form>
      {act.note}
      {r.isPending && <Loading />}
      <ProblemNote error={r.error} retry={() => void r.refetch()} />
      <div className={r.isPlaceholderData ? 'messages refreshing' : 'messages'}>
        {r.data?.rows.map((m) => {
          const subject = subjects.has(m.speaker_key)
          return (
            <blockquote key={m.seq} className={subject ? 'from-subject' : ''}>
              <SpeakerBadge speaker={m.speaker} subject={subject} />
              <div className={m.incidental ? 'muted' : ''}>
                <div className="row">
                  <code>{m.speaker}</code>
                  <small>{m.at ? stamp(m.at) : 'No time'}</small>
                </div>
                <p className="pre">{m.body}</p>
              </div>
            </blockquote>
          )
        })}
      </div>
      {r.data && !total && <Empty>No messages</Empty>}
      {total > page && (
        <div className="row">
          <button disabled={!at} onClick={() => go(Math.max(0, at - page))}>
            Earlier
          </button>
          {at + 1} to {Math.min(at + page, total)} of {total.toLocaleString('en-US')}
          <button disabled={at + page >= total} onClick={() => go(at + page)}>
            Later
          </button>
        </div>
      )}
    </>
  )
}
function Picture({ d }: { d: T.ItemDetail }) {
  const [zoom, set] = useState(false),
    box = useRef<HTMLDivElement>(null)
  const meta = Object.entries(d.image?.exif ?? {})
  return (
    <>
      {d.has_image && (
        <>
          <div className="row">
            <button onClick={() => set(!zoom)}>{zoom ? 'Zoom out' : 'Zoom in'}</button>
            {d.can_write && (
              <Action doIt={() => request('/profiles/' + d.profile_id, { avatar_item_id: d.id }, 'PATCH')}>
                Use as profile picture
              </Action>
            )}
          </div>
          <div className="scroll" ref={box} tabIndex={zoom ? 0 : undefined}>
            <img
              className={zoom ? 'zoom' : 'photo'}
              src={base + '/items/' + d.id + '/image'}
              alt={d.title}
            />
          </div>
        </>
      )}
      {d.image && (
        <>
          {meta.length ? (
            <Table
              cols={['Metadata', 'Value']}
              rows={meta.map(([k, v]) => [
                k,
                <>
                  <code>{String(v)}</code>
                  <Copy text={String(v)} />
                </>,
              ])}
            />
          ) : (
            <p>No metadata in the file</p>
          )}
          <h3>Text read from the image</h3>
          {d.image.ocr_state !== 'done' ? (
            <p>
              {d.image.ocr_state === 'failed'
                ? 'The text could not be read'
                : 'Text reading is not available'}
            </p>
          ) : (
            !d.text && <p>No text found</p>
          )}
        </>
      )}
    </>
  )
}
function Dump({ d }: { d: T.ItemDetail }) {
  const x = d.dump
  return (
    <>
      {x && (
        <>
          <strong>
            {x.lines.toLocaleString('en-US')} rows read, {x.matched.toLocaleString('en-US')} kept
          </strong>
          {x.truncated && <p>The listing is cut short</p>}
          {x.original_deleted && <p>The original was deleted. The matches stay.</p>}
          <Table
            cols={['File', 'Rows', 'Kept', 'Note']}
            rows={x.files.map((f) => [
              <code>{f.path}</code>,
              f.lines?.toLocaleString('en-US'),
              f.matches,
              f.note,
            ])}
          />
        </>
      )}
      {!!d.children && (
        <Data<T.ProfilePage> path={'/profiles/' + d.profile_id}>
          {(a) =>
            a.items
              .filter((i) => i.parent_id === d.id)
              .map((i) => <ItemRow key={i.id} i={i} write={d.can_write} />)
          }
        </Data>
      )}
      {x && (
        <Panel title="Searched for">
          <div className="pad stack">
            <ul className="terms mono" aria-label="Searched for" tabIndex={0}>
              {x.needles.map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
            {!!x.skipped.length && (
              <p>
                Too short to search for: <code>{x.skipped.join(', ')}</code>
              </p>
            )}
          </div>
        </Panel>
      )}
      {d.can_write && d.processing !== 'PENDING' && !x?.original_deleted && (
        <Form
          label="Search again"
          secondary
          save={(v) => request('/items/' + d.id + '/search-again', filled(v))}
        >
          <label>
            Archive password
            <input name="password" autoComplete="off" />
          </label>
        </Form>
      )}
    </>
  )
}
function Edit({ d }: { d: T.ItemDetail }) {
  return (
    <Popup label="Edit" title="Edit item">
      {(close) => (
        <Form
          label="Save item"
          done={close}
          save={(v) =>
            request(
              '/items/' + d.id,
              {
                title: v.title,
                description: v.description,
                classification: v.classification,
                occurred_at: v.occurred
                  ? v.occurred === d.occurred_at?.slice(0, 10)
                    ? undefined
                    : noon(v.occurred)
                  : null,
                written_by_subject: !!v.written,
              },
              'PATCH',
            )
          }
        >
          <label>
            Title
            <input name="title" required defaultValue={d.title} maxLength={300} />
          </label>
          <label>
            Description
            <textarea name="description" defaultValue={d.description} />
          </label>
          <Choice group="classification" title="Classification" initial={d.classification} />
          <label>
            Date of the material
            <input name="occurred" type="date" defaultValue={d.occurred_at?.slice(0, 10)} />
          </label>
          <label>
            <input name="written" type="checkbox" defaultChecked={d.written_by_subject} />
            Written by this actor
          </label>
        </Form>
      )}
    </Popup>
  )
}
function Keep({ d }: { d: T.ItemDetail }) {
  return (
    <Popup label="Keep longer" title="Keep longer">
      {(close) => (
        <Form
          label="Keep longer"
          done={close}
          save={(v) => request('/items/' + d.id + '/retention', { until: noon(v.until), reason: v.reason })}
        >
          <label>
            Until
            <input name="until" type="date" required min={new Date().toISOString().slice(0, 10)} />
          </label>
          <label>
            Why?
            <input name="reason" required pattern=".*\S.*" />
          </label>
        </Form>
      )}
    </Popup>
  )
}
function Details({ d }: { d: T.ItemDetail }) {
  const { label } = useSession(),
    [matches, set] = useState<boolean>(),
    size =
      d.size < 1024
        ? d.size + ' bytes'
        : d.size < 1048576
          ? (d.size / 1024).toFixed(1) + ' KB'
          : (d.size / 1048576).toFixed(1) + ' MB'
  const hash = (v: string) => (
    <>
      <code>{v}</code>
      <Copy text={v} />
    </>
  )
  const rows = [
    ['Source', label('acquisition', d.acquisition)],
    d.provenance_class && ['Origin', label('provenance', d.provenance_class)],
    d.authority && ['Authority', d.authority],
    ['Added', d.created_by.name + ', ' + stamp(d.created_at)],
    d.occurred_at && ['Date of the material', date(d.occurred_at)],
    d.written_by_subject && ['Written by', 'This actor'],
    d.sources_shared_with > 0 && [
      'Same source',
      d.sources_shared_with === 1 ? '1 other item' : d.sources_shared_with + ' other items',
    ],
    d.filename && ['File', <code>{d.filename}</code>],
    ['Size', size],
    ['SHA-256', hash(d.sha256)],
    ['BLAKE3', hash(d.blake3)],
    d.locked_until && [
      'Locked until',
      date(d.locked_until) + (d.sealed_by ? ', sealed by ' + d.sealed_by.name : ''),
    ],
    d.retention_until && ['Due for deletion', date(d.retention_until)],
  ].filter((r) => !!r)
  return (
    <>
      <div className="between">
        <h2>Details</h2>
        <div className="row">
          {d.can_write && d.state !== 'SEALED' && <Edit d={d} />}
          {d.can_write && d.retention_until && <Keep d={d} />}
          <Action
            doIt={async () =>
              set((await request<{ matches: boolean }>('/items/' + d.id + '/verify', {})).matches)
            }
          >
            Check the file
          </Action>
          {!d.dump?.original_deleted && (
            <Download path={'/items/' + d.id + '/download'} filename={d.filename || d.title}>
              Download original
            </Download>
          )}
        </div>
      </div>
      {matches !== undefined && (
        <p role="status" className={matches ? 'success' : 'problem'}>
          {matches ? 'The file matches its hash' : 'The file does not match its hash'}
        </p>
      )}
      <Table look="fields" cols={['Field', 'Value']} rows={rows} />
    </>
  )
}
function Content({ d }: { d: T.ItemDetail }) {
  const path = '/items/' + d.id,
    { label } = useSession()
  return (
    <>
      {d.integrity_failed && hashError}
      <div className="row">
        <StateChip value={d.state} />
        <TlpChip value={d.classification} />
        <KindIcon kind={d.kind} />
        <span className="end">
          <ProfileLink p={d.profile} />
        </span>
      </div>
      {d.purged_at ? (
        <>
          <strong>Deleted {date(d.purged_at)}</strong>
          <p>The title, the hash and the history stay.</p>
          <code>{d.sha256}</code>
        </>
      ) : (
        <>
          {d.state === 'SEALED' && (
            <div className="sealed">
              <strong>Sealed, locked until {date(d.locked_until)}</strong>
              <p>Nobody, administrators included, can undo it or shorten the lock.</p>
            </div>
          )}
          {d.can_write && (
            <div className="row">
              <Controls i={d} drawer />
              <Action doIt={() => request(path, { pinned: !d.pinned }, 'PATCH')}>
                {d.pinned ? 'Unpin' : 'Pin'}
              </Action>
            </div>
          )}
          <div>
            Is this about this actor? <Confidence value={d.relevance} none="Not judged" />
            {d.relevance_reason && <p>{d.relevance_reason}</p>}
          </div>
          {d.processing === 'PENDING' ? (
            <Reading id={d.id} />
          ) : (
            d.processing === 'FAILED' && (
              <div className="problem">{d.processing_note || 'This file could not be read'}</div>
            )
          )}
          {d.processing === 'DONE' && d.processing_note && <small>{d.processing_note}</small>}
          {d.source_url && (
            <div className="row nowrap">
              <code>{defang(d.source_url)}</code>
              <Copy text={d.source_url} />
            </div>
          )}
          {d.description && d.kind !== 'LINK' && <p className="pre">{d.description}</p>}
          <Picture d={d} />
          {d.text && !d.chat && (
            <div className="reading pre" tabIndex={0} role="region" aria-label="Text">
              {d.kind === 'LINK' ? defang(d.text) : d.text}
            </div>
          )}
          {d.text_truncated && <small>Only the beginning is shown. The original holds the rest.</small>}
          {d.chat && <Chat d={d} />}
          {d.kind === 'DUMP' && <Dump d={d} />}
          <Panel title="Used by">
            {d.used_by.map((c) => (
              <div className="line" key={c.claim_id}>
                {c.label}
                <small>
                  {label('section', c.section)} · {c.role === 'SUPPORTS' ? 'Supports' : 'Contradicts'}
                </small>
              </div>
            ))}
            {d.events.map((e) => (
              <div className="line" key={e.id}>
                <Link to={'/events/' + e.id}>{e.title}</Link>
                <small>Event</small>
              </div>
            ))}
            {!d.used_by.length && !d.events.length && <Empty>No claims rest on this</Empty>}
          </Panel>
          <Panel title="Identifiers">
            {d.found.length ? (
              d.found.map((f) => (
                <div className="line" key={f.type + f.norm}>
                  <Identifier a={f} />
                  {f.also_on.map((p) => (
                    <span key={p.id} className="row">
                      Also on <ProfileLink p={p} />
                    </span>
                  ))}
                  <span className="end">
                    {f.on_profile ? (
                      <small>On this profile</small>
                    ) : (
                      d.can_write && (
                        <Action
                          doIt={() =>
                            request('/profiles/' + d.profile_id + '/accounts', {
                              type: f.type,
                              value: f.value,
                              item_id: d.id,
                            })
                          }
                        >
                          Add to profile
                        </Action>
                      )
                    )}
                  </span>
                </div>
              ))
            ) : (
              <Empty>No identifiers found</Empty>
            )}
          </Panel>
          <Details d={d} />
        </>
      )}
      <h2>Custody log</h2>
      <div className="log" role="region" aria-label="Custody log" tabIndex={0}>
        {d.custody.map((l) => (
          <div key={l.seq}>
            <time>{stamp(l.at)}</time> {l.label} · {l.actor}
          </div>
        ))}
      </div>
    </>
  )
}
export function ItemDrawer({ id }: { id: string }) {
  const { change } = useParamsState(),
    r = useData<T.ItemDetail>('/items/' + id)
  return (
    <Dialog drawer title={r.data?.title || 'Evidence'} close={() => change({ item: '' })}>
      {r.isPending && <Loading />}
      <ProblemNote error={r.error} retry={() => void r.refetch()} />
      {r.data && r.error?.code !== 'not_found' && <Content d={r.data} />}
    </Dialog>
  )
}
