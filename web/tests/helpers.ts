import { expect, type Locator, type Page } from '@playwright/test'
import type * as T from '../contract/types'
export const btn = (p: Page | Locator, n: string) => p.getByRole('button', { name: n, exact: true })
export async function login(p: Page, user = 'admin') {
  await p.goto('/sign-in')
  await p.getByLabel('Email').fill(user + '@example.test')
  await p.getByLabel('Password').fill('DEMO ONLY')
  await p.getByLabel('Code', { exact: true }).fill('111111')
  await btn(p, 'Sign in').click()
  await expect(p.getByRole('heading', { name: 'Home' })).toBeVisible()
}
export async function find(p: Page, name: string) {
  const rows: T.Page<T.ProfileCard> = await (
    await p.request.get('/api/v1/profiles?q=' + encodeURIComponent(name))
  ).json()
  const card = rows.rows.find((x) => x.display_name === name)!
  return (card.kind === 'GROUP' ? '/groups/' : '/actors/') + card.id
}
export async function open(p: Page, name: string, tab = 'overview') {
  const url = await find(p, name)
  await p.goto(url + '?tab=' + tab)
  await expect(p.locator('h1')).toHaveText(name)
  return url
}
