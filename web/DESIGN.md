# The portal: what it is and how it behaves

The specification the portal is built and changed by. `contract/types.ts` has every shape, `contract/ENDPOINTS.md` every route, `contract/tokens.css` the colours,
type and spacing. [../docs/PROJECT-MAP.md](../docs/PROJECT-MAP.md) says why the product works as it does.

## 1. The product in one minute

Correl8 is a CRM for tracking cybercriminals. Each actor has a page that reads like a social media profile. Analysts drop in anything that *might* concern the actor, judge it later, and grade what they conclude. It is loose while people work and strict when they finish: a report cannot be made until its requirements are met.

Two ideas shape every screen:

- **Material has a state.** *Possible* (might be them), *Linked* (accepted), *Sealed* (locked evidence), *Ruled out*. Possibles never count toward anything.
- **Statements have a confidence,** and the server decides the highest grade the evidence allows. The UI shows that ceiling and the reason for it.

Two confidences must never be mixed up: on an **item**, "is this about this actor?"; on a **claim**, "is this true?". Always print the question beside the value on an item.

## 2. Ground

React, strict TypeScript and Vite, with plain CSS on the tokens. Few, well-kept packages: a router, a query cache, `d3-force` for the network chart, and IBM Plex Sans and Mono
with their Cyrillic subsets. `npm run dev` serves the portal on a typed mock with invented people in it, or proxies `/api` to a real server. `npm run build` writes `web/dist`,
which the backend serves at `/`. The contract is shared with the backend: change it on both sides or not at all.

**The server sends a strict content policy.** No inline scripts, no `<style>` tags added at run time (so no CSS-in-JS that injects them), no request to any other host: fonts, icons and libraries are bundled.

## 3. Frame

```
┌────────────┬──────────────────────────────────────────────────────────────────────┐
│ Correl8  « │ 🔍 Search actors, groups, events, evidence, or paste identifiers   ⌘K │ + New ▾  🔔 3  DB ▾
├────────────┼──────────────────────────────────────────────────────────────────────┤
│ Home       │                                                                      │
│ Actors     │  Page title                                             page actions │
│ Groups     │                                                                      │
│ Events     │                                                                      │
│ Evidence 7 │                          page content                                │
│ Reports    │                                                                      │
│            │                                                                      │
│ ────────── │                                                                      │
│ Users      │                                                                      │
│ Activity   │                                                                      │
│ Settings   │                                                                      │
└────────────┴──────────────────────────────────────────────────────────────────────┘
```

**Left menu.** `--menu` wide, collapsing to icons at `--menu-min`; the choice is remembered. The current page has an `--accent-soft` fill and a 3 px accent bar. Counts come from `Me.counts`.

| Item | Route | Who sees it |
|---|---|---|
| Home | `/` | everyone |
| Actors | `/actors` | everyone |
| Groups | `/groups` | everyone |
| Events | `/events` | everyone |
| Evidence | `/evidence` | everyone. Badge: possibles waiting |
| Reports | `/reports` | everyone. Badge: reviews waiting for me |
| Sharing | `/sharing` | everyone while the firm shares, and administrators always. Badge: shared profiles with something to decide or to send |
| Users | `/users` | admin |
| Activity | `/activity` | admin, reviewer |
| Settings | `/settings` | everyone; most tabs are admin only |

**Top bar.** `--topbar` high and always visible. The search field takes the remaining width, up to 720 px. `/` and Ctrl/⌘+K focus it.

- From two characters, wait 200 ms, then open a panel grouped Actors, Groups, Events, Evidence, with "See all 34" links to `/search?q=`. Show `match` as the reason for each hit.
- If the text holds identifiers, or several lines are pasted, put **Identifiers** first: each one normalised, marked strong or weak, with the profiles that already hold it, or "Not on any profile" with Create actor and Add to an existing profile. One that a profile marks as somebody else's says whose it is, and one that can be several things says "Could be this".
- Up and Down move, Enter opens, Escape closes and returns focus. Use the ARIA combobox pattern.
- **New** offers Actor, Group, Event, and Evidence on the open profile. **Bell** opens the alerts panel. **User menu**: name, role, clearance, theme, help, change password, sign out.
- `?` opens Help from any page, unless somebody is typing or a dialog is open.

## 4. Look

Calm, dense and readable for hours. Think of a well-made case file, not a dashboard or a hacker film.

