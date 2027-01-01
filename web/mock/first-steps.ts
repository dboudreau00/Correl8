import type * as T from '../contract/types'
import { isFirst } from './fixtures.ts'
// The first steps, worked out as the server does. For the first account the installation is as new as its own work; for
// everybody else it is long in use.
const hidden = new Set<string>()
export function firstSteps(
  user: T.User,
  pages: T.ProfilePage[],
  settings: T.Settings,
  people: T.UserRow[],
): T.FirstSteps {
  const fresh = isFirst(user),
    seen = pages.filter((a) => !a.profile.merged_into && (!fresh || a.profile.created_by.id === user.id)),
    items = seen.flatMap((a) => a.items).filter((i) => !i.purged_at && i.kind !== 'ANALYSIS'),
    page = seen[0] && (seen[0].profile.kind === 'GROUP' ? '/groups/' : '/actors/') + seen[0].profile.id,
    declared = settings.declarations.filter((d) => d.value && (!fresh || d.by?.id === user.id)).length,
    step = (key: string, label: string, to: string, done: boolean, detail = '') => ({
      key,
      label,
      detail,
      done,
      to,
    })
  return {
    hidden: hidden.has(user.id),
    steps: [
      ...(user.role === 'ADMIN'
        ? [
            step(
              'declarations',
              'Make the three declarations',
              '/settings?tab=declarations#step-declare',
              declared === 3,
              declared + ' of 3 on record. Files are refused until the first two are.',
            ),
            step(
              'second_person',
              'Add a second administrator or a reviewer',
              '/users#step-add_user',
              !fresh || people.some((u) => u.name === 'Second Pair'),
              'A report that names a person needs somebody other than its author to approve it.',
            ),
            step('keys', 'Encryption keys', '/settings?tab=health#step-keys', true, 'Every key is present.'),
            // A health check keeps the name it has on the Health page. A new installation has no backups yet.
            step(
              'backup',
              'Last backup',
              '/settings?tab=health#step-backup',
              !fresh,
              'Automatic backups are off. A failed disk would lose every case. Turn them on with ./install.sh --configure.',
            ),
          ]
        : []),
      ...(user.role === 'VIEWER'
        ? []
        : [
            step(
              'first_actor',
              'Make a profile of the first actor',
              '/actors?new=actor',
              !!seen.length,
              'Paste a post or a list of identifiers. The text is kept as evidence.',
            ),
            step(
              'first_evidence',
              'Add evidence',
              (page ?? '/evidence') + '?new=evidence',
              !!items.length,
              'Pictures, chats, dumps, text or addresses. Everything arrives as a possible.',
            ),
            step(
              'first_judged',
              'Judge it: is this about them?',
              '/evidence',
              items.some((i) => i.state !== 'POSSIBLE'),
              'Link what is, rule out what is not, and seal what a report will rest on.',
            ),
            step(
              'first_claim',
              'Write a claim, rest it on that evidence and grade it',
              (page ?? '/actors') + '#step-first_claim',
              seen.some((a) => a.claims.some((c) => c.confidence)),
              "One statement, such as the actor's role. The grade says how sure you are, and why.",
            ),
            step(
              'first_report',
              'Submit a version and make the first report',
              page ? page + '?tab=reports#step-submit' : '/actors',
              seen.some((a) => a.reports.length),
              'The bar at the bottom of a profile lists what is still missing.',
            ),
          ]),
    ],
  }
}
export const putAway = (user: T.User, away: boolean) =>
  void (away ? hidden.add(user.id) : hidden.delete(user.id))
