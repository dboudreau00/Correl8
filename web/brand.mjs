// Replace public/logo.svg and run node brand.mjs to refresh the exports.
import { chromium } from '@playwright/test'
import { readFileSync, writeFileSync } from 'node:fs'

const logo = readFileSync('public/logo.svg', 'utf8')
const mark = logo.replace('320 64', '64 64').replace(/  <g id="name"[\s\S]*?<\/g>\s*/, '')
const reversed = logo.replace('currentColor', 'white')
const docs = '../docs/images/'
writeFileSync(docs + 'logo.svg', logo)
writeFileSync(docs + 'logo-dark.svg', reversed)
writeFileSync(docs + 'mark.svg', mark)
writeFileSync(
  'public/favicon.svg',
  mark.replace(
    '  <path',
    '  <style>@media (prefers-color-scheme: dark) { svg { color: white } }</style>\n  <path',
  ),
)

const browser = await chromium.launch()
try {
  const page = await browser.newPage()
  const font = readFileSync(
    'node_modules/@fontsource/ibm-plex-sans/files/ibm-plex-sans-latin-400-normal.woff2',
  )
  async function render(path, width, height, content) {
    await page.setViewportSize({ width, height })
    await page.setContent(`<!doctype html><meta charset="utf-8"><style>
      @font-face { font-family: Plex; src: url(data:font/woff2;base64,${font.toString('base64')}) }
      body { margin:0; display:grid; place-content:center; background:#14191f; color:white;
             height:100vh; text-align:center; font:36px Plex; gap:48px }
      svg { width:${height === width ? Math.round(width * 0.625) : 760}px }
    </style>${content}`)
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path })
  }
  for (const size of [180, 192, 512]) {
    await render(size === 180 ? 'public/apple-touch-icon.png' : `public/icon-${size}.png`, size, size, mark)
  }
  await render(
    docs + 'social.png',
    1280,
    640,
    reversed + '<div>Threat actor profiles that show their evidence.</div>',
  )
} finally {
  await browser.close()
}
