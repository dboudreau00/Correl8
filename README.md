# Correl8

A profile database and workspace for tracking threat actors: loose while you work, strict when you finish. Material is
hashed when it arrives, sealed under an object lock when it matters, and every read, change and export goes into a
hash-chained ledger. Claims carry a grade that the evidence under them has to allow.

**Status: version 0.1, phases 0 to 4 of the project map.** It has not been used on a real case. [docs/HANDOFF.md](docs/HANDOFF.md)
says what was checked and what was not: the typing signature above all, which has never been measured on real writing.

## Run it

Linux, or Windows with WSL2 and Docker.

```sh
docker build -t correl8:local .
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD":/srv correl8:local correl8 setup     # writes .env with new secrets
docker compose up -d --wait
docker compose run --rm app correl8 create-user --email you@example.test --name "Your name" --role ADMIN --clearance RED
```

Then open http://localhost:8080. Before images and files are accepted, an administrator declares the prohibited content
policy and the person responsible under Settings. Keep a copy of `CORREL8_KEK` from `.env` somewhere safe.

| Container | Does | Sees |
|---|---|---|
| `app` | The API and the portal | Database (as a role that can only add to the ledger), storage, key |
| `worker` | Queued work and the daily upkeep | The same |
| `parser` | Opens untrusted files | No network, no secrets, only the shared spool |
| `migrate` | Applies schema changes, then stops | The database owner |
| `postgres`, `minio` | Data and files | Not published outside the compose network |

## Commands

| Command | Does |
|---|---|
| `correl8 setup` | Writes `.env`, readable by you alone. Never overwrites one |
| `correl8 migrate` | Creates or updates the database and the buckets |
| `correl8 create-user` | Makes an account and prints its sign-in details once |
| `correl8 serve`, `worker`, `parser` | The three services |
| `correl8 ledger verify` | Recomputes the ledger and compares it with its anchors. Exit 1 if anything was changed |
| `correl8 ledger anchor` | Copies the head of the ledger to locked storage |
| `correl8 policy load FILE` | Loads a new edition of the rules reports are held to |
| `correl8 unlock-user` | Opens an account that wrong codes have locked |
| `correl8 rotate-keys` | Wraps every file key again under a new `CORREL8_KEK` and `CORREL8_KEK_ID` |
| `correl8 demo` | Fills an empty database with a fictional case. It writes locked files, so use a throwaway deployment |

## Know before you rely on it

- **The key.** `CORREL8_KEK` wraps every file key and authenticator secret. It is not in the database. Lose it and the
  stored files are gone.
- **Locked means locked.** Sealed evidence and reports are held under a COMPLIANCE lock. Nobody, the storage
  administrator included, can delete them before their date.
- **The app holds the storage root credential.** The lock holds against it, but unsealed material does not have that
  protection. Give it a narrower MinIO user if the machine is shared.
- **Backups** are yours to arrange: the `database` volume, the `files` volume and, kept apart from both, the key.
- **Link capture is off** unless `CORREL8_CAPTURE_PROXY` points at a separate exit (an `http://` proxy) and Playwright with Chromium is
  installed (`pip install ".[capture]" && playwright install chromium`). The image does not include a browser. Capture
  looks a name up locally to refuse private addresses, so the resolver it uses learns the name; the proxy should refuse
  internal addresses as well. Pages are captured with scripts off.
- The policy file's numbers are working defaults, not a published standard.

## Develop

```sh
python3.12 -m venv ~/venvs/correl8 && . ~/venvs/correl8/bin/activate && pip install -e ".[dev]"
docker compose -f dev/compose.yml up -d --wait     # Postgres and a real MinIO, on this machine only
bash dev/test.sh                                   # each run gets its own database and buckets
ruff check .
cd web && npm ci --ignore-scripts && npm run dev   # the portal on a mock; see web/README.md
```

The file reader needs Linux user namespaces. On Ubuntu 24.04 outside WSL:
`sudo sysctl kernel.apparmor_restrict_unprivileged_userns=0`.

| Read | For |
|---|---|
| [docs/PROJECT-MAP.md](docs/PROJECT-MAP.md) | What it does, every module, the rules it keeps |
| [docs/MODULES.md](docs/MODULES.md) | Who owns what in the backend |
| [docs/HANDOFF.md](docs/HANDOFF.md) | Backend: where the build stands |
| [web/HANDOFF.md](web/HANDOFF.md) | Portal: screens, behaviour and design |
| [web/contract/](web/contract/) | The API both sides are built to |
