# Correl8: project map

What the product is and the rules it keeps. This is the design it was built from, written on 2026-12-31 against NocTORnal 0.9.8 (commit `d34faa2`), `pycti`
7.261229.0 and `stix2` 3.0.2. Phases 0 to 4 are built, and [STATUS.md](STATUS.md) says what was checked. The integrations in sections 12 and 13 are not,
and neither are passkeys, `pgvector` and the JSON export.
In this document the product is called the Profiler.

Statements marked **[verified]** were checked in source code or package contents for this document. Statements marked **[confirm]** still need checking before you build on them. Every threshold is a proposed default, not a published standard.

---

## 1. What this is

A separate web portal that works like a CRM for threat actors. Each actor has a profile page that reads like a social media page. You search a database of profiles, open one, and work on it in a loose, tidy workspace. Rigour arrives when you mark a profile complete, seal evidence or produce a report, not while you are still thinking.

### How it differs from NocTORnal

| | NocTORnal | Profiler |
|---|---|---|
| Unit of work | A case | An individual actor |
| Main view | Sociogram and case panes | Profile page and profile database |
| Entry rule | Nothing exists without a graded source, enforced by a database trigger **[verified]** | Anything can be dropped in as a *possible*, ungraded |
| Same actor in three cases | Three separate nodes, because `core.node` has one `case_id` **[verified]** | One profile, linked to all three |
| Output | Markdown report **[verified]** | PDF, CSV, STIX, evidence pack |
| Strictness | At every write | At the gates |

### What NocTORnal already does, so the Profiler should not rebuild it

Case management, the sociogram and network metrics, ACH scoring, collection from forums and Telegram, malware handling, entity merge, and the case-level custody ledger. The Profiler links to these.

### What is new

NocTORnal today has no stylometry, no psychological or ideological profiling, no STIX or OpenCTI export, no PDF export and no profile completion gates **[verified by search of its source and docs]**. Its docs list stylometry and STIX export as deliberately unscheduled. Those are the core of this project.

---

## 2. The idea everything follows from: loose in, strict out

Every piece of material and every statement has a state. The state decides what it may be used for.

### Material (images, links, chats, dumps, files)

| State | Meaning | Stored in | Counts toward confidence | Can appear in a final report |
|---|---|---|---|---|
| **POSSIBLE** | "Might be them." Dropped in, hashed, ungraded | Encrypted bucket, deletable, on a retention clock | No | No (only as a count) |
| **LINKED** | An analyst says it concerns this actor, and why | Same | Yes, capped at MODERATE | Yes, marked unsealed |
| **SEALED** | Locked evidence | WORM bucket, object lock | Yes, no cap from this rule | Yes |
| **RULED OUT** | Checked, not them | Kept as a record of the check | As counter-evidence | In the "considered and rejected" annex |

**Why possibles are not WORM locked on arrival.** A compliance lock cannot be shortened by anyone, including you. Locking an unread dump commits you to holding uninvolved people's data, or worse, until the lock expires. So the file is hashed the moment it lands and that hash goes into the append-only custody ledger. When it is sealed, the sealed copy must match the intake hash. You keep provable integrity from the first second without locking junk. A **Seal now** button covers fragile evidence.

### Statements (claims)

Anything the profile says about the actor is a claim: "speaks Russian", "member of X", "motivated by money", "is the same operator as Y".

- Typing a value creates an **ungraded** claim straight away. No form.
- Grading adds: confidence (LOW / MODERATE / HIGH), source reliability (A to F), information credibility (1 to 6), basis, a one-line reason, and links to supporting and contradicting material.
- These are the same scales NocTORnal uses **[verified]**, so claims move between the two without translation.

Two different questions get two different confidence values, and the interface must never blend them:

1. **Is this item about this actor?** (on the material)
2. **Is this statement true?** (on the claim)

---

