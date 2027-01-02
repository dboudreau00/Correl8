import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import type * as T from '../contract/types'
import {
  Action,
  Age,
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
  filled,
  Form,
  Icon,
  Identifier,
  ItemLink,
  ItemTitle,
  keep,
  KindIcon,
  learned,
  Loading,
  num,
  Options,
  Panel,
  Popup,
  type Problem,
  ProblemNote,
  ProfileLink,
  ProfileSelect,
  reasons,
  refresh,
  request,
  SearchBox,
  short,
  stamp,
  StateChip,
  Suggested,
  Table,
  TlpChip,
  urlFor,
  useAction,
  useData,
  useParamsState,
  useSession,
  Why,
} from './core'
import { StillThere } from './Forums'
import { ActivityLink } from './Audit'
import { Browse, useIntake } from './Intake'
import { Custody, DeleteItem, GoingSoon, moment, occurred, Receipt, Repair, TimeFields, Trash } from './Kept'
import { CreateProfile } from './Registry'
import { Whose } from './Money'
export const possible = (i: T.ItemCard) => i.state === 'POSSIBLE' && !i.purged_at
export const usable = (i: T.ItemCard) =>
  ['LINKED', 'SEALED'].includes(i.state) && !i.purged_at && !i.integrity_failed
export const bad = (a: T.ProfilePage) =>
  a.items.some((i) => i.integrity_failed && !i.purged_at && i.state !== 'RULED_OUT')
export const excerpt = (i: T.ItemCard) => (i.kind === 'LINK' ? defang(i.excerpt) : i.excerpt)
// A text without a title is called by its first words, and printing both says the same thing twice.
const echoes = (i: T.ItemCard) => !!i.excerpt && i.excerpt.startsWith(i.title.replace(/…$/, ''))
// What the excerpt says beyond the title.
function beyond(i: T.ItemCard) {
  const more = echoes(i) ? i.excerpt.slice(i.title.replace(/…$/, '').length).trim() : ''
  return echoes(i) ? more && '…' + more : excerpt(i)
}
export const hashError = (
  <div className="problem" role="alert">
    <strong>A file no longer matches its hash</strong>
    <p>Exports are off for this profile. Restore the file, or rule the item out.</p>
  </div>
)
export const brandKinds: T.BrandingKind[] = [
  'LOGO',
  'AVATAR',
  'BANNER',
  'THREAD',
  'ADVERT',
  'SITE',
  'OTHER',
]
export const branded = (i: T.ItemCard) =>
  i.kind === 'IMAGE' && !!i.branding && i.state !== 'RULED_OUT' && !i.purged_at
