import { crc32, deflateSync } from 'node:zlib'
import { expect, type Locator, type Page } from '@playwright/test'
import type * as T from '../contract/types'
export const btn = (p: Page | Locator, n: string) => p.getByRole('button', { name: n, exact: true })
// The title of an item is a real link, so that it opens in a new tab too.
export const link = (p: Page | Locator, n: string) => p.getByRole('link', { name: n, exact: true })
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
// A real picture of two plain colours, different for each `shade`.
export function png(width: number, height: number, shade = 90) {
  const chunk = (type: string, data: Buffer) => {
    const body = Buffer.concat([Buffer.from(type), data]),
      out = Buffer.alloc(body.length + 8)
    out.writeUInt32BE(data.length)
    body.copy(out, 4)
    out.writeUInt32BE(crc32(body), body.length + 4)
    return out
  }
  const head = Buffer.alloc(13)
  head.writeUInt32BE(width)
  head.writeUInt32BE(height, 4)
  head.set([8, 2], 8)
  const row = Buffer.alloc(1 + width * 3, shade)
  row[0] = 0
  row.fill(230, 1 + Math.floor(width / 2) * 3)
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk('IHDR', head),
    chunk('IDAT', deflateSync(Buffer.concat(Array(height).fill(row)))),
    chunk('IEND', Buffer.alloc(0)),
  ])
}
export const picture = (name: string, width: number, height: number, shade?: number) => ({
  name,
  mimeType: 'image/png',
  buffer: png(width, height, shade),
})
