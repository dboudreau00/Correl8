import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import type * as T from '../contract/types'
import {
  Action,
  announce,
  Choice,
  Confidence,
  Data,
  date,
  Dialog,
  Download,
  Empty,
  failure,
  filled,
  Form,
  Heading,
  Icon,
  Identifier,
  keep,
  num,
  Options,
  Paged,
  PersonSelect,
  Popup,
  ProfileLink,
  ProfileSelect,
  refang,
  request,
  SearchBox,
  short,
  split,
  StateChip,
  Table,
  TlpChip,
  useAction,
  useData,
  useDebounce,
  useParamsState,
  useSession,
  type Values,
} from './core'
import { slips, slipWords, Whose, type Holder } from './Money'
import './ease.css'
// A sentence is no identifier, and neither is a heading or a rule of dashes. A telephone number may have spaces in it.
const said = (line: string) =>
  (/\s/.test(line) && !/^[+()\d\s.-]{7,}$/.test(line)) || /:$/.test(line) || !/[\p{L}\p{N}]{2}/u.test(line)
const linesOf = (text: string) => [
  ...new Set(
    text
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean),
  ),
]
// What somebody typed themselves is not evidence of anything. A post, or a list from somewhere, is.
const pasted = (text: string) => linesOf(text).length > 1 || /\s/.test(text.trim())
// Pasted identifiers, each with its type, and the text they came from. What the server cannot tell from the text, the
// analyst says: single words are asked about, sentences are left out.
function useIdentifiers(
  initial: string,
  noun: string,
  name: string,
  given: { type: string; value: string }[] = [],
) {
  const { meta } = useSession(),
    [text, set] = useState(initial),
    [read, keep] = useState<{ text: string; hits: T.IdentifierHit[]; found: string[] }>(),
    // What kind it is was known where it came from.
    [types, choose] = useState<Values>(() => Object.fromEntries(given.map((x) => [x.value, x.type]))),
    [theirs, exclude] = useState<string[]>([]), // read from the text, and somebody else's
    [kept, decide] = useState<boolean>(),
    act = useAction(),
    [held, hold] = useState<string[]>([]), // what kept it from being created the last time
    [whose, say] = useState<Record<string, Holder>>({}),
    holder = (h: T.IdentifierHit): Holder =>
      whose[h.type + h.norm] ?? h.marked[0] ?? h.suggested ?? { held_by: 'ACTOR', holder: '' },
    // Their name alone on a line is the name this profile has already.
    plain = (line: string) =>
      said(line) || line.replace(/^@/, '').toLowerCase() === name.trim().toLowerCase(),
    hits = read?.hits ?? [],
    // Text that was brought here with its identifiers known is on record where it came from.
    keeping = pasted(text) && (kept ?? !(given.length && text === initial)),
    unread = (source: string, known: T.IdentifierHit[]) =>
      linesOf(source).filter((line) => !known.some((h) => line.includes(h.value))),
    lines = unread(read?.text ?? '', hits),
    asked = lines.filter((line) => !plain(line)),
    prose = lines.filter(plain),
    // The same check as Paste identifiers makes: an address that does not add up is not among what the server read.
    // Once somebody has said what such a line is, or left it out, it is no longer in question.
    odd = slips(read?.text ?? '', read?.found ?? []).filter((w) => !(asked.includes(w) && types[w]))
  async function look(now = text) {
    if (read?.text === now) return read.hits
    const found = now.trim() ? await request<T.IdentifierHit[]>('/search/identifiers', { text: now }) : [],
      // What could be several things is asked about below, like a line nothing was read from.
      hits = found.filter((h) => !h.unsure && meta.identifier_types.some((t) => t.key === h.type))
    keep({ text: now, hits, found: found.map((h) => h.value) })
    return hits
  }
  async function result() {
    const known = await look(),
      rest = unread(text, known),
      open = rest.filter((line) => !plain(line) && !types[line])
    if (open.length) {
      hold(open)
      throw {
        ...failure(
          open.length === 1
            ? 'Say what kind of identifier this is, or leave it out.'
            : 'Say what kind of identifier these are, or leave them out.',
        ),
        reasons: open.slice(0, 5),
      }
    }
    return {
      identifiers: [
        ...known
          .filter((h) => !theirs.includes(h.type + h.norm))
          .map((h) => {
            const { held_by, holder: who } = holder(h)
            return { type: h.type, value: h.value, held_by, holder: held_by === 'ACTOR' ? '' : who }
          }),
        ...rest
          .filter((line) => types[line] && types[line] !== 'none')
          .map((value) => ({ type: types[value], value })),
      ],
      ...(keeping && { text }),
    }
  }
  const sort = (line: string) => (
    <div className="between" key={line}>
      <code>{line}</code>
      <select
        className="auto"
        aria-label={'Type of ' + line}
        aria-invalid={(held.includes(line) && !types[line]) || undefined}
        value={types[line] ?? (plain(line) ? 'none' : '')}
        onChange={(e) => choose({ ...types, [line]: e.target.value })}
      >
        {!plain(line) && <option value="">What is this?</option>}
        <option value="none">Leave it out</option>
        {meta.identifier_types.map((t) => (
          <option key={t.key} value={t.key}>
            {t.label}
          </option>
        ))}
      </select>
    </div>
  )
  const field = (
    <>
      <label>
        Identifiers
        <textarea
          className="mono"
          value={text}
          placeholder={'Paste a post or a list: handles, emails,\nphones, wallets, domains, keys'}
          onChange={(e) => set(e.target.value)}
          onPaste={(e) => {
            const box = e.currentTarget
            setTimeout(() => void act.run(() => look(box.value), false))
          }}
          onBlur={() => void act.run(look, false)}
        />
      </label>
      {pasted(text) && (
        <div className="stack keeping">
          <div className="row">
            <label>
              <input type="checkbox" checked={keeping} onChange={(e) => decide(e.target.checked)} />
              Keep this text as evidence
            </label>
            {keeping && (
              <label>
                <input type="checkbox" name="written_by_subject" />
                Written by this {noun}
              </label>
            )}
          </div>
          {keeping && (
            <label>
              Where it was found
              <input type="url" name="source_url" className="mono" placeholder="https://" />
            </label>
          )}
        </div>
      )}
      {act.note}
      {!!hits.length && (
        <ul className="read" aria-label="Identifiers in it">
          {hits.map((h) => {
            const key = h.type + h.norm
            return (
              <li key={key}>
                <input
                  type="checkbox"
                  aria-label={'Take ' + h.value}
                  checked={!theirs.includes(key)}
                  onChange={(e) =>
                    exclude(e.target.checked ? theirs.filter((x) => x !== key) : [...theirs, key])
                  }
                />
                <Identifier whole a={{ ...h, strong: h.strong && holder(h).held_by === 'ACTOR' }} />
                {!theirs.includes(key) && h.type !== 'TXID' && !h.type.startsWith('HASH_') && (
                  <Whose
                    label={'Whose is ' + short(h.value, 12) + '?'}
                    value={holder(h)}
                    on={(v) => say({ ...whose, [key]: v })}
                  />
                )}
                {!!h.profiles.length && (
                  <small>{'On ' + h.profiles.map((p) => p.display_name).join(', ')}</small>
                )}
              </li>
            )
          })}
        </ul>
      )}
      {!!odd.length && (
        <div className="warning">
          {slipWords(
            odd,
            odd.every((w) => asked.includes(w))
              ? 'or say what it is below'
              : 'and correct it in the text',
          )}
        </div>
      )}
      {!!asked.length && (
        <div className="stack sorting">
          <div className="between">
            <strong>{asked.length === 1 ? '1 line to sort out' : asked.length + ' lines to sort out'}</strong>
            {asked.some((line) => !types[line]) && (
              <button
                type="button"
                onClick={() =>
                  choose({ ...Object.fromEntries(asked.map((line) => [line, 'none'])), ...filled(types) })
                }
              >
                Leave all out
              </button>
            )}
          </div>
          {asked.map(sort)}
        </div>
      )}
      {!!prose.length && (
        <details className="sorting">
          <summary>{prose.length === 1 ? '1 line left out' : prose.length + ' lines left out'}</summary>
          <div className="stack">{prose.map(sort)}</div>
        </details>
      )}
    </>
  )
  return { field, result }
}
/** Opened from the menu it goes to the new profile. With `created` the page it was opened from goes on with it. */
export function CreateProfile({
  kind,
  name: first = '',
  identifiers,
  created,
  close,
}: {
  kind: T.ProfileKind
  name?: string
  identifiers?: { type: string; value: string }[]
  created?: (p: T.ProfileRef) => unknown
  close?: () => void
}) {
  const { params, change } = useParamsState(),
    nav = useNavigate(),
    [name, set] = useState(first),
    debounced = useDebounce(name),
    [force, allow] = useState(false),
    noun = kind === 'GROUP' ? 'group' : 'actor',
    ids = useIdentifiers(
      identifiers?.map((x) => x.value).join('\n') ?? (created ? '' : (params.identifier ?? '')),
      noun,
      name,
      identifiers,
    )
  return (
    <Dialog title={'New ' + noun} close={close ?? (() => change({ new: '', identifier: '' }))}>
      <Form
        label={force ? 'Create anyway' : 'Create ' + noun}
        pinned
        save={async (v) => {
          const source_url = refang(v.source_url?.trim() ?? '')
          const { id } = await request<{ id: string }>('/profiles', {
            kind,
            display_name: v.display_name,
            subject_basis: v.subject_basis,
            classification: v.classification,
            aliases: split(v.aliases),
            ...(await ids.result()),
            ...filled({ source_url }),
            ...(v.written_by_subject && { written_by_subject: true }),
            force,
          }).catch((e) => {
            if (e.code === 'duplicate') allow(true)
            throw e
          })
          // The rest of the evidence is often from the same page.
          if (source_url) keep('found', source_url, 3)
          if (created)
            await created({
              id,
              kind,
              display_name: v.display_name,
              classification: v.classification as T.Tlp,
            })
          else nav('/' + noun + 's/' + id, { replace: true })
        }}
        after={(e) =>
          e.similar?.map((p) => (
            <div className="between" key={p.id}>
              <ProfileLink p={p} />
              <small>{p.match || p.aliases.join(' · ')}</small>
            </div>
          ))
        }
        done={() => allow(false)}
      >
        <label>
          Name
          <input
            required
            name="display_name"
            maxLength={200}
            defaultValue={first}
            onChange={(e) => {
              allow(false)
              set(e.target.value)
            }}
          />
        </label>
        {debounced && (
          <Data<T.ProfileCard[]>
            path={'/profiles/similar?kind=' + kind + '&name=' + encodeURIComponent(debounced)}
          >
            {(rows) =>
              rows.length > 0 && (
                <div className="stack">
                  <strong>Similar profiles</strong>
                  {rows.slice(0, 5).map((p) => (
                    <div className="between" key={p.id}>
                      <ProfileLink p={p} />
                      <small>{p.match || p.aliases.join(' · ')}</small>
                    </div>
                  ))}
                </div>
              )
            }
          </Data>
        )}
        <label>
          Why is this a subject?
          <textarea required name="subject_basis" minLength={10} />
          <small>One line, 10 characters or more. Nobody is profiled without a reason.</small>
        </label>
        <Choice group="classification" title="Classification" initial="AMBER" />
        <label>
          Aliases
          <input name="aliases" placeholder="Separate with commas" />
        </label>
        {ids.field}
      </Form>
    </Dialog>
  )
}
const filters: Values = {
  q: 'Search',
  status: 'Status',
  work_state: 'Work state',
  role: 'Role',
  language: 'Language',
  tag: 'Tag',
  platform: 'Platform',
  motivation: 'Motivation',
  group: 'Group',
  owner: 'Owner',
  confidence: 'Attribution',
  min_completeness: 'Minimum completeness',
  active_since: 'Active since',
  sort: 'Sort by',
}
const sorts: Values = {
  '-updated': 'Last updated first',
  updated: 'Longest untouched first',
  name: 'Name, A to Z',
  '-name': 'Name, Z to A',
  '-last_seen': 'Last seen first',
  last_seen: 'Longest unseen first',
  '-completeness': 'Most complete first',
  completeness: 'Least complete first',
}
// What a filter is set to, in words. Groups and people are kept by id.
function useFilterNames(fields: Values) {
  const { label, meta } = useSession(),
    people = useData<T.PersonRef[]>('/people', !!fields.owner),
    groups = useData<T.Page<T.ProfileCard>>('/profiles?sort=name&limit=200&kind=GROUP', !!fields.group)
  return (k: string) =>
    (k === 'owner'
      ? people.data?.find((x) => x.id === fields.owner)?.name
      : k === 'group'
        ? groups.data?.rows.find((x) => x.id === fields.group)?.display_name
        : k === 'sort'
          ? sorts[fields.sort]
          : k === 'motivation'
            ? meta.motivations.find((m) => m.key === fields.motivation)?.label
            : k === 'role'
              ? fields.role
              : k === 'min_completeness'
                ? fields[k] + '%'
                : k === 'confidence'
                  ? label('confidence', fields[k]) + ' or higher'
                  : k === 'active_since'
                    ? date(fields[k])
                    : label(k, fields[k])) ?? '...'
}
function SaveView({ kind, fields, close }: { kind: T.ProfileKind; fields: Values; close: () => void }) {
  return (
    <>
      <Form
        label="Save view"
        save={async (v) => {
          await request('/views', { name: v.name, shared: !!v.shared, params: fields, kind })
          announce('View saved')
        }}
        done={close}
      >
        <label>
          Name
          <input required name="name" maxLength={80} />
        </label>
        <label>
          <input type="checkbox" name="shared" />
          Share with team
        </label>
      </Form>
      <Data<T.SavedView[]> path="/views">
        {(rows) => {
          const mine = rows.filter((v) => v.mine && v.kind === kind)
          return (
            !!mine.length && (
              <div>
                <h3>My views</h3>
                {mine.map((v) => (
                  <div className="between" key={v.id}>
                    <span>
                      {v.name} {v.shared && <small>Shared</small>}
                    </span>
                    <Action doIt={() => request('/views/' + v.id, undefined, 'DELETE')}>Remove</Action>
                  </div>
                ))}
              </div>
            )
          )
        }}
      </Data>
    </>
  )
}
export function Registry({ kind }: { kind: T.ProfileKind }) {
  const group = kind === 'GROUP',
    noun = group ? 'group' : 'actor',
    title = group ? 'Groups' : 'Actors',
    { params, change } = useParamsState(),
    [, set] = useSearchParams(),
    { write, meta } = useSession()
  const [cards, show] = useState(localStorage[kind] === 'cards'),
    [selected, select] = useState<string[]>([])
  const fields: Values = Object.fromEntries(Object.entries(params).filter(([k]) => filters[k])),
    query = new URLSearchParams({ kind, sort: '-updated', ...fields }).toString(),
    named = useFilterNames(fields)
  function apply(v: Values) {
    set(filled(v))
    select([])
  }
  const create = write && (
    <button className="primary" onClick={() => change({ new: noun })}>
      <Icon name="plus" />
      New {noun}
    </button>
  )
  return (
    <>
      <Heading
        actions={
          <>
            <Download path={'/profiles.csv?' + query} filename={noun + 's.csv'}>
              Export CSV
            </Download>
            {create}
          </>
        }
      >
        {title}{' '}
        <Data<T.SavedView[]> path="/views">
          {(rows) => (
            <select
              className="auto"
              aria-label="Saved views"
              value=""
              onChange={(e) => apply(rows.find((x) => x.id === e.target.value)!.params)}
            >
              <option disabled value="">
                Saved views
              </option>
              {rows
                .filter((v) => v.kind === kind)
                .map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.name}
                  </option>
                ))}
            </select>
          )}
        </Data>
      </Heading>
      <div className="panel registry">
        <div className="row pad">
          <SearchBox
            label={'Search ' + noun + 's'}
            value={fields.q || ''}
            on={(q) => {
              select([])
              change({ q }, true)
            }}
          />
          <Popup
            label={
              <>
                <Icon name="filter" />
                Filters
              </>
            }
            title={'Filter ' + noun + 's'}
          >
            {(close) => (
              <Form label="Apply filters" save={async (v) => apply({ ...fields, ...v })} done={close}>
                <div className="grid">
                  {Object.keys(filters)
                    .slice(1)
                    .filter((k) => !(group && ['group', 'confidence'].includes(k)))
                    .map((k) => (
                      <label key={k}>
                        {filters[k]}
                        {k === 'group' ? (
                          <ProfileSelect
                            label="Group"
                            name="group"
                            kind="GROUP"
                            empty="Any"
                            initial={fields.group ? { id: fields.group, name: named('group') } : null}
                          />
                        ) : k === 'owner' ? (
                          <PersonSelect
                            label="Owner"
                            name="owner"
                            empty="Any"
                            initial={fields.owner ? { id: fields.owner, name: named('owner') } : null}
                          />
                        ) : ['status', 'work_state', 'motivation', 'confidence', 'sort'].includes(k) ? (
                          <select name={k} defaultValue={fields[k] ?? ''}>
                            <option value="">{k === 'sort' ? sorts['-updated'] : 'Any'}</option>
                            {k === 'motivation' ? (
                              meta.motivations.map((m) => (
                                <option key={m.key} value={m.key}>
                                  {m.label}
                                </option>
                              ))
                            ) : k === 'sort' ? (
                              Object.entries(sorts)
                                .slice(1)
                                .map(([key, name]) => (
                                  <option key={key} value={key}>
                                    {name}
                                  </option>
                                ))
                            ) : (
                              <Options group={k} />
                            )}
                          </select>
                        ) : (
                          <input
                            name={k}
                            defaultValue={fields[k]}
                            type={
                              k === 'active_since' ? 'date' : k === 'min_completeness' ? 'number' : 'text'
                            }
                            min={0}
                            max={k === 'min_completeness' ? 100 : undefined}
                          />
                        )}
                      </label>
                    ))}
                </div>
              </Form>
            )}
          </Popup>
          {write && (
            <Popup label="Save view" title="Save view">
              {(close) => <SaveView kind={kind} fields={fields} close={close} />}
            </Popup>
          )}
          {selected.length === 2 && (
            <Link className="button primary" to={'/compare?a=' + selected[0] + '&b=' + selected[1]}>
              Compare
            </Link>
          )}
          <div className="row end">
            {['table', 'cards'].map((v) => (
              <button
                key={v}
                aria-label={v === 'table' ? 'Table' : 'Cards'}
                aria-pressed={cards === (v === 'cards')}
                onClick={() => {
                  show(v === 'cards')
                  localStorage[kind] = v
                }}
              >
                <Icon name={v} />
              </button>
            ))}
          </div>
        </div>
        {!!Object.keys(fields).length && (
          <div className="row chips">
            {Object.entries(fields).map(([k, v]) => (
              <button
                key={k}
                onClick={() => {
                  select([])
                  change({ [k]: '' })
                }}
              >
                {filters[k]}: {k === 'q' ? v : named(k)} <Icon name="close" />
              </button>
            ))}
            <button className="text" onClick={() => apply({})}>
              Clear filters
            </button>
          </div>
        )}
        <Paged<T.ProfileCard> path={'/profiles?' + query}>
          {(rows, total) =>
            rows.length ? (
              <>
                <p className="count above">
                  {num(total)} {total === 1 ? noun : noun + 's'}
                </p>
                <Table
                  cards={cards}
                  cols={[
                    'Name',
                    ...(group
                      ? ['Status', 'Members', 'Brand ties']
                      : ['Roles', 'Groups', 'Status', 'Attribution']),
                    'Completeness',
                    'Last seen',
                    'Owner',
                  ]}
                  rows={rows.map((p) => {
                    const status = <StateChip value={p.status} group="status" />,
                      groups = p.groups.map((g) => g.name).join(', ') || 'None'
                    return [
                      <div className="registry-name">
                        <input
                          type="checkbox"
                          aria-label={'Select ' + p.display_name}
                          checked={selected.includes(p.id)}
                          disabled={!selected.includes(p.id) && selected.length >= 2}
                          onChange={(e) =>
                            select(
                              e.target.checked ? [...selected, p.id] : selected.filter((id) => id !== p.id),
                            )
                          }
                        />
                        <div>
                          <ProfileLink p={p} />
                          <div className="aliases mono" title={p.aliases.join(' · ')}>
                            {p.aliases.join(' · ')}
                            {p.alias_count > p.aliases.length && ' +' + (p.alias_count - p.aliases.length)}
                          </div>
                        </div>
                        <TlpChip value={p.classification} />
                      </div>,
                      ...(group
                        ? [status, p.member_count, groups]
                        : [
                            p.roles.join(', ') || 'Unknown',
                            groups,
                            status,
                            <Confidence value={p.attribution} />,
                          ]),
                      <div className="completion">
                        <progress value={p.completeness} max="100" />
                        {p.completeness}%
                      </div>,
                      date(p.last_seen),
                      p.owner.name,
                    ]
                  })}
                />
              </>
            ) : Object.keys(fields).length ? (
              <Empty clear={() => apply({})}>No results</Empty>
            ) : (
              <Empty>
                No {noun}s yet {create}
              </Empty>
            )
          }
        </Paged>
      </div>
    </>
  )
}