- **Colour means something, or it is not used.** Red, amber and green belong to TLP labels and to real problems. Blue is for things you can act on. Everything else is ink on paper.
- **Confidence is dots, never colour:** `●○○` low, `●●○` moderate, `●●●` high, `○○○` with the word "Ungraded". Always with the word beside it or in the accessible name.
- **TLP chip:** black with the TLP colour, monospace, "TLP:AMBER+STRICT" for `AMBER_STRICT`. On every profile, item, claim (when it differs from its profile), event and report.
- **Monospace** for every handle, identifier, hash, address and filename. It keeps `l`, `I`, `1` and `0`, `O` apart, which matters here. Body text is Plex Sans 14/20; nothing is smaller than 12.
- **Suggested means dashed.** Anything found by a machine has a dashed outline or line and the word "Suggested", everywhere, exports and charts included.
- Light and dark themes, following the system until the user picks.
- No gradients, glow, decorative icons, or stat tiles that only show off a number.

## 5. Shared components

| Component | Notes |
|---|---|
| `Confidence` | Dots and word. On a claim it opens a popover: rationale, grade such as "B2, probably true", graded by whom, supporting and contradicting items, `cap_reasons` under "What is holding it here", `to_raise` under "What would raise it" |
| `TlpChip`, `StateChip`, `KindIcon` | One spelling each, from `Meta.labels` |
| `Identifier` | Monospace, middle-truncated past 28 characters with the full value on hover and on copy, a copy button, ✔ strong or ○ weak with a tooltip saying what that means |
| `ProfileLink` | Name and small avatar, hover card with aliases, status and groups |
| `Drawer` | From the right, `--drawer` wide, full width under 768 px. Traps focus, Escape closes, URL carries it (`?item=...`) so it can be linked and reloaded |
| `GradeForm` | Confidence, reliability A to F, credibility 1 to 6, basis, one-sentence reason. Options above `cap` are disabled **with the reason shown**, not hidden |
| `ConfirmCode` | Opens on a 403 `confirm`, takes six digits, then repeats the request that was refused |
| `ProblemNote` | `message` in bold, `reasons` as a list. Used for every failed action, next to what failed, not as a toast |
| `Empty` | One line on what belongs here and the button that adds it |
| `Dropzone` | Drag, paste and browse |

Toasts are only for success that is otherwise invisible ("Copied"). Never for errors.

## 6. Screens

### Sign in, `/sign-in`
Email, password and code on one form. One failure message, whatever was wrong. If `must_change_password`, go to a "Choose a new password" step first (12 characters or more). Offer "Use a recovery code".

### Home, `/`
While an installation is new, **First steps** come first: `GET /first-steps`, in order, the next one marked, ticked from real data, each a link to the exact place. It can be put away, and Help brings it back.
What needs me today, in this order; hide a block that is empty: Reopened profiles, Reviews waiting for me, My tasks, Possibles (oldest first), Due for deletion within 14 days, Recent events, Recently updated profiles.

### Actors, `/actors`, and Groups, `/groups`
One screen, two kinds. Table by default, cards as an option, both remembered.

- Columns for actors: name with aliases under it, roles, groups, status, attribution, completeness, last seen, owner. For groups: name, status, members, brand ties, completeness, last seen, owner.
- Filters above the table as removable chips. All filter state is in the URL. Saved views sit beside the title.
- Actions: New, Export CSV (what is filtered). Selecting two rows offers Compare.

### New actor or group (dialog)
Name, then "Why is this a subject?" (required, at least 10 characters, with the help text "One line. Nobody is profiled without a reason."), classification, aliases, and a box to paste identifiers. Call `/profiles/similar` while the name is typed and list matches inline. A 409 `duplicate` shows `similar` with "Open" on each and "Create anyway".
A post or a list is read as it is pasted. "Keep this text as evidence" is ticked unless a single handle was typed. What was recognised can be unticked: a post also names other people. A single word is asked about, a sentence is left out, and "Leave all out" settles the rest. Why it was refused stays in view above the button.

### Profile, `/actors/:id` and `/groups/:id`
The heart of the product.

