# Correl8 @VERSION@: installing

You need an x86-64 computer with Linux, or Windows with WSL2 (type these commands in the Ubuntu window, and keep the folder
in your Linux home, not under /mnt/c). At least 2 GB of memory (8 GB recommended) and 5 GB of free disk.

## 1. Docker, once

On Ubuntu:

    sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2
    sudo usermod -aG docker $USER

Close the terminal and open a new one.

## 2. Install

    ./install.sh

It asks who should reach Correl8, where backups go, has you confirm that you have stored a copy of the key, and creates the
first administrator. To look around with an invented case first: `./install.sh --demo` (a throwaway, remove it before real work).

## 3. Later

    ./install.sh --status       what is running, and when the last backup was
    ./install.sh --configure    change the address, port or backup settings
    ./install.sh --uninstall    remove it and destroy its data

**Update:** download the new release into the same place, check it, unpack it over this folder (`tar xzf correl8-NEW.tar.gz`,
from the folder above this one), then `./install.sh --update`. It makes a backup first. Your `.env` and your data stay.

## 4. Backups, and a new machine

Backups are made by themselves, encrypted, into the folder you chose. Copy that folder to another disk or machine now and then. Settings, Health
in the portal shows the last backup and the last check, and administrators get an alert when one fails or is late. Anything deleted from
Correl8 leaves the backups when the oldest of them are thinned out.

    docker compose exec backup correl8 backup run       make one now
    docker compose exec backup correl8 backup list      what there is
    docker compose exec backup correl8 backup verify    read the newest from end to end

To move to a new machine, or after this one is lost: unpack Correl8 there, bring a copy of the backup folder, and run

    ./install.sh --restore FOLDER

It asks for the key you stored. Everything comes back: cases, evidence with its locks, reports, accounts and the audit log.

If only the database was lost and the stored files are still here, stop `app`, `worker` and `backup`, and run
`docker compose run --rm -v FOLDER:/restore:ro migrate correl8 restore /restore --keep-storage`.

**Keep this folder.** Its `.env` holds the key and the passwords. Without the key no stored file can ever be opened.

Source code and licence (AGPL-3.0): https://github.com/dboudreau00/Correl8
