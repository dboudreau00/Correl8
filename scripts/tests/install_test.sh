#!/usr/bin/env bash
# Tests of install.sh with Docker stubbed: arguments, checks, the run that cannot ask, and running it twice.
#   bash scripts/tests/install_test.sh
# The real installation is tested by the image job in CI.
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd -P)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
PASSED=0 FAILED=0
export CORREL8_SETTLE_SECONDS=0
# A port nothing else uses, so that a Correl8 already running here does not fail the tests.
export CORREL8_PORT=47180

# -- a Docker that keeps its state in files ------------------------------------------------------------------------
mkdir "$WORK/bin"
cat > "$WORK/bin/docker" <<'STUB'
#!/usr/bin/env bash
echo "$*" >> "$STUB/calls"
case "$*" in
  "info") [ ! -f "$STUB/down" ] || { echo "Cannot connect to the Docker daemon" >&2; exit 1; } ;;
  *"{{.MemTotal}}"*) echo 16000000000 ;;
  *"{{.DockerRootDir}}"*) echo /var/lib/docker ;;
  "info "*) echo null ;;
  "compose version --short") cat "$STUB/version" 2>/dev/null || echo 2.40.3 ;;
  "image inspect"*) exit 0 ;;
  "volume inspect"*) [ -f "$STUB/volume" ] ;;
  "ps -a --filter label=com.docker.compose.project.working_dir="*) cat "$STUB/called" 2>/dev/null || true ;;
  "ps -a --filter label=com.docker.compose.project="*) cat "$STUB/from" 2>/dev/null || true ;;
  "volume ls"*) [ ! -f "$STUB/volume" ] || echo correl8_database ;;
  "ps -q --filter"*) [ ! -f "$STUB/up" ] || echo c0ffee ;;
  "ps --filter"*) [ ! -f "$STUB/up" ] || echo "127.0.0.1:$(cat "$STUB/up")->8080/tcp" ;;
  *"backup list"*) [ ! -f "$STUB/nothing" ] || { echo "There is no backup in /restore."; exit 1; }
    opens="opens with the "; grep -q 'KEK=wwww' "$STUB_DIR/.env" 2>/dev/null && opens="NEEDS ANOTHER KEY, "
    case $* in *--env-file*) ;; *) opens="" ;; esac
    echo "  2027-01-01T120000Z       5 files      1.2 MB   ledger row 9   ${opens}key k7" ;;
  *"correl8 restore"*) [ ! -f "$STUB/refuse" ] || { echo "This installation already holds data" >&2; exit 1; }; echo 1 > "$STUB/admins"; echo "Restored from backup" ;;
  *"backup status"*) echo "Last backup     Made on 2027-01-01" ;;
  *"backup run"*) [ ! -f "$STUB/full" ] || { echo "The backup folder is full." >&2; exit 1; } ;;
  *"--status running backup"*) [ -f "$STUB/asleep" ] || echo beef ;;
  run*"correl8 setup"*) cat <<'ENV'
POSTGRES_PASSWORD=stub-owner
CORREL8_APP_PASSWORD=stub-app
MINIO_ROOT_USER=stub-user
MINIO_ROOT_PASSWORD=stub-storage
CORREL8_KEK=stub-key-not-a-key
CORREL8_BASE_URL=http://localhost:8080
ENV
    ;;
  run*) exit 0 ;;
  *" ps -a --format"*worker) [ ! -f "$STUB/crash" ] || echo "Restarting (1) 2 seconds ago" ;;
  *" config --services") printf 'app\nworker\n' ;;
  *" up -d"*"postgres minio") touch "$STUB/volume" ;;
  *" up -d"*) touch "$STUB/volume"; sed -n 's/^CORREL8_PORT=//p' "$STUB_DIR/.env" > "$STUB/up" ;;
  *"FROM app_user WHERE role"*) cat "$STUB/admins" 2>/dev/null || echo 0 ;;
  *"FROM app_user"*) cat "$STUB/admins" 2>/dev/null || echo 0 ;;
  *"create-user"*) echo 1 > "$STUB/admins"; echo "  Temporary password  stub-temporary" ;;
  *) exit 0 ;;
