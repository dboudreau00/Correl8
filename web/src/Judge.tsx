import { useState } from 'react'
import type * as T from '../contract/types'
import {
  announce,
  date,
  Dialog,
  failure,
  Form,
  ItemTitle,
  keep,
  KindIcon,
  Options,
  type Problem,
  problemOf,
  reasons,
  refresh,
  learned,
  request,
  short,
  Why,
} from './core'
import { allowed } from './Items'
type Row = T.ItemCard & { profile: T.ProfileRef }
const states = { Link: 'LINKED', 'Rule out': 'RULED_OUT' } as const
/** Several possibles judged with one answer and one reason. Each is a request of its own, so each has its own row in the history, and
 *  one that is refused stops nothing. */
export function JudgeMany({
  rows: ticked,
  action,
  judged,
  close,
}: {
  rows: Row[]
  action: keyof typeof states
  judged: (left: string[]) => void
  close: () => void
}) {
  const [rows] = useState(() => ticked.filter((i) => allowed(i, action))),
    [at, go] = useState<number>(),
    left = ticked.length - rows.length,
    owners = [...new Map(rows.map((i) => [i.profile_id, i.profile])).values()],
    one = owners.length === 1 ? owners[0] : undefined,
    past = reasons(action, one?.id ?? 'several'),
    things = rows.length + (rows.length === 1 ? ' item' : ' items')
  return (
    <Dialog title={action + ' ' + things} close={close}>
      <ul className="terms judged" tabIndex={0} aria-label="Ticked">
        {rows.map((i) => (
          <li key={i.id}>
            <KindIcon kind={i.kind} branding={i.branding} />
            <span>
              <ItemTitle title={i.title} />
            </span>
            <small>
              {!one && <code>{short(i.profile.display_name, 40)}</code>} {date(i.occurred_at ?? i.created_at)}
            </small>
          </li>
        ))}
      </ul>
      {left > 0 && (
        <p className="warning">
          {left} of the ticked {left === 1 ? 'is' : 'are'} left out: still being read, or a file that no
          longer matches its hash.
        </p>
      )}
      <Form
        label={at === undefined ? action + ' ' + things : at + ' of ' + rows.length}
        disabled={!rows.length}
        quiet
        done={close}
        save={async (v) => {
          const wrong: { i: Row; why: Problem }[] = [],
            lowered: string[] = []
          try {
            for (const [n, i] of rows.entries()) {
              go(n)
              try {
                const r = await request<{ item: T.ItemCard; lowered: string[] }>(
                  '/items/' + i.id + '/state',
                  {
                    state: states[action],
                    reason: v.reason,
                    ...(v.relevance && { relevance: v.relevance }),
                  },
                )
                learned(r.item)
                lowered.push(...r.lowered)
              } catch (e) {
                wrong.push({ i, why: problemOf(e) })
              }
            }
          } finally {
            go(undefined)
          }
          keep(past, v.reason, 3)
          judged(wrong.map((x) => x.i.id))
          void refresh()
          const done = rows.length - wrong.length
          if (done)
            announce(
              (action === 'Link' ? 'Linked ' : 'Ruled out ') + done + (done === 1 ? ' item' : ' items'),
            )
          if (lowered.length) announce('Confidence lowered for ' + [...new Set(lowered)].join(', '))
          if (wrong.length)
            throw {
              ...failure(wrong.length + ' of ' + rows.length + ' stayed as they were.'),
              reasons: wrong.map((x) => x.i.title + ': ' + x.why.message),
            }
        }}
      >
        {action === 'Link' && (
          <label>
            <span>
              {one ? (
                <>
                  {rows.length === 1 ? 'Is this' : 'Are these'} about <bdi>{short(one.display_name)}</bdi>?
                </>
              ) : (
                'Is each of these about the profile it is on?'
              )}
            </span>
            <select required name="relevance" defaultValue="">
              <option value="">Choose confidence</option>
              <Options group="confidence" />
            </select>
          </label>
        )}
        <Why from={past} />
      </Form>
    </Dialog>
  )
}
