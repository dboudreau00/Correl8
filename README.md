<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/logo-dark.svg">
    <img src="docs/images/logo.svg" alt="Correl8" width="340">
  </picture>
</p>

<p align="center"><b>Threat actor profiles that show their evidence.</b></p>

<p align="center">
  <a href="https://github.com/dboudreau00/Correl8/actions/workflows/ci.yml"><img src="https://github.com/dboudreau00/Correl8/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/dboudreau00/Correl8/releases"><img src="https://img.shields.io/github/v/release/dboudreau00/Correl8?color=1D4ED0" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-1D4ED0" alt="AGPL-3.0"></a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/overview-dark.webp">
  <img src="docs/images/overview.webp" alt="An actor's profile: judgements with their grades, branding, identifiers and material waiting to be judged">
</picture>

Correl8 is a self-hosted workspace for analysts who track cybercriminals. Every actor and every crew has a page. Anything that might concern them can be dropped on it. What you
conclude is graded, and the grade can never be higher than the evidence under it allows.

**Loose while you work, strict when you finish.** Nobody is asked for a source while thinking. A report is another matter: it comes from a frozen version, names what it rests on, says what
is not known, and can be checked years later.

> The screenshots show the case that `correl8 demo` makes. Every person, crew, message and picture in it is invented.

