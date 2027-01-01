# Backend handoff

Where the build stands, and what the next session needs to finish phases 0 to 4. The UI is a separate job: `web/HANDOFF.md`.

Read `docs/PROJECT-MAP.md` for the product, then `web/contract/types.ts` and `web/contract/ENDPOINTS.md`, which the API must match exactly because the UI is being built against them.

## State

**Checked:** all five migrations apply to an empty Postgres 16. The Python modules listed below pass `ruff`, and the ones that do not need a server import cleanly. The default policy file validates.

**Not checked:** nothing else has been run. There are no tests yet. Treat every module below as a first draft: encryption, storage, the ledger, sign-in, the parsers and the confidence engine have never been executed end to end.

| Written | File |
|---|---|
| Schema and the seven database rules | `src/correl8/migrations/0001` to `0005` |
| Settings, pool, JSON, errors | `config.py`, `db.py`, `jsonutil.py`, `errors.py` |
| Migration runner and the least-privilege role | `migrate.py` |
| Chunked file encryption, key wrapping | `crypto.py` |
| Buckets, hashing, sealing, ledger anchors | `store.py` |
| Hash-chained ledger and its verifier | `ledger.py` |
| Passwords, TOTP, recovery codes, sessions, accounts | `security.py`, `accounts.py` |
| Policy file, loading and validation | `policy/` |
| Who may open what | `access.py` |
| Alerts | `alerts.py` |
| Claims, ceilings, automatic lowering, reopening | `claims.py` |
| Confined reader and its five tasks | `sandbox/` (`image`, `text`, `chat`, `dump`, `roster`) |
| Identifier types, normal forms, extraction | `identifiers.py`, and `src/noctornal_ontology` (vendored, do not edit) |

**Not started:** `profiles.py`, `items.py`, `events.py`, `search.py`, `gates.py`, `versions.py`, `reports.py`, `exports.py`, `stix.py`, `groups.py`, `imports.py`, `style.py`, `behaviour.py`, `attribution.py`, `capture.py`, `jobs.py`, `api/`, `cli.py`, report templates, tests, Dockerfile, compose file, CI, demo data, README.

## Running it

Linux, or Windows with WSL2 or Docker. The sandbox uses Linux process limits and will not run on Windows itself.

- Python 3.12 or later: `python3.12 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"`
- Postgres 16. No extensions beyond the bundled `pgcrypto` and `pg_trgm`.
- An S3 server **with object lock**. Use a real MinIO: a mock does not prove the lock. The Docker Hub image could not be pulled when this was written, so use the build NocTORnal's compose file pins, `ghcr.io/dboudreau00/minio:RELEASE.2025-04-22T22-12-26Z`.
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

Optional: `CORREL8_KEK_ID`, `CORREL8_KEK_RETIRED`, `CORREL8_S3_SECURE`, `CORREL8_BUCKET_PREFIX`, `CORREL8_MAX_UPLOAD_MB`, `CORREL8_SANDBOX` (`process` or `spool`), `CORREL8_SPOOL_DIR`, `CORREL8_INLINE_WORKER`, `CORREL8_CAPTURE_PROXY`, `CORREL8_TRUSTED_PROXIES`.

## Next steps, in order

**First, test what exists.** Locking and the ledger are the foundation, and nothing above has run.

**Phase 0**
1. `cli.py`: `setup`, `migrate`, `create-user`, `serve`, `worker`, `parser`, `ledger verify`, `ledger anchor`, `policy load`, `demo`.
2. `jobs.py`: the `job` table with `FOR UPDATE SKIP LOCKED`; an in-process thread when `CORREL8_INLINE_WORKER` is on. Anchor the ledger daily.
3. `api/`: app factory, session cookie and CSRF, `ApiError` for every failure, security headers, sign-in, users, settings, ledger.
4. Done when: a file is uploaded and sealed; a delete **with the storage administrator's credentials** on that exact version is refused; editing a ledger row as a superuser with triggers off is caught by `ledger verify`; so are deleting the last rows and rebuilding the whole chain.

