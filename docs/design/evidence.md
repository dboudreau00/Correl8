# Evidence that is kept, provably, and handed over with its history

Closes #2 (keys), #3 (retention), #4 (custody and the case file). Migration `0022_evidence_kept.sql`.

## What it does, and for whom

- **Keys (administrators).** The server, the worker and every write check `CORREL8_KEK` against a check value kept in the database before a file
  is taken in. A wrong key stops the start with a sentence, and sign-in answers 503 with the reason, not 401. `rotate-keys` goes on past a key it
  cannot open and lists what stayed behind. Setup, Settings and Health show the check value of a key, never the key.
- **Retention (analysts, police investigators).** What a report, a version, a claim, an event or an explanation rests on cannot be deleted by anybody.
  Deleting anything else puts it in a trash for 30 days, out of sight, and it can be restored. The clock on a dump's original warns first and spares what is rested on.
  A reader that died is noticed at once. A lost file can be put back from a copy with the recorded hashes.
- **Custody (exhibits officers, disclosure).** One exhibit's record shows every report and pack it went into and who downloaded them, with no end cut off, and
  downloads as PDF and CSV with row hashes. A profile carries a case reference, legal basis and officer in the case, an item its exhibit reference, and all of
  them are printed and searchable. Events and dates of material can carry a time of day and a UTC offset.

## What it stores

`key_check (kek_id, check_value)`: the first 8 hex characters of HMAC-SHA256(key, "correl8/key-check/v1"). Append only. It says nothing useful about a
256 bit key and lets an offline copy be labelled. On `item`: `exhibit_ref`, `occurred_offset` (minutes, null when no time of day is known),
`retention_warned_at`, `trashed_at`, `trashed_by`, `trash_reason`, `purge_after`, `trash_warned_at`. On `profile`: `case_reference`, `legal_basis`,
`officer_in_case`. On `event`: `starts_time`, `ends_time`, `utc_offset`. The name a file arrived under goes into its `ITEM_ADDED` ledger row, escaped,
so it is part of the chain and cannot be edited. Nothing new leaves the database: the custody record and the disclosure schedule are exports like the others,
recorded in the ledger and known again if uploaded.

## Decisions

- **"Rests on".** An item is held while any of these exists: a report or a version that is not rejected names it (`report_holds`, `version_holds`), a claim
  that is not withdrawn lists it, an event, an explanation or a behaviour indicator uses it, an identifier on the profile was read from it, a group map read
  from it is under review, it is the profile's picture, or something taken from it, such as a match in a dump, is evidence here. The last holds a person and not the clock: the
  original of a dump still goes when its time is up, which a written rule decides and nobody chooses. The refusal names what holds it, as far as the reader may see. A report is permanent, so an exhibit
  it cites is kept for good: there is no override, for administrators either. Sealed evidence was never deletable and stays so.
- **The trash is a rule in the database.** `item` has row level security: a row with `trashed_at` set and not yet purged is invisible to the application's
  role unless the transaction says `SET LOCAL correl8.trash = 'on'`, which only the trash functions in `items.py` do. So lists, search, counts, completeness,
  pickers, exports, reports and look-alike matching leave it out without each query having to remember, including queries other people write later.
  The owner of the tables (migrations, key rotation, a dump of the database) still sees every row.
- **Restore puts back exactly what was there.** Only material that nothing rests on can be trashed, so trashing lowers no claim and restoring raises none.
- **Who may do what.** Trash and restore: whoever may write on the profile (as deletion was), with a reason, no fresh code, because it can be undone. The
  trash list: whoever could open the item. Purge now: a fresh code, a reason, and `items.may_purge_now(user)`, the one place that decides it.
  Repair of a file, check of every file: administrators, with a fresh code.
- **The clock.** The original of an unsealed dump still goes when its time is up, as the project map has it, but never what is rested on, and never unless
  the owner and the administrators were warned at least 7 days before (`retention_warned_at`, cleared when the date changes). A trashed item is purged by the
  daily job 30 days later (`retention.trash_days`, optional in a policy file) after an alert to its owner and to whoever deleted it the day before.
- **Empty files** are accepted only when the sender says so (`allow_empty`), because a 0 byte upload is far more often a failed transfer than an exhibit.
- **Repair** writes the same bytes back under the same key in the unlocked bucket, after checking SHA-256 and BLAKE3 against the record. No row of `blob`
  changes. A damaged copy in the locked bucket is not repaired here: it cannot be deleted there, and putting it back belongs to restore from backup.
- **Custody rows of a report the reader may not open are absent,** and every custody record says who made it, so a partial record cannot pass for a whole one.
- **A dead reader is known by a lock.** A worker holds a session advisory lock on its job for as long as it lives. A job marked as running whose lock is
  free lost its worker: the next worker takes it at once, and the page that waits says that nothing reads it.

## What could go wrong, and how it is refused

| Risk | Refusal |
|---|---|
| A wrong key takes files in that never open | Check value compared before serve, worker and every `store.put`. A key the database does not know is proven on a stored key first |
| The check value leaks the key | 32 bits of an HMAC under a fixed label. Never the key, never logged |
| Rotation half done is read as done | It lists what did not open, exits 1 and says to keep the old key |
| Deleting evidence a report cites | `items.held` in the one function that decides what may go, also for the clock and for purge now |
| The trash as a way to hide evidence from a colleague | Only unheld possibles and ruled-out items can go there. `ITEM_TRASHED` in the ledger and the profile history, a trash list for everybody who could open it |
| A trashed item leaking through a list or a count | Row level security, and a test that walks the lists, search, counts and exports |
| A worker restart purging without warning | The warning step runs before the deleting step and the deletion needs a warning at least 7 days (trash: 20 hours) old |
| Repair used to swap a file | Both recorded hashes must match, administrators only, `ITEM_FILE_RESTORED` with the hash |
| A custody record naming a closed report | Rows are filtered by the reader's clearance and sections, as the report list is |
| Case reference or officer's name above a reader's clearance | They are fields of the profile and follow its label and visibility |

## Known limits

- A key the database has not met is proven on the oldest file key and the oldest sign-in secret stored under its name. An install whose very
  first file was taken in under a wrong key has to be put right by hand.
- A role that dumps the database and is neither the owner nor `BYPASSRLS` does not see what is in the trash, and `pg_dump` refuses to run as it.
- A profile merged or split while one of its items is in the trash leaves that item where it was. It is still purged on its date.
- The custody of an exhibit names a report as "Included in" only for an evidence pack, which carries the file. Every other report is "Cited in".
- While no worker runs, an item whose reader died says so to whoever looks at it. It is read again only when a worker is back.

## Not done

Signing of packs and their check outside Correl8 (package `audit`). Backup and restore, and repair of a locked copy (package `backup`). An override to delete
what a report cites. A second person for deletion. Time zones by name: an offset is what a log line or a block explorer gives, and it does not change with
daylight saving rules after the fact.
