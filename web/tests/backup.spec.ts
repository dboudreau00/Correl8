import { expect, test } from '@playwright/test'
import { login } from './helpers'

test('Health says when the last backup was, and what went wrong with it', async ({ page }) => {
  await login(page)
  await page.goto('/settings?tab=health')
  const line = (label: string) =>
    page.locator('.line').filter({ has: page.getByText(label, { exact: true }) })
  await expect(line('Last backup')).toContainText('Problem')
  await expect(line('Last backup')).toContainText('The backup folder is full.')
  await expect(line('Last backup')).toContainText('The last good one is from')
  await expect(line('Last backup check')).toContainText('Working')
  await expect(line('Last backup check')).toContainText('opened and matched')
})
