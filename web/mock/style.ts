import type * as T from '../contract/types'
import { id, pages, time, ref } from './fixtures.ts'
export const calibration: T.Calibration = {
  id: id(),
  language: 'EN',
  accounts: 42,
  different_pairs: 200,
  same_pairs: 100,
  false_match: { CONSISTENT: 0.015, STRONGLY_CONSISTENT: 0.005 },
  missed_match: { CONSISTENT: 0.1, STRONGLY_CONSISTENT: 0.2 },
  synthetic: false,
  created_at: time(),
}
const styles = new Map<string, T.StyleReport>()
export function comparison(other: T.ProfileRef, enough: boolean): T.StyleComparison {
  return {
    id: id(),
    other: ref(other),
    language: 'EN',
    words: enough ? 5130 : 0,
    other_words: 5200,
    background: 42,
    band: enough ? 'CONSISTENT' : 'INSUFFICIENT_TEXT',
    provisional: false,
    reasons: enough
      ? [
          {
            label: 'Opening',
            this_profile: 'lowercase',
            other_profile: 'lowercase',
            typical: 'capitalised',
          },
        ]
      : [],
    calibration: enough ? calibration : null,
    saved_item_id: null,
    created_at: time(),
  }
}
export function style(a: T.ProfilePage): T.StyleReport {
  const p = a.profile,
    exists = styles.get(p.id)
  if (exists) return exists
  const enough = p.display_name === 'bit_forge' || p.display_name === 'bit_lathe'
  const entry: T.StyleReport = {
    fingerprints: enough
      ? [
          {
            id: id(),
            language: 'EN',
            words: 5130,
            messages: 452,
            sufficiency: 'SUFFICIENT',
            habits: [
              { label: 'Opening', value: 'Lowercase', example: 'meet at noon.' },
              { label: 'Spacing', value: 'Double space after a stop', example: 'sent.  see above.' },
            ],
            rhythm: {
              timed: 420,
              hours_utc: [
                2, 4, 0, 0, 0, 1, 3, 14, 25, 39, 55, 41, 38, 45, 34, 42, 32, 17, 12, 5, 3, 2, 4, 2,
              ],
              median_words: 11,
              burst_share: null,
              quiet_hours: null,
            },
            created_at: time(),
          },
        ]
      : [],
    comparisons: enough
      ? [
          comparison(
            pages.find(
              (x) =>
                x.profile.display_name === (p.display_name === 'bit_forge' ? 'bit_lathe' : 'bit_forge'),
            )!.profile,
            true,
          ),
        ]
      : [],
    calibration,
    sources: { items: enough ? 3 : 0, words: enough ? 5130 : 0 },
  }
  styles.set(p.id, entry)
  return entry
}
