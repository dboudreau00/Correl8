import { useState } from 'react'
import { Link } from 'react-router'
import type * as T from '../contract/types'
import { Data, date, Empty, ItemTitle, Panel, StateChip, TlpChip, useParamsState, useSession } from './core'
import { Browse, useIntake } from './Intake'
import { Alikes, Blocked, branded, brandKinds, Shot } from './Items'
type Props = { a: T.ProfilePage }
const day = (i: T.ItemCard) => i.occurred_at ?? i.captured_at
function Asset({ i, p }: { i: T.BrandAsset; p: T.ProfileRef }) {
  const { change } = useParamsState(),
    // A long page is shown from its top. Opening it shows the rest.
    long = ['THREAD', 'ADVERT', 'SITE'].includes(i.branding!) && (i.height ?? 0) > (i.width ?? 0) * 1.8
  return (
    <article className="asset">
      <button onClick={() => change({ item: i.id })}>
        <span className="plate">
          <Shot i={i} size={i} />
        </span>
        <strong>
          <ItemTitle title={i.title} />
        </strong>
      </button>
      <div className="row metadata">
        <small>{date(day(i))}</small>
        <StateChip value={i.state} />
        {i.classification !== p.classification && <TlpChip value={i.classification} />}
        {long && i.has_image && <small>Top part shown</small>}
      </div>
      {i.integrity_failed && <div className="problem">This file no longer matches its hash</div>}
      {i.processing === 'FAILED' && i.processing_note && <small>{i.processing_note}</small>}
      <Alikes found={i.looks_like} here={p.id} />
    </article>
  )
}
function Gallery({ assets, p }: { assets: T.BrandAsset[]; p: T.ProfileRef }) {
  const { label } = useSession(),
    [wanted, want] = useState(''),
    groups = Map.groupBy(assets, (i) => i.branding!),
    kinds = brandKinds.filter((k) => groups.has(k)),
    only = kinds.find((k) => k === wanted)
  return (
    <>
      {kinds.length > 1 && (
        <div className="row kinds" role="group" aria-label="Kind">
          <button aria-pressed={!only} onClick={() => want('')}>
            All {assets.length}
          </button>
          {kinds.map((k) => (
            <button key={k} aria-pressed={k === only} onClick={() => want(k)}>
              {label('branding', k)} {groups.get(k)!.length}
            </button>
          ))}
        </div>
      )}
      {/* A short group shares its line with the next, where there is room for both. */}
      <div className="brandgroups">
        {kinds
          .filter((k) => !only || k === only)
          .map((k) => (
            <Panel
              key={k}
              title={label('branding', k)}
              look={'on-' + k.toLowerCase() + ' n' + Math.min(groups.get(k)!.length, 5)}
            >
              <div className={'gallery of-' + k.toLowerCase()}>
                {groups.get(k)!.map((i) => (
                  <Asset key={i.id} i={i} p={p} />
                ))}
              </div>
            </Panel>
          ))}
      </div>
    </>
  )
}
// What is being read is a possible, so the tray beside this asks after it, and everything here follows.
export function BrandingTab({ a }: Props) {
  const p = a.profile,
    { meta } = useSession(),
    intake = useIntake()
  return (
    <div className="stack">
      {p.can_write &&
        (meta.files_accepted ? (
          <Browse pictures take={(files) => intake({ files, branding: true })}>
            Drop pictures, or paste them
          </Browse>
        ) : (
          <Blocked />
        ))}
      <Data<T.Branding> path={'/profiles/' + p.id + '/branding'}>
        {({ assets }) =>
          assets.length ? <Gallery assets={assets} p={p} /> : <Empty>No pictures yet</Empty>
        }
      </Data>
    </div>
  )
}
export function BrandingCard({ a }: Props) {
  const p = a.profile,
    { meta, label } = useSession(),
    { change } = useParamsState(),
    intake = useIntake(),
    newest = a.items
      .filter(branded)
      .sort((x, y) => day(y).localeCompare(day(x)))
      .slice(0, 6)
  return (
    <>
      <Panel
        title="Branding"
        action={
          newest.length ? (
            <Link to="?tab=branding">View</Link>
          ) : (
            p.can_write &&
            meta.files_accepted && <button onClick={() => intake({ branding: true })}>Add</button>
          )
        }
      >
        {newest.length ? (
          <div className="newest">
            {newest.map((i) => (
              <button
                key={i.id}
                className="plate"
                aria-label={i.title}
                title={i.title + ', ' + label('branding', i.branding!).toLowerCase()}
                onClick={() => change({ item: i.id })}
              >
                <Shot i={i} />
              </button>
            ))}
          </div>
        ) : (
          <Empty>No pictures yet</Empty>
        )}
      </Panel>
    </>
  )
}
