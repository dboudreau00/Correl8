# Status

Where Correl8 stands, what was decided along the way, and what is left. The portal is described in `web/DESIGN.md`, and `docs/MODULES.md` says what each module offers the others.

Read `docs/PROJECT-MAP.md` for the product, then `web/contract/types.ts` and `web/contract/ENDPOINTS.md`, which the API matches exactly because the portal is built against them.

## State

**Phases 0 to 4 are written and work together.** The backend, the worker, the confined reader, the command line, the container stack and the portal run as one. `correl8 demo` makes a fictional case through every phase.

**Version 0.2.0** came out of a round in which four testers did the work of a threat intelligence analyst, a police investigator and a blockchain
investigator, and tried to lose evidence and to find holes in the audit log. Issues 1 to 11 hold what they found, and `docs/design/` holds one note for each
package built in answer: `backup`, `evidence`, `audit`, `money`, `ease`. Three verifiers then repeated every finding on the merged build.

**Version 0.3.0** added sharing between firms, off until a firm allows it (`docs/design/partners.md`). It was tried with three installations over HTTPS.

**Version 0.4.0** limits each connection to the actors and groups that were chosen for it, and closes what five security reviews and three reviews by first-time users found in sharing.
The reviewers' tests are `tests/test_review_*.py`.

**Version 0.5.0** added accounts on forums, kept as what was shown and when (`docs/design/forums.md`).

**Version 0.6.0** closes what a full review of 0.5.0 by six reviewers found, in every part of the program. Their tests are `tests/test_full_*.py`.

**Version 0.6.1** is a pass over the whole portal, described in `web/DESIGN.md`, with the faults in adding evidence that a further review found. What that
review found and 0.6.1 does not fix is in `docs/ROADMAP.md`, and is the work of 0.6.2.

**Checked:** the test suite, on a real Postgres 16 and a real MinIO with object lock; the "done when" of each phase; the compose stack, driven over HTTP by CI at every change; the portal, in
Chromium, on its mock and on the real server. Two rounds of review tried to break it, and what they found is closed, each with a test.

**Not checked, and worth knowing:**

- **The typing signature on real writing.** Its test writers are generated, so the tests prove the code and not the method. Until an administrator calibrates a language on accounts whose owner is known, every comparison answers "inconclusive".
- Link capture through a real outside proxy.
- A STIX import into a real OpenCTI.
- Migrations on a database that holds real cases. Databases of 0.1.0, 0.2.0 and 0.4.1, each filled by its own demonstration, were updated to 0.5.0 with the ledger intact.

## Running it

Linux, or Windows with WSL2 or Docker. The sandbox uses Linux process limits and will not run on Windows itself.

- Python 3.12 or later: `python3.12 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"`
- Postgres 16. No extensions beyond the bundled `pgcrypto` and `pg_trgm`.
- An S3 server **with object lock**. Use a real MinIO: a mock does not prove the lock. `dev/compose.yml` names the build that is used.
- System packages: Pango for PDFs (`libpango-1.0-0 libpangoft2-1.0-0`), `tesseract-ocr`, `tesseract-ocr-rus`.

Environment, which `correl8 setup` should write to `.env`:

```
CORREL8_OWNER_DATABASE_URL=postgresql://correl8:...@127.0.0.1:5432/correl8
CORREL8_DATABASE_URL=postgresql://correl8_app:...@127.0.0.1:5432/correl8   # its own role, created by migrate
CORREL8_S3_ENDPOINT=127.0.0.1:9000
CORREL8_S3_ACCESS_KEY=...
CORREL8_S3_SECRET_KEY=...
CORREL8_KEK=<base64 of 32 random bytes>     # losing it loses every file
CORREL8_BASE_URL=http://localhost:8080
```

Optional: `CORREL8_KEK_ID`, `CORREL8_KEK_RETIRED`, `CORREL8_S3_SECURE`, `CORREL8_BUCKET_PREFIX`, `CORREL8_MAX_UPLOAD_MB`, `CORREL8_SANDBOX` (`process` or `spool`), `CORREL8_ALLOW_WEAK_SANDBOX`, `CORREL8_SPOOL_DIR`, `CORREL8_INLINE_WORKER`, `CORREL8_CAPTURE_PROXY`, `CORREL8_TRUSTED_PROXIES`, `CORREL8_BACKUP_DIR`, `CORREL8_BACKUP_EVERY_HOURS`, `CORREL8_BACKUP_KEEP`.

