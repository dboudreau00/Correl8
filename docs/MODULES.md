# Who owns what, and what each module offers the others

The backend's seams. A signature here is a promise to the other modules: change it only together with them.

## How a request works

`api/core.py` gives every route `ctx: Signed` (or `Fresh` where the contract has the confirm sign): `ctx.conn`, one transaction that
commits before the answer is sent, and `ctx.user`. A route parses, calls a service function, and returns `ok(...)` or `done()`.
The service authorises (`access.open_profile(conn, user, id, write=True)`), changes, writes the ledger row, and raises `Refused` (`errors.py`) with words a
person can act on. Request bodies extend `core.Body`. Lists take `page: Paged` and return `{"rows": [...], "total": n}`.
`Refused` may carry extra fields for the error body in an attribute `more` (a dict), as `similar` on a `duplicate`.

Work that opens a file runs as a job (`jobs.py`): `jobs.enqueue(conn, kind, payload)` and `@jobs.handler(kind)`.

Shared shapes are in `views.py`, the words for codes in `vocab.py`.

## Services

| Module | Offers |
|---|---|
| `profiles.py` | `cards(conn, user, ids) -> list[ProfileCard]` in the order given, unreadable ones left out. `page(conn, user, id) -> ProfilePage`. `create(conn, user, **fields) -> dict` with `id`; its `text` is kept as a possible, and the identifiers in it rest on it. `add_alias(conn, user, profile_id, value, note="")`. `add_account(conn, user, profile_id, *, type, value, platform="", control="OBSERVED", first_seen=None, last_seen=None, note="", item_id=None) -> dict` (Account; idempotent for one the profile already holds, and raises the shared-identifier alert). `similar(conn, user, name, kind=None, identifiers=()) -> list[ProfileCard]` |
| `workspace.py` | notes, tasks, saved views, `home(conn, user) -> Home` |
| `first_steps.py` | `read(conn, user) -> FirstSteps`, `hide(conn, user, hidden)`. To add a line, put a function `(conn, user) -> Step or None` in `SETUP` or `CASE` where it belongs in the order, or name a health check in `HEALTH` |
| `items.py` | `add_file(conn, user, profile_id, received, *, kind, media_type, filename, **fields) -> dict` (item row), `add_text(conn, user, profile_id, *, title, body, **fields) -> dict`, `ready_text(conn, user, body)` (the slow part of `add_text`, for a caller that writes to the ledger before it), `add_generated(conn, user, profile_id, *, title, body, origin, derived) -> dict` (an ANALYSIS item, LINKED), `cards(conn, user, where, params, page) -> Page`, `open_item(conn, user, id, write=False) -> dict`, `detail(conn, user, id) -> ItemDetail`, `verify(conn, actor, item) -> bool` (re-hashes the stored file; on a mismatch marks it, tells the owner and admins), `edit(conn, user, id, fields)` (a new `kind` takes away what the last reading made and queues another), `move(conn, user, id, profile_id, reason) -> {item, lowered, identifiers_removed}`, `processing(conn, user, id)` (not recorded) |
| `events.py` | `cards(conn, user, *, profile_id=None, q=None, limit=5) -> list[EventCard]`, `for_profile(conn, user, profile_id)` for the timeline, CRUD, `recheck(conn, actor, item_ids)` which clears the grade of an event that lost its support |
| `groups.py` | `for_profile(conn, user, profile_id) -> list[Relationship]`, `brief(conn, user, ids) -> {id: {"groups": [...], "member_count": n}}` for ProfileCard, `add`, `change`, `remove`, `network(conn, user, id, depth) -> Network` |
| `ownership.py` | Whose an identifier is. `belongs(held_by, holder) -> str` in words, `marked(conn, user, pairs) -> {(type, norm): [...]}` for readable profiles that say one is somebody else's, `hint(text, value)` for what the words around it say. `views.holders` gives only those who hold one as their own |
| `payments.py` | `for_profile(conn, user, profile_id) -> list[Payment]`, `read(conn, user, profile_id, text) -> PaymentDraft`, `add`, `change`, `remove`, `links(conn, user, ids)` for the network, `frozen` and `moved` for versions, `unsupported`, `let_go` and `follow` when evidence goes |
| `forums.py` | Accounts on forums. `for_profile(conn, user, profile_id) -> list[ForumAccount]`, `add`, `see`, `take_back`, `link`, `unlink`, `remark`, `find(conn, user, words)` for the search, `frozen`, `moved` and `low` for versions and reports, `unsupported`, `let_go` and `follow` when evidence goes |
| `links.py` | Whether a saved page is still there. `say` for what a person saw, `ask` to have the address asked once, `of` to read |
| `paste.py` | `accounts(conn, user, profile_id, text=, accounts=, ...)`: many identifiers at once, resting on the text they came from |
| `partners.py` | Connections to other firms. `allowed(conn) -> bool` and `need_allowed(conn)`, the switch for the whole firm. `Channel.seal` and `.open` for one call, `ask(url, line, what, said)` to make one, `opened(conn, token, what, sealed)` to take one. `guarded(conn)`: from there on the database refuses any change to a profile. Everything that serves a partner runs inside it |
| `shared_entries.py` | What one firm can tell another. `of_profile(conn, user, p) -> list` of ours, `read(raw, most)` for one that arrived, `why_not(entry, partner_id, most)` in words. A new section or kind stays here until it is added to `SECTIONS` or `KINDS` |
| `sharing.py` | Threads. `for_profile`, `thread`, `listing`, `waiting` to read; `start`, `offer`, `say`, `preview`, `release`, `withdraw` for our side; `place`, `take`, `deny`, `keep` for theirs; `outbox`, `absorb`, `sync` for the calls |
| `indicators.py` | `techniques(list) -> list` checked ATT&CK ids, `table` for the indicators CSV, `defanged(type, value)` |
| `checksums.py` | Whether a wallet address adds up. Used by `identifiers.make` |
| `imports.py` | `start`, `read`, `decide`, `settle_line`, `apply`, `discard` |
| `gates.py` | `evaluate(conn, profile_id, purpose, *, user=None, include_identity=False) -> list[Gate]`, `rehash(conn, ids)` and `rehashed(conn, user, rows)` (hash first, record last), `completeness(conn, ids) -> {id: int}` (cheap: no re-hashing, one query per gate at most, for lists of 200) |
| `versions.py` | `outdated(...)`: the one test of whether a frozen version may still be approved or made into an output. It compares all that the version says with what the profile says now. `with_reviews(conn, content)`: the content as a report prints it, with the reviews its claims were given since. `waiting_for(conn, user) -> list[Version]`, `for_profile(conn, user, id) -> list[Version]`, `submit`, `detail`, `review` |
| `reports.py` | `is_ours(conn, sha256)`, `is_ours_text(conn, text)`: whether Correl8 made it, so that it never comes back as evidence. `for_profile(conn, user, id) -> list[ReportRow]`, `listing`, `make`, `make_working`, `download` |
| `custom_report.py` | `options`, `make`, `templates`, `save_template`, `remove_template`. Built from a version and from what `versions.offer_of` holds beside it, whose hash is in the version's content. It is not in the content, so it never raises the version's label or changes a standard report. Speakers are numbered by the server, so the builder and the PDF agree |
| `exports.py`, `stix.py` | CSV with neutralised cells (`exports.csv_response(name, header, rows)`), evidence pack, STIX 2.1 bundle |
| `style.py` | `report(conn, user, id) -> StyleReport`, `comparison_between(conn, user, a, b) -> StyleComparison or None`, `calibrations(conn) -> list[Calibration]`, `calibrate` |
| `behaviour.py` | `indicators(conn, user, id) -> list[Indicator]`, `motivations(conn, user, id) -> list[Motivation]`, `assess`, `assessments(conn, id)` |
| `attribution.py` | `hypotheses(conn, user, id) -> list[Hypothesis]` and changes to them |
| `search.py` | `everything(conn, user, q) -> SearchHits`, `identifiers(conn, user, text) -> list[IdentifierHit]` |
| `capture.py`, `upkeep.py` | link capture, the daily job, `health(conn) -> list` for Settings |
| `backup.py`, `backup_set.py`, `restore.py` | `backup.run(folder=None, *, reread=False) -> dict`, `backup.verify(folder=None) -> Checked`, `backup.serve()` (the service), `backup.watch(up_for)` for the worker, `backup.health_last(conn)` and `health_check(conn)`. `restore.restore(folder, *, keep_storage=False) -> dict`, into an empty installation only. Every table is in a backup without being named anywhere, if the application's role may read it, and so is every file a `blob` row names. Anything kept **only** in storage has to be added to `backup._catalogue` and `restore._anchors`. [Why it is so](design/backup.md) |
| `claims.py` | `supersede(conn, actor, *, claim_ids, item_ids, event_ids, profile_id, why)` marks every report whose version holds any of these. `other_ids` are payments and identifiers. `lock_reach(...)` takes the locks that needs, before the first ledger row |
| `alerts.py` | `shared_identifier(conn, profile_id, type_, norm, label, classification, *, item_id=None, imported=False)`; alerts are worded again at each reading, for that reader, and `shared_words` and `branding_words` give `{message, other, item_id}` |
| `access.py` | `VISIBLE`, `ACCOUNT_SEEN`: the SQL conditions for a profile and for an identifier. `need_master(user)`, `need_auditor(user)` |
| `accounts.py` | `User.master`: the master administrator, a flag that only the owner of the tables sets (`set_master`, for the command line). `update` and `reset` hold the rule that only a master or the command line demotes, lowers, switches off or resets an administrator |
| `ledger.py` | `record(...)` as before. `begin(**stamp)` and `origin()`: every row of a request carries its address and session, every row of a command its operator. `MATTERS`: the actions after which the head is anchored at once; add a new action that changes who may do what, or destroys or sends out something. `protect()`, `unprotected(conn)`, `Verdict.unanchored` |
| `audit.py` | `refused(...)` (called by `api/core.py` for every refusal), `after(conn, user, request)` (the row for a read that wrote none: add a GET route that shows case material to `_READS`), `first_in` and `count_in` (limits), `whole(conn, rows)` (the master's unredacted rows, for the log only), `dressed(...)` (what `views.ledger_rows` adds for everybody else), `where(...)` and `VIEWS` (filters), `watch()` (alerts drawn from new rows, whoever wrote them), `take_over`, `seal(conn)` |
| `signing.py` | `current(conn) -> Key` (made on first use), `envelope(conn, manifest) -> (Key, {"manifest.sig": ..., "signing-key.pub": ...})`, `every(conn)`, `rewrap(conn)` |
| `handover.py` | `export(conn, actor, where, params, filters) -> dict` with the path of a ZIP of ledger rows that checks itself offline, `listing(conn)` |

## Locks

Profiles by id, then items, then claims, then the ledger last. Nothing slow (storage, hashing, parsing) after the first ledger row of a transaction. Read a row again after waiting for its profile's lock. Whatever changes something outside the database calls `outside.changed` first.

## Rules that are easy to miss

- `account.strong` means "points at this actor". It is false for everything that belongs to somebody else, whatever its type, and the database holds that. Ask for it wherever two profiles are linked or an
  actor is told apart, and for `held_by = 'ACTOR'` wherever weak identifiers count as well.
- After any change to an item's state, seal or origin group, in the same transaction: `claims.recheck(conn, actor, claim_ids, why)` and
  `events.recheck(conn, actor, [item_id])`. Taking support away also ends a claim's second review.
- Every read, change or export of evidence writes a ledger row in the same transaction. Opening a profile page or an item is a read.
- A thing above the reader's clearance, or in a section they may not open, is absent and, where the contract has a field for it, counted. Never say what it is.
  404 covers "gone" and "not yours" alike.
- Restricted sections (`BEHAVIOUR`, `IDEOLOGY`, `IDENTITY`) are checked with `user.sections` wherever a claim, excerpt, report or export could carry them.
- Files are opened only in `correl8.sandbox`.
- A refused request, and a GET that shows case material without writing a row, are recorded by `api/core.py` through `audit.py`. A route needs to
  do nothing for the first. For the second, name it in `audit._READS`.
- A manifest that leaves Correl8 is signed: put the hash of every file into it, then add what `signing.envelope` returns.

## Migrations

Numbered files, each applied once. Since 0.1.0 no migration is ever edited: `migrate` keeps a hash of each and stops at one that changed.
