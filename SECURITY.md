# Security

## Reporting a problem

**Do not open a public issue for a security problem.** Use GitHub's private reporting on this repository: Security, then "Report a
vulnerability". If that button is missing, open an issue that says only that you need a private contact. Say what you did, what happened, what you expected, and the version or commit. A proof of concept helps and is not required.

## What counts

- Reading, or learning of, something above your clearance, in a closed section or on a closed profile. A name or a different error is enough, and so is a count, except where the
  page says on purpose that something is withheld: a claim numbers the items you may not open, a gate counts claims it does not name, a version names the
  sections left out of it, and a shared identifier says that another profile has it.
- Getting past one of the rules in [docs/PROJECT-MAP.md](docs/PROJECT-MAP.md), section 15: a grade above what the evidence allows, Correl8's own output
  counted as evidence, an author reviewing their own work, a sealed file changed or deleted before its date.
- Changing or removing a ledger row without `correl8 ledger verify` noticing, or reading or changing evidence without a row.
- Granting or removing the master administrator flag from the running service, demoting or switching off a master as another administrator, or
  an altered pack or ledger export that still passes its `verify.py` with the same key fingerprint.
- A file, name or message that runs code, reaches the network, reads another job, or stops the service.
- Sign-in, sessions, the confirmation code, secrets in logs or answers.
- Anything a partner firm sends that changes a profile, reaches another firm's share, or is accepted without the secret and the compared key. Anything that
  leaves for a partner above the label set for it, from a restricted section, before a person released it, or while sharing is off.

## What is known

- Version 0.1 has not been audited by anybody outside the project and is not certified for evidential use.
- The service holds the storage server's root credential unless you give it a narrower one. The object lock holds against it. Unsealed files do not
  have that protection.
- The ledger is compared with copies of its head in locked storage. A copy is made within two minutes of a row that matters (accounts, access,
  rules, keys, exports, sealing, deletion), and otherwise when 500 rows or 15 minutes have gone by, while the worker runs. Rows written since the
  last copy can be cut or rewritten by whoever holds the database owner's password, and the check does not notice. The check, Activity, Settings
  and `correl8 ledger verify` say how many rows that is. `correl8 ledger anchor`, or Anchor now on Activity, closes the gap at once.
- **Backups** are encrypted under `CORREL8_KEK`, and the key is never in them. Whoever can write to the backup folder can still delete them, so keep a
  copy elsewhere. Material deleted from Correl8 stays in older backups until they are thinned out.
- A restore is recorded in locked storage and in the ledger, and every check of the ledger names it. Somebody who holds the storage credential and the
  database owner's password can forge one. They cannot hide it: look into any restore you do not know of.
- A signed pack or ledger export proves that the holder of the installation's signing key made it. Whoever can write to the database could add a
  key of their own, so the fingerprint is worth what the recipient knows of it from another channel. The key's making is a row in the ledger.
- The master administrator reads every row of the ledger whole, also rows of profiles they may not open. That is the role. It opens no
  evidence, and each reading is itself a row.
- Behind Docker's port mapping, or a proxy that `CORREL8_TRUSTED_PROXIES` does not count, every request carries the same address. Settings,
  Health says so. The ledger then records that one address for everybody.
- **Sharing with other firms** was reviewed after 0.3.0, and the holes that were found are closed in 0.4.0. Do not share with 0.3.0: update both firms, then renew the connection. It is off until a master administrator allows it, and then opens one address to the outside, `/api/partner/v1/`. A call without a
  known token is refused before its body is read. What was sent to a partner is theirs: withdrawing tells them, and deletes nothing there. A partner whose server is
  broken into can read what you sent it and send you false statements, which change nothing until somebody here adds them. Pause or end the connection.
- A shared entry carries the name of the firm it began with. Correl8 believes that only when the named firm told you the same itself, and otherwise counts it as the word of whoever sent it.
- The two firms of a connection each see that the other exists, when it calls, and what it releases. A firm never learns whether what it shared matched something here.
- **Pillow.** GHSA-rr9w-vmjp-9cg9 (a division in `ImageMath` can stop the process) has no fixed release yet. Correl8 never calls `ImageMath`, and
  pictures are opened only in the parser container. The dependency audit lists it as a reviewed exception.
- **MinIO.** The release in the compose files has known holes: CVE-2026-41145 and CVE-2026-40344 (objects written without the secret key) and
  CVE-2025-62506 (a restricted account gaining rights). For the first no fixed open-source release is named. The compose files do not publish its port and give it a random access key. Never make port 9000 reachable from outside that network, and do
  not share the server with anything else. Another S3 server with a real object lock in compliance mode can take its place.
- On one machine without the parser container (`CORREL8_SANDBOX=process`) the reader needs Linux user namespaces. Without them it refuses to read.