esac
STUB
cat > "$WORK/bin/uname" <<'STUB'
#!/usr/bin/env bash
case $1 in -s) echo Linux ;; -m) cat "$STUB/arch" 2>/dev/null || echo x86_64 ;; esac
STUB
chmod +x "$WORK/bin/docker" "$WORK/bin/uname"

# -- helpers --------------------------------------------------------------------------------------------------------
N=0
fresh() { # a folder that looks like an unpacked release, and a clean stub
  N=$((N + 1))
  export STUB=$WORK/state$N STUB_DIR=$WORK/install$N
  mkdir -p "$STUB" "$STUB_DIR" "$WORK/home$N"
  export HOME=$WORK/home$N
  cp "$ROOT/install.sh" "$ROOT/compose.yml" "$STUB_DIR/"
  chmod 755 "$STUB_DIR"
}
run() { # run ARGS... -> OUT, CODE
  OUT=$(PATH="$WORK/bin:$PATH" timeout 60 bash "$STUB_DIR/install.sh" "$@" </dev/null 2>&1); CODE=$?
}
check() { # check "what" command...
  local what=$1; shift
  if "$@"; then PASSED=$((PASSED + 1)); else FAILED=$((FAILED + 1)); printf 'FAIL: %s\n      exit %s\n%s\n' "$what" "$CODE" "$OUT" >&2; fi
}
code() { [ "$CODE" = "$1" ]; }
says() { case $OUT in *"$1"*) ;; *) return 1 ;; esac; }
never_says() { ! says "$1"; }
called() { grep -q -- "$1" "$STUB/calls" 2>/dev/null; }
times() { grep -c -- "$1" "$STUB/calls" 2>/dev/null || true; }
env_is() { grep -qx -- "$1" "$STUB_DIR/.env"; }
file_mode() { [ "$(stat -c %a "$1")" = "$2" ]; }
ready=(--yes --key-saved --email first@example.test --name "First Person")

# -- arguments ------------------------------------------------------------------------------------------------------
fresh
run --help;                               check "help exits 0" code 0;                 check "help names --demo" says "--demo"
run --nonsense;                           check "unknown option" code 2
run --port 70000;                         check "port out of range" code 2
run --port;                               check "port without value" code 2
run --base-url http://correl8.example.org; check "plain http is never offered" code 2; check "says https" says "HTTPS"
run --bind 0.0.0.0;                       check "every network is not offered" code 2
run --backup-keep 0;                      check "keep at least one" code 2
run --email nobody;                       check "bad email" code 2
run --demo --base-url https://c.example.org; check "demo stays on this machine" code 2
check "none of those touched docker" test ! -e "$STUB/calls"

# -- checks ---------------------------------------------------------------------------------------------------------
fresh; echo aarch64 > "$STUB/arch";       run "${ready[@]}"; check "ARM is refused" code 1;  check "says x86-64" says "x86-64"
fresh; touch "$STUB/down";                run "${ready[@]}"; check "daemon down" code 1;     check "says how to start" says "not running"
fresh; echo 2.5.0 > "$STUB/version";      run "${ready[@]}"; check "old compose" code 1;     check "says too old" says "too old"
fresh; mkdir "$WORK/nodocker"
for tool in bash id dirname uname sed awk grep cat rm; do ln -sf "$(command -v $tool)" "$WORK/nodocker/$tool"; done
ln -sf "$WORK/bin/uname" "$WORK/nodocker/uname"
OUT=$(PATH="$WORK/nodocker" "$WORK/nodocker/bash" "$STUB_DIR/install.sh" --yes </dev/null 2>&1); CODE=$?
check "no docker" code 1;                 check "says how to get it" says "apt-get install"
fresh; touch "$STUB/volume";              run "${ready[@]}"; check "data without .env is refused" code 1
check "and no new secrets" test ! -e "$STUB_DIR/.env"
if command -v python3 >/dev/null 2>&1; then
  python3 -c 'import socket,time
