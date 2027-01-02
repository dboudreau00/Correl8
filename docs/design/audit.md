# The audit log, the master administrator, and signed hand-over

Closes #5 (the log is complete), #6 (a master administrator) and #7 (an auditor can work with it and hand it over).
Findings A1 to A14 and ideas I1 to I8 of the audit field test, and E7 of the evidence field test.

## What it does, and for whom

One person answers for a Correl8 installation. That person, the **master administrator**, gets the whole ledger: every
row, with who, when, what, on what, from where, and the detail. They can search it, watch it through alerts, and hand it
to an auditor or a court as a file that is checked without Correl8. Ordinary administrators and reviewers keep the
redacted view they had.

## Decisions

1. **A master is a flag on an account (`app_user.is_master`), not a fifth role.** The first administrator made on a system
   without one is the master. `correl8 create-user --master` and `correl8 master --email ... [--remove]` are the only
   ways to change the flag. The database refuses the change from the application's own role (a trigger), so no route, no
   stolen session and no injected SQL in the running service can grant or remove it. Both commands need the owner's
   database password: with Docker they run in the `migrate` service. Once a master exists, the last active one can be
   neither removed nor switched off, by anybody.
2. **Changes to an administrator.** Only a master or the command line can demote, lower, switch off or reset an
   administrator. Nobody raises their own clearance or sections. Every change to an administrator, and every new one,
   alerts all active administrators. **Nobody hands out more than they hold:** an administrator who is not the master cannot give an
   account, or reset one that has, more clearance or sections than their own, because signing in as a second account would get round
   the rule. Every other new account and every reset alerts the administrators too, and a reset alerts the person it was done to.
3. **The master reads the whole log.** `GET /ledger` gives a master every row unredacted: actor (id, name, email), time,
   action, object with a label, profile name, address, session and detail, also for restricted profiles and profiles
   above their clearance. This is a deliberate exception to "what a reader may not open is absent", and it is for the log
   only: no other route opens anything more for a master. Every reading of the log and of the account list is itself a
   row (once per person and filter set in ten minutes), and every export always.
4. **Taking over a profile.** When the owner's account is off, a master can give the profile to themselves or to another
   active person who is cleared for it: fresh code, a reason, a row `OWNER_TAKEN`, and alerts to the old owner, the new
   one, everybody on the access list and the administrators.
5. **Deletion is not decided here.** The owner of the product decided that analysts keep the right to delete through a
   trash; package `evidence` builds it. This package gives it `user.master` and covers `ITEM_TRASHED`, `ITEM_RESTORED`
   and `ITEM_PURGED` in the deletions view and in the alerts.
6. **Completeness.**
   - A refused request (401 with a session cookie or on a closed route, 403, 404, 409) is a row `ACCESS_REFUSED`: method,
     route template, status, code, the object from the path, address, session. Never the body, the query or the words of
     the refusal. One row per person, route, object and answer per minute, at most 60 per person per minute and 30 per
     address per minute for strangers; past that one row says the rest is not listed, and the administrators are alerted.
   - Every row written during a request carries `address` and `session`. Rows from the command line carry `via`,
     `os_user` and `host`, and their actor is "command line".
   - The Activity view gives the actor's id and email beside the name. A new account cannot be called "system" or
     "command line", nor by the name of an active account.
   - Reads that left no row now leave one: the profile list and look-alike search, a profile's timeline, branding,
     history, access list and gates (as `PROFILE_OPENED`, under its ten-minute rule), the event and report lists, the
     account list, the ledger. They are written by the request's own transaction, before the answer is sent.
   - Search words are kept (`q`, at most 300 characters) and shown to a master only. What is pasted into the identifier
     lookup is still not kept: a paste can hold anything.
   - Account rows say `was` and `now`. Access changes say `added` and `removed`. A wrong sign-in for an unknown email
     carries a keyed mark of what was typed, so one typo can be told from a sweep.
7. **Protection.** The head of the chain is copied to locked storage after rows that matter (accounts, keys, policy,
   exports, sealing, deletion), when 500 rows are unprotected, or when the oldest unprotected row is 15 minutes old. The
   verdict, Health and the command line say how many rows are not yet protected and since when. An administrator can
   anchor at once. A cut or rewrite after the newest copy is not caught, and the product now says so in numbers.