## What is left

1. Calibrate the typing signature on real accounts, English and Russian apart, and write the measured rates down.
2. Try link capture behind the exit it will really use.
3. Copy the backup folder to a second place, and restore from that copy once (`./install.sh --restore`). CI does it at every change; your disk, your key and your people are not in CI.
4. The application uses the storage server's root credential. Give it one of its own that can write, read and lock, and nothing else.
5. MinIO's community builds are archived. Move to a maintained store with object lock, and run `tests/test_storage.py` against it.
6. Counsel on profiling a named person, and on who may receive a report that names one (`docs/PROJECT-MAP.md`, section 16).

## Decisions already made

- **Sharing with other firms** (migrations `0027`, `0028` and `0030`, `docs/design/partners.md`). Off until the master administrator allows it, and then a connection
  carries only the actors and groups that were chosen for it, up to a label. What a partner sends never changes a profile: every transaction that serves one runs with `correl8.partner` set, and
  triggers refuse. Firms connect in pairs, with no server in the middle. `/api/partner/v1/` is the one address without a session, and `capture.post` the one way out.

- **The master administrator** (migration `0023`, `docs/design/audit.md`). A flag on an administrator's account, set by `correl8 create-user --master`
  or `correl8 master --email ... [--remove]` with the owner's database password (with Docker: `docker compose run --rm migrate correl8 master ...`).
  The first administrator of an installation is one. The master reads the whole ledger, exports it, and gives a profile whose owner has left to
  somebody else. Only a master or the command line demotes, lowers, switches off or resets an administrator. `correl8 reset-user` is the way back in
  for a master who has lost everything.
- **Where a request came from** is in every ledger row's detail as `address` and `session`, search words as `q`. A refusal is a row
  `ACCESS_REFUSED` that keeps what was asked for in its detail, not as its object, so it is no part of an exhibit's custody.
- **Signed hand-over.** Evidence packs and `correl8 ledger export` carry `manifest.json`, `manifest.sig` and `signing-key.pub`; `verify.py` in each
  checks them with no library. The key is in `signing_key`, its private half under the key-encryption key, and `rotate-keys` moves it.

Things the code or the contract assumes that the project map does not spell out.

- **Events** (migration `0006`). `event(id, title, kind, starts_on, ends_on, precision, summary, location, classification, confidence, reliability, credibility, rationale, created_by, created_at, updated_at, removed_at)`, `event_participant(event_id, profile_id null, name, part)` and `event_item(event_id, item_id)`. A graded event needs a reason and one accepted item, as a claim does.
- **A new key needs a new name.** Set `CORREL8_KEK_ID` as well, keep the old one in `CORREL8_KEK_RETIRED`, and run `correl8 rotate-keys`.
- **A stricter policy lowers grades when it is loaded.** A milder one raises nothing.
- **Events obey the source and seal ceilings of claims.**
- **An identifier is readable only if the item it came from is.**
- **Files are not read at all when the reader cannot be confined,** unless `CORREL8_ALLOW_WEAK_SANDBOX=1` accepts it. The health page then says so.
- **A storage error is not tampering.** Only bytes that differ, or a file that is truly gone, mark an item as damaged.
- **Branding is evidence.** A logo, avatar, banner, thread design or advertisement is an ordinary picture with a branding kind, so custody, clearance and sealing apply to it. Look-alikes are found by a
  perceptual hash at a distance of 6 or less: re-encoded, resized and moderately recoloured copies, not crops or redrawn ones.
- **A version goes out of date** when anything it says changed for the worse since: a claim, a contradiction (answered or not), an explanation, the summary, an account's standing, a typing result. It can
  then no longer be approved or printed. Lost support and a changed explanation also supersede the reports already made and reopen the profile.