s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("127.0.0.1", 0)); s.listen(8)
print(s.getsockname()[1], flush=True); time.sleep(20)' > "$WORK/port" &
  listener=$!
  for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$WORK/port" ] && break; sleep 0.3; done
  fresh; run "${ready[@]}" --port "$(cat "$WORK/port")"; check "taken port" code 1; check "says so" says "in use"
  kill "$listener" 2>/dev/null
fi

# -- the run that cannot ask -----------------------------------------------------------------------------------------
fresh; run --yes --email first@example.test --name First
check "stops until the key is confirmed" code 3
check "says why" says "key has not been confirmed"
check ".env is written" test -f "$STUB_DIR/.env"
check ".env is private" file_mode "$STUB_DIR/.env" 600
check "the stack was not started" test ! -f "$STUB/volume"
run "${ready[@]}"
check "then it installs" code 0
check "secrets made once" test "$(times 'correl8 setup')" = 1
check "backup folder made" test -d "$HOME/correl8-backups"
check "backup folder private" file_mode "$HOME/correl8-backups" 700
check "backup defaults" env_is CORREL8_BACKUP_EVERY_HOURS=24
check "keep default" env_is CORREL8_BACKUP_KEEP=14
check "this machine only" env_is CORREL8_BIND=127.0.0.1
check "no proxy trusted" env_is CORREL8_TRUSTED_PROXIES=0
check "the temporary password is shown" says "stub-temporary"
for secret in stub-owner stub-app stub-storage stub-key-not-a-key; do check "never prints $secret" never_says "$secret"; done
check "says when backups are made" says "every 24 hours, 14 copies kept"

# -- twice ------------------------------------------------------------------------------------------------------------
before=$(cat "$STUB_DIR/.env")
run "${ready[@]}"
check "second run succeeds" code 0
check "says installed" says "already installed"
check "no second administrator" test "$(times create-user)" = 1
check "no new secrets" test "$(times 'correl8 setup')" = 1
check ".env untouched" test "$before" = "$(cat "$STUB_DIR/.env")"
run --yes --port 9999;                    check "a changed setting needs --configure" code 2
run --yes --configure --port 9999;        check "configure changes it" code 0; check "port written" env_is CORREL8_PORT=9999
check "base url follows" env_is CORREL8_BASE_URL=http://localhost:9999

run --status;                             check "status" code 0; check "says when the last backup was" says "Last backup     Made on"
run --update;                             check "updates" code 0; check "makes a backup first" called "backup run"
check "stops the backup service for it" called "stop app worker parser backup"
touch "$STUB/full"; ups=$(times ' up -d'); run --update
check "no backup, no update" code 1; check "says why" says "folder is full"; check "nothing was restarted" test "$(times ' up -d')" = "$ups"
run --update --no-backups;                check "unless that is accepted" code 0

# -- an installation from before there were backups ------------------------------------------------------------------
fresh; run "${ready[@]}"
sed -i '/BACKUP/d;/CONFIGURED/d' "$STUB_DIR/.env"
run --update;                             check "it updates" code 0; check "says backups are off" says "backups are OFF"
check "and makes none" test "$(times 'backup run')" = 0
run --status;                             check "status says so too" says "OFF (./install.sh --configure turns them on)"
check "nothing was turned on behind their back" test "$(grep -c BACKUP "$STUB_DIR/.env")" = 0
run --yes --key-saved --configure;        check "configure turns them on" code 0; check "every day" env_is CORREL8_BACKUP_EVERY_HOURS=24
check "in a folder that is there" test -d "$HOME/correl8-backups"