8. **Hand-over.** `GET /ledger/export` (master, fresh code) and `correl8 ledger export` give a ZIP: `ledger.jsonl` (the
   exact hashed payload of every row with both hashes), `ledger.csv` for people, `anchors.json`, `manifest.json`,
   `manifest.sig`, `signing-key.pub`, `SHA256SUMS`, `README.txt` and `verify.py`. The script needs only Python 3: it
   recomputes the chain, checks each file against the signed manifest, and checks the Ed25519 signature with a small
   verify-only implementation that is tested against the `cryptography` package. A filtered export proves each row and
   says plainly that it cannot prove none is missing.
9. **The signing key** is an Ed25519 key of the installation, made on first use. The private half is sealed under the
   key-encryption key in `signing_key`; public halves are kept for good. Its making is a ledger row with the
   fingerprint. The fingerprint is shown in Settings, on Health and on the cover of every report; the ZIP's SHA-256 is
   shown beside every report and every ledger export with a copy button. The evidence pack is signed the same way.
10. **Sign-in lock.** A browser that has signed in to an account keeps a cookie that is not a credential. Wrong tries
    from a browser without it are counted apart from tries with it, so a stranger who knows an email locks out
    strangers, not the owner on a browser they have used. Another administrator can end a lock in the portal. Health
    says when every sign-in comes from the server's own gateway, which means Correl8 cannot see real addresses.

## What it stores (migration 0023)

- `app_user.is_master`, with the trigger that guards it.
- `signing_key`: id, public key, sealed private key, key-encryption key id, made and retired times.
- `ledger_export`: who exported which rows when, the filters, the ZIP's SHA-256 and size, the key fingerprint.
- `known_device`: a hash of each browser's cookie per account.
- `audit_mark`: small counters for "once per ten minutes" and the refusal limits. `audit_cursor`: how far the alert
  watcher has read.
- Two indexes on the ledger, by actor and by action.

No change to the ledger table or to what its hash covers: addresses, sessions and search words live in `detail`.

## Who may use it

| What | Who |
|---|---|
| Whole log, export, take-over | master, fresh code for the last two |
| Redacted log, integrity check | administrator, reviewer |
| Anchor now, unlock an account | administrator |
| Demote, lower, switch off or reset an administrator | master, or the command line |
| Grant or remove master | command line with the owner's database password |

## What could go wrong, and how it is refused

- **A stolen administrator session demotes the master or clears itself.** Refused in `accounts.update`; the flag is
  refused by the database; every try is an `ACCESS_REFUSED` row and the change alerts everybody.
- **The log is flooded through refusals or reads.** Limits per person and address, kept in `audit_mark`.
- **A secret reaches the log.** Refusal rows hold the route template and ids only. Search words are cut at 300
  characters and shown to the master alone. Pasted text is not kept.
- **The master's view leaks.** It is one route, it needs the flag, and each use is recorded. Ordinary auditors get no
  label, email, address or id of a thing they cannot open.
- **The private signing key leaks or is lost.** It is sealed under the key-encryption key, never leaves `signing.py`,
  and `rotate-keys` moves it. Where the key-encryption key it is sealed under is not at
  hand, nothing is signed and Health says so; only `correl8 new-signing-key` makes a new one, and that is recorded. Old public
  keys still verify old files. Somebody who can write to the database could add a key of their own, which is why its making is in the
  anchored ledger and the fingerprint is meant to be noted outside Correl8.
- **A pack or export is altered after it left.** The manifest is signed; `verify.py` fails on one changed byte.
- **Nobody is left who can manage a profile.** The master's take-over.
- **The cookie that marks a known browser is stolen.** It opens nothing. It gives its holder five tries of their own.

## Not done, and why

- No email, syslog or webhook for alerts. Each administrator alert writes one line with its kind, and nothing else, to
  the service log, which a site can forward.
- The export is not kept in storage: the record of it and its hash are.
- Look-alike names in other scripts are not refused. The email beside every name is the answer to those.
- The number of exports that counts as "many" is a constant, not a line of the policy file.
- Reading one's own tasks and alerts is not recorded: they are messages to that person, not case material.