## 3. The profile page

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ ▓▓▓▓▓▓  bit_forge                     TLP:AMBER   ACTIVE   Owner: analyst    │
│ ▓avatar▓ aka forge.b1 · b1tforge · +3        Completeness ███████░░░ 71%     │
│ ▓▓▓▓▓▓  Initial access broker · RU/EN        Attribution: LOW  (why?)        │
│          First seen 2023-04 · Last seen 6d   [Drop evidence] [Report ▾]      │
├──────────────────────────────────────────────────────────────────────────────┤
│ Overview  Timeline  Evidence  Accounts  Groups  Writing  Behaviour           │
│ Ideology  Attribution  Reports  History                                      │
├───────────────────┬────────────────────────────────┬─────────────────────────┤
│ ABOUT             │ TIMELINE                       │ POSSIBLES (7)           │
│ Languages  ●●○    │ 12 Dec  Sale thread captured   │ ▫ dump_0412.zip   new   │
│ Active hrs ●○○    │ 09 Dec  New Tox key seen       │ ▫ photo_desk.jpg        │
│ Motive     ●●○    │ 02 Dec  Joined "Crew A" ●●○    │ ▫ forum link      3d    │
│                   │ 28 Nov  Note by analyst        │ [Link] [Seal] [Rule out]│
│ ACCOUNTS          │                                │                         │
│ Tox  4F9A…  ✔     │                                │ GROUPS                  │
│ PGP  9C1E…  ✔     │                                │ Crew A  affiliate ●●○   │
│ TG   @bit…  ○     │                                │ ASSOCIATES              │
│                   │                                │ bit_lathe · vouched     │
├───────────────────┴────────────────────────────────┴─────────────────────────┤
│ TO COMPLETE: grade 4 claims · second reviewer · typing signature not run     │
└──────────────────────────────────────────────────────────────────────────────┘
  ●○○ low   ●●○ moderate   ●●● high   ✔ strong identifier   ○ weak identifier
```

- **Possibles** is always on the right, on every tab, and accepts drag, paste and URL.
- **To complete** is always at the bottom and lists exactly what blocks a report. Each entry is a link to the fix.
- Clicking any confidence dot shows the reason, the supporting items and what is capping it.

### The profile database

Results are cards or a table. Search covers handles, aliases, identifiers, notes, claim text and evidence text. Filters: group, role, language, platform, status, owner, confidence at or above, completeness, last activity, tag, motivation. Filter sets can be saved as views and shared.

Three searches matter most:

| Search | What it does |
|---|---|
| **Paste anything** | Paste a contact block, wallet or handle list. The Profiler normalises each identifier and shows which profiles already have it. |
| **Shared identifiers** | Every other profile sharing a strong identifier with this one. |
| **Duplicate check on create** | Warns before you make a second profile for the same actor. |

---

## 4. System map

```
                        ┌──────────────────────────────┐
                        │  Portal (React + TypeScript)  │
                        └──────────────┬───────────────┘
                                       │ HTTPS, session cookie + CSRF
┌──────────────────────────────────────┴──────────────────────────────────────┐
│ Profiler API (FastAPI)                                                       │
│  CRM core        Evidence         Analysis             Output                │
│  profiles        capture          claims+confidence    gates+triggers        │
│  search          possibles        typing signature     report builder        │
│  workspace       seal/WORM        behaviour, ideology  exports               │
│                  selectors        groups, attribution                        │
└───┬──────────────┬───────────────────┬──────────────────────┬───────────────┘
    │              │                   │ job queue            │
┌───┴─────┐  ┌─────┴────────┐  ┌───────┴──────────┐  ┌────────┴─────────┐
│Postgres │  │S3 store      │  │Parser worker     │  │Connector worker  │
│16       │  │ possibles    │  │ no network       │  │ allowlisted only │
│+pgvector│  │ sealed (WORM)│  │ no secrets       │  │                  │
│+pg_trgm │  │ reports(WORM)│  │ archives, OCR,   │  └───┬──────────┬───┘
└─────────┘  └──────────────┘  │ chat logs, EXIF  │      │          │
                               └──────────────────┘  NocTORnal   OpenCTI