# -- a new machine -----------------------------------------------------------------------------------------------------
A_KEY=$(printf 'k%.0s' $(seq 43))= WRONG=$(printf 'w%.0s' $(seq 43))=
fresh; mkdir "$WORK/copy"; run --restore "$WORK/copy" --yes
check "a restore needs the key" code 3;   check "and makes nothing without" test ! -e "$STUB_DIR/.env"
CORREL8_KEK=short run --restore "$WORK/copy" --yes;    check "something that is no key" code 2; check "no .env from it" test ! -e "$STUB_DIR/.env"
CORREL8_KEK=$WRONG run --restore "$WORK/copy" --yes;   check "the wrong key" code 1; check "says so" says "not the key this backup was made under"
check "leaves no .env behind" test ! -e "$STUB_DIR/.env"; check "starts nothing" test "$(times ' up -d')" = 0
check "and makes no volumes" test "$(times '^compose.* run ')" = 0
CORREL8_KEK=$A_KEY run --restore "$WORK/copy" --yes;   check "restores" code 0; check "says so" says "Restored. Open"
check "with the key given" env_is "CORREL8_KEK=$A_KEY"; check "under the name it had" env_is CORREL8_KEK_ID=k7
check "never prints the key" never_says "$A_KEY"
check "backups go on" env_is CORREL8_BACKUP_EVERY_HOURS=24
check "the backup is only read" called "copy:/restore:ro"
check "no second administrator is made" test "$(times create-user)" = 0
run --restore "$WORK/copy" --yes;         check "not over a running one" code 1; check "says so" says "running here"
fresh; mkdir -p "$WORK/copy/abc/runs/2027-01-01T120000Z"
CORREL8_KEK=$A_KEY run --restore "$WORK/copy/abc/runs/2027-01-01T120000Z/" --yes
check "one backup of several" code 0;     check "with the files it shares" called "correl8 restore /restore/runs/2027-01-01T120000Z"
fresh; touch "$STUB/refuse"; CORREL8_KEK=$A_KEY run --restore "$WORK/copy" --yes
check "a restore that fails is a failure" code 1; check "the app is not started" test "$(times ' up -d')" = 1
rm "$STUB/refuse"; run --restore "$WORK/copy" --yes;   check "and can be run again" code 0
fresh; touch "$STUB/nothing"; CORREL8_KEK=$A_KEY run --restore "$WORK/copy" --yes; check "a folder with no backup" code 1
fresh; run --restore "$WORK/nowhere";     check "no such folder" code 2
fresh; touch "$STUB/volume"; CORREL8_KEK=$A_KEY run --restore "$WORK/copy" --yes; check "data without .env" code 1; check "no new secrets" test ! -e "$STUB_DIR/.env"
run --restore "$WORK/copy" --demo;        check "not with --demo" code 2

# -- a demonstration, then the real thing ----------------------------------------------------------------------------
fresh; run --demo --yes;                  check "demo installs" code 0;   check "demo has no backups" env_is CORREL8_BACKUP_EVERY_HOURS=0
rm "$STUB/volume" "$STUB/up"
run "${ready[@]}";                        check "then a real install" code 0; check "backups are on again" env_is CORREL8_BACKUP_EVERY_HOURS=24
check "no longer marked as a demonstration" env_is CORREL8_CONFIGURED=1

# -- other answers --------------------------------------------------------------------------------------------------
fresh; run "${ready[@]}" --base-url https://correl8.example.org/
check "behind a proxy" code 0;            check "proxy trusted" env_is CORREL8_TRUSTED_PROXIES=1
check "address kept" env_is CORREL8_BASE_URL=https://correl8.example.org
check "still bound to this machine" env_is CORREL8_BIND=127.0.0.1
check "prints the proxy line" says "proxy_pass http://127.0.0.1:47180;"
fresh; run "${ready[@]}" --bind 192.0.2.7; check "plain http on the network is refused" code 2
fresh; run "${ready[@]}" --backup-every 0; check "backups off needs saying so" code 3
fresh; run "${ready[@]}" --no-backups;    check "backups off, said" code 0; check "written" env_is CORREL8_BACKUP_EVERY_HOURS=0
fresh; mkdir -m 755 "$WORK/open$N"; run "${ready[@]}" --backup-dir "$WORK/open$N"
check "a folder others can read is refused" code 2
fresh; mkdir -m 700 "$WORK/full$N"; touch "$WORK/full$N/holiday.jpg"; run "${ready[@]}" --backup-dir "$WORK/full$N"
check "a folder with other things in it is refused" code 2
fresh; run "${ready[@]}" --backup-dir "$STUB_DIR/backups"; check "not inside the install folder" code 2
fresh; run "${ready[@]}" --backup-dir /var/lib/docker/volumes/x; check "not inside docker's storage" code 2
fresh; chmod 777 "$STUB_DIR"; run "${ready[@]}"; check "world-writable folder is closed" code 0; check "closed" file_mode "$STUB_DIR" 775

