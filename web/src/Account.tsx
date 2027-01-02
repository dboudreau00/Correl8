import { useState } from 'react'
import { Form, request } from './core'
/** `current` is given when it was typed a moment ago, and is then not asked for again. */
export function Password({ done, current }: { done: () => void; current?: string }) {
  const [shown, show] = useState(false),
    type = shown ? 'text' : 'password'
  return (
    <Form
      label="Change password"
      save={(v) => request('/auth/password', { current: current ?? v.current, new: v.new })}
      done={done}
    >
      {current === undefined && (
        <label>
          Current password
          <input type={type} autoComplete="current-password" required name="current" />
        </label>
      )}
      <label>
        New password
        <input type={type} name="new" required minLength={12} autoComplete="new-password" />
      </label>
      <div className="between">
        <small>12 characters or more</small>
        <button type="button" className="text" onClick={() => show(!shown)}>
          {shown ? 'Hide password' : 'Show password'}
        </button>
      </div>
    </Form>
  )
}
const media = matchMedia('(prefers-color-scheme: dark)')
function apply() {
  const v = localStorage.theme
  document.documentElement.dataset.theme = v && v !== 'system' ? v : media.matches ? 'dark' : 'light'
}
apply()
media.addEventListener('change', apply)
/** `bare`: under a heading that says Theme already, the name is for a screen reader only. */
export function Theme({ bare = false }: { bare?: boolean }) {
  return (
    <label>
      <span className={bare ? 'hidden' : ''}>Theme</span>
      <select
        defaultValue={localStorage.theme || 'system'}
        onChange={(e) => {
          localStorage.theme = e.target.value
          apply()
        }}
      >
        <option value="system">System</option>
        <option value="light">Light</option>
        <option value="dark">Dark</option>
      </select>
    </label>
  )
}