- **A custom report comes from a frozen version,** like every other. It prints that it is a selection and what was left out. People in a chat marked "not a subject" are printed as "Speaker 1".
- **The kind of a file can be corrected,** and a possible or linked item moved to another profile, where it has to be judged again. Sealed items can do neither.
- **A dump keeps its deletion date** whatever kind it is given afterwards, and the date is shown. Sealing anything that is, was or may be a dump asks for a confirmation.
- **One page is one source.** Material with the same address shares an origin, however often it was collected, until an analyst separates it.
- **Every item has a stored file.** Pasted text is saved as UTF-8 bytes; a link is saved as a JSON record of the address, time and note. So everything can be hashed and sealed the same way.
- **Uploads wait for two declarations:** `PROHIBITED_CONTENT_POLICY` and `RESPONSIBLE_PERSON`. Until both exist, file uploads answer 451. Text and links are accepted.
- **Sealing a dump** needs an explicit flag, because it locks other people's data.
- **A sealed item can still be ruled out.** The locked copy stays; the item stops supporting anything.
- **Dump matches become one item per file inside the dump,** holding that file's matching rows, not one item per row. Secrets are masked inside the sandbox, so the real values never reach the database.
- **Origin groups:** the same SHA-256, or text with a simhash distance of 3 or less, joins an existing group. An analyst can correct it.
- **The kind of an uploaded file can be put right until it is sealed** (migration `0018`, in `item_guard`): only together with a new reading, and never while a claim, an indicator, an event, a hypothesis, a named speaker, a judged match or an open import rests on the old one.
- **An item moved to another profile arrives as a possible,** with its matches and its origin group. What rested on it loses it. Sealed evidence does not move, nothing moves from a restricted profile to one that more people can open, and a copy there that the reader may not open is not mentioned.
- **Joining a name in a relationship to its profile clears the grade,** and keeps the claim and its evidence: the grade was given to a name.
- **Lowering is immediate, raising is only suggested.** `claims.recheck` must run after any change to an item's state, seal, or origin group, inside the same transaction. The database checks the result at commit.
- **Editing a completed profile** returns it to `WORKING` and leaves its reports alone. Only losing support under a claim in a finished version sets `REOPENED` and supersedes reports.
- **Naming a person.** A version contains identity claims only when `include_identity` is set. Then `names_person` is true, the review gate applies to an actor report too, and a self-review cannot approve it.
- **Self-review** opens 24 hours after submission (`review.self_review_after_hours`) and prints "Not independently reviewed" on the report.
- **A reviewer must be cleared for everything in the version** or they cannot approve it.
- **STIX and OpenCTI.** An actor's ID in OpenCTI comes from its lower-cased name and type alone, so two different people named "admin" merge. Export a distinguishing name such as `admin (forum-a)`, refuse a stop-listed handle on its own (`identifiers.COMMON_HANDLES`), and always set `x_opencti_type`: without it, an individual is stored as a group. Confidence maps to 15, 50 and 85. RED and AMBER+STRICT are never exported.
- **An identifier on a profile may be somebody else's** (migration `0025`): an exchange's, a mixer's, another person's. It is kept and labelled, and never strong, so it ties nobody to anybody.
- **The ends of a payment are identifiers, not profiles.** Who holds them is worked out for each reader, so a payment never gives a closed profile away, and is never hidden because of one.
- **A payment has no grade.** It counts while an accepted item supports it. Whose the wallets are is what gets doubted, and that is said on the profiles.
- **Addresses are checked** by the checksum of their format, in Bitcoin, Tron, Monero and mixed-case Ethereum too. Addresses in tests and demonstrations have to add up: `tests/wallets.py` makes them.
- **CSV cells** starting with `=`, `+`, `-`, `@`, tab or carriage return are neutralised.
- **Typing signature:** character n-grams, function words, punctuation, casing and layout slips, scored against a background of unrelated writers with random feature subsets (the "impostors" method). Compare like languages only. Bands come from a calibration run. Made-up test writers prove the code and not the method, so mark that calibration `synthetic`.
- **Sign-in and wrong codes** must commit their failure count, so raise the refusal after the transaction ends, not inside it. `accounts.count_bad_code` needs its own transaction.
- **Text shown from actors is hostile everywhere,** the PDF templates included. Keep autoescaping on.

## Out of scope for now

The OpenCTI and NocTORnal connectors, passkeys, and any language model. Do not remove `external_ref` or `item.origin`: they keep the integrations cheap to add later.