// What a picture most likely is, by its shape alone. It is offered, and the person decides.
export function guess(width: number, height: number): T.BrandingKind {
  const wide = width / height
  return wide >= 2.5 ? 'BANNER' : wide <= 0.8 ? 'THREAD' : wide > 0.87 && wide < 1.15 ? 'AVATAR' : 'LOGO'
}
export const noon = (day?: string) => (day ? day + 'T12:00:00Z' : undefined)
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
// Who an item is about, by name when the page knows it.
const named = (i: { profile?: T.ProfileRef }, p?: T.ProfileRef) => {
  const who = p ?? i.profile
  return who ? <bdi>{short(who.display_name)}</bdi> : 'this actor'
}
// What is being judged, in view while it is judged.
function Material({ i, open }: { i: T.ItemCard; open?: () => void }) {
  return (
    <div className="material">
      <div className="row metadata">
        <KindIcon kind={i.kind} branding={i.branding} />
        <small>{date(i.occurred_at ?? i.created_at)}</small>
        {open && (
          <button type="button" className="text end" onClick={open}>
            Open in full
          </button>
        )}
      </div>
      {i.has_image && (
        <span className="plate">
          <Shot i={i} alt={i.title} />
        </span>
      )}
      {i.excerpt ? <p className="pre">{excerpt(i)}</p> : !i.has_image && <small>No text to show</small>}
    </div>
  )
}
type Undo = { i: T.ItemCard; p?: T.ProfileRef }
export function Decide({
  i,
  p,
  action,
  close,
  done,
  inside = false,
}: {
  i: T.ItemCard & { profile?: T.ProfileRef }
  p?: T.ProfileRef
  action: Decision
  close: () => void
  done?: () => void
  inside?: boolean
}) {
  const seal = action === 'Seal',
    relevant = seal || action === 'Link',
    { meta } = useSession(),
    { change } = useParamsState(),
    who = p ?? i.profile,
    until = date(new Date(Date.now() + meta.policy.sealed_days * 86400000).toISOString()),
    past = reasons(action, i.profile_id),
    accept = (
      <label>
        <input name="accept" type="checkbox" required />
        Lock everything in this {i.kind === 'DUMP' ? 'dump' : 'file'}, other people&apos;s data included
      </label>
    )
  return (
    <Dialog title={action === 'Link' && who ? 'Link to ' + short(who.display_name) : action} close={close}>
      {!echoes(i) && (
        <strong>
          <ItemTitle title={i.title} />
        </strong>
      )}
      <Material
        i={i}
        open={
          inside
            ? undefined
            : () => {
                close()
                change({ item: i.id })
              }
        }
      />
      <Form
        label={action}
        after={(e) => e.code === 'third_party_data' && i.kind !== 'DUMP' && accept}
        done={() => {
          close()
          done?.()
        }}
        save={async (v) => {
          const body = filled({ reason: v.reason, relevance: v.relevance })
          let now: T.ItemCard,
            lowered: string[] = []
          if (seal)
            now = await request<T.ItemCard>('/items/' + i.id + '/seal', {
              ...body,
              accept_third_party_data: !!v.accept,
            })
          else
            ({ item: now, lowered } = await request<{ item: T.ItemCard; lowered: string[] }>(
              '/items/' + i.id + '/state',
              { ...body, state: actions[action] },
            ))
          learned(now)
          if (!seal) keep(past, v.reason, 3)
          const title = short(i.title)
          announce(
            {
              Link: 'Linked: ' + title + '. It can now support a claim.',
              Seal: 'Sealed: ' + title,
              'Rule out': 'Ruled out: ' + title,
              'Back to possible': 'Possible again: ' + title,
            }[action],
            // A seal has no way back, and neither has ruling out what is sealed.
            seal || action === 'Back to possible' || i.state === 'SEALED'
              ? undefined
              : {
                  label: 'Change',
                  run: () =>
                    window.dispatchEvent(
                      new CustomEvent('undo', { detail: { i: now, p: who } satisfies Undo }),
                    ),
                },
          )
          if (lowered.length) announce('Confidence lowered for ' + lowered.join(', '))
        }}
      >
        {relevant && (
          <label>
            <span>Is this about {named(i, p)}?</span>
            <select required name="relevance" defaultValue={i.relevance || ''}>
              <option value="">Choose confidence</option>
              <Options group="confidence" />
            </select>
          </label>
        )}
        {/* Linked already, it has its reason. Sealing it is the same judgement, and the words stay theirs to change. */}
        <Why from={seal ? undefined : past} first={seal ? i.relevance_reason : ''} />
        {seal && (
          <>
            <div className="warning">
              <strong>Locked until {until}</strong>
              <p>Nobody, administrators included, can undo a seal or shorten the lock.</p>
            </div>
            {i.kind === 'DUMP' && accept}
          </>
        )}
        {action === 'Rule out' && (
          <div className="warning">
            {i.state === 'SEALED'
              ? 'The locked copy stays until its lock ends. Claims lose its support.'
              : i.state === 'LINKED'
                ? 'Claims lose its support, and it becomes due for deletion.'
                : 'It stays on the list for deletion.'}
          </div>
        )}
      </Form>
    </Dialog>
  )
}
/** The way back from a decision, asked for in the notice about it. */
export function Undoing() {
  const [now, set] = useState<Undo>()
  useEffect(() => {
    const listen = (e: Event) => set((e as CustomEvent<Undo>).detail)
    window.addEventListener('undo', listen)
    return () => window.removeEventListener('undo', listen)
  }, [])
  return now && <Decide key={now.i.id} {...now} action="Back to possible" close={() => set(undefined)} />
}
/** The row of items somebody is working through, so that the drawer can go on to the next. */
export const Line = createContext<{ ids: string[]; set: (ids: string[]) => void }>({
  ids: [],
  set: () => {},
})
export const judgingKeys: Record<string, Decision> = { l: 'Link', s: 'Seal', r: 'Rule out' }
const keyOf = (k: Decision) => Object.keys(judgingKeys).find((x) => judgingKeys[x] === k)?.toUpperCase()
export const typing = (e: KeyboardEvent) =>
  e.ctrlKey ||
  e.altKey ||
  e.metaKey ||
  e.repeat ||
  (e.target as Element).matches('input:not([type=checkbox]),textarea,select')
