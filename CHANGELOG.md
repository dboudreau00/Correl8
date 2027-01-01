# Changelog

## 0.5.0, 1 January 2027

### Accounts on forums
- **What a forum showed, and when.** Record a user ID, name, address, status, join date, post count and PGP key as they were shown on one day, with the evidence. Whoever runs
  a forum can change all of it, so nothing is written over: a user ID that changed is two sightings, and both are found in search.
- **Why it is still the same account.** When an ID, name or key changed, say what shows that it is the same one. What the forum cannot forge, such as a signed message or control
  of a wallet, can carry a higher grade. What its staff could have made up carries a low one at most. The database holds that.
- **Weak points in words,** on the page and in the report: a change nobody explained, a key that changed because the account may have been sold, and staff who are on record for
  selling changes. Reports say what the forum showed, and never that the subject is that user.
- **Another profile with the same ID or name on the same forum** is shown as a possible. It raises no alert, ties nobody, and lifts no grade.
- **Is the page still there?** On every saved link, say whether it is still there, changed or gone. Your sealed copy stays. Where link capture is set up, Correl8 can ask the address
  once when you press the button. It never visits a forum by itself.
- Forum accounts are in the timeline, in search, in the CSV, in reports and STIX, and can be shared with other firms. [docs/design/forums.md](docs/design/forums.md) says why it is so.

### Fixed
- **The same user ID on two forums** was kept only once on a profile, and the second was dropped without a word. Two profiles with the same number on different forums were shown as
  sharing it. A user ID is now compared within its forum. What was recorded before gets its forum on the update. What was dropped has to be added again.
- Since 0.4.1, commands such as `correl8 ledger verify` ended with an error about a thread after they had done their work. They end quietly again.

### Upgrading from 0.4.x
Unpack the new version over the old folder (or `git pull`), then `./install.sh --update`. Migration 0029 is applied for you and your data stays. A firm on 0.4.x that you share with
sees a forum entry as one it could not read, until it updates.

## 0.4.1, 1 January 2027

Maintenance. Nothing changes in how Correl8 is used, and there is no new migration.

- The image runs on Python 3.15 and the portal is built with Node 26. Every change is now tested on Python 3.12, the oldest that is supported, and on the one in the image.
- The portal's files are given out from a list made at the start, so no path on the disk is ever made from what a browser asks for. An address with a zero byte in it is answered
  like any other unknown page.

Update as usual: unpack the new version over the old folder (or `git pull`), then `./install.sh --update`.

## 0.4.0, 1 January 2027

**If you connected firms with 0.3.0, update both sides and then renew each connection.** Five security reviews and three reviews by first-time users went into this version.
Each fault they found is fixed, and the security tests they wrote are in the test suite.

### Sharing with other firms: what a key may carry
- **A key carries only what it was made for.** When you connect a firm you choose the actors and groups that may be shared with it. A group can stand alone or with
  its members, also those who join later. Every profile has to be chosen expressly, and nothing chosen means that nothing leaves. The database holds it, and it is
  checked again when something is fetched. Change it in the console at any time. Each profile's history says when it was opened for a firm.
- A connection made with 0.3.0 carries nothing until an administrator has chosen.

### Sharing with other firms: security
- **Both firms compare fingerprints.** Before, only the firm that invited was asked to. Each side waits until somebody there has compared and confirmed.
- **What was pasted to connect opens nothing afterwards.** The two sides agree on a new key while joining, and each signs who it is talking to, so an invitation that was
  passed on or found later is of no use.
- A new signing key never replaces a compared one by itself, not even on a renewal. It is offered, and waits for a person.
- **Labels and limits hold until the moment of delivery.** An entry that was raised, withdrawn, restricted or taken off the choice after it was released no longer goes out. A name
  that a partner told you under TLP:AMBER does not leave in a title.
- **What began with one firm stays one source,** also after that firm changed its key, after you merged profiles, or when it comes back by way of somebody else. A partner can no
  longer claim that something began with a firm that did not say so.
- A slow or hostile partner can no longer hold the worker, and what one call may cost is limited before it is opened.
- After a restore from a backup, sharing is off until a master administrator allows it again. Statements that were lost with the older copy are sent again.