```
┌───────────────────────────────────────────────────────────────────────────────────┐
│ ▓▓▓▓  bit_forge                    TLP:AMBER  Active      Owner Dana  [Add ▾]     │
│ ▓▓▓▓  forge.b1 · b1tforge · +3                            [Submit]  [Report ▾] ⋯  │
│ ▓▓▓▓  Initial access broker · RU, EN      Attribution ●○○ Low     Last seen 6 days │
├───────────────────────────────────────────────────────────────────────────────────┤
│ Overview  Timeline  Evidence 12  Accounts 5  Groups 2  Writing  Behaviour  ...    │
├──────────────────────────────────────────────────────────────┬────────────────────┤
│                                                              │ POSSIBLES 7    [+] │
│                        tab content                           │ drop, paste a link │
│                                                              │ ▫ dump_0412.zip    │
│                                                              │ ▫ photo_desk.jpg   │
├──────────────────────────────────────────────────────────────┴────────────────────┤
│ TO COMPLETE  71%   Grade 4 claims · Accounts not reviewed · Typing signature  ▴    │
└───────────────────────────────────────────────────────────────────────────────────┘
```

- **Possibles tray**, 300 px, on every tab. Accepts files, pasted text and URLs anywhere on it. Each card: kind, title, excerpt, age, days until deletion once under 14, and three actions: **Link**, **Seal**, **Rule out**. Link and Seal ask "Is this about this actor?" (confidence) and "Why?" (one line). Rule out asks why. Collapses to a tab under 1100 px.
- **To complete bar**, pinned to the bottom: gates with `ok: false`. Each one jumps to its `tab`. Expands to the full list. Where `or_reason` applies, offer "Not assessed, because...". When all pass it reads "Ready to submit".
- The header stays visible, shrunk to one line, on scroll.
- A claim that is still to be graded is graded on the overview, and a tie on its own line too.
- If `lowered_from` is set on any claim, or the profile is `REOPENED`, say so in a banner under the header with the reason.

| Tab | Content |
|---|---|
| **Overview** | Summary (edit in place). Key judgements first, then the other claims by section. Each claim: label, value, confidence, stance when set, and flags for "Nothing supports this yet", "Contradicted", "Stale", "Could be raised". Add a claim by typing a label and value and pressing Enter: no grade is asked for. Side column: identifiers, groups, tasks, notes |
| **Timeline** | One line of time, newest first, grouped by month. Filter by entry kind. Day-only entries show no clock time |
| **Evidence** | All items with filters by state and kind. Dump matches sit under their dump. Pinned first |
| **Accounts** | Identifiers grouped strong, weak, and belonging to others, which say whose they are. `shared_with` is shown as "Also on bit_lathe" with Compare. "Mark accounts as reviewed". Paste identifiers, Label a set, Copy all and the two exports above the list, with a filter for the labels. See below |
| **Money** | Payments, newest first: amount, time in UTC, who is at each end, the transaction, and what it rests on. One that nothing accepted supports is dashed and reads "Does not count yet" |
| **Groups** | For an actor: memberships with role and dates, then other ties, hostile ones apart. For a group: roster by role with dates, brand history, rivals. Network chart above. Import button. Suggested ties are dashed with Accept and Remove |
| **Writing** | Typing signature. See below |
| **Behaviour** | Indicators by dimension, each with an Observed or Inferred label, its excerpts as dated quotes, and "Evidence against" given equal weight. The add form will not submit under three excerpts and a counter-evidence line. State once: "Observations, not a diagnosis" |
| **Ideology** | Motivations with rank, and belief claims split into **Stated**, with the quote, and **Inferred** |
| **Attribution** | Hypotheses as columns, evidence as rows, each cell consistent, inconsistent or not applicable (blank is "not judged"). Sort columns by fewest inconsistent. Under it, identity claims |
| **Reports** | Versions with review state, reports with superseded ones struck through and the reason, submit and review actions |
| **History** | The profile's ledger rows |

`behaviour: null`, `ideology: null` or `identity_locked: true` means this reader is not cleared. Show a locked panel saying so and who to ask. Never show an empty section instead: that would read as "nothing found".

**Writing tab.** Show how much text there is against the minimum. Habits as a plain list with real examples, activity hours as a 24-bar strip in UTC, and comparisons as a **band in words, never a percentage**. Beside every result print the calibration in a sentence: "When two different people were compared, this band came up 3 times in 200." If `calibration` is null or `synthetic`, say "Not measured on real accounts yet". `INSUFFICIENT_TEXT` is a normal answer, not an error.