function Controls({
  i,
  p,
  drawer = false,
  keys = false,
  hints = keys,
  done,
  step,
}: {
  i: T.ItemCard
  p?: T.ProfileRef
  drawer?: boolean
  keys?: boolean // the keys are listened for here
  hints?: boolean // the keys are listened for by the list this stands in
  done?: () => void
  step?: boolean
}) {
  const [action, set] = useState<Decision>()
  useEffect(() => {
    if (!keys) return
    function key(e: KeyboardEvent) {
      const what = judgingKeys[e.key.toLowerCase()]
      if (!what || typing(e) || document.querySelectorAll('dialog[open]').length > 1 || !allowed(i, what))
        return
      e.preventDefault()
      set(what)
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [keys, i])
  if (i.purged_at || (i.state === 'SEALED' && !drawer)) return null
  return (
    <>
      <div className="row controls">
        {open[i.state].map((k) => (
          <button
            key={k}
            className={k === 'Link' ? 'lead' : ''}
            data-step={step && k === 'Seal' ? 'sealed_exhibit' : undefined}
            disabled={!allowed(i, k)}
            // The key that does the same, where the keys are listening.
            title={hints && keyOf(k) ? 'Key ' + keyOf(k) : undefined}
            aria-keyshortcuts={hints ? keyOf(k) : undefined}
            onClick={() => set(k)}
          >
            {k}
          </button>
        ))}
      </div>
      {action && (
        <Decide action={action} i={i} p={p} inside={drawer} done={done} close={() => set(undefined)} />
      )}
    </>
  )
}
// Waiting for a file to be read is not looking at it, so this asks only whether it has been.
function Reading({ id, title }: { id: string; title: string }) {
  const [since] = useState(() => Date.now()),
    r = useData<Pick<T.ItemCard, 'processing' | 'processing_note'>>('/items/' + id + '/processing', true, {
      poll: (d) => !d || d.processing === 'PENDING',
    }),
    state = r.dataUpdatedAt >= since ? r.data?.processing : undefined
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
export const dragged = 'application/x-correl8-item'
export function ItemRow({
  i,
  p,
  write,
  compact = false,
  step,
  keys = false,
}: {
  i: T.ItemCard & { profile?: T.ProfileRef }
  p?: T.ProfileRef
  write: boolean
  compact?: boolean
  step?: boolean
  keys?: boolean // the list it stands in listens for L, S and R
}) {
  const days = i.retention_until ? Math.ceil((Date.parse(i.retention_until) - Date.now()) / 86400000) : 99
  return (
    <article
      className="item stack"
      draggable={compact && write}
      onDragStart={(e) => {
        if (compact && write) e.dataTransfer.setData(dragged, i.id)
      }}
    >
      {i.integrity_failed && <div className="problem">This file no longer matches its hash</div>}
      <div className="row metadata">
        <KindIcon kind={i.kind} branding={i.branding} />
        {!compact && <StateChip value={i.state} />}
        <small className="end">
          {i.pinned && 'Pinned · '}
          <Age at={i.created_at} />
        </small>
        <TlpChip value={i.classification} />
      </div>
      <ItemLink i={i} />
      {i.purged_at ? (
        <small>Deleted {date(i.purged_at)}</small>
      ) : (
        <>
          {i.processing === 'PENDING' ? (
            <Reading id={i.id} title={i.title} />
          ) : i.processing === 'FAILED' ? (
            <div className="problem">{i.processing_note || 'This file could not be read'}</div>
          ) : (
            beyond(i) && <p>{beyond(i)}</p>
          )}
          {i.original_deleted && <small className="due">The original was deleted. What matched stays.</small>}
          {i.kind === 'LINK' && i.processing_note && <small className="due">{i.processing_note}</small>}
          {days <= 14 && !i.original_deleted && (
            <span className="chip warn" title={date(i.retention_until)}>
              {days > 1
                ? days + ' days until deletion'
                : days === 1
                  ? '1 day until deletion'
                  : 'Due for deletion'}
            </span>
          )}
          {i.relevance && (
            <div>
              Is this about {named(i, p)}? <Confidence value={i.relevance} />
            </div>
          )}
          {write && <Controls i={i} p={p ?? i.profile} step={step} hints={keys} />}
        </>
      )}
    </article>
  )
}
export const needDeclaration = (e: Problem, admin: boolean) =>
  e.code === 'declaration_needed' && admin && <Link to="/settings?tab=declarations">Declarations</Link>
export function Blocked() {
  const { admin } = useSession()
  return (
    <div className="warning">
      An administrator must complete the declarations before files are accepted. Text and links work.{' '}
      {admin && <Link to="/settings?tab=declarations">Declarations</Link>}
    </div>
  )
}
// The safe copy. Its size is known before it arrives, so the page does not move when it does.
export function Shot({
  i,
  size,
  alt = '',
}: {
  i: Pick<T.ItemCard, 'id' | 'has_image' | 'processing'>
  size?: { width: number | null; height: number | null }
  alt?: string
}) {
  const [lost, set] = useState(false)
  if (!i.has_image || lost)
    return (
      <span className="noshot">
        <Icon name="IMAGE" />
        {lost ? 'Did not load' : i.processing === 'PENDING' ? 'Reading...' : 'Could not be read'}
      </span>
    )
  return (
    <img
      alt={alt}
      loading="lazy"
      decoding="async"
      width={size?.width ?? undefined}
      height={size?.height ?? undefined}
      src={base + '/items/' + i.id + '/image'}
      onError={() => set(true)}
    />
  )
}
function Alike({ x, here }: { x: T.BrandAsset['looks_like'][number]; here: string }) {
  const { change } = useParamsState(),
    { label } = useSession(),
    own = x.profile.id === here
  return (
    <div className="alike">
      <button
        className="thumb"
        aria-label={'Open ' + x.title}
        title={x.title}
        onClick={() => change({ item: x.item_id })}
      >
        <Shot i={{ id: x.item_id, has_image: true, processing: 'DONE' }} />
      </button>
      <div>
        <p>
          {x.same_file ? 'Same file as' : 'Looks like'}{' '}
          {x.branding && x.branding !== 'OTHER'
            ? 'the ' + label('branding', x.branding).toLowerCase()
            : 'a picture'}{' '}
          on{' '}
          {own ? (
            'this profile'
          ) : (
            <Link className="mono" to={urlFor(x.profile)}>
              <bdi>{x.profile.display_name}</bdi>
            </Link>
          )}
        </p>
        <div className="row">
          <Suggested />
          {!own && <Link to={'/compare?a=' + here + '&b=' + x.profile.id}>Compare</Link>}
        </div>
      </div>
    </div>
  )
}
// A stock avatar can look like fifty others. The closest come first, the rest when asked for.
export function Alikes({ found, here }: { found: T.BrandAsset['looks_like']; here: string }) {
  const [all, set] = useState(false)
  return (
    <>
      {(all ? found : found.slice(0, 3)).map((x) => (
        <Alike key={x.item_id} x={x} here={here} />
      ))}
      {!all && found.length > 3 && (
        <button className="text" onClick={() => set(true)}>
          Show all {found.length}
        </button>
      )}
    </>
  )
}
export function Tray({ a }: { a: T.ProfilePage }) {
  const p = a.profile,
    { meta } = useSession(),
    intake = useIntake(),
    items = a.items.filter(possible)
  return (
    <section aria-label="Possibles" className="tray">
      <div className="between">
        <h2>
          Possibles <span className="chip">{items.length}</span>
        </h2>
        {p.can_write && items.length > 1 && <Link to={'/evidence?profile_id=' + p.id}>Judge together</Link>}
        {p.can_write && (
          <button className="icon" aria-label="Add a possible" title="Add a possible" onClick={() => intake({})}>
            <Icon name="plus" />
          </button>
        )}
      </div>
      {p.can_write &&
        (meta.files_accepted ? (
          <Browse take={(files) => intake({ files })}>Drop or paste files, text or links</Browse>
        ) : (
          <Blocked />
        ))}
      {items.length ? (
        <div className="traylist">
          {items.map((i) => (
            <ItemRow key={i.id} i={i} p={p} write={p.can_write} compact />
          ))}
        </div>
      ) : (
        <Empty>No possibles waiting</Empty>
      )}
    </section>
  )
}
export function BrandFilter() {
  return (
    <>
      <option value="">All</option>
      <option value="any">Any branding</option>
      <Options group="branding" values={brandKinds} />
    </>
  )
}
const wide = matchMedia('(min-width: 1100px)')
export function EvidenceTab({ a }: { a: T.ProfilePage }) {
  const { params, change } = useParamsState(),
    intake = useIntake(),
    { meta, label } = useSession(),
    { kind, branding: brand, q = '' } = params,
    count = (s: string) => a.items.filter((i) => inState(i, s)).length,
    // The possibles stand beside this already, so it opens on what was accepted.
    state = params.state ?? (wide.matches && count('ACCEPTED') ? 'ACCEPTED' : 'ALL'),
    words = q.toLowerCase()
  const list = a.items
    .filter(
      (i) =>
        inState(i, state) &&
        (!kind || kind === i.kind) &&
        (!brand || (brand === 'any' ? !!i.branding : brand === i.branding)) &&
        (!words || (i.title + ' ' + i.excerpt).toLowerCase().includes(words)),
    )
    .sort((a, b) => Number(b.pinned) - Number(a.pinned))
  const first = list.find((i) => allowed(i, 'Seal')),
    row = (i: T.ItemCard) => (
      <ItemRow i={i} p={a.profile} key={i.id} write={a.profile.can_write} step={i === first} />
    )
  const shown = new Set(list.map((i) => i.id)),
    under = Map.groupBy(list, (i) => (i.parent_id && shown.has(i.parent_id) ? i.parent_id : ''))
  if (params.trash)
    return (
      <div className="stack">
        <div className="row">
          <button onClick={() => change({ trash: '' })}>Back to the evidence</button>
        </div>
        <Trash profile={a.profile.id} />
      </div>
    )
  return (
    <div className="stack">
      <GoingSoon items={a.items} />
      <div className="row filters">
        <SearchBox label="Search this evidence" value={q} on={(q) => change({ q })} />
        <label>
          State
          <select value={state} onChange={(e) => change({ state: e.target.value })}>
            <option value="ALL">All</option>
            <option value="ACCEPTED">Linked or sealed</option>
            {Object.keys(meta.labels.state).map((s) => (
              <option key={s} value={s}>
                {label('state', s)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Kind
          <select value={kind ?? ''} onChange={(e) => change({ kind: e.target.value })}>
            <option value="">All</option>
            <Options group="kind" />
          </select>
        </label>
        <label>
          Branding
          <select value={brand ?? ''} onChange={(e) => change({ branding: e.target.value })}>
            <BrandFilter />
          </select>
        </label>
      </div>
      {/* How many are listed, and what leaves the list: quiet, at the end of the bar. */}
      <div className="between listfoot">
        <p className="count">
          {list.length === a.items.length
            ? many(a.items.length, 'item')
            : list.length + ' of ' + many(a.items.length, 'item')}
        </p>
        <button className="quiet small last" onClick={() => change({ trash: '1' })}>
          Trash
        </button>
        <span className="row">
          {/* A schedule lists what there is, or answers for a case. With neither there is nothing to print. */}
          {(a.items.length > 0 || !!a.profile.case_reference) && (
            <>
              <Download
                look="quiet small"
                path={'/profiles/' + a.profile.id + '/disclosure.pdf'}
                filename={a.profile.display_name + '-disclosure-schedule.pdf'}
              >
                Disclosure schedule PDF
              </Download>
              <Download
                look="quiet small"
                path={'/profiles/' + a.profile.id + '/disclosure.csv'}
                filename={a.profile.display_name + '-disclosure-schedule.csv'}
              >
                Disclosure schedule CSV
              </Download>
            </>
          )}
        </span>
      </div>
      {list.length ? (
        under.get('')?.map((i) => (
          <div key={i.id}>
            {row(i)}
            {under.has(i.id) && <div className="indent">{under.get(i.id)!.map(row)}</div>}
          </div>
        ))
      ) : a.items.length ? (
        <Empty clear={() => change({ state: 'ALL', kind: '', branding: '', q: '' })}>No results</Empty>
      ) : (
        <Empty>
          No evidence yet
          {a.profile.can_write && <button onClick={() => intake({})}>Add evidence</button>}
        </Empty>
      )}
    </div>
  )
}
const many = (n: number, one: string) => num(n) + ' ' + one + (n === 1 ? '' : 's')
const inState = (i: T.ItemCard, state: string) =>
  state === 'ALL' || (state === 'ACCEPTED' ? ['LINKED', 'SEALED'].includes(i.state) : i.state === state)
// One line for each speaker. The control shows what has been said so far, and choosing saves.
function SpeakerBadge({ speaker, subject }: { speaker: string; subject: boolean }) {
  return (
    <span aria-hidden="true" className={subject ? 'avatar subject' : 'avatar'}>
      {Array.from(speaker).slice(0, 2).join('').toUpperCase()}
    </span>
  )
}
// A new actor made from something in an item. Afterwards the item is still there.
function NewActor({
  name,
  identifiers,
  close,
  then,
}: {
  name: string
  identifiers?: { type: string; value: string }[]
  close: () => void
  then?: (p: T.ProfileRef) => Promise<unknown>
}) {
  return (
    <CreateProfile
      kind="INDIVIDUAL"
      name={name}
      identifiers={identifiers}
      close={close}
      created={async (p) => {
        close()
        await then?.(p)
        await refresh()
        announce(short(p.display_name) + ' created', { label: 'Open', to: urlFor(p) })
      }}
    />
  )
}
function SpeakerRow({ s, d }: { s: T.Speaker; d: T.ItemDetail }) {
  const act = useAction(),
    [making, make] = useState(false),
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
      <small>{num(s.messages)}</small>
      {d.can_write ? (
        <select
          aria-label={'Who is ' + s.name}
          disabled={act.busy}
          value={other ? 'other' : now}
          onChange={(e) => {
            const v = e.target.value
            if (v === 'new') return make(true)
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
          <option value="new">New actor...</option>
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
      {making && <NewActor name={s.name} close={() => make(false)} then={(p) => save(p.id)} />}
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
      <div className="row nowrap">
        <SearchBox
          label="Search messages"
          value={words}
          on={(q) => {
            find(q.trim())
            go(0)
          }}
        />
      </div>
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
          {at + 1} to {Math.min(at + page, total)} of {num(total)}
          <button disabled={at + page >= total} onClick={() => go(at + page)}>
            Later
          </button>
        </div>
      )}
    </>
  )
}
function SetBranding({ d }: { d: T.ItemDetail }) {
  const title = d.branding ? 'Change branding' : 'Add to branding'
  return (
    <Popup label={title} title={title}>
      {(close) => (
        <Form
          label={d.branding ? 'Save' : title}
          done={close}
          save={(v) => request('/items/' + d.id, { branding: v.branding || null }, 'PATCH')}
        >
          <label>
            What does it show?
            <select
              name="branding"
              defaultValue={d.branding ?? (d.image ? guess(d.image.width, d.image.height) : 'OTHER')}
            >
              <Options group="branding" values={brandKinds} />
              {d.branding && <option value="">Not branding</option>}
            </select>
          </label>
        </Form>
      )}
    </Popup>
  )
}
function Likenesses({ d }: { d: T.ItemDetail }) {
  const r = useData<T.Branding>('/profiles/' + d.profile_id + '/branding'),
    found = r.data?.assets.find((x) => x.id === d.id)?.looks_like ?? []
  return (
    <>
      <ProblemNote error={r.error} retry={() => void r.refetch()} />
      <Alikes found={found} here={d.profile_id} />
    </>
  )
}
function Picture({ d }: { d: T.ItemDetail }) {
  const [zoom, set] = useState(false),
    box = useRef<HTMLDivElement>(null)
  const meta = Object.entries(d.image?.exif ?? {})
  return (
    <>
      {d.kind === 'IMAGE' && (d.has_image || d.can_write) && (
        <div className="row">
          {d.has_image && <button onClick={() => set(!zoom)}>{zoom ? 'Zoom out' : 'Zoom in'}</button>}
          {d.can_write && d.state !== 'RULED_OUT' && <SetBranding d={d} />}
          {d.has_image && d.can_write && (
            <Action doIt={() => request('/profiles/' + d.profile_id, { avatar_item_id: d.id }, 'PATCH')}>
              Use as profile picture
            </Action>
          )}
        </div>
      )}
      {d.has_image && (
        <div className="scroll" ref={box} tabIndex={zoom ? 0 : undefined}>
          <img
            className={zoom ? 'zoom' : 'photo'}
            width={d.image?.width}
            height={d.image?.height}
            src={base + '/items/' + d.id + '/image'}
            alt={d.title}
          />
        </div>
      )}
      {branded(d) && <Likenesses d={d} />}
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
            {num(x.lines)} rows read, {num(x.matched)} kept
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
              .map((i) => <ItemRow key={i.id} i={i} p={d.profile} write={d.can_write} />)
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
const fileKinds: T.ItemKind[] = ['FILE', 'IMAGE', 'CHAT', 'DUMP']
function Edit({ d, as, label = 'Edit' }: { d: T.ItemDetail; as?: T.ItemKind; label?: string }) {
  const [kind, pick] = useState(as ?? d.kind),
    [origin, record] = useState<string>(d.provenance_class ?? ''),
    sourced = kind === 'CHAT' || kind === 'DUMP',
    again = kind !== d.kind
  return (
    <Popup label={label} title="Edit item">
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
                ...dated(d, v),
                exhibit_ref: v.exhibit_ref ?? '',
                written_by_subject: !!v.written,
                ...(d.kind !== 'LINK' && { source_url: v.source_url || null }),
                ...(again && { kind }),
                ...(sourced && {
                  provenance_class: v.provenance_class || null,
                  authority: v.authority || null,
                }),
              },
              'PATCH',
            )
          }
        >
          <label>
            Title
            <input name="title" required defaultValue={d.title} maxLength={300} />
          </label>
          {fileKinds.includes(d.kind) && (
            <label>
              Kind
              <select value={kind} onChange={(e) => pick(e.target.value as T.ItemKind)}>
                <Options group="kind" values={fileKinds} />
              </select>
              {again && <small>The file is read again.</small>}
            </label>
          )}
          {sourced && (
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
          {sourced && ['SEIZED', 'DISCLOSED'].includes(origin) && (
            <label>
              Authority
              <input required name="authority" defaultValue={d.authority ?? ''} />
            </label>
          )}
          {d.kind !== 'LINK' && (
            <label>
              Where it was found
              <input name="source_url" type="url" className="mono" defaultValue={d.source_url ?? ''} />
            </label>
          )}
          <label>
            Description
            <textarea name="description" defaultValue={d.description} />
          </label>
          <Choice group="classification" title="Classification" initial={d.classification} />
          <TimeFields at={d.occurred_at} offset={d.occurred_offset} />
          <label>
            Exhibit reference
            <input name="exhibit_ref" defaultValue={d.exhibit_ref} maxLength={100} />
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
// The date of the material as the form has it, only when it is not what the item has already.
function dated(d: T.ItemDetail, v: Record<string, string>) {
  const next = occurred(v)
  const same =
    next.occurred_offset === d.occurred_offset &&
    (next.occurred_at === null || d.occurred_at === null
      ? next.occurred_at === d.occurred_at
      : next.occurred_offset === null
        ? next.occurred_at.slice(0, 10) === d.occurred_at.slice(0, 10)
        : Date.parse(next.occurred_at) === Date.parse(d.occurred_at))
  return same ? {} : next
}
// Sealed evidence keeps what it is. The number the force gives it afterwards is not part of that.
function ExhibitRef({ d }: { d: T.ItemDetail }) {
  return (
    <Popup label="Exhibit reference" title="Exhibit reference">
      {(close) => (
        <Form
          label="Save reference"
          done={close}
          save={(v) => request('/items/' + d.id, { exhibit_ref: v.exhibit_ref ?? '' }, 'PATCH')}
        >
          <label>
            Exhibit reference
            <input name="exhibit_ref" defaultValue={d.exhibit_ref} maxLength={100} />
          </label>
        </Form>
      )}
    </Popup>
  )
}
// What a plain file turns out to be, with the one step that makes it so.
function Reread({ d }: { d: T.ItemDetail }) {
  if (!d.can_write || d.state === 'SEALED' || d.kind !== 'FILE' || d.processing === 'PENDING') return null
  const name = d.filename ?? d.title
  if (d.media_type.startsWith('image/') || /\.(png|jpe?g|webp|gif|bmp|tiff?)$/i.test(name))
    return (
      <div>
        <Action doIt={() => request('/items/' + d.id, { kind: 'IMAGE' }, 'PATCH')}>
          Read this as an image
        </Action>
      </div>
    )
  return /\.json$/i.test(name) && /"messages"\s*:/.test(d.text.slice(0, 4000)) ? (
    <div>
      <Edit d={d} as="CHAT" label="Read this as a chat" />
    </div>
  ) : null
}
function Move({ d }: { d: T.ItemDetail }) {
  const [to, choose] = useState<T.ProfileRef>()
  return (
    <Popup label="Move to another profile" title="Move to another profile">
      {(close) => (
        <Form
          label="Move"
          done={close}
          save={async (v) => {
            const {
              item,
              lowered,
              identifiers_removed: gone = [],
            } = await request<{ item: T.ItemCard; lowered: string[]; identifiers_removed: string[] }>(
              '/items/' + d.id + '/move',
              { profile_id: v.profile_id, reason: v.reason },
            )
            announce(
              'Moved: ' + short(item.title) + (to ? ', to ' + short(to.display_name) : ''),
              to && { label: 'Open', to: urlFor(to) + '?item=' + d.id },
            )
            if (gone.length)
              announce(
                'Identifiers removed from the old profile: ' +
                  gone.map((value) => short(value)).join(', '),
              )
            if (lowered.length) announce('Confidence lowered for ' + lowered.join(', '))
          }}
        >
          <label>
            Which profile?
            <ProfileSelect
              label="Which profile?"
              name="profile_id"
              required
              exclude={d.profile_id}
              choose={choose}
            />
          </label>
          <Why from={reasons('Move', d.profile_id)} />
          <p>It has to be judged again there.</p>
        </Form>
      )}
    </Popup>
  )
}
// From the evidence to the claim, for somebody who has just accepted it.
function UseForClaim({ d }: { d: T.ItemDetail }) {
  const [claim, pick] = useState(''),
    { label } = useSession()
  return (
    <Popup label="Use for a claim" title="Use for a claim">
      {(close) => (
        <Data<T.ProfilePage> path={'/profiles/' + d.profile_id}>
          {(a) => (
            <Form
              label="Attach"
              done={close}
              save={async (v) => {
                const id =
                  v.claim === 'new'
                    ? (
                        await request<T.Claim>('/profiles/' + d.profile_id + '/claims', {
                          section: 'OVERVIEW',
                          label: v.label,
                          value: v.value,
                        })
                      ).id
                    : v.claim
                await request('/claims/' + id + '/items/' + d.id, { role: v.role, note: '' }, 'PUT')
              }}
            >
              <label>
                Claim
                <select name="claim" required value={claim} onChange={(e) => pick(e.target.value)}>
                  <option value="">Choose</option>
                  <option value="new">New claim</option>
                  {a.claims
                    .filter((c) => !d.used_by.some((u) => u.claim_id === c.id))
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {short(c.label + ': ' + c.value, 90)} ({label('section', c.section)})
                      </option>
                    ))}
                </select>
              </label>
              {claim === 'new' && (
                <div className="grid">
                  <label>
                    Label
                    <input required name="label" maxLength={120} placeholder="Role" />
                  </label>
                  <label>
                    Value
                    <input required name="value" placeholder="Sells panel access" />
                  </label>
                </div>
              )}
              <label>
                Role
                <select name="role">
                  <option value="SUPPORTS">Supports</option>
                  <option value="CONTRADICTS">Contradicts</option>
                </select>
              </label>
            </Form>
          )}
        </Data>
      )}
    </Popup>
  )
}
function Found({ f, d }: { f: T.FoundIdentifier; d: T.ItemDetail }) {
  const [making, make] = useState(false),
    { meta } = useSession(),
    known = meta.identifier_types.some((t) => t.key === f.type),
    add = (profile: string, v: { held_by?: string; holder?: string } = {}) =>
      request('/profiles/' + profile + '/accounts', {
        type: f.type,
        value: f.value,
        item_id: d.id,
        held_by: v.held_by,
        holder: v.holder ?? '',
      })
  return (
    <div className="line found">
      <Identifier a={f} />
      {f.also_on
        .filter((p) => p.id !== d.profile_id)
        .map((p) => (
          <span key={p.id} className="row">
            Also on <ProfileLink p={p} />
          </span>
        ))}
      <span className="row end">
        {f.on_profile ? (
          <small>On this profile</small>
        ) : (
          d.can_write && (
            <>
              <Action doIt={() => add(d.profile_id)}>Add to {short(d.profile.display_name, 24)}</Action>
              <Popup label="Not their own" title="Add as somebody else's">
                {(close) => (
                  <Form label="Add identifier" done={close} save={(v) => add(d.profile_id, v)}>
                    <Identifier a={f} />
                    <Whose initial={{ held_by: 'EXCHANGE', holder: '' }} />
                  </Form>
                )}
              </Popup>
            </>
          )
        )}
        {d.can_write && !f.also_on.some((p) => p.id !== d.profile_id) && !f.on_profile && (
          <>
            <Popup label="Add to another profile" title="Add to another profile">
              {(close) => (
                <Form label="Add identifier" done={close} save={(v) => add(v.profile_id, v)}>
                  <Identifier a={f} />
                  <label>
                    Which profile?
                    <ProfileSelect
                      label="Which profile?"
                      name="profile_id"
                      required
                      exclude={d.profile_id}
                    />
                  </label>
                  <Whose />
                </Form>
              )}
            </Popup>
            {known && <button onClick={() => make(true)}>New actor</button>}
          </>
        )}
        {making && (
          <NewActor
            name={f.value.replace(/^@/, '').split('@')[0]}
            identifiers={[f]}
            close={() => make(false)}
          />
        )}
      </span>
    </div>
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
    d.exhibit_ref && ['Exhibit reference', d.exhibit_ref],
    d.occurred_at && ['Date of the material', moment(d.occurred_at, d.occurred_offset)],
    d.written_by_subject && ['Written by', d.profile.display_name],
    d.sources_shared_with > 0 && [
      'Same source',
      d.sources_shared_with === 1 ? '1 other item' : d.sources_shared_with + ' other items',
    ],
    d.filename && ['File', <code>{d.filename}</code>],
    d.name_received && ['Name as received', <code>{d.name_received}</code>],
    ['Size', size],
    ['SHA-256', hash(d.sha256)],
    ['BLAKE3', hash(d.blake3)],
    d.locked_until && [
      'Locked until',
      date(d.locked_until) + (d.sealed_by ? ', sealed by ' + d.sealed_by.name : ''),
    ],
    d.retention_until && !d.original_deleted && ['Due for deletion', date(d.retention_until)],
    d.original_deleted && ['Original', 'Deleted when its time was up. The hash, the listing and what matched stay.'],
  ].filter((r) => !!r)
  return (
    <Panel
      title="Details"
      action={
        <div className="row controls">
          {d.can_write && d.state !== 'SEALED' && <Edit key={d.kind} d={d} />}
          {d.can_write && d.state === 'SEALED' && <ExhibitRef d={d} />}
          {d.can_write && d.retention_until && !d.original_deleted && <Keep d={d} />}
          <Repair d={d} />
          <Action
            doIt={async () =>
              set((await request<{ matches: boolean }>('/items/' + d.id + '/verify', {})).matches)
            }
          >
            Check the file
          </Action>
          {!d.original_deleted && (
            <Download path={'/items/' + d.id + '/download'} filename={d.filename || d.title}>
              Download original
            </Download>
          )}
          <Receipt d={d} />
        </div>
      }
    >
      {matches !== undefined && (
        <p role="status" className={matches ? 'success' : 'problem'}>
          {matches ? 'The file matches its hash' : 'The file does not match its hash'}
        </p>
      )}
      <Table look="fields" cols={['Field', 'Value']} rows={rows} />
    </Panel>
  )
}
function Content({
  d,
  keys,
  judged,
  gone,
}: {
  d: T.ItemDetail
  keys: boolean
  judged?: () => void
  gone: () => void // it went to the trash: there is nothing left here to show
}) {
  const path = '/items/' + d.id,
    { label } = useSession()
  const identifiers = (
    <Panel title="Identifiers">
      {d.found.length ? (
        d.found.map((f) => <Found key={f.type + f.norm} f={f} d={d} />)
      ) : (
        <Empty>No identifiers found</Empty>
      )}
    </Panel>
  )
  return (
    <>
      {d.integrity_failed && hashError}
      <div className="row">
        <StateChip value={d.state} />
        <TlpChip value={d.classification} />
        <KindIcon kind={d.kind} branding={d.branding} />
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
              <Controls i={d} p={d.profile} drawer keys={keys} done={judged} />
              <span className="row controls end">
                <Action doIt={() => request(path, { pinned: !d.pinned }, 'PATCH')}>
                  {d.pinned ? 'Unpin' : 'Pin'}
                </Action>
                {d.state !== 'SEALED' && !d.parent_id && <Move d={d} />}
                {['POSSIBLE', 'RULED_OUT'].includes(d.state) && d.processing !== 'PENDING' && (
                  <DeleteItem i={d} done={gone} />
                )}
              </span>
            </div>
          )}
          <div>
            Is this about {named(d)}? <Confidence value={d.relevance} none="Not judged" />
            {d.relevance_reason && <p>{d.relevance_reason}</p>}
          </div>
          {d.processing === 'PENDING' ? (
            <Reading id={d.id} title={d.title} />
          ) : (
            d.processing === 'FAILED' && (
              <div className="problem">{d.processing_note || 'This file could not be read'}</div>
            )
          )}
          {d.processing === 'DONE' && d.processing_note && (
            <div className={d.kind === 'LINK' ? 'warning' : undefined}>
              <small>{d.processing_note}</small>
            </div>
          )}
          <Reread d={d} />
          {d.source_url && (
            <div className="row nowrap">
              <code>{defang(d.source_url)}</code>
              <Copy text={d.source_url} />
            </div>
          )}
          {d.source_url && <StillThere d={d} />}
          {d.description && d.kind !== 'LINK' && <p className="pre">{d.description}</p>}
          <Picture d={d} />
          {d.text && !d.chat && (
            <div className="reading pre" tabIndex={0} role="region" aria-label="Text">
              {d.kind === 'LINK' ? defang(d.text) : d.text}
            </div>
          )}
          {d.text_truncated && <small>Only the beginning is shown. The original holds the rest.</small>}
          {d.chat && identifiers}
          {d.chat && <Chat d={d} />}
          {d.kind === 'DUMP' && <Dump d={d} />}
          <Panel title="Used by" action={usable(d) && d.can_write && <UseForClaim d={d} />}>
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
          {!d.chat && identifiers}
          <Details d={d} />
        </>
      )}
      <Custody d={d} />
      <ActivityLink id={d.id} />
    </>
  )
}
export function ItemDrawer({ id }: { id: string }) {
  const { change } = useParamsState(),
    { ids } = useContext(Line),
    at = ids.indexOf(id),
    before = ids[at - 1],
    after = at < 0 ? undefined : ids[at + 1],
    r = useData<T.ItemDetail>('/items/' + id),
    go = (item = '') => change({ item }, !!item)
  useEffect(() => {
    if (at < 0) return
    function key(e: KeyboardEvent) {
      const to = { j: after, k: before }[e.key.toLowerCase()]
      if (!to || typing(e) || document.querySelectorAll('dialog[open]').length > 1) return
      change({ item: to }, true)
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  })
  return (
    <Dialog drawer title={r.data?.title || 'Evidence'} close={() => go()}>
      {at >= 0 && ids.length > 1 && (
        <div className="row step">
          <button disabled={!before} onClick={() => go(before)}>
            Previous
          </button>
          <button disabled={!after} onClick={() => go(after)}>
            Next
          </button>
          <small>
            {at + 1} of {ids.length}
          </small>
        </div>
      )}
      {r.isPending && <Loading />}
      <ProblemNote error={r.error} retry={() => void r.refetch()} />
      {r.data && r.error?.code !== 'not_found' && (
        <Content
          key={id}
          d={r.data}
          keys={at >= 0 && r.data.can_write}
          // Working through a queue, the next one comes up by itself.
          judged={at >= 0 ? () => go(after ?? before) : undefined}
          // What was deleted is out of sight. The next one comes up, or the drawer closes.
          gone={() => go(after ?? before)}
        />
      )}
    </Dialog>
  )
}
