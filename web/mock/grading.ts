import type * as T from '../contract/types'
import { time } from './fixtures.ts'
export const levels: T.Confidence[] = ['LOW', 'MODERATE', 'HIGH']
export function evaluate(a: T.ProfilePage, c: T.Claim) {
  const supports = c.items.filter((i) => i.role === 'SUPPORTS' && ['LINKED', 'SEALED'].includes(i.state))
  c.has_open_contradiction = c.items.some((i) => i.role === 'CONTRADICTS') && !c.contradiction_note
  c.cap_reasons = []
  c.to_raise = []
  if (!supports.length) {
    c.cap = null
    c.cap_reasons.push('Nothing supports this yet')
    c.to_raise.push('Add linked or sealed evidence.')
  } else {
    if (supports.length < 2) {
      c.cap_reasons.push('Only one independent source.')
      c.to_raise.push('Add another independent source.')
    }
    if (!supports.some((i) => i.state === 'SEALED')) {
      c.cap_reasons.push('All support is unsealed.')
      c.to_raise.push('Seal a supporting item.')
    }
    if (c.has_open_contradiction) {
      c.cap_reasons.push('An unresolved contradiction remains.')
      c.to_raise.push('Resolve the contradiction.')
    }
    if (['BEHAVIOUR', 'IDEOLOGY', 'IDENTITY'].includes(c.section))
      c.cap_reasons.push('This section requires additional review.')
    c.cap = c.cap_reasons.length ? 'MODERATE' : 'HIGH'
    if (supports.every((i) => i.kind === 'ANALYSIS')) {
      c.cap = 'LOW'
      c.cap_reasons.push('Typing signature alone.')
    }
  }
  c.may_raise = !!c.confidence && !!c.cap && levels.indexOf(c.cap) > levels.indexOf(c.confidence)
  if (c.confidence && (!c.cap || levels.indexOf(c.confidence) > levels.indexOf(c.cap))) {
    c.lowered_from = c.confidence
    c.confidence = c.cap
    c.lowered_reason = c.cap_reasons.join(' ')
    if (!c.cap) {
      c.reliability = null
      c.credibility = null
      c.basis = null
      c.graded_by = null
    }
    if (a.profile.work_state === 'COMPLETE') {
      a.profile.work_state = 'REOPENED'
      a.reports.forEach((r) => {
        r.superseded_at = time()
        r.superseded_reason = c.lowered_reason
      })
    }
    return true
  }
  return false
}