**Network chart.** Force layout in SVG. Solid lines asserted, dashed suggested, hostile ties marked with a cross-stroke as well as colour. An arrow is money, with the sum beside it, and a wallet two profiles hold is a dashed line. Lines between the same two lie side by side. Hollow nodes have no profile. Click selects and shows the tie's label, dates and confidence; double-click opens the profile. Give the same content as a table for keyboard and screen reader users. Clusters are a faint outline labelled "Suggested cluster" with the explanation. Fit to view past 60 nodes and show labels on hover only.

**Whose is it?** is asked wherever an identifier is added: their own, an exchange's, a mixer's, a payment service's, another person's or somebody else's, with a name where it is known. What the
words around a pasted value say is filled in and can be changed. One that is not their own is never called strong or weak: it reads "Belongs to Example Exchange, an exchange".

**Record payment** starts with one box to paste into. What is read fills the fields, and each end says at once who holds it. An address nobody holds can be given a holder there. The pasted text
can be kept as evidence and judged in the same step. A transaction that is on record already is pointed out before anything is saved.

### Item drawer, `?item=:id`
State and actions at the top; the question "Is this about this actor?" with its answer; content; "Used by" claims; identifiers found, each with "Add to profile"; details (source, hashes, size, lock date); custody log.

- **Image:** the safe copy, zoomable. Metadata table. Text read from the image. GPS shown as text with copy, never as a link or map.
- **Chat:** messages, filter by speaker, jump by date. Speakers panel: say who each is, or mark "Not a subject". Offer "Start a group map from this".
- **Dump:** file listing with matched counts, "4,210,334 rows read, 12 kept", matches as cards, the list of what was searched for and what was too short to search for, and "Search again".
- **Link:** the address **defanged** (`hxxps://example[.]com`) as text with a copy button. Never clickable.
- **Sealed:** a clear "Sealed, locked until 9 Dec 2027". Seal is the one action to slow down for: say that nobody, administrators included, can undo it or shorten the lock.

### Import review, `/imports/:id`
The dialog guesses the source from the text and shows an example of each. On an actor's page a list takes a group name, which is matched or made without another question. Lines nobody was read from stand on top, each with a name and a role to fill in, or to be left out. The text itself can be linked here, so that its ties can be graded at once.
Parties on top, ties below. For each party: **New profile**, **Match** (with the suggested profile and why), **Name only** (stays as a name on the group), **Ignore**. Default to Match when a strong identifier matches, otherwise to Name only, never to New. Bulk actions on selected rows. Apply is disabled until everything is decided, and then says what it will do: "Create 3 profiles, match 5, add 14 ties".

### Compare, `/compare?a=&b=`
Two columns with what they share in the middle: identifiers, aliases, sources, groups, typing signature. Actions: Merge (asks which one stays, and why) and Run typing comparison. Say that a merge can be undone.

### Events, `/events`
Things that happened, across all profiles: attacks, leaks, disputes, arrests, takedowns, rebrands. List and timeline views, filters by kind, date and participant. The drawer or page `/events/:id` shows participants with their part, evidence, confidence. A participant may be a plain name with no profile.

### Evidence, `/evidence`
Two tabs. **To judge**: possibles across profiles, oldest first, quick to work through by keyboard (J/K to move, X tick, L link, S seal, R rule out). What is ticked is linked or ruled out with one confidence and one reason. Sealing is always one at a time. **All**: searchable list. A filter for "Due for deletion" with a reviewed, bulk delete that lists what will go.

### Reports, `/reports`
Every report I may open, and a "To review" tab. The review page `/versions/:id` shows the frozen version, not the live profile: claims, gates, overrides with reasons, then Approve or Return with a note. `review.why` explains when the button is not available.
**Not covered by approval** lists the graded claims only their author has looked at, those that name somebody first, each with "Mark as reviewed" or why this reader cannot. Requirements that were signed past are listed once, under Overrides.

**Submit dialog:** choose Actor profile or Attribution report; whether to include the identity section (with the warning that a named person needs an independent reviewer); then the gates. Failing gates marked `can_override` take a written reason, which is printed in the report. What was not assessed can share one reason; a requirement that is not met never does. "Ask for a second reviewer" is offered where the rules do not ask for one, and remembered in this browser.
**Report dialog:** which reports, several at once, those that cannot be made with the reason; whether to include behaviour and ideology and why (off by default), and the classification it will carry.

### Users, `/users` (admin)
Table; add and edit in a drawer. After create or reset, show `NewCredentials` once: password, QR code, recovery codes, with copy and print, and "This will not be shown again".