### Sharing with other firms: in use
- **What you decided and did not send stays on the list,** marked Not sent, until it is sent. Home and the profile's Sharing tab show how many wait.
- The preview marks what is new to the other firm and lists what it will no longer have from you.
- What would replace something of yours is never part of Add all. You choose it one by one, with Use theirs.
- Large shares are added a hundred entries at a time, so nobody else waits.
- What you closed stays closed until you open it again. Keep ours can be taken back. A share put to the wrong profile can be moved while nothing was added from it.
- What you added rests on a text that says who told you, and that text cannot be deleted while the entry is there.
- A paused or ended connection says so wherever something would be sent. An invitation that was lost can be made again. Help explains the words.
- Your place on the page is kept when a dialog closes, in the whole portal.

### Upgrading from 0.3.0 or 0.2.0
Unpack the new version over the old folder (or `git pull`), then `./install.sh --update`. Migration 0028 (and 0027 from 0.2.0) is applied for you and your data stays. Then, under
Sharing, API access: choose the profiles for each firm, and renew each connection once the other firm runs 0.4.0 too.

## 0.3.0, 1 January 2027

### Sharing with other firms
- **Off until your firm allows it.** Only the master administrator can turn sharing on, with a fresh code, and a new connection starts with nothing allowed to
  leave. While it is off there is no address to call, no call is made, and the menu does not show it. The database holds both rules.
- **API access console.** Connect another firm's Correl8 directly, with no server in the middle: an invitation with an access token, a separate shared secret, both
  shown once, and a key fingerprint that two people compare before anything flows. Pause, renew, end, and a limit by TLP for each firm.
- **Side by side.** One column for each firm on one subject. Add an entry of theirs, deny it with a reason, offer your own, and see what they added or denied.
  What they share that looks like a profile of yours is flagged, and they never learn whether it matched.
- **Your copy is yours.** Nothing a partner sends changes a profile: the database refuses it. If they call your profile not adequate, you read why, keep yours, and
  they are told.
- **Nothing leaves by itself.** A person chooses the entries, sees the list, and releases it. TLP:AMBER+STRICT, TLP:RED, behaviour, ideology,
  attribution, identity, evidence, notes and the names of your people never leave.
- **One origin counts once.** What began with one firm is one source here, whoever passed it on. What you take comes in without a grade and rests on a text that says who told you.
- Each statement is signed, numbered and kept with its hash. Activity has a ready-made view for partners.
- This is the first version of sharing, and the review of it is not finished. Its findings come with 0.4.0. Sharing stays off until you allow it.

### Upgrading from 0.2.0
Unpack the new version over the old folder (or `git pull`), then `./install.sh --update`. Migration 0027 is applied for you and your data stays. Sharing is off after the update.

## 0.2.0, 1 January 2027

Built from a round of testing by people doing three jobs with it: a threat intelligence analyst, a police investigator and a blockchain investigator.
Issues 1 to 11 have what was found.

### Installing and keeping it running
- **One installer.** `./install.sh` checks the machine, asks who may reach Correl8, where backups go and whether the key is stored apart, starts
  everything and creates the first administrator. The same script updates, reconfigures, reports status, restores and uninstalls.
- **A release package** with a prebuilt image: download, check, unpack, run. No build tools needed.
- **Automatic backups** into a folder you choose, encrypted with your key and checked after they are written. `./install.sh --restore FOLDER`
  brings a whole installation back on a new machine, with evidence locks and the audit log. An update makes a backup first.
- Health lines and alerts for backups, keys, the signing key, HTTPS and where people sign in from. A worker or parser that will not stay up is reported.

### Evidence
- **Deleting is a trash.** Deleted items wait 30 days out of sight, can be restored, and are then purged. Only the master administrator can purge
  sooner. What a report, a version, a claim, an event or an identifier rests on cannot be deleted by anybody.
- **The key is checked before anything is stored.** A server started with the wrong key refuses to run and says so. `rotate-keys` finishes past a
  file it cannot open and lists what stayed behind. A key is named by a short check value, never shown.
- **Custody of one exhibit:** every report and pack it went into and who downloaded them, as PDF and CSV with row hashes. A disclosure schedule per
  profile. An intake receipt for every file.