[Evidence](#get-evidence-in) · [Branding](#branding) · [Grades](#grades-that-have-to-be-earned) · [Analysis](#see-the-whole-picture) · [Reports](#reports) · [Run it](#run-it) · [Security](#built-to-be-doubted)

## Get evidence in

Drop files, paste a screenshot, paste five links. Anywhere on a profile, from Home, or straight onto the statement it proves. Each thing gets a row with its kind already guessed, and one bad
file never stops the rest.

![Four files of different kinds being added at once](docs/images/add.webp)

Files from criminals are opened by a reader that has no network and no secrets. Pictures give up their text and metadata. Chats become conversations with a name for every speaker. **A dump
leaves only the rows that concern your actor,** passwords masked, and everybody else's data is never stored.

| A chat, with its speakers identified | A picture, with the text read from it |
|---|---|
| ![A Telegram export as a conversation](docs/images/chat.webp) | ![A sealed screenshot with recognised text](docs/images/picture.webp) |

New material is a *possible*. It counts for nothing until somebody says how sure they are that it is about this actor, and why. A queue takes you through them by keyboard.

![The queue of material waiting to be judged](docs/images/queue.webp)

## Branding

Crews care about how they look, and they reuse it. Logos, avatars, banners, thread designs, advertisements and site looks have a place of their own on every profile. Correl8 compares them all, and
says when one **looks like the artwork of somebody else**: often the first sign of a rebrand.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/branding-dark.webp">
  <img src="docs/images/branding.webp" alt="A crew's logo and banner, with a look-alike found on another crew's profile">
</picture>

![Two crews compared, with their near-identical marks side by side](docs/images/compare.webp)

## Grades that have to be earned

Write a statement, attach what supports it, choose a grade. Correl8 works out the ceiling and says what holds it there: one source, nothing sealed, only the actor's own word, a contradiction nobody
answered. The same leak on nine sites is one source. When support falls away the grade drops at once, and every report that used it is marked superseded.

| A grade, its evidence and its reason | What still stands between you and a report |
|---|---|
| ![The grade of a statement](docs/images/grade.webp) | ![The requirements, each leading to its next step](docs/images/requirements.webp) |

## See the whole picture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/network-dark.webp">
  <img src="docs/images/network.webp" alt="A crew's network: members, hired help, a rival, and a suggested tie drawn dashed">
</picture>

| | |
|---|---|
| ![Competing explanations weighed against the evidence](docs/images/attribution.webp) **Attribution.** Competing explanations against the same evidence. The one with the least against it leads. | ![Everything about an actor in one line of time](docs/images/timeline.webp) **Timeline.** Events, evidence, accounts and ties in one line of time. |
| ![Writing habits with examples and active hours](docs/images/writing.webp) **Typing signature.** Habits, active hours and comparisons that decline to answer when there is too little text. | ![An observation with dated quotes and the evidence against it](docs/images/behaviour.webp) **Behaviour.** Observations with three dated quotes and the evidence against them. Never a diagnosis. |

Paste a message into the search field and every identifier in it is recognised, reduced to one form, and matched to whoever holds it.

![Pasted text, with its identifiers matched to profiles](docs/images/search.webp)

## Reports

Standard reports are one click: a full profile, an attribution report, a single page, CSV, STIX 2.1, or an evidence pack that checks its own hashes. When you need something else, **build your own**. Tick the
parts you want, pick pictures, chats and texts as appendices, put them in order, and see the outline as you go. Everything beyond the standard parts is off until you ask for it.

![The report builder, with chosen appendices and a live outline](docs/images/builder.webp)

| Take a stretch of a chat, or some of its speakers | What comes out |
|---|---|
| ![Choosing messages for an appendix](docs/images/messages.webp) | ![Pages of a finished custom report](docs/images/report.webp) |

Every report carries its label, its review, the hash of the version it came from and the register of its evidence. A custom one also prints that it is a selection, and what was left out.

## On a phone, and the rest

| Overview | Branding | Chat | Queue |
|---|---|---|---|
| ![A profile on a phone](docs/images/overview-phone.webp) | ![Branding on a phone](docs/images/branding-phone.webp) | ![A chat on a phone](docs/images/chat-phone.webp) | ![The queue on a phone](docs/images/queue-phone.webp) |

<details>
<summary><b>More screens</b></summary>

| | |
|---|---|
| ![What waits for you today](docs/images/home.webp) **Home.** What waits, and what changed. | ![The list of actors](docs/images/actors.webp) **Actors.** Every profile, with filters and CSV. |
| ![Judging a possible](docs/images/judge.webp) **Judging.** One question, one reason. | ![Versions and finished reports](docs/images/reports.webp) **Reports.** Versions and every file made from them. |
| ![The state of each service](docs/images/health.webp) **Health.** Storage lock, file reader, ledger and keys. | ![The sign-in page](docs/images/sign-in.webp) **Sign-in.** Password and a code, always. |

</details>

## Built to be doubted

- **Sealed means sealed.** Evidence and reports sit under a storage lock that nobody can shorten, the storage administrator included.
- **Everything leaves a trace.** Reads, changes and exports go into a hash-chained ledger that is checked against copies in locked storage.
- **The rules are in the database,** not only in the code: an author cannot review their own work, a possible cannot support a grade, and Correl8's own output never counts as evidence.
- **What you may not open does not exist.** No name, count or error gives a closed profile away.
- **Encrypted at rest,** each file under its own key. Sign-in always takes a second factor.

![The ledger, checked and intact](docs/images/activity.webp)

Version 0.1 has not been audited by anybody outside the project. [SECURITY.md](SECURITY.md) says what is known and how to report a problem.

## Run it

You need an x86-64 computer with at least 2 GB of memory (8 GB recommended), 5 GB of free disk, and Docker with Compose 2.17 or later. The storage image is not built for ARM.

**On Windows, run Correl8 inside WSL2.** Open your Ubuntu window and type every command there. Keep the folder in your Linux home (`~`), not under `/mnt/c`.

On Ubuntu, Docker is installed once with:

```sh
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2
sudo usermod -aG docker $USER      # then close the terminal and open a new one
```

### From a release package (recommended)

Take the newest version from the [Releases page](https://github.com/dboudreau00/Correl8/releases) and put its number in the first line:

```sh
V=0.2.0
curl -fLO https://github.com/dboudreau00/Correl8/releases/download/v$V/correl8-$V.tar.gz
curl -fLO https://github.com/dboudreau00/Correl8/releases/download/v$V/SHA256SUMS
sha256sum -c SHA256SUMS && tar xzf correl8-$V.tar.gz && cd correl8 && ./install.sh
```

The second check must say `OK`. It shows that the download arrived whole. The package names the program image by its digest, so that exact image is what runs.

### From the source

```sh
git clone https://github.com/dboudreau00/Correl8.git && cd Correl8
./install.sh
```

This builds the image on your machine, which takes a few minutes the first time.

### What the installer asks

1. **Who can reach it:** this machine only (the default), or other machines through your own HTTPS reverse proxy. Plain HTTP over a network is not offered.
2. **Backups:** the folder, how often and how many copies. They are made by themselves from then on, encrypted with your key, and checked after they are written.
3. **The key:** you confirm that you have stored a copy of `CORREL8_KEK` away from this machine.
4. **The first administrator:** an email and a name. The temporary password, the authenticator code and the recovery codes are shown once.

Then open http://localhost:8080, sign in and choose your own password. Record the declarations under Settings before files are accepted, and add a colleague who can review: nobody approves their own work.

**To look around first,** run `./install.sh --demo`. It makes the case in the screenshots and prints three accounts. It is a throwaway: it locks files that cannot be deleted before their date. Remove it with `./install.sh --uninstall`.

| Command | Does |
|---|---|
| `./install.sh` | Installs. Run again, it starts what is stopped and changes nothing else |
| `./install.sh --status` | Says what is running and how it is set up |
| `./install.sh --configure` | Changes the address, port or backup settings |
| `./install.sh --update` | Makes a backup, then moves to a new version and keeps the data. From a package, unpack the new one over the same folder first; from source, `git pull` first |
| `./install.sh --restore FOLDER` | Brings a whole installation back on a new machine from a backup folder and the key you stored: evidence, locks and audit log |
| `./install.sh --uninstall` | Asks twice, then destroys the program's data, sealed evidence included |

`./install.sh --help` lists the options for installing without being asked.

> **Keep a copy of `CORREL8_KEK` from `.env` somewhere safe.** Without that key no stored file can ever be opened.

<details>
<summary><b>What runs, and what each part can see</b></summary>

| Container | Does | Sees |
|---|---|---|
| `app` | The API and the portal | Database (as a role that can only add to the ledger), storage, key |
| `worker` | Queued work and the daily upkeep | The same |
| `parser` | Opens untrusted files | No network, no secrets, only the shared spool |
| `migrate` | Applies schema changes, then stops | The database owner |
| `postgres`, `minio` | Data and files | Not published outside the compose network |

</details>

<details>
<summary><b>Commands inside the program</b></summary>

Run them with `docker compose exec app correl8 ...` in the install folder.

| Command | Does |
|---|---|
| `correl8 setup` | Writes `.env`, readable by you alone. Never overwrites one. `install.sh` calls it for you |
| `correl8 migrate` | Creates or updates the database and the buckets |
| `correl8 create-user`, `unlock-user` | Makes an account and prints its sign-in details once; opens one that wrong codes have locked |
| `correl8 serve`, `worker`, `parser` | The three services |
| `correl8 ledger verify` | Recomputes the ledger and compares it with its anchors. Exit 1 if anything was changed |
| `correl8 ledger anchor` | Copies the head of the ledger to locked storage |
| `correl8 policy load FILE` | Loads a new edition of the rules reports are held to |
| `correl8 rotate-keys` | Wraps every file key again under a new `CORREL8_KEK` and `CORREL8_KEK_ID` |
| `correl8 demo` | Fills an empty database with the invented case |

</details>

## Know before you rely on it

- **The typing signature has never been measured on real writing.** Until an administrator calibrates it on accounts whose owner is known, every comparison answers "inconclusive".
- **Backups are made for you, and moving them off the machine is yours to do.** Copy the backup folder to another disk now and then, and keep the key apart from it: without the key nobody can open a backup, and neither can you. Anything deleted stays in older backups until they are thinned out.
- **The app holds the storage root credential.** The lock holds against it, but unsealed material does not have that protection. Give it a narrower one if the machine is shared.
- **Link capture is off** unless `CORREL8_CAPTURE_PROXY` points at a separate exit (an `http://` proxy) and Playwright with Chromium is installed. Without it a link is kept as a reference.
- **MinIO must stay on its private network.** The release used here has known holes, which [SECURITY.md](SECURITY.md) names.
- **It names suspects and holds other people's data.** Have a lawful basis and a policy before the first real case. Nothing here is legal advice.

## Develop

Python 3.12, FastAPI, Postgres 16, S3 with object lock, React and TypeScript. The identifier vocabulary is shared with [NocTORnal](https://github.com/dboudreau00/NocTORnal).

```sh
sudo apt-get install -y libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core tesseract-ocr tesseract-ocr-rus
python3.12 -m venv ~/venvs/correl8 && . ~/venvs/correl8/bin/activate && pip install -e ".[dev]"
docker compose -f dev/compose.yml up -d --wait     # Postgres and a real MinIO, on this machine only
bash dev/test.sh && ruff check .
cd web && npm ci --ignore-scripts && npm run dev    # the portal on a mock, see web/README.md
```

On Ubuntu 24.04 outside WSL the file reader also needs `sudo sysctl kernel.apparmor_restrict_unprivileged_userns=0`.

[Status and decisions](docs/STATUS.md) · [Project map](docs/PROJECT-MAP.md) · [Modules](docs/MODULES.md) · [Portal design](web/DESIGN.md) · [API contract](web/contract/) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

## Licence

[AGPL-3.0](LICENSE). If you change Correl8 and let others use it over a network, set `CORREL8_SOURCE_URL` to where your source is: the user menu links to it. [NOTICE.md](NOTICE.md) names what it builds on.
