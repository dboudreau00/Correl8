# Security

## Reporting a problem

**Do not open a public issue for a security problem.** Use GitHub's private reporting on this repository: Security, then "Report a
vulnerability". If that button is missing, open an issue that says only that you need a private contact. Say what you did, what happened, what you expected, and the version or commit. A proof of concept helps and is not required.

## What counts

- Reading, or learning of, something above your clearance, in a closed section or on a closed profile. A name, a count or a different error is enough.
- Getting past one of the rules in [docs/PROJECT-MAP.md](docs/PROJECT-MAP.md), section 15: a grade above what the evidence allows, Correl8's own output
  counted as evidence, an author reviewing their own work, a sealed file changed or deleted before its date.
- Changing or removing a ledger row without `correl8 ledger verify` noticing, or reading or changing evidence without a row.
- A file, name or message that runs code, reaches the network, reads another job, or stops the service.
- Sign-in, sessions, the confirmation code, secrets in logs or answers.

## What is known

- Version 0.1 has not been audited by anybody outside the project and is not certified for evidential use.
- The service holds the storage server's root credential unless you give it a narrower one. The object lock holds against it. Unsealed files do not
  have that protection.
- The ledger is compared with copies in locked storage that are made once a day. Rows cut from the end since the last copy are not noticed.
- **Backups** are encrypted under `CORREL8_KEK`, and the key is never in them. Whoever can write to the backup folder can still delete them, so keep a
  copy elsewhere. Material deleted from Correl8 stays in older backups until they are thinned out.
- A restore is recorded in locked storage and in the ledger, and every check of the ledger names it. Somebody who holds the storage credential and the
  database owner's password can forge one. They cannot hide it: look into any restore you do not know of.
- **MinIO.** The release in the compose files has known holes: CVE-2026-41145 and CVE-2026-40344 (objects written without the secret key) and
  CVE-2025-62506 (a restricted account gaining rights). For the first no fixed open-source release is named. The compose files do not publish its port and give it a random access key. Never make port 9000 reachable from outside that network, and do
  not share the server with anything else. Another S3 server with a real object lock in compliance mode can take its place.
- On one machine without the parser container (`CORREL8_SANDBOX=process`) the reader needs Linux user namespaces. Without them it refuses to read.
