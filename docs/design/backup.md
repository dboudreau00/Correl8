# Automatic backup and restore

Closes #1, and the rest of #11.

**For whom.** The administrator of one Correl8 on one machine, who is often not a system administrator. `install.sh` asks once where backups go, how often
and how many to keep. From then on a service makes them, checks them, and tells the administrators when it cannot. On a new machine
`./install.sh --restore FOLDER` and the saved key bring everything back.

## What a backup is

The folder holds one subfolder per installation (named by the hash of its first ledger row, so a new installation never thins out an old one's copies):

```
<installation>/objects/ab/<file id>        every stored file once, as the ciphertext storage holds
<installation>/runs/<time>/database.c8     the whole database, compressed and encrypted
<installation>/runs/<time>/catalogue.c8    encrypted: ledger anchors, lock dates, what was missing
<installation>/runs/<time>/manifest.json   sizes and hashes of all of it, the ledger head, the name of the key, and a seal made with the key
```

Every run names all the files it needs, so each one restores on its own. Files never change, so a run copies only the new ones. Thinning removes
whole runs and then only files that no remaining run names. If one remaining manifest cannot be read, no file is removed at all.

**The database is copied first,** in one snapshot, and then the files that snapshot names, by key and version and never by listing a bucket: a plain
listing hides a sealed file behind a delete marker and takes a forged overwrite for the original. Storage deletes nothing while a run copies (an advisory lock).
Anchors are copied only up to the ledger's last row in the snapshot. A file being taken in at that moment has no row in the snapshot and is in the next run.

**The database is written with `COPY`, not `pg_dump`.** The image has no `pg_dump`; the one Debian offers is not the server's version; and an archive is SQL that
a restore would run as the owner. Here a backup holds rows only. The schema comes from Correl8's own numbered migrations: a restore applies the ones the backup lists (by
hash), loads the rows, checks that every table gives back exactly the rows that were copied, and then applies newer migrations as an update would.

## What is stored and who can read it

`CORREL8_KEK` and `.env` are never in it. The database is encrypted under a key of its own for each run, wrapped with `CORREL8_KEK`. Stored files keep the encryption they have.
Without the key a thief learns how many files there are, their sizes, when backups were made, which version made them and how long the ledger is. No name, case, file name or hash of an original.

**On the host** the folder belongs to uid 10001 (Correl8's user), and the group of the person who installed may read it (mode 2750), when that group is theirs alone; otherwise
mode 700. Finding I5: an off-site copy should not need sudo, and that person already holds the key in `.env`, so reading the ciphertext adds nothing. They cannot change or delete backups
without sudo. A restore does not refuse a folder that others can read, because a USB disk or a share has no such modes: what it reads is sealed with the key instead.

## Who does what

The service uses the application's own database role, which cannot rewrite the ledger. It alone mounts the folder: the web service cannot reach backups. The owner's database
password goes to the restore command only. No endpoint starts, lists or downloads a backup. Health shows the last backup and the last check to administrators.

Ledger rows: `BACKUP_SETTINGS`, `BACKUP_MADE` (run, hash of the manifest, ledger row and hash in it), `BACKUP_FAILED`, `BACKUP_VERIFIED`, `BACKUPS_REMOVED`, `LEDGER_RESTORED`, `FILE_RESTORED`.

## What can go wrong

| What | What happens |
|---|---|
| The folder is full, read-only, or the disk is not mounted (no `.correl8-backup` in it) | The run fails before it copies, or takes back what it had copied. Alert, red on Health, tried again within the hour. Older runs are kept |
| A run is stopped half way | Its folder is never given a final name; the next run clears it |
| The service is dead | The worker notices: after two intervals without a good backup the administrators are alerted |
| `CORREL8_KEK` was changed by mistake | The run fails at once. Otherwise good old backups would be thinned out by ones nobody can open |
| A file is gone from storage | If an earlier run has it, it stays in the backup. If not, the run says which, marks the exhibit, and is shown as incomplete |
| A backup file rots on disk | Once a week the newest run is read from end to end and every file opened. What does not match is copied again by the next run, which also mends the older runs that share the file |
| Somebody edits a backup | The seal on the manifest, the hashes, and the file encryption do not fit. Without the key, `verify` compares the manifest with the live ledger |
| An old backup is passed off as the newest | The restore says what day it is from and which row the ledger ends at. It cannot know of later ones |
| Two installations share the folder | Each has its own subfolder |
| Deleted material | Leaves the backups when the runs that hold it are thinned out: `keep` times the interval |

## Restore

Only into an empty installation: no rows in the database, and nothing in storage that this backup does not name. (A restore that stopped half way can therefore be run again.)
It checks the whole backup first: seal, hashes, every file opened with the key. It asks again whether the installation is empty before it changes the database. It puts the files back with their lock dates, reads each one back, loads the database in one
transaction, gives unfinished jobs back to the queue, ends all sessions, and checks the ledger against its anchors. Anything that does not fit is listed and the command fails.
A lock date that has passed cannot be set again and is counted. Storage gives a locked copy a new version number. The blob guard is not loosened for that: the number is set while the rows are loaded,
by the owner, and each file gets a `FILE_RESTORED` row.

**The marker.** Anchors written after the backup would fail the ledger check for ten years when only the database is put back (`--keep-storage`, finding E6). The restore writes a marker to locked storage:
the row and hash it went back to, the backup it came from, and the exact versions of the anchors it leaves behind. The check passes over those versions and no others, and only if the
ledger has that row and hash and a `LEDGER_RESTORED` row naming the marker. A marker cannot excuse an anchor at or before its own row. Every check names the restores it found. Somebody with the storage
credential and the owner's password can forge a restore. They cannot hide it.

## Decided against

- Incremental database copies, point-in-time recovery: the evidence is the bulk, and it is copied once.
- A lock on the backup folder itself: that needs a second locked store. Copy the folder to another disk or an append-only share.
- Sending backups anywhere: outbound traffic is the capture client's alone.
- Backup buttons in the portal: a stolen administrator session would get them too.
- A migration: the ledger holds the history, and no rule in the database had to change. Number 0024 is not used.
