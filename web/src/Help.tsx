import { Fragment } from 'react'
import { Link } from 'react-router'
import type * as T from '../contract/types'
import { Action, Heading, Panel, type Slot, TlpChip, useData, useSession } from './core'
import { putAway } from './FirstSteps'
const flow: [string, Slot][] = [
  [
    'Name the subject',
    'New, Actor. Give a name and one line on why this is a subject. Paste a post or a list of identifiers: what can be recognised is read from it, and the text is kept.',
  ],
  [
    'Add evidence',
    'Drop, paste or browse on any page: pictures, chat exports, dumps, text, or many addresses at once. Everything arrives as a possible and counts for nothing yet.',
  ],
  [
    'Judge it',
    <>
      <Link to="/evidence">Evidence</Link>, To judge. Link what is about them, rule out what is not. Tick
      several to judge them together. Seal what a report will rest on: it is locked, and nobody can undo that.
    </>,
  ],
  [
    'Say what it means',
    'On the profile, add a claim, choose what it rests on, and grade it. The server allows no higher grade than the evidence does, and says what would raise it.',
  ],
  [
    'Finish',
    'The bar at the bottom of a profile lists what is missing, and each line leads to its place. Submit freezes the profile as a numbered version. Another person reviews it when it names somebody, when it is an attribution report, or when you ask.',
  ],
  [
    'Hand it over',
    'From a finished version: a report, a one-page summary, a STIX bundle, an evidence pack, or a custom report. Each is locked and recorded.',
  ],
]
const words: [string, Slot, string?][] = [
  ['Actor, group', 'Somebody, or a crew or brand, with a page of its own.'],
  ['Item', 'One piece of evidence: a picture, a chat, a dump, a file, a text or an address.'],
  [
    'Possible',
    'An item nobody has judged yet. It supports nothing and is deleted after its time unless somebody accepts it.',
  ],
  ['Linked', 'Somebody said how sure they are that it is about this actor, and why. It can support a claim.'],
  [
    'Sealed',
    'Linked, and locked in storage until a date. Administrators cannot undo it or shorten the lock.',
  ],
  ['Ruled out', 'Not about this actor. It supports nothing, and the reason stays on record.'],
  ['Claim', 'One statement about an actor, such as their role, that rests on items.'],
  ['Key judgement', 'A claim a reader has to see first. Reports open with these.'],
  [
    'Grade',
    'How sure somebody is that a claim is true: low, moderate or high, with a grade for the source and one for the information, and a reason.',
    'grades',
  ],
  [
    'Ceiling',
    'The highest grade the evidence allows today. Losing evidence lowers a grade by itself; raising one is up to a person.',
  ],
  [
    'Strong identifier',
    'One that points at a single holder, such as a key or an account number. A weak one can be reused or shared.',
  ],
  ['Tie', 'How two actors or groups are connected: member, affiliate, guarantor, rival.'],
  [
    'Suggested',
    'Found by the program and not by a person. Drawn with a dashed line until somebody accepts it.',
  ],
  [
    'Version',
    'The profile frozen as it was on the day it was submitted. Reports are made from versions, never from the live page.',
  ],
  [
    'Second reviewer',
    'Somebody other than the author who approves or returns a version. A claim is reviewed on its own, by somebody who did not grade it.',
  ],
  ['Working copy', 'Made from unfinished work. Every page carries a watermark.'],
  ['Superseded', 'A report whose evidence has changed since. It can still be read, and says so.'],
  ['Custody log', 'Who added, opened, judged, sealed or exported an item, and when. It cannot be edited.'],
  [
    'Locked copy',
    'A copy of where the activity log stood, kept where it cannot be changed. Rows written since the last one are not yet protected: cut or rewritten, they would pass the check.',
  ],
  [
    'Check value',
    'A short value that names an encryption key without showing it. Write it on the offline copy of the key.',
  ],
  [
    'Firm',
    'Another team with its own Correl8. What it sends waits under Sharing and changes nothing until you add it. Your copy stays yours.',
  ],
  [
    'Sighting',
    'What a forum showed on one day: a user ID, a name, a page. It is never rewritten. Whoever runs a forum can change all of it, so a user ID is a lead and not proof of who somebody is.',
  ],
  ['Entry', 'One thing said about a subject: a name, an identifier, a claim. Firms share and answer entry by entry.'],
  [
    'Invitation and shared secret',
    'What connects two firms. They are shown once and sent by two different ways, so that one that is stolen opens nothing.',
  ],
  [
    'Fingerprint',
    'A short form of the key a firm signs with. Two people read it to each other before anything flows, and again when the key changes.',
  ],
  [
    'Adequate, not adequate',
    'What one firm thinks of another’s profile as a whole. It changes nothing: each firm can keep its own.',
  ],
  [
    'Withdraw',
    'To say that you no longer stand by what you shared. The other firm is told. What it added to its own profile stays there.',
  ],
  ['Clearance', 'The highest label a person may open. What lies above it is not shown to them at all.'],
  [
    'Restricted section',
    'Behaviour, ideology and real identity. Each has to be opened for a person by an administrator.',
  ],
  [
    'TLP',
    'The label that says how far something may travel. A report carries the strictest label inside it.',
    'tlp',
  ],
]
const reach: Record<T.Tlp, string> = {
  CLEAR: 'No limit.',
  GREEN: 'The community you share with, and not in public.',
  AMBER: 'Your organisation, and clients who need it.',
  AMBER_STRICT: 'Your organisation only.',
  RED: 'The people it was given to, and nobody else.',
}
const keys: [string, [string[], string][]][] = [
  [
    'Anywhere',
    [
      [['/'], 'Search. Ctrl K does the same, from an open item too'],
      [['?'], 'This page'],
      [['Ctrl', 'V'], 'Add what was copied as evidence: files, pictures, text or addresses'],
      [['Esc'], 'Close what is open'],
    ],
  ],
  [
    'In the search results',
    [
      [['↑', '↓'], 'Move'],
      [['Enter'], 'Open the one that is marked, or show all results'],
    ],
  ],
  [
    'Evidence, To judge',
    [
      [['J'], 'Next'],
      [['K'], 'Previous'],
      [['O'], 'Open it. Enter does the same'],
      [['X'], 'Tick it, or take the tick away'],
      [['L'], 'Link it, or all that are ticked'],
      [['R'], 'Rule it out, or all that are ticked'],
      [['S'], 'Seal it. Always one at a time'],
    ],
  ],
  [
    'In an item opened from there',
    [
      [['J'], 'Next'],
      [['K'], 'Previous'],
      [['L'], 'Link'],
      [['S'], 'Seal'],
      [['R'], 'Rule out'],
    ],
  ],
  [
    'Custom report, choosing messages',
    [
      [['↑', '↓'], 'Move one message'],
      [['Home', 'End'], 'First or last on the page'],
      [['Enter'], 'Choose the first message, then the last. Space does the same'],
    ],
  ],
]
function Scale({ group }: { group: 'reliability' | 'credibility' }) {
  const { meta } = useSession()
  return (
    <div>
      <strong>{group === 'reliability' ? 'The source' : 'The information'}</strong>
      <ul>
        {Object.entries(meta.labels[group] ?? {}).map(([k, v]) => (
          <li key={k}>
            <b>{k}</b> {v}
          </li>
        ))}
      </ul>
    </div>
  )
}
export function Help() {
  const { write } = useSession(),
    steps = useData<T.FirstSteps>('/first-steps', write).data
  return (
    <>
      <Heading
        actions={steps?.hidden && <Action doIt={() => putAway(false)}>Show the first steps on Home</Action>}
      >
        Help
      </Heading>
      <div className="row jumps" role="navigation" aria-label="On this page">
        <a href="#flow">The work in six steps</a>
        <a href="#words">Words</a>
        <a href="#keys">Keyboard</a>
      </div>
      <div className="stack help">
        <Panel title={<span id="flow">The work in six steps</span>}>
          <ol className="steps flow">
            {flow.map(([title, text], n) => (
              <li key={title}>
                <span className="tick" aria-hidden="true">
                  {n + 1}
                </span>
                <div>
                  <strong>{title}</strong>
                  <p>{text}</p>
                </div>
              </li>
            ))}
          </ol>
        </Panel>
        <Panel title={<span id="words">Words</span>}>
          <dl className="glossary">
            {words.map(([word, text, more]) => (
              <Fragment key={word}>
                <dt>{word}</dt>
                <dd>
                  {text}
                  {more === 'grades' && (
                    <div className="grid scales">
                      <Scale group="reliability" />
                      <Scale group="credibility" />
                    </div>
                  )}
                  {more === 'tlp' && (
                    <ul className="reach">
                      {(Object.keys(reach) as T.Tlp[]).map((k) => (
                        <li key={k}>
                          <TlpChip value={k} /> {reach[k]}
                        </li>
                      ))}
                    </ul>
                  )}
                </dd>
              </Fragment>
            ))}
          </dl>
        </Panel>
        <Panel title={<span id="keys">Keyboard</span>}>
          <div className="shortcuts">
            {keys.map(([where, rows]) => (
              <section key={where}>
                <h3>{where}</h3>
                <dl>
                  {rows.map(([k, text]) => (
                    <Fragment key={k.join() + text}>
                      <dt>
                        {k.map((one) => (
                          <kbd key={one}>{one}</kbd>
                        ))}
                      </dt>
                      <dd>{text}</dd>
                    </Fragment>
                  ))}
                </dl>
              </section>
            ))}
          </div>
        </Panel>
      </div>
    </>
  )
}