```

**Its own database, never NocTORnal's.** The two talk over HTTP. Reading NocTORnal's Postgres directly would bypass its row-level security and access gate.

**Stack.** Python 3.12, FastAPI, Postgres 16 with pgvector, S3 with object lock, and React with TypeScript and Vite. The backend matches NocTORnal, so its patterns carry over. NocTORnal's console has no bundler and is written as plain modules, which suits its panes; a portal built around reusable cards, trays and filters gains more from a component framework.

**One package worth sharing:** `noctornal-ontology`. It holds the identifier normalisers and has a single dependency, `idna` **[verified]**. Using it means a Tox ID or wallet reduces to the same value in both systems, which is what makes matching work.

---

## 5. Modules

24 modules. Size is relative: S, M or L. Phase refers to section 11.

### Foundation

| # | Module | What it does | Size | Phase |
|---|---|---|---|---|
| M01 | **Access** | Accounts, password plus TOTP or passkey, roles (viewer, analyst, reviewer, admin), per-profile access, restricted sections for psychology, ideology and real-world identity | M | 0 |
| M02 | **Audit and custody** | Append-only, hash-chained ledger. Records views and exports as well as edits. Includes a verify command | M | 0 |
| M03 | **Blob store and WORM** | Three buckets: possibles, sealed, reports. SHA-256 and BLAKE3 at intake, per-object encryption key, read-back check after write | M | 0 |
| M04 | **Policy** | Versioned file holding the confidence caps, gates and retention clocks. Every report records the policy version it was built under | S | 0 |

### CRM core

| # | Module | What it does | Size | Phase |
|---|---|---|---|---|
| M05 | **Profile registry** | Create, status, owner, tags, aliases, duplicate check, reversible merge and split | M | 1 |
| M06 | **Profile page** | The page in section 3, for individuals and for groups | L | 1 |
| M07 | **Search and views** | Full text, fuzzy handle match, filters, saved views, paste-anything lookup | M | 1 |
| M08 | **Workspace** | Possibles tray, notes, tasks, pins, side-by-side compare of two profiles | M | 1 |

### Evidence

| # | Module | What it does | Size | Phase |
|---|---|---|---|---|
| M09 | **Capture** | Images (metadata extraction, OCR, perceptual hash), links (saved with screenshot, address and time), files, pasted text | M | 1 |
| M10 | **Dump handler** | Opens archives in the isolated worker and keeps only rows that match this actor's identifiers (section 6) | L | 3 |
| M11 | **Chat and forum parser** | Telegram JSON export, XMPP and Tox logs, forum threads, CSV, pasted chat. Separates speakers and strips quotes and signatures | L | 3 |
| M12 | **Identifier extraction** | Finds and normalises handles, wallets, keys, addresses. Marks each strong or weak | S | 1 |

### Analysis

| # | Module | What it does | Size | Phase |
|---|---|---|---|---|
| M13 | **Claims and confidence** | Grades, support and contradiction links, the cap rules in section 7 | L | 2 |
| M14 | **Typing signature** | Writing-style extraction and comparison (section 8) | L | 4 |
| M15 | **Behaviour profile** | Structured psychological indicators (section 9) | M | 4 |
| M16 | **Ideology and motivation** | Stated versus inferred, using the STIX motivation list | S | 4 |
| M17 | **Groups and relationships** | Group profiles, membership over time, group-map import and parsing (section 10) | L | 3 |
| M18 | **Attribution workbench** | Competing hypotheses, account-to-account and account-to-person links | M | 4 |

### Output

| # | Module | What it does | Size | Phase |
|---|---|---|---|---|
| M19 | **Gates and triggers** | Mandatory fields, completion, automatic reopening (section 7) | M | 2 |
| M20 | **Report builder** | Builds from a frozen snapshot of the profile. Seals the finished file | M | 2 |
| M21 | **Exports** | CSV, PDF, JSON, STIX 2.1, evidence pack with manifest | M | 2 |

### Integrations and operations

| # | Module | What it does | Size | Phase |
|---|---|---|---|---|
| M22 | **NocTORnal connector** | Parked, section 12 | L | 6 |
| M23 | **OpenCTI connector** | Parked, section 13 | M | 5 |
| M24 | **Operations** | Jobs, backup and restore, retention purge, health page, demo data | M | 0 onward |

---

## 6. Dumps and artefacts

The tidy version of "throw a dump at a profile":

1. **Drop.** The file is hashed, logged and stored encrypted as a POSSIBLE. Nothing opens it in the API process or in the browser.
2. **Scan.** The isolated worker lists the contents, under limits on size, depth and expansion ratio.
3. **Extract for this actor only.** The worker searches for the profile's known identifiers and returns matching rows with a little context. Non-matching rows are counted, not kept.
4. **Review.** Matches show up as individual possibles, grouped under the dump. Link, seal or rule out each one.
5. **Close.** Keep the original, or delete it and keep the hash, file listing, extraction log and matches. The default is delete after 90 days.

Step 3 keeps the workspace usable and stops the portal turning into a searchable store of uninvolved victims' data. It also means profiles stay small.

**Stealer logs and credential dumps.** NocTORnal keeps these out of its evidence store by design decision 19 and gives them their own ingest path **[verified]**. Here they go through the same five steps, with the original deleted after extraction unless someone gives a reason to keep it. Once the integration is built, the whole dump can be forwarded to NocTORnal instead. Passwords and session tokens are masked in the portal and never exported.

**Bulk storage is out of scope.** The Profiler is not a data warehouse. If you want terabytes of searchable dumps, that is a separate system the Profiler queries by identifier.

---

## 7. Confidence, triggers and gates

### Confidence caps

The analyst chooses the grade. The engine works out the highest grade the support allows and explains why. It does not calculate a score, because a made-up number looks more certain than it is.

| Rule | Highest grade allowed |
|---|---|
| No linked material | Stays ungraded |
| Only the actor's own statement about themselves | LOW |
| One independent source | MODERATE |
| All support is unsealed | MODERATE |
| An unresolved contradiction | MODERATE, flagged |
| Typing signature is the only support | LOW |
| Behavioural or ideological inference | MODERATE, always |
| Machine suggestion not yet reviewed | Ungraded |
| Two or more independent sources, at least one sealed, contradictions dealt with | HIGH |
| Real-world identity at HIGH | Also needs a strong identifier or legal process, two or more hypotheses tested, and a second reviewer |

**Independent** means different origins. The same leak reposted on nine sites is one source. The engine groups items by matching hash and near-duplicate text, and the analyst can correct the grouping.

**No circular support.** A Profiler report, or anything pushed out and pulled back from OpenCTI, can never support a claim. Each exported object carries its origin so this can be enforced.

**A section's confidence is its weakest mandatory claim**, not an average. Averages hide the weak link.

### Triggers

| When | Then |
|---|---|
| New material holds a strong identifier found on another profile | Alert both owners, offer compare |
| A claim could now support a higher grade | Suggest a regrade. Never raise it automatically |
| Support is removed, ruled out or retracted | Claim drops to its new cap immediately, owner alerted |
| That claim was in a completed profile | Profile **reopens**. Existing reports are marked superseded, not deleted |
| Contradicting material is linked | Cap applied, contradiction added to "To complete" |
| Real-world identity reaches MODERATE | Second reviewer requested |
| A claim is not reviewed for 180 days | Marked stale. Grade unchanged |
| A file no longer matches its hash | Exports of that profile stop, admin alerted |
| A possible reaches its retention date | Listed for deletion. A person confirms |

### Completion states

`DRAFT → WORKING → IN REVIEW → COMPLETE → (REOPENED → WORKING)`

Completing a profile freezes a numbered version. Reports are always built from a version, never from the live page.

### Mandatory fields by output

● required, ○ optional, "or reason" means *not assessed* plus a reason also passes.

| Requirement | Working export | Actor profile | Attribution report | OpenCTI push |
|---|---|---|---|---|
| Why this person is a subject | ● | ● | ● | ● |
| Classification and owner | ● | ● | ● | ● |
| Primary handle and at least one identifier | ● | ● | ● | ● |
| Every included claim graded | ○ | ● | ● | ● |
| At least one sealed exhibit | ○ | ● | ● | ○ |
| Accounts and aliases reviewed | ○ | ● | ● | ● |
| Groups | ○ | ● or reason | ● or reason | ○ |
| Typing signature | ○ | ● or reason | ● or reason | ○ |
| Behaviour profile | ○ | ● or reason | ○ | Not sent |
| Ideology and motivation | ○ | ● or reason | ○ | Motivation only |
| Two or more hypotheses, with the rejected ones | ○ | ○ | ● | ○ |
| Contradictions resolved or stated | ○ | ● | ● | ● |
| Cited exhibits re-hashed at build time | ○ | ● | ● | ○ |
| Second reviewer | ○ | ○ | ● | ○ |
| Watermark | "WORKING, NOT ASSESSED" | None | None | n/a |

**"Not assessed, because…" must pass the gate.** If a psychology section is compulsory with no way out, people will invent one to get their PDF. The reason is printed in the report, except for a
restricted section that the report leaves out.

Some gates can be overridden with a name and a reason, which the report prints. Four cannot: subject basis, classification, hash verification, and the second reviewer on a real-world identity.

---

## 8. Typing signature

### What can and cannot be extracted

| Signal | Available from captured text? |
|---|---|
| Writing style: word habits, punctuation, spacing, capitals, recurring typos, emoji, slang, character patterns | Yes |
| Keyboard-layout traces: Russian typed on an English layout, layout-specific slips | Yes |
| Message rhythm: length, burst sending, reply delay, active hours | Yes, if timestamps are kept |
| **Keystroke dynamics:** key hold and gap times | **No.** Chat and forum platforms do not transmit it. It would need code running on the actor's device, which this project does not do |

"Typing signature" here therefore means writing style plus message rhythm.

### Pipeline

1. Collect text the actor wrote, with quotes, signatures, code, templates and adverts removed.
2. Split by language. Compare like with like only.
3. Check quantity. Refuse below a floor and say so.
4. Extract features and store them as a versioned fingerprint tied to the exact inputs.
5. Compare against candidates **and** against a background set of unrelated writers, so "similar" means more similar than strangers are.
6. Report a band: *insufficient text, inconsistent, inconclusive, consistent, strongly consistent*. List the features that drove it, with examples.

### What the research supports

- Underground-forum work (Afroz et al., 2014) reports 77% to 84% attribution accuracy in its first scenario and says its forum-specific features and clean-up improved accuracy by 10 to 15%. [1]
- At 100,000 candidate authors, the right author came out first in just over 20% of cases. Letting the system decline to answer raised precision above 80% while halving recall. [2]

That is why the module must be able to decline, and why this evidence alone is capped at LOW. Known failure cases: short text, translated text, AI-written or AI-polished text, shared accounts, and deliberate imitation.

**Proposed floors, to be calibrated on your own data:** refuse under 1,000 words, mark provisional under 5,000. The cap stays at LOW until you have measured the false-match rate on accounts whose ownership you already know. That measurement goes in the report.

---

## 9. Behaviour, psychology and ideology

### Behaviour profile

Structured observations, not a diagnosis. There is no field for a clinical condition, and free text naming one is flagged at review.

| Dimension | Examples of what is recorded |
|---|---|
| Motivation | Money, status, revenge, belief, thrill |
| Risk and operational security | Reuses identifiers, changes accounts after exposure, discusses arrests |
| Conflict | Response to scam accusations, disputes and bans |
| Trust | Who they vouch for, use of escrow, willingness to deal directly |
| Status and ego | Boasting, credit seeking, reaction to criticism |
| Influence tactics | Urgency, flattery, threats, impersonation |
| Tempo | Planning horizon, consistency, active periods |

Each indicator needs at least three dated excerpts, a field for evidence against it, and a label of **observed** or **inferred**.

Text-based personality inference is weak on individuals. One meta-analysis of 23 estimates found correlations of roughly .26 to .30 with the Big Five traits [3]. Another, over 31 samples, found the strongest effects for self-reported traits at about .08 to .14, and .18 to .39 for observer ratings [4]. So this section guides questions and approach. It never counts toward attribution.

### Ideology and motivation

- **Stated** (they said it, with a quote) and **inferred** (you think so) are separate fields.
- Motivation uses the ten STIX values so it exports cleanly: accidental, coercion, dominance, ideology, notoriety, organizational-gain, personal-gain, personal-satisfaction, revenge, unpredictable **[verified]**.
- Performance and provocation are common in these communities, so "assessed as trolling" is an available answer.
- Religion, politics and health are sensitive data in many legal systems. The section is restricted by default and left out of exports unless someone includes it with a reason.

### Use of language models

Optional, off by default, and local-first. A model may find excerpts and draft summaries with quotes attached. It may not grade, diagnose or attribute. Quotes are checked against the source text before they are shown. Text from an actor is untrusted input and could contain instructions aimed at the model.

---

## 10. Groups and relationship mapping

**Group profiles** are pages too: aliases, brand history, roster by role, timeline, infrastructure, victims, rivals and a network chart.

**Membership is a relationship with dates and a role**, not a tag. The same person can be an affiliate of two crews in one year. Relationship names reuse NocTORnal's: member of, leads, affiliate of, splinter of, rebrand of, rival of, vouched for, guarantor for, escrow for, recruited, accused of scam and so on **[verified]**. Hostile ties are stored as well as friendly ones.

### Parsing group maps

| Input | What comes out |
|---|---|
| CSV or JSON roster | Members, roles, dates |
| Pasted staff list or announcement | Suggested members and roles |
| Telegram or forum export | Participants, reply network, admins |
| Contact block | Identifiers with their owner, keeping the escrow's or guarantor's separate from the seller's |
| STIX bundle | Actors, groups and relationships |
| NocTORnal case | Entities and ties, once the integration is built |

Everything parsed lands in an **import review** screen: new profile, match to an existing one, or ignore. Nothing is created silently.

**Guardrails.** Being in the same channel is not membership. Clusters found by algorithm are suggestions labelled as such, and are drawn dashed. A channel member list does not create a profile per person: unmatched handles stay as names on the group until someone promotes them.

---

## 11. Build order

**Seven phases: five to build the Profiler, two parked for integrations.** Each ends with something usable.

| Phase | Modules | Done when |
|---|---|---|
| **0. Foundation** | M01 to M04, M24 basics | A file can be uploaded, sealed, and shown to resist deletion by the admin account. Editing a ledger row is detected by the verify command |
| **1. Portal** | M05 to M09, M12 | You can create a profile, drop in possibles, search by any identifier and use it daily. **First useful release** |
| **2. Rigour and reports** | M13, M19, M20, M21 | An incomplete profile is refused with a list of reasons. A complete one produces a sealed PDF and CSV. Removing a source reopens it |
| **3. Parsing and groups** | M10, M11, M17 | A Telegram export becomes a reviewed group map. A test dump leaves only matching rows |
| **4. Analysis** | M14, M15, M16, M18 | Typing signature has a measured false-match rate on known accounts and declines when text is short. **The Profiler is complete here** |
| *5. OpenCTI (parked)* | M23 | Scoped when phase 4 is done |
| *6. NocTORnal (parked)* | M22 | Scoped when phase 4 is done |

Reports come before analysis because gates shape how every later module stores its results. Phases 0 to 4 need neither NocTORnal nor OpenCTI. Phase 2 already exports STIX 2.1 files, so a profile can be loaded into OpenCTI by hand before the connector exists.

### Four cheap choices that keep the integrations easy

Build these in from phase 0, so nothing has to be reworked later:

1. The same confidence, reliability, credibility and TLP scales as NocTORnal.
2. The same identifier normaliser, `noctornal-ontology`.
3. The `external_ref` table, empty until needed.
4. An origin marker on every item, so exported material can never come back as evidence.

---

## 12. NocTORnal integration (parked)

Not needed for phases 0 to 4. This records what was found so the scoping does not start from nothing. Re-check it against the NocTORnal version current at that time.

**Works today with no change:** pushing dumps in with an ingest key. Those keys are write-only by design, and requests default to a 32 MiB cap **[verified]**.

**Four gaps to close in NocTORnal, all found in its source:**

| # | Gap | Likely change |
|---|---|---|
| **N1** | Another application cannot read. Ingest keys are barred from it by a database constraint, and everything else needs a signed-in user | A connected-app credential, tied to one user and revocable, that is exchanged for a short session with no second factor. Every step-up check already refuses such a session, and row-level security already binds to sessions, so both keep working |
| **N2** | Collected text is cut to 400 characters in the document list | A full-text route, audited |
| **N3** | No route accepts a general proposal from outside | `POST /cases/{id}/proposals`, landing in triage |
| **N4** | No dependable change feed. A live socket sends hints for entities, ties, proposals and notifications, but keeps nothing for a client that was offline, and claims and exhibits do not announce | A numbered change log covering retracted claims, purged exhibits and label changes |

Two shortcuts to refuse when the time comes: collecting users' NocTORnal passwords and codes in the Profiler, and using a shared service account.

**Decided:** a profile may join information from several NocTORnal cases. It takes the strictest classification and all compartments among them, and nobody is told about a link to a case they cannot open.

---

## 13. OpenCTI integration (parked)

The two traps below also apply to the STIX files exported in phase 2, so they matter before the connector is built.

| Profiler | OpenCTI |
|---|---|
| Individual profile | Threat Actor (Individual) |
| Group profile | Threat Actor (Group) |
| Accounts, wallets, domains | Observables **[confirm the type for each identifier]** |
| Member of, works for | `employed-by` is documented for individual to group. **[confirm the others against your platform version]** |
| Finished report | Report, with the PDF attached |
| LOW / MODERATE / HIGH | 15 / 50 / 85, the STIX conversion **[verified in `stix2`]** |
| TLP label | Marking definition |
| Real identity, behaviour, possibles | Not sent |

### Two traps found in the client library

1. **Same name, same actor.** `pycti` builds an actor's ID from the lower-cased name and type only. Two different people called `admin` become one record, silently. This was reproduced. The connector must send a distinguishing name such as `admin (forum-a)` and refuse to push stop-listed handles on their own.
2. **Individuals become groups.** If the type is missing, `pycti` treats a threat actor as an individual only when `resource_level` is `individual`. Otherwise it is stored as a group. The connector must always set `x_opencti_type`.

### Rules

- Pin `pycti` to your platform's version. The current release is 7.261229.0, from 2026-12-29.
- OpenCTI limits each user to a maximum confidence. A connector account with none cannot write at all, and one below an entity's confidence cannot update that entity. Set it to at least 85 so HIGH grades survive.
- Push completed versions only, and show the exact objects before sending. Use draft mode for the first pushes.
- RED and AMBER+STRICT never leave. This matches NocTORnal's invariant 8.
- Anything pulled from OpenCTI arrives as a **possible**.

---

## 14. Reports and exports

| Format | Contents | Notes |
|---|---|---|
| **PDF** | Full actor profile, attribution report or one-page summary | WeasyPrint, with network fetching switched off. PDF/A is supported for archiving |
| **CSV** | Identifiers, claims, evidence register, timeline, relationships, or a profile list | Cells starting with `=`, `+`, `-` or `@` are neutralised, because actor-supplied handles can carry spreadsheet formulas |
| **JSON** | Whole profile version | For backup and migration |
| **STIX 2.1** | Same content as the OpenCTI push | |
| **Evidence pack** | ZIP of cited exhibits, custody log, manifest of hashes, verify script | Links and domains are defanged in readable text |

### Actor profile report, in order

1. Cover: classification, version, policy version, date
2. Key judgements, each with confidence and the reason for it
3. Identity: handles, accounts, identifiers
4. Activity timeline
5. Groups and associates, with chart
6. Capability and methods
7. Typing signature, with limits
8. Behaviour, motivation and ideology, if included
9. Attribution, including rejected hypotheses
10. What is not known: gaps, sections not assessed and why (for a restricted section only that it was not), overrides
11. Evidence register with hashes
12. How to read the confidence scale

Every finished report is written to the WORM reports bucket and its hash recorded. Every key judgement links to a claim, and the build fails if one does not.

---

## 15. Data model

Main tables. All carry `classification`, `created_by` and `created_at`.

| Table | Key fields |
|---|---|
| `profile` | kind (INDIVIDUAL, GROUP), display_name, status, subject_basis, owner_id, merged_into_id |
| `alias`, `account` | profile_id, platform, value as observed, normalised value, strong or weak, first and last seen |
| `item` | profile_id, kind, state, title, blob_id, source_url, captured_at, origin_group_id, retention_until, parent_item_id |
| `blob` | sha256, blake3, bucket, object_version, locked_until, wrapped_key |
| `claim` | profile_id, section, path, value, confidence, reliability, credibility, basis, rationale, observed_at, valid_from, valid_to, superseded_by |
| `claim_item` | claim_id, item_id, SUPPORTS or CONTRADICTS |
| `relationship` | source, target, type, role, sign, valid_from, valid_to, suggested, claim_id |
| `style_fingerprint`, `style_comparison` | input list, method version, word count, language, band, top features |
| `indicator` | dimension, observed or inferred, counter_evidence |
| `hypothesis`, `hypothesis_item` | statement, status, consistent / inconsistent / not applicable |
| `profile_version` | number, frozen content, content_hash, policy_version |
| `review`, `gate_override` | version, reviewer, decision, reason |
| `report` | version_id, type, blob_id, superseded_at |
| `external_ref` | system, case ID, object ID, last synced, origin |
| `ledger` | actor, action, object, detail, previous hash, hash |

### Rules the database enforces, not just the code

1. A POSSIBLE item cannot support a graded claim.
2. A graded claim needs a reason and at least one item.
3. Sealed items, versions and ledger rows cannot be updated or deleted.
4. A sealed copy's hash must equal its intake hash.
5. A profile cannot exist without a subject basis.
6. An item that originated from a Profiler export cannot support a claim.
7. The author of a version cannot be its reviewer. Self-review (section 19) is stored as a separate type and refused on any version that names a real person.

---

## 16. Security and legal

This store would name suspects and hold material taken from criminals. It is both a target and a liability.

**Security.** Uploads are never rendered from the main site. Images are re-encoded for display while the original stays untouched. Parsers run with no network and no secrets. Link capture goes through a separate exit so it does not expose you. Outbound traffic is allowlisted. Encryption keys live outside the database.

**A loose workspace needs a firm subject rule.** One line at creation says why this person is a subject. Associates who are not subjects can be named on a profile but do not get one. There is no face recognition and no search for private individuals.

**Legal items.** This is not legal advice. NocTORnal's register already covers three that apply here at least as strongly **[verified]**:

| Item | Why it applies here |
|---|---|
| L1, prohibited content | This portal accepts images and dumps, some of which could be illegal to possess. Keep the same block: no image or dump intake until a policy and a responsible person are declared |
| L2, third-party data | Dumps hold victims' data. Section 6 reduces what you keep, but a lawful basis is still needed |
| L4, intercepted messages | Chats need a recorded origin: were you a party, was it public, seized or leaked |

Two are new to this project and need counsel:

- **Profiling a named person,** including inferred psychology and beliefs.
- **Wrongly naming someone,** and who may receive a report that does so.

---

## 17. Testing

- One test per database rule in section 15, named after the rule, each trying to break it.
- **Gates:** for every mandatory field, a profile missing only that field must be refused.
- **WORM:** an actual delete attempt with admin credentials, on the real store you deploy on.
- **Parsers:** archive bombs, path traversal, malformed files, hostile file names.
- **Exports:** formula injection, scripts in handles, restricted sections absent from the raw file and not only from the page.
- **Access:** two users with different access open the same profile, and restricted sections stay hidden from one of them.
- **Typing signature:** false-match rate on known accounts, rerun whenever the method changes.
- **Demo data:** entirely fictional.

---

## 18. Risks

| Risk | Response |
|---|---|
| The loose workspace becomes a dumping ground | Retention clock on possibles, counts on the page, weekly review view |
| Two sources of truth with NocTORnal, once linked | One exhibit of record, change feed (N4) |
| Confident but wrong attribution | Caps, required alternatives, second reviewer, printed limits |
| Working alone makes a second reviewer impossible | Self-review rule in section 19 |
| Integration work stalls the project | Phases 0 to 4 depend on neither system |
| Psychology section read as fact | Observed or inferred label, MODERATE cap, off by default in exports |

---

## 19. Decisions

### Settled

| Question | Decision |
|---|---|
| May a profile join information across NocTORnal cases? | Yes |
| Change NocTORnal to support this? | Yes, after the Profiler is built. Scoped then |

### Defaults

These live in the policy file (M04), so changing one later is an edit and not a rebuild.

| Question | Default |
|---|---|
| Second reviewer when working alone | Self-review allowed after 24 hours, printed on the report as "not independently reviewed". Never for a named real person: that report stays a working export until someone else reviews it, for example through a temporary reviewer account |
| How long are possibles kept? | 90 days, extendable with a reason |
| How long are sealed items locked? | 365 days. It can be lengthened, never shortened |
| May a language model see this material? | No. Local only, if added later |

---

## Sources

NocTORnal facts come from its source at the commit named above. OpenCTI facts come from its documentation and the `pycti` package.

The research figures come from abstracts and summaries, not from the full papers. Read those before quoting a number in a report.

1. Afroz et al., *Doppelgänger Finder: Taking Stylometry to the Underground*, IEEE S&P 2014. <https://faculty.washington.edu/aylin/papers/oakland2014-underground.pdf>
2. Narayanan et al., *On the Feasibility of Internet-Scale Author Identification*, IEEE S&P 2012. <https://collaborate.princeton.edu/en/publications/on-the-feasibility-of-internet-scale-author-identification/>
3. Moreno et al., *Can personality traits be measured by analyzing written language?*, 2021. <https://docta.ucm.es/entities/publication/05bc4e43-218f-4b34-be54-0d6baae0b945/full>
4. *The kernel of truth in text-based personality assessment*, meta-analysis. <https://research.vu.nl/en/publications/the-kernel-of-truth-in-text-based-personality-assessment-a-meta-a/>
