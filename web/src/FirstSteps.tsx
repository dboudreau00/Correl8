import { useEffect } from 'react'
import { Link, useLocation } from 'react-router'
import type * as T from '../contract/types'
import { Action, Panel, request, useData } from './core'
/** What a new installation still has to do. Undefined once it is done or put away. */
export function useFirstSteps(on: boolean) {
  const r = useData<T.FirstSteps>('/first-steps', on),
    d = r.data
  return d && !d.hidden && d.steps.some((s) => !s.done) ? d.steps : undefined
}
// A health check is named for what it looks at. In a list of things to do, it is named for what is to be done.
const todo: Record<string, string> = {
  keys: 'Check the encryption keys',
  backup: 'Turn on automatic backups',
  https: 'Put the portal behind HTTPS',
}
export const putAway = (hidden: boolean) => request<T.FirstSteps>('/first-steps', { hidden }, 'PUT')
export function FirstSteps({ steps }: { steps: T.FirstSteps['steps'] }) {
  const next = steps.find((s) => !s.done)
  return (
    <Panel
      title={
        <>
          First steps{' '}
          <small>
            {steps.filter((s) => s.done).length} of {steps.length}
          </small>
        </>
      }
      action={
        <div className="row">
          <Link to="/help">Help</Link>
          <Action doIt={() => putAway(true)}>Put away</Action>
        </div>
      }
    >
      <ol className="steps">
        {steps.map((s, n) => (
          <li
            key={s.key}
            className={s.done ? 'done' : s === next ? 'next' : ''}
            aria-current={s === next ? 'step' : undefined}
          >
            <span className="tick" aria-hidden="true">
              {s.done ? '✓' : n + 1}
            </span>
            <div>
              <Link to={s.to}>
                {todo[s.key] ?? s.label}
                {s.done && <span className="hidden"> (done)</span>}
              </Link>
              {!s.done && s.detail && <small>{s.detail}</small>}
            </div>
          </li>
        ))}
      </ol>
    </Panel>
  )
}
/** An address that ends in "#step-x" leads to the control marked with that step, which may still be on its way. */
export function useLanding() {
  const { hash, key } = useLocation()
  useEffect(() => {
    const step = /^#step-([\w-]+)$/.exec(hash)?.[1]
    if (!step) return
    let tries = 50,
      timer = 0
    const look = () => {
      const there = document.querySelector<HTMLElement>('main [data-step="' + step + '"]')
      if (there) {
        there.scrollIntoView({ block: 'center' })
        there.focus({ preventScroll: true })
      } else if (tries--) timer = window.setTimeout(look, 100)
    }
    timer = window.setTimeout(look)
    return () => clearTimeout(timer)
  }, [hash, key])
}
