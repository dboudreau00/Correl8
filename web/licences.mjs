// The licence texts of everything that ends up in the built portal, written beside it as licences.txt.
import { existsSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'

const { packages } = JSON.parse(readFileSync('package-lock.json', 'utf8'))
const parts = ['Correl8 is licensed under AGPL-3.0. Its portal contains these works, under licences of their own.']
for (const [path, p] of Object.entries(packages)) {
  if (!path || p.dev || p.optional || p.devOptional || !existsSync(path)) continue
  const texts = readdirSync(path).filter((f) => /^(licen[cs]e|notice|ofl)/i.test(f))
  if (!texts.length) throw new Error(path + ' has no licence text')
  parts.push(
    [
      path.replace(/^.*node_modules\//, '') + ' ' + p.version + ', ' + p.license,
      ...texts.map((f) => readFileSync(path + '/' + f, 'utf8').trim()),
    ].join('\n\n'),
  )
}
if (parts.length < 2) throw new Error('no packages were found')
writeFileSync('dist/licences.txt', parts.join('\n\n' + '-'.repeat(72) + '\n\n') + '\n')
