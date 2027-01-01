# Everyday use: less ceremony, nothing silently lost, help where it is looked for

Issue 10. A tester did three whole jobs in the browser as somebody who had never seen Correl8 and wrote down every place they had to guess, lose
something or repeat themselves. This note covers what changes, what it stores and how each risk is refused.

## What it does, and for whom

- **A pasted post stays (every analyst).** Making an actor or a group takes the text beside the identifiers. The text becomes a possible on the new
  profile, and every identifier read from it names that item as its source. Sentences are left out by themselves; only single words are asked about.
- **A crew list works from an actor's page (CTI).** A staff list or a roster started there takes a group name. Any words after a dash are a role. Lines that do
  not read are kept with the import, shown, and corrected in place.
- **Review says what it does not cover (reviewers, courts).** A version lists the graded claims nobody but their author has looked at, identity first, with
  "Mark as reviewed" beside each. A review given after the version was frozen is printed by its reports. Any submission can ask for a second reviewer.
- **Judging many at once (everyone).** In the evidence queue, ticked items are linked or ruled out with one confidence and one reason. Sealing stays one at a time.
- **First steps and Help (newcomers).** Home lists what to do next while an installation is new, each line a link to the exact place, ticked from real data.
  Help holds the flow, the words and every shortcut. Working screens get no explanations of their own.

## What it stores

- Migration `0026`: `import_batch.unread`, the lines no person was read from, and `first_steps_hidden`, who put the list away and when.
- The pasted text is an ordinary item: encrypted, hashed, on the deletion clock, with its own ledger row. Nothing else about it is new.
- No new setting. Choices that only save a click (asking for a reviewer, the last search) live in the browser, and hold no case material.

## Who may use it

Nobody gets a right they did not have. Every change goes through the service that already authorises it: bulk judging sends one request for each item, so each is
checked, refused and recorded by itself. The first steps show what this reader may open and nothing else: somebody who cannot open the only actor is told to make a first one.
Security steps are for administrators.

## What could go wrong, and how it is refused

| Risk | Answer |
|---|---|
| The text is a secret or a report of our own | It is kept only when a profile is made from it, and the box says so and can be unticked. Our own words are marked as such on arrival, as any text is |
| An identifier is tied to a text it is not in | The server ties only those it finds in the text. What came from elsewhere has no source |
| Storing is slow and holds up the ledger | The file is stored and read before the first ledger row |
| A corrected line adds somebody to a map after the decisions | Only while the import is under review, and the new name and its tie wait for a decision like the others. The line has to be one the import holds |
| Unread lines outlive a deleted item | They are shown only while the item has its content, as the other words of an import are |
| A review is credited to a claim that has moved on | It counts for a version only when the claim's words, grade and evidence are the ones in the version |
| Asking for a reviewer and signing past one in the same breath | Refused |
| A declaration replaced by mistake | The server refuses to replace one unless it is told which one it replaces |
| A closed case shows through the first steps | They use the same conditions as every list, and name only a profile this person may change |

## Decided against

- **One route that judges many items.** It would take the ledger and then other profiles' locks. Separate requests keep the lock order, and one refusal stops nothing.
- **Presetting a confidence or a grade.** A remembered answer to "is this about them?" is not a judgement.
- **Guessing who is the person and who is the role** when neither word is known. The side that the rest of the list uses decides, and the review shows the line.
- **Tours, hints and pop-ups.** The checklist is the tour.