- **The case file:** case reference, legal basis and officer in the case on a profile, your own exhibit reference on an item, printed and
  searchable. Times of day with their UTC offset.
- The original of a dump is never deleted without a week's warning, and never while something rests on it. A reader that dies is replaced at once.
  A lost file can be put back from a copy with the recorded hashes. `correl8 evidence verify --all` checks every file.

### The audit log
- **A master administrator:** the first administrator, or `correl8 master`. Reads the whole activity log, exports it, and hands on a profile whose
  owner has left. Only a master or the command line demotes, switches off or resets an administrator, and nobody raises their own clearance.
- **Complete:** refused requests, where each request came from and in which session, what was searched for, reads of lists and of the log itself,
  and who was at the command line.
- **Handed over:** `correl8 ledger export`, or Export on Activity, writes a signed ZIP that is checked offline with the `verify.py` inside it.
  Evidence packs are signed the same way. The signing key's fingerprint is in Settings and on the cover of every report.
- **Protected sooner:** the ledger is anchored within two minutes of a row that matters and at least every 15 minutes, and says how many rows are not yet protected.
- Activity: every action in the filter, ready-made views, filters kept in the address, one sentence a row. Alerts for sign-in locks, changes to
  administrators, many exports, deletions or refusals by one person, and a failed check.

### Money and hand-over
- **Payments:** who paid whom, with amount, asset, chain, transaction and time, on the profile, the timeline, the network, and in reports, CSV and STIX.
- **Whose wallet it is:** an identifier can belong to an exchange, a mixer, a payment service or another person, and is then never treated as the actor's.
- **More identifiers:** Solana, Litecoin, Bitcoin Cash, Lightning, ENS, transaction ids, file hashes, and other wallets with their chain. Addresses are
  checked by their own checksum, so a typing slip is refused. A wallet two actors hold is drawn in the network.
- **For a SOC:** MITRE ATT&CK technique ids on capability claims, STIX indicators and attack-patterns, and an indicators CSV with defanged values.

### Everyday use
- The post a new actor is made from is kept as evidence, and the identifiers read from it rest on it.
- A crew list imports from an actor's page, and lines that do not read are corrected in place.
- Judge many possibles at once. Paste many addresses into one box. Paste many identifiers and keep the text they came from.
- First steps on Home while an installation is new, a Help page (`?`), and "Court bundle" and "SOC handover" as starting points for a custom report.
- A review given after a version was submitted now reaches the report. An analyst can ask for a second reviewer.
- The same job now takes about a third fewer clicks and typed fields.

### Changed
- `POST /items/purge` purges from the trash only: use `POST /items/trash` to delete.
- File hashes are weak identifiers now, and wallet addresses that do not add up are no longer accepted.
- An account cannot take the name of an active account, or "system". Declaring twice needs the time of the declaration it replaces.

### Upgrading from 0.1.0
Unpack the new version over the old folder (or `git pull`), then `./install.sh --update`. Migrations 0022 to 0026 are applied for you and your data stays.
Backups are off until you run `./install.sh --configure`. The longest-serving active administrator becomes the master administrator.

## 0.1.0, 1 January 2027

The first release.

- **Profiles** of actors and groups: aliases, identifiers in one compared form, duplicate warnings, merge with undo, split, search by anything pasted.
- **Evidence** from anywhere: files, pictures, chats, dumps, text and links, dropped or pasted. Files are opened by a reader without a network. Dumps keep only the rows that concern the actor, with secrets
  masked. Sealed items sit under an object lock that no credential can shorten.
- **Branding:** logos, avatars, banners, thread designs, advertisements and sites on every profile, with look-alikes on other profiles pointed out.
- **Claims** with a ceiling worked out from the evidence under them. Losing support lowers a grade at once and supersedes the reports that used it.
- **Analysis:** groups and networks, group-map import, events, typing signature, behaviour, motivation, competing hypotheses.
- **Reports** from frozen, reviewed versions: PDF, one page, CSV, STIX 2.1, an evidence pack, and a custom report with chosen parts and appendices.
- **A hash-chained ledger** of every read, change and export, checked against copies in locked storage.
