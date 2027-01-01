import { Form, request } from './core'
export function Password({ done }: { done: () => void }) {
  return (
    <Form label="Change password" save={(v) => request('/auth/password', v)} done={done}>
      <label>
        Current password
        <input type="password" autoComplete="current-password" required name="current" />
      </label>
      <label>
        New password
        <input type="password" name="new" required minLength={12} autoComplete="new-password" />
      </label>
      <small>12 characters or more</small>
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
export function Theme() {
  return (
    <label>
      Theme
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