# -- a part that will not stay up ------------------------------------------------------------------------------------
fresh; touch "$STUB/crash";               run "${ready[@]}"; check "a crash loop is reported" code 1
check "says so" says "did not start properly"; check "no administrator made" test "$(times create-user)" = 0

# -- removing ---------------------------------------------------------------------------------------------------------
fresh; run "${ready[@]}"
run --uninstall --yes;                    check "removing needs more than --yes" code 3
check "nothing removed" test "$(times ' down ')" = 0
run --uninstall --yes --delete-everything; check "removes when meant" code 0; check "down -v" called "down -v"
check ".env is kept" test -f "$STUB_DIR/.env"
check "says what goes" says "correl8_database"
fresh; run --uninstall --yes --delete-everything; check "a folder that installed nothing removes nothing" code 2
check "nothing removed" test "$(times ' down ')" = 0

# -- two installations on one machine ---------------------------------------------------------------------------------
fresh; first=$STUB_DIR; run "${ready[@]}"
fresh; export COMPOSE_PROJECT_NAME=second; run "${ready[@]}"; unset COMPOSE_PROJECT_NAME
check "the name is kept" env_is COMPOSE_PROJECT_NAME=second
: > "$STUB/calls"; run --uninstall --yes --delete-everything
check "a new terminal removes the same one" called "compose -p second"; check "and no other" test "$(times '-p correl8')" = 0
COMPOSE_PROJECT_NAME=other run --status; check "another name from the shell is refused" code 2
fresh; run "${ready[@]}"; echo "$first" > "$STUB/from"; sed -i 's/^CORREL8_KEK=.*/CORREL8_KEK=stub-key-of-another/' "$STUB_DIR/.env"; : > "$STUB/calls"
for what in --uninstall --update --configure --status; do
  sure=(--yes); [ "$what" != --uninstall ] || sure+=(--delete-everything)
  run "$what" "${sure[@]}"; check "$what leaves another folder's installation alone" code 2
done
check "nothing touched" test "$(times 'compose -p')" = 0; check "says where" says "$first"
echo "$WORK/gone" > "$STUB/from"; run --status; check "a folder that was moved still works" code 0
fresh; run "${ready[@]}"; sed -i '/^COMPOSE_PROJECT_NAME=/d' "$STUB_DIR/.env"; echo older > "$STUB/called"
run --yes --update; check "an installation from before finds its name" env_is COMPOSE_PROJECT_NAME=older

# -- an update without the backup it promises --------------------------------------------------------------------------
fresh; run "${ready[@]}"; touch "$STUB/asleep"; : > "$STUB/calls"
run --yes --update; check "stops when no backup can be made" code 1; check "nothing stopped" test "$(times 'stop app')" = 0
run --yes --update --no-backups; check "goes on when told to" code 0

# -- a disk that is full when a setting is written ----------------------------------------------------------------------
fresh; run "${ready[@]}"; before=$(cat "$STUB_DIR/.env")
printf '#!/usr/bin/env bash\necho "No space left on device" >&2; exit 1\n' > "$WORK/bin/mv"; chmod +x "$WORK/bin/mv"
run --yes --configure --backup-every 6; rm "$WORK/bin/mv"
check "says so" says "left as it was"; check "the key is still there" test "$(cat "$STUB_DIR/.env")" = "$before"
check "and nothing beside it" test -z "$(ls "$STUB_DIR"/.env.tmp* 2>/dev/null)"

echo "$PASSED passed, $FAILED failed"
[ "$FAILED" = 0 ]
