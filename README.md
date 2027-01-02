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

Correl8 is a self-hosted workspace for people who track cybercriminals: threat intelligence teams, police investigators and blockchain investigators. Every actor and every
crew has a page. Anything that might concern them can be dropped on it. What you conclude is graded, and the grade can never be higher than the evidence under it allows.

**Loose while you work, strict when you finish.** Nobody is asked for a source while thinking. A report is another matter: it comes from a frozen version, names what it rests on, says what
is not known, and can be checked years later.

> The screenshots show the case that `correl8 demo` makes. Every person, crew, message and picture in it is invented.
> Yes, I clankermaxxed this with Claude to accelerate a full UX, QA and engineering cycle. It is thoroughly tested and adversarial reviewed twice.

[What you get](#what-you-get) · [Evidence](#get-evidence-in) · [Branding](#branding) · [Grades](#grades-that-have-to-be-earned) · [Analysis](#see-the-whole-picture) · [Money](#follow-the-money) · [Keeping evidence](#keep-it-and-prove-it) · [Reports](#reports) · [Audit log](#the-whole-audit-log) · [Run it](#run-it)

## What you get

One self-hosted program for the whole job: from the first pasted post to a report that stands up to questions. ● marks what each kind of team leans on most.

| | Feature | CTI | Police | Blockchain |
|---|---|:-:|:-:|:-:|
| **Profiles** | A page for every actor and every crew: aliases, roles, languages, status, owner, tags | ● | ● | ● |
| | Duplicate warnings, merge with undo, split, side-by-side compare | ● | ● | ● |
| | Search by anything pasted: a name, a fragment of an address, a whole message | ● | ● | ● |
| | Case reference, legal basis, officer in the case, your own exhibit numbers | | ● | ● |
| **Identifiers** | 35+ kinds recognised in pasted text and reduced to one form: Telegram, Jabber, Tox, Session, Matrix, email, phone, PGP, domains, onion addresses, IPs | ● | ● | ● |
| | Wallets: Bitcoin, Ethereum, Monero, Tron, Solana, Litecoin, Bitcoin Cash, Lightning, ENS, with checksums verified; transaction ids and file hashes | ● | | ● |
| | Whose it is: the actor's own, or an exchange, mixer or third party, so a deposit address is never read as the actor's | | ● | ● |
| | Shared identifiers found across profiles and drawn in the network | ● | ● | ● |
| **Evidence in** | Drop or paste anywhere: files, screenshots, chat exports, dump archives, text, many links at once | ● | ● | ● |
| | Untrusted files opened by a reader with no network and no secrets; text read from pictures; metadata kept | ● | ● | ● |
| | Chats become conversations with a name for every speaker (Telegram, XMPP, Tox, forum threads, CSV) | ● | ● | |
| | Dumps keep only the rows about your actor, with passwords masked | ● | ● | |
| | Branding: logos, avatars, banners, thread designs, advertisements, with look-alikes on other profiles pointed out | ● | ● | |
| **Evidence kept** | Every original hashed twice on arrival, encrypted under its own key, fetched back byte for byte | ● | ● | ● |
| | Sealing under a storage lock nobody can shorten or lift, the storage administrator included | ● | ● | ● |
| | Nothing a claim or a finished report rests on can be deleted; deleted items wait 30 days in a trash | ● | ● | ● |
| | Chain of custody for each exhibit, as a record you can download | | ● | ● |
| | Automatic encrypted backups to a folder you choose, verified, with a one-command restore | ● | ● | ● |
| **Analysis** | Claims graded on a fixed scale, with a ceiling worked out from the evidence, and a reason for every grade | ● | ● | ● |
| | Crews and networks, membership over time, group maps imported from rosters and staff lists | ● | ● | ● |
| | Payments between wallets with amount, asset, transaction id and time, on the timeline and the network | | ● | ● |
| | Accounts on forums as they were shown, changes of user ID with the reason they are still one account, and weak points in words | ● | ● | ● |
| | Timeline of events, evidence, accounts and ties | ● | ● | ● |
| | Typing signature, behaviour indicators with dated quotes, motivation | ● | ● | |
| | Competing explanations weighed against the same evidence; naming a real person needs a second reviewer | ● | ● | ● |
| | MITRE ATT&CK technique references on capabilities | ● | | |
| **Reports** | Full profile, attribution report and one-page summary as PDF/A, from a frozen, reviewed version | ● | ● | ● |
| | Custom reports: tick the parts, add pictures and stretches of chat as appendices, start from "Court bundle" or "SOC handover" | ● | ● | ● |
| | Evidence pack that a recipient verifies offline, signed by your installation | | ● | ● |
| | STIX 2.1 with indicators and techniques, indicator CSV for a SOC, profile CSV | ● | | ● |
| | Disclosure schedule listing every item with its state, reason and hash | | ● | |
| **Audit** | Every read, change, export and refusal in a hash-chained ledger, with who, when, from where | ● | ● | ● |
| | A master administrator who sees the whole log and exports it as a signed file anybody can check offline | ● | ● | ● |
| | Alerts for what matters: sign-in attacks, account changes, mass exports, failed integrity checks | ● | ● | ● |
| **Access** | Four roles, clearance by TLP, per-profile access lists, restricted sections for behaviour, ideology and identity | ● | ● | ● |
| | Password and authenticator code always; what you may not open does not exist for you | ● | ● | ● |
| **Other firms** | Compare profiles with other firms that run Correl8, side by side, and take or deny each entry. Off until your firm allows it | ● | ● | ● |
| | Your copy is yours: nothing a partner sends changes a profile, and "not adequate" from them is an opinion you can answer with "Keep ours" | ● | ● | ● |
| | Each connection carries only the actors and groups picked for it when its key was made | ● | ● | ● |
| | Direct connections with an access token, a separate shared secret and a key fingerprint that people compare. No server in the middle | ● | ● | ● |
| | TLP:AMBER+STRICT, TLP:RED and the restricted sections never leave. What one firm told two others counts as one source | ● | ● | ● |
| **Running it** | One installer with a security step; update, status and uninstall by the same script | ● | ● | ● |
| | A release package with a prebuilt image: no build tools needed | ● | ● | ● |
| | Health page, first steps on Home, a Help page and keyboard shortcuts | ● | ● | ● |
| | Light and dark, works on a phone | ● | ● | ● |

**What it is not.** Correl8 does not look anything up by itself: it never queries a blockchain, a forum or a chat service. Nothing leaves your machine unless your firm allows
[sharing with other firms](#share-with-other-firms), which is off until then, and a person sends it. It runs on one x86-64 machine with Docker, for one team. It is the place to keep, weigh and report what your people collect. [Know before you rely on it](#know-before-you-rely-on-it) lists its limits.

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

## Follow the money

Record who paid whom: amount, asset, chain, transaction and time. Paste a transaction and two addresses and the form fills itself. A payment sits on both timelines, is an arrow in the
network, and is printed in reports, CSV and STIX. It counts once accepted evidence shows it.

![Payments of an actor, with both ends named](docs/images/money.webp)

Every wallet says **whose it is**: the actor's own, or an exchange's, a mixer's, a payment service's, somebody else's. A deposit address at an exchange is never read as the actor's wallet, and
never links two people. Bitcoin, Ethereum, Monero, Tron, Solana, Litecoin, Bitcoin Cash and Lightning addresses are checked by their own checksum, so a typing slip is refused.

![An actor's identifiers, each with its holder](docs/images/accounts.webp)

## Forums, whose staff can be paid

A forum's administrator can change a user ID, rename an account, edit a post or sell all of that. So Correl8 keeps **what the forum showed, and on which day**, with the capture it was
read from, and never takes an ID for a person.

![An account on a forum whose user ID changed, with the reason it is held to be the same](docs/images/forums.webp)

- **An ID that changed is two sightings.** Both are found in search, and the page shows between which days it changed.
- **Say why it is still the same account.** A signed message or a payment from a known wallet can carry a grade. A join date or a word from staff carries a low one at most, and the
  database holds that.
- **Weak points are named** on the page and in the report, before somebody else names them: a change nobody explained, a key that changed, staff known to sell changes.
- **Saved pages can be looked at again.** Still there, changed or gone, with the day and who looked. Your sealed copy stays.

[docs/design/forums.md](docs/design/forums.md) has the whole design.

## Keep it, and prove it

Every original is hashed twice when it arrives, encrypted under a key of its own, and can be fetched back byte for byte. Sealing puts it under a lock nobody can lift. Nothing that a claim or a
finished report rests on can be deleted by anybody. What you do delete waits 30 days in a trash, out of sight, and can be restored.

| The custody of one exhibit | The trash |
|---|---|
| ![The custody record of a sealed exhibit](docs/images/custody.webp) | ![Deleted items, with who, when, why and the date they go](docs/images/trash.webp) |

Each exhibit carries its whole history: who took it in, who opened it, every report and pack it went into and who downloaded those. Download it as a custody record with row hashes, and a
disclosure schedule for the whole profile. A profile holds your case reference, legal basis and officer in the case, and an item your own exhibit number.

**Backups are made for you,** into a folder you choose, encrypted with your key and checked after they are written. One command brings a whole installation back on a new machine, locks and
audit log included.

## Reports

Standard reports are one click: a full profile, an attribution report, a single page, CSV, STIX 2.1 with indicators and ATT&CK techniques, an indicators CSV for a SOC, or an evidence pack. The
pack is signed by your installation, and whoever receives it checks it offline with the script inside. When you need something else, **build your own**, starting from "Court bundle",
"SOC handover" or nothing. Tick the parts you want, pick pictures, chats and texts as appendices, put them in order, and see the outline as you go. Everything beyond the standard parts
is off until you ask for it.

![The report builder, with chosen appendices and a live outline](docs/images/builder.webp)

| Take a stretch of a chat, or some of its speakers | What comes out |
|---|---|
| ![Choosing messages for an appendix](docs/images/messages.webp) | ![Pages of a finished custom report](docs/images/report.webp) |

Every report carries its label, its review, the hash of the version it came from and the register of its evidence. A custom one also prints that it is a selection, and what was left out.

## Share with other firms

Several teams often know pieces of the same actor. Each keeps its own Correl8, and connects directly to those it trusts: no server in the middle, no shared database.

**It is off until your firm allows it.** Only the master administrator turns it on, with a fresh code. **A key carries only what it was made for:** when you connect a firm you pick the
actors and groups that may be shared with it, a group alone or with its members, and up to which TLP label. Nothing picked, nothing leaves. After that, each profile is still sent by a
person, who sees what goes before it does.

![Three firms side by side on one actor: what we have, what each of the others has, and what to decide](docs/images/sharing.webp)

What another firm shares never touches your profiles. It is put beside them, one column for each firm, and what looks like a profile of yours is flagged. Add an entry, deny it with a reason,
offer your own, and see what they made of it. **If they say that your profile is not adequate, you read why and keep yours.** They are told, and nothing of yours changes. The database
refuses it, not only the code.

| What keeps it safe | |
|---|---|
| Access | An invitation with a token, and apart from it a shared secret that is never sent. Both are spent once the firms are connected. Every call is sealed with a key the two sides agreed on, on top of HTTPS |
| Who it is | People at both firms compare a key fingerprint before anything flows. Each statement is signed, numbered and kept with its hash |
| What never leaves | TLP:AMBER+STRICT and TLP:RED, behaviour, ideology, attribution and identity, the evidence itself, notes, and the names of your people |
| What you take in | It comes without a grade and rests on a text that says who told you. What began with one firm is one source, whoever passed it on |

| The API access console | What leaves, before it does |
|---|---|
| ![Connections to other firms, with state, limit and key](docs/images/partners.webp) | ![The preview of a share, entry by entry](docs/images/sharing-send.webp) |

A firm that nobody can reach from outside can still take part: it joins, and calls the others. [docs/design/partners.md](docs/design/partners.md) has the whole design and what was decided against.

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
| ![The state of each service](docs/images/health.webp) **Health.** Storage lock, file reader, ledger, keys and backups. | ![The sign-in page](docs/images/sign-in.webp) **Sign-in.** Password and a code, always. |
| ![The Help page](docs/images/help.webp) **Help.** The flow in six steps, the words, every shortcut. Press `?`. | ![The list of users](docs/images/users.webp) **Users.** Roles, clearance, last sign-in, and who the master is. |

</details>

## The whole audit log

The person who answers for the system sees all of it. Every read, change, export and refused request is a row: who, when, what, from where, in which session. The **master administrator**
reads every row whole, also of cases they may not open, and each reading is itself a row. Ready-made views answer the usual questions: sign-ins, exports and downloads, deletions, changes to
accounts, refusals.

![The activity log, with its views and the check of its integrity](docs/images/activity.webp)

The log leaves the screen as a signed file. `correl8 ledger export`, or Export on Activity, writes a ZIP with every row, the locked anchors and a script that recomputes the chain on any
computer, with no Correl8 needed. Administrators are alerted to what matters: a locked sign-in, a change to an administrator, many exports or deletions by one person, a failed check.

## Built to be doubted

- **Sealed means sealed.** Evidence and reports sit under a storage lock that nobody can shorten, the storage administrator included.
- **Everything leaves a trace.** The ledger is hash-chained and checked against copies in locked storage, made within two minutes of a row that matters. It says how many rows are not yet protected.
- **Signed hand-over.** Packs and exports carry the signature of your installation, whose fingerprint is on the cover of every report.
- **The rules are in the database,** not only in the code: an author cannot review their own work, a possible cannot support a grade, and Correl8's own output never counts as evidence.
- **What you may not open does not exist.** No name, count or error gives a closed profile away.
- **Encrypted at rest,** each file under its own key, and the server refuses to start with the wrong one. Sign-in always takes a second factor.

Version 0.3 has not been audited by anybody outside the project. [SECURITY.md](SECURITY.md) says what is known and how to report a problem.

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
V=0.6.0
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
| `./install.sh --uninstall` | Names what goes, asks twice, then destroys the program's data, sealed evidence included. It only touches the installation of its own folder |

`./install.sh --help` lists the options for installing without being asked.

> **Keep a copy of `CORREL8_KEK` from `.env` somewhere safe, apart from the backups.** Without that key no stored file and no backup can ever be opened. The installer prints the key's
> check value at that question: write it on the copy. Settings, Health shows the value the database expects.

The first administrator is the **master administrator**: the one who reads the whole audit log and whom no other administrator can demote.

<details>
<summary><b>What runs, and what each part can see</b></summary>

| Container | Does | Sees |
|---|---|---|
| `app` | The API and the portal | Database (as a role that can only add to the ledger), storage, key |
| `worker` | Queued work and the daily upkeep | The same |
| `parser` | Opens untrusted files | No network, no secrets, only the shared spool |
| `backup` | Makes and checks the backups | Database, storage, key, and the backup folder |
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
| `correl8 create-user`, `unlock-user`, `reset-user` | Makes an account and prints its sign-in details once; opens one that wrong codes have locked; gives one new sign-in details |
| `correl8 master --email ...` | Makes somebody a master administrator, or with `--remove` takes that away. Run it in the migrate container: `docker compose run --rm migrate correl8 master ...` |
| `correl8 backup run`, `list`, `verify` | Makes a backup now, lists them, reads the newest from end to end. Run them in the `backup` container |
| `correl8 evidence verify --all` | Hashes every stored file again and records the result |
| `correl8 ledger export --out -` | Writes the ledger, or part of it, as a signed ZIP that is checked without Correl8. From the install folder: `docker compose exec -T app correl8 ledger export --out - > ledger.zip` |
| `correl8 serve`, `worker`, `parser` | The three services |
| `correl8 ledger verify` | Recomputes the ledger and compares it with its anchors. Exit 1 if anything was changed |
| `correl8 ledger anchor` | Copies the head of the ledger to locked storage |
| `correl8 policy load FILE` | Loads a new edition of the rules reports are held to |
| `correl8 rotate-keys` | Wraps every file key again under a new `CORREL8_KEK` and `CORREL8_KEK_ID`. Run it in the migrate container. It lists anything that did not open: keep the old key while it lists any |
| `correl8 demo` | Fills an empty database with the invented case |

</details>

## Know before you rely on it

- **The typing signature has never been measured on real writing.** Until an administrator calibrates it on accounts whose owner is known, every comparison answers "inconclusive".
- **Backups are made for you, and moving them off the machine is yours to do.** Copy the backup folder to another disk now and then, and keep the key apart from it: without the key nobody can open a backup, and neither can you. Anything deleted stays in older backups until they are thinned out.
- **The app holds the storage root credential.** The lock holds against it, but unsealed material does not have that protection. Give it a narrower one if the machine is shared.
- **Link capture is off** unless `CORREL8_CAPTURE_PROXY` points at a separate exit (an `http://` proxy) and Playwright with Chromium is installed. Without it a link is kept as a reference.
- **Behind a reverse proxy, set `CORREL8_TRUSTED_PROXIES=1`** (the installer does when you choose that). Without it every request is recorded with the proxy's address, and Settings, Health says so.
- **Rows written since the last locked copy of the ledger** could be cut or rewritten by whoever holds the database owner's password. That window is minutes, and its size is shown.
- **A damaged file in the backup folder stops a restore** of every backup that holds it, and says which file. Keep a second copy of the folder on another disk.
- **MinIO must stay on its private network.** The release used here has known holes, which [SECURITY.md](SECURITY.md) names.
- **It names suspects and holds other people's data.** Have a lawful basis and a policy before the first real case. Nothing here is legal advice.

## Develop

Python 3.12 or later, FastAPI, Postgres 16, S3 with object lock, React and TypeScript. The identifier vocabulary is shared with [NocTORnal](https://github.com/dboudreau00/NocTORnal).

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
