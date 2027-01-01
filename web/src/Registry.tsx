import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import type * as T from '../contract/types'
import {
  Action,
  announce,
  Choice,
  Confidence,
  Data,
  Dialog,
  Empty,
  failure,
  filled,
  Form,
  Heading,
  Icon,
  Identifier,
  Options,
  Paged,
  PersonSelect,
  Popup,
  ProfileLink,
  ProfileSelect,
  SearchBox,
  StateChip,
  Table,
  TlpChip,
  Download,
  date,
  request,
  short,
  split,
  useAction,
  useData,
  useDebounce,
  useParamsState,
  useSession,
  type Values,
} from './core'
import { Whose, type Holder } from './Money'
// Pasted identifiers, each with its type. What the server cannot tell from the text, the analyst says.
function useIdentifiers(initial: string, given: { type: string; value: string }[] = []) {
  const { meta } = useSession(),
    [text, set] = useState(initial),
    [read, keep] = useState<{ text: string; hits: T.IdentifierHit[] }>(),
    // What kind it is was known where it came from.
    [types, choose] = useState<Values>(() => Object.fromEntries(given.map((x) => [x.value, x.type]))),
    act = useAction(),
    [whose, say] = useState<Record<string, Holder>>({}),
    holder = (h: T.IdentifierHit): Holder =>
      whose[h.type + h.norm] ?? h.marked[0] ?? h.suggested ?? { held_by: 'ACTOR', holder: '' },
    hits = read?.hits ?? [],
    lines = (read?.text ?? '')
      .split('\n')
      .map((line) => line.trim())
      .filter((line) => line && !hits.some((h) => line.includes(h.value)))
  async function look() {
    if (read?.text === text) return read.hits
    const found = text.trim() ? await request<T.IdentifierHit[]>('/search/identifiers', { text }) : [],
      // What could be several things is asked about below, like a line nothing was read from.
      hits = found.filter((h) => !h.unsure && meta.identifier_types.some((t) => t.key === h.type))
    keep({ text, hits })
    return hits
  }
  async function result() {
    const known = await look(),
      rest = text
        .split('\n')
        .map((line) => line.trim())
        .filter((line) => line && !known.some((h) => line.includes(h.value)))
    if (rest.some((line) => !types[line]))
      throw failure('Say what kind of identifier each line is, or leave it out.')
    return [
      ...known.map((h) => {
        const { held_by, holder: name } = holder(h)
        return { type: h.type, value: h.value, held_by, holder: held_by === 'ACTOR' ? '' : name }
      }),
      ...rest.filter((line) => types[line] !== 'none').map((value) => ({ type: types[value], value })),
    ]
  }
  const field = (
    <>
      <label>
        Identifiers
        <textarea
          className="mono"
          value={text}
          placeholder={'One per line: handle, email, phone,\nwallet, domain, PGP key'}
          onChange={(e) => set(e.target.value)}
          onBlur={() => void act.run(look, false)}
        />
      </label>
      {act.note}
      {hits.map((h) => (
        <div className="between" key={h.type + h.norm}>
          <Identifier a={{ ...h, strong: h.strong && holder(h).held_by === 'ACTOR' }} />
          {h.type !== 'TXID' && !h.type.startsWith('HASH_') && (
            <Whose
              label={'Whose is ' + short(h.value, 12) + '?'}
              value={holder(h)}
              on={(v) => say({ ...whose, [h.type + h.norm]: v })}
            />
          )}
          <small>{!!h.profiles.length && 'On ' + h.profiles.map((p) => p.display_name).join(', ')}</small>
        </div>
      ))}
      {[...new Set(lines)].map((line) => (
        <div className="between" key={line}>
          <code>{line}</code>
          <select
            className="auto"
            aria-label={'Type of ' + line}
            value={types[line] ?? ''}
            onChange={(e) => choose({ ...types, [line]: e.target.value })}
          >
            <option value="">What is this?</option>
            {meta.identifier_types.map((t) => (
              <option key={t.key} value={t.key}>
                {t.label}
              </option>
            ))}
            <option value="none">Leave it out</option>
          </select>
        </div>
      ))}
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
    ids = useIdentifiers(
      identifiers?.map((x) => x.value).join('\n') ?? (created ? '' : (params.identifier ?? '')),
      identifiers,
    ),
    noun = kind === 'GROUP' ? 'group' : 'actor'
  return (
    <Dialog title={'New ' + noun} close={close ?? (() => change({ new: '', identifier: '' }))}>
      <Form
        label={force ? 'Create anyway' : 'Create ' + noun}
        save={async (v) => {
          const { id } = await request<{ id: string }>('/profiles', {
            kind,
            display_name: v.display_name,
            subject_basis: v.subject_basis,
            classification: v.classification,
            aliases: split(v.aliases),
            identifiers: await ids.result(),
            force,
          }).catch((e) => {
            if (e.code === 'duplicate') allow(true)
            throw e
          })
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
                <div className="line muted">
                  {total} {total === 1 ? noun : noun + 's'}
                </div>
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