**Phase 1.** `profiles.py` (cards, page, duplicates, merge with undo, split), `items.py` (intake, state changes, sealing, retention, purge), `events.py`, `search.py`, `capture.py`. Done when a profile can be created, filled and found by any identifier through the API.

**Phase 2.** `gates.py`, `versions.py`, `reports.py` (WeasyPrint, PDF/A, no network fetches), `exports.py`, `stix.py`. Done when an incomplete profile is refused with reasons, a complete one gives a sealed PDF and a CSV, and ruling out a source lowers the claim, reopens the profile and marks the report superseded.

**Phase 3.** `groups.py`, `imports.py`, dump and chat processing. Done when a Telegram export becomes a reviewed group map and a test dump leaves only matching rows.

**Phase 4.** `style.py`, `behaviour.py`, `attribution.py`. Done when the typing signature declines on short text and reports a false-match rate measured on accounts whose owner is known.

## Decisions already made

Things the code or the contract assumes that the project map does not spell out.

- **Events need a migration.** `event(id, title, kind, starts_on, ends_on, precision, summary, location, classification, confidence, reliability, credibility, rationale, created_by, created_at, updated_at, removed_at)`, `event_participant(event_id, profile_id null, name, part)` and `event_item(event_id, item_id)`. A graded event needs a reason and one accepted item, as a claim does. Add it as `0006`. The migration files have not been deployed anywhere, so 0001 to 0005 may still be edited; once a real deployment exists, they may not.
- **Every item has a stored file.** Pasted text is saved as UTF-8 bytes; a link is saved as a JSON record of the address, time and note. So everything can be hashed and sealed the same way.
- **Uploads wait for two declarations:** `PROHIBITED_CONTENT_POLICY` and `RESPONSIBLE_PERSON`. Until both exist, file uploads answer 451. Text and links are accepted.
- **Sealing a dump** needs an explicit flag, because it locks other people's data.
- **A sealed item can still be ruled out.** The locked copy stays; the item stops supporting anything.
- **Dump matches become one item per file inside the dump,** holding that file's matching rows, not one item per row. Secrets are masked inside the sandbox, so the real values never reach the database.
- **Origin groups:** the same SHA-256, or text with a simhash distance of 3 or less, joins an existing group. An analyst can correct it.
- **Lowering is immediate, raising is only suggested.** `claims.recheck` must run after any change to an item's state, seal, or origin group, inside the same transaction. The database checks the result at commit.
- **Editing a completed profile** returns it to `WORKING` and leaves its reports alone. Only losing support under a claim in a finished version sets `REOPENED` and supersedes reports.
- **Naming a person.** A version contains identity claims only when `include_identity` is set. Then `names_person` is true, the review gate applies to an actor report too, and a self-review cannot approve it.
- **Self-review** opens 24 hours after submission (`review.self_review_after_hours`) and prints "Not independently reviewed" on the report.
- **A reviewer must be cleared for everything in the version** or they cannot approve it.
- **STIX and OpenCTI.** An actor's ID in OpenCTI comes from its lower-cased name and type alone, so two different people named "admin" merge. Export a distinguishing name such as `admin (forum-a)`, refuse a stop-listed handle on its own (`identifiers.COMMON_HANDLES`), and always set `x_opencti_type`: without it, an individual is stored as a group. Confidence maps to 15, 50 and 85. RED and AMBER+STRICT are never exported.
- **CSV cells** starting with `=`, `+`, `-`, `@`, tab or carriage return are neutralised.
- **Typing signature:** character n-grams, function words, punctuation, casing and layout slips, scored against a background of unrelated writers with random feature subsets (the "impostors" method). Compare like languages only. Bands come from a calibration run. Made-up test writers prove the code and not the method, so mark that calibration `synthetic`.
- **Sign-in and wrong codes** must commit their failure count, so raise the refusal after the transaction ends, not inside it. `accounts.count_bad_code` needs its own transaction.
- **Text shown from actors is hostile everywhere,** the PDF templates included. Keep autoescaping on.

## Out of scope for now

The OpenCTI and NocTORnal connectors, passkeys, and any language model. Do not remove `external_ref` or `item.origin`: they keep the integrations cheap to add later.