### Activity, `/activity`
The ledger, newest first, with filters. A "Check integrity" button that shows the verdict in words, and any problems as a list.

### Settings, `/settings`
**My account** (password, recovery codes, sessions, theme), then for admins **Policy** (the current file as text, with an editor and each problem listed on failure), **Declarations** (what must be stated before files are accepted, and by whom), **Health**, **Calibration**.
What is not declared yet is a field and a button. What is declared shows its words, and Change says whose it replaces.

### Help, `/help`
The work in six steps, the product's words, and every keyboard shortcut. Explanations live here and in the first steps, never on a working screen. A new shortcut is added to this page in the same change.

## 7. States every screen needs

| State | Rule |
|---|---|
| Loading | Keep the frame. Skeleton rows shaped like the content after 200 ms, nothing before that. Never a full-page spinner |
| Refreshing | Keep the old content visible |
| Empty | Say what goes here and how to add it. A filter with no results says so and offers to clear it |
| Failed | `ProblemNote` in place, with Try again. Keep whatever the person typed |
| Not allowed | A 404 covers both "gone" and "not yours": say exactly that. Hide controls the role can never use; disable and explain those it could use after a step |
| Saving | Disable the control and keep its width. Do not show a change as done until the server says so: the server may refuse it |
| Processing | An item shows "Reading..." and updates itself |

## 8. Wording

Plain, short, sentence case. Buttons say what happens ("Seal", "Submit for review") and keep that name in the result. Labels come from `Meta.labels`. Server messages are shown word for word. No exclamation marks. "Actor" for an individual, "group" for a group, "possible" as a noun, "sealed" never "WORM".

## 9. Awkward data to design for

- Names in Cyrillic, mixed scripts, 200 characters, or all symbols. **Text from an actor is hostile:** never render it as HTML, never auto-link it. Show control and direction-changing characters as a visible mark.
- A handle such as `<img src=x onerror=alert(1)>` or `=HYPERLINK("...")` must appear as plain text.
- A profile with nothing on it. A profile with 400 items, 90 claims and 200 ties. A group with 300 members.
- A claim whose support is partly above the reader's clearance: "and 2 items you cannot open".
- A merged profile: a page that points to the surviving one. A deleted possible: title and hash remain, content is gone.
- An item that failed its hash check: a red banner, and exports are off for that profile.
- `files_accepted: false`: the dropzone explains that an administrator must complete the declarations, and links there for an admin.
- A viewer account: every edit control is absent, and the tray is read only.

## 10. Size, keyboard, access

| Width | Change |
|---|---|
| 1440 and up | Design target |
| 1100 to 1439 | Overview side column moves under the claims |
| 768 to 1099 | Menu collapses to icons, tray becomes a drawer tab |
| under 768 | Menu behind a button, tables become cards, tabs scroll sideways. Reading and triage must work; the attribution matrix may scroll |

WCAG 2.2 AA. Everything works by keyboard, focus is always visible (2 px `--accent`, 2 px offset), targets are at least 24 px. Order: skip link, top bar, menu, page. Changes the server makes (a grade that dropped, an item that finished reading) are announced in a polite live region. Never rely on colour alone. `--quick` for hover and focus, `--move` for drawers; nothing else moves.

## 11. Taking evidence in

One dialog, reached from everywhere: the button, the Possibles tray, a drop or paste anywhere on a profile, Home, the Evidence page, the New menu and a claim. One row for each
thing, with its kind guessed and open to change. Link gives one box that takes many addresses, one on each line. A row that fails stays with its reason and never stops the others. Without an open profile it asks whose it is first.
A file dropped on a claim asks the two questions every piece of evidence has to answer, and is attached when they are answered. The confidence is never preset.

## 12. Branding

The second tab of every actor and group: logos, avatars, banners, thread designs, advertisements and sites, in their true proportions. A picture that looks like one on another
profile says so, dashed and marked Suggested.

## 13. Custom report

A page of its own beside the standard reports. What a standard report holds is ticked, everything else is not. Pictures, chats (whole, a stretch, or some speakers), texts and dump
matches become appendices in the order chosen. "Court bundle" and "SOC handover" are starting points: they tick parts, and the first attaches everything the claims rest on. Neither ticks a restricted section. An outline shows what will be printed, and what will be printed as left out.
