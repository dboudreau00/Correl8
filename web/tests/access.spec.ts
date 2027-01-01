import { test, expect } from '@playwright/test'
import { AxeBuilder } from '@axe-core/playwright'
import { login, open } from './helpers'
test('automated accessibility checks for home, registry, profile and evidence', async ({ page }) => {
  await login(page)
  const failures: string[] = []
  for (const path of ['/', '/actors', 'profile', '/evidence']) {
    if (path === 'profile') await open(page, 'bit_forge')
    else await page.goto(path)
    await expect(page.locator('main .panel').first()).toBeVisible()
    const result = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze()
    for (const v of result.violations)
      failures.push(path + ' ' + v.id + ' ' + v.nodes[0].target.join(' ') + ' ' + v.nodes[0].failureSummary)
  }
  expect(failures).toEqual([])
})
