#!/usr/bin/env bash
# Installs, updates and removes Correl8 on one machine with Docker. Run `./install.sh --help`.
#
# It works from a release package (a published image) and from a git checkout (the image is built here): the difference is
# whether a Dockerfile lies beside it. Written for bash 3.2 and later.
#
# What it writes: .env beside this file (mode 600), the backup folder, and what Docker creates for the compose project.
# Secrets are made inside the Correl8 image and go straight into .env. Nothing here prints one from that file.
set -euo pipefail

DIR=$(cd "$(dirname "$0")" && pwd -P)
ENV_FILE=$DIR/.env
SOURCE_URL=https://github.com/dboudreau00/Correl8
KEY_PHRASE="I have saved the key"
TMP_ENV=""

say() { printf '%s\n' "$*"; }
warn() { printf 'Warning: %s\n' "$*" >&2; }
die() { printf '%s\n' "$1" >&2; exit "${2:-1}"; }
head1() { printf '\n== %s\n' "$*"; }

usage() {
  cat <<'EOF'
Usage: ./install.sh [options]

With no options it installs Correl8, asking what it needs. Run it again at any time: it changes nothing that is already set up.

What to do
  --demo                 install with the invented demonstration case instead of your own administrator
  --configure            show the security settings of an installation and change them
  --update               fetch or build the new version, update the database and restart; data is kept, and a backup is made first
  --status               say what is running, how it is set up, and when the last backup was
  --restore FOLDER       on a new machine: install, and put the newest backup in FOLDER back (or one backup, FOLDER/.../runs/TIME)
  --uninstall            remove Correl8 and destroy its data (asks twice)
  --help                 this text

Answers, for a run that cannot ask (each also has an environment variable)
  --yes                  never ask; use defaults and the values given here
  --email ADDRESS        first administrator's email            CORREL8_ADMIN_EMAIL
  --name "NAME"          first administrator's name             CORREL8_ADMIN_NAME
  --port N               port of the portal (default 8080)      CORREL8_PORT
  --local                only this machine can reach Correl8 (default)
  --base-url https://..  other machines reach it through your HTTPS reverse proxy at this address   CORREL8_BASE_URL
  --bind ADDRESS         with --base-url, the address the proxy connects to (default 127.0.0.1)     CORREL8_BIND
  --backup-dir FOLDER    where backups go (default ~/correl8-backups)       CORREL8_BACKUP_DIR
  --backup-every HOURS   how often (default 24; 0 turns backups off)        CORREL8_BACKUP_EVERY_HOURS
  --backup-keep N        how many copies to keep (default 14)               CORREL8_BACKUP_KEEP
  --no-backups           turn automatic backups off and accept the risk; with --update, do not make one first
  --key-saved            you have a copy of CORREL8_KEK stored apart from this machine and the backups   CORREL8_KEY_SAVED=1
  --delete-everything    with --uninstall and --yes: really destroy the data
  With --restore, the key of the backup is asked for. A run that cannot ask reads it from the environment       CORREL8_KEK

Exit codes: 0 done, 1 refused or failed, 2 a wrong option or value, 3 stopped until you confirm or answer something.
EOF
}

# -- arguments ----------------------------------------------------------------------------------------------------

ACTION=install
YES=0
DEMO=0
NO_BACKUPS=0
DELETE_EVERYTHING=0
# What was given now (flag or environment). Empty means "not given": the value in .env, or the default, stands.
IN_EMAIL=${CORREL8_ADMIN_EMAIL:-}
IN_NAME=${CORREL8_ADMIN_NAME:-}
IN_PORT=${CORREL8_PORT:-}
IN_BASE_URL=${CORREL8_BASE_URL:-}
IN_BIND=${CORREL8_BIND:-}
IN_BACKUP_DIR=${CORREL8_BACKUP_DIR:-}
IN_BACKUP_EVERY=${CORREL8_BACKUP_EVERY_HOURS:-}
IN_BACKUP_KEEP=${CORREL8_BACKUP_KEEP:-}
IN_KEY_SAVED=${CORREL8_KEY_SAVED:-}
IN_LOCAL=0
IN_KEK=${CORREL8_KEK:-}
RESTORE_FROM=""

need_value() { [ "$1" -ge 2 ] || die "$2 needs a value. See ./install.sh --help" 2; }

while [ $# -gt 0 ]; do
  case $1 in
    --help|-h) usage; exit 0 ;;
    --demo) DEMO=1 ;;
    --yes|-y) YES=1 ;;
    --configure) ACTION=configure ;;
    --update) ACTION=update ;;
    --status) ACTION=status ;;
    --uninstall) ACTION=uninstall ;;
    --restore) need_value $# "$1"; ACTION=restore; RESTORE_FROM=$2; shift ;;
    --delete-everything) DELETE_EVERYTHING=1 ;;
    --local) IN_LOCAL=1 ;;
    --no-backups) NO_BACKUPS=1; IN_BACKUP_EVERY=0 ;;
    --key-saved) IN_KEY_SAVED=1 ;;
    --email) need_value $# "$1"; IN_EMAIL=$2; shift ;;
    --name) need_value $# "$1"; IN_NAME=$2; shift ;;
    --port) need_value $# "$1"; IN_PORT=$2; shift ;;
    --base-url) need_value $# "$1"; IN_BASE_URL=$2; shift ;;
    --bind) need_value $# "$1"; IN_BIND=$2; shift ;;
    --backup-dir) need_value $# "$1"; IN_BACKUP_DIR=$2; shift ;;
    --backup-every) need_value $# "$1"; IN_BACKUP_EVERY=$2; shift ;;
    --backup-keep) need_value $# "$1"; IN_BACKUP_KEEP=$2; shift ;;
    *) die "There is no option $1. See ./install.sh --help" 2 ;;
  esac
  shift
done

# compose lets the shell's environment override .env. .env is the record of this installation, so the shell's copies go.
unset CORREL8_ADMIN_EMAIL CORREL8_ADMIN_NAME CORREL8_PORT CORREL8_BASE_URL CORREL8_BIND CORREL8_BACKUP_DIR \
  CORREL8_BACKUP_EVERY_HOURS CORREL8_BACKUP_KEEP CORREL8_KEY_SAVED CORREL8_TRUSTED_PROXIES CORREL8_KEK CORREL8_KEK_ID \
  CORREL8_KEK_RETIRED POSTGRES_PASSWORD CORREL8_APP_PASSWORD MINIO_ROOT_USER MINIO_ROOT_PASSWORD COMPOSE_FILE

INTERACTIVE=0
if [ "$YES" = 0 ] && [ -t 0 ] && [ -t 1 ]; then INTERACTIVE=1; fi

is_digits() { case $1 in ''|*[!0-9]*) return 1 ;; esac; }
valid_number() { is_digits "$1" && [ ${#1} -le 6 ]; }
valid_port() { valid_number "$1" && [ "$((10#$1))" -ge 1 ] && [ "$((10#$1))" -le 65535 ]; }
valid_url() { printf '%s' "$1" | grep -Eq '^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?/?$'; }
valid_email() { printf '%s' "$1" | grep -Eq '^[^@[:space:]]+@[^@[:space:]]+$'; }
valid_bind() {
  printf '%s' "$1" | grep -Eq '^((25[0-5]|2[0-4][0-9]|1?[0-9]?[0-9])\.){3}(25[0-5]|2[0-4][0-9]|1?[0-9]?[0-9])$' && [ "$1" != 0.0.0.0 ]
}

[ -z "$IN_PORT" ] || valid_port "$IN_PORT" || die "The port must be a number from 1 to 65535, not '$IN_PORT'." 2
if [ -n "$IN_BASE_URL" ]; then
  case $IN_BASE_URL in
    # The plain address this script itself writes for use on one machine.
    http://localhost|http://localhost:*) IN_LOCAL=1; IN_BASE_URL="" ;;
    *) valid_url "$IN_BASE_URL" || die "Correl8 is only offered to other machines over HTTPS. Give an address such as https://correl8.example.org, not '$IN_BASE_URL'." 2 ;;
  esac
fi
IN_BASE_URL=${IN_BASE_URL%/}
[ "$IN_LOCAL" = 0 ] || [ -z "$IN_BASE_URL" ] || die "Give --local or --base-url, not both." 2
[ -z "$IN_BIND" ] || valid_bind "$IN_BIND" || die "--bind takes one IPv4 address of this machine, such as 127.0.0.1. Not '$IN_BIND'; 0.0.0.0 (every network) is not offered." 2
[ -z "$IN_BACKUP_EVERY" ] || valid_number "$IN_BACKUP_EVERY" || die "--backup-every is a number of hours, not '$IN_BACKUP_EVERY'." 2
if [ -n "$IN_BACKUP_KEEP" ]; then
  { valid_number "$IN_BACKUP_KEEP" && [ "$((10#$IN_BACKUP_KEEP))" -ge 1 ]; } || die "--backup-keep is a number of copies, at least 1, not '$IN_BACKUP_KEEP'." 2
fi
[ -z "$IN_EMAIL" ] || valid_email "$IN_EMAIL" || die "'$IN_EMAIL' does not look like an email address." 2
[ "$DEMO" = 0 ] || [ "$ACTION" != restore ] || die "Give --demo or --restore, not both." 2
[ "$DEMO" = 0 ] || [ -z "$IN_BASE_URL" ] || die "The demonstration has published sign-in details, so it is for this machine only." 2

on_interrupt() {
  trap - INT TERM
  [ -z "$TMP_ENV" ] || rm -f "$TMP_ENV"
  printf '\nStopped. Nothing is lost: run ./install.sh again to carry on.\n' >&2
  exit 130
}
trap on_interrupt INT TERM
trap '[ -z "$TMP_ENV" ] || rm -f "$TMP_ENV"' EXIT

ask() { # ask "Question" "default" -> REPLY_VALUE
  local prompt=$1 default=${2:-}
  if [ -n "$default" ]; then printf '%s [%s]: ' "$prompt" "$default" >&2; else printf '%s: ' "$prompt" >&2; fi
  IFS= read -r REPLY_VALUE || die "No answer could be read. Run this in a terminal, or use --yes with the options in --help." 3
  [ -n "$REPLY_VALUE" ] || REPLY_VALUE=$default
}

# -- .env ---------------------------------------------------------------------------------------------------------

env_get() { # env_get NAME
  [ -f "$ENV_FILE" ] || return 0
  awk -v k="$1" 'index($0, k "=") == 1 { v = substr($0, length(k) + 2) } END { sub(/\r$/, "", v); print v }' "$ENV_FILE"
}

env_set() { # env_set NAME VALUE, keeping the file's owner and mode
  local out
  out=$(K="$1" V="$2" awk 'index($0, ENVIRON["K"] "=") == 1 { if (!done) print ENVIRON["K"] "=" ENVIRON["V"]; done = 1; next }
                           { print } END { if (!done) print ENVIRON["K"] "=" ENVIRON["V"] }' "$ENV_FILE")
  # Beside it first, and then in its place: a disk that fills up, or a stop in between, must not cost the key.
  TMP_ENV=$ENV_FILE.tmp.$$
  if ! { (umask 077; cp -p "$ENV_FILE" "$TMP_ENV") && printf '%s\n' "$out" > "$TMP_ENV" && [ "$(cat "$TMP_ENV")" = "$out" ] && mv -f "$TMP_ENV" "$ENV_FILE"; } 2>/dev/null; then
    rm -f "$TMP_ENV"
    TMP_ENV=""
    die "$ENV_FILE could not be written, so it was left as it was. Is the disk full? Make room and run this again."
  fi
  TMP_ENV=""
}

# -- checks -------------------------------------------------------------------------------------------------------

mode_of() { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"; }
owner_of() { stat -c %u "$1" 2>/dev/null || stat -f %u "$1"; }
OWNER_UID=${SUDO_UID:-$(id -u)}
OWNER_GID=${SUDO_GID:-$(id -g)}

check_platform() {
  case $(uname -s) in
    Linux|Darwin) ;;
    *) die "Correl8 is installed from Linux. On Windows, open your WSL2 Ubuntu terminal and run this there." ;;
  esac
  case $(uname -m) in
    x86_64|amd64) ;;
    *) die "This machine is $(uname -m). Correl8 needs an x86-64 (Intel or AMD) machine: the storage server it uses is not built for ARM." ;;
  esac
}

check_docker() {
  command -v docker >/dev/null 2>&1 || die "Docker is not installed. On Ubuntu, also in WSL2:
  sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2
  sudo usermod -aG docker \$USER     (then close the terminal and open a new one)
Other systems: https://docs.docker.com/engine/install/"
  local said
  if ! said=$(docker info 2>&1); then
    case $said in
      *"permission denied"*) die "Docker is installed but your account may not use it. Run:
  sudo usermod -aG docker \$USER
then close this terminal, open a new one, and run ./install.sh again." ;;
      *) die "Docker is installed but not running. Start it and run ./install.sh again:
  Linux:           sudo systemctl start docker
  WSL2:            sudo service docker start
  Docker Desktop:  open the Docker Desktop application (and switch on WSL integration for your distribution)" ;;
    esac
  fi
  local version major minor
  version=$(docker compose version --short 2>/dev/null) || die "The Docker Compose plugin is missing. On Ubuntu:
  sudo apt-get install -y docker-compose-v2
(with Docker's own packages it is docker-compose-plugin). See https://docs.docker.com/compose/install/"
  version=${version#v}
  major=${version%%.*}
  minor=${version#*.}; minor=${minor%%.*}
  if valid_number "$major" && valid_number "$minor"; then
    if [ "$major" -lt 2 ] || { [ "$major" -eq 2 ] && [ "$minor" -lt 17 ]; }; then
      die "Docker Compose $version is too old. Correl8 needs 2.17 or later."
    fi
  fi
  find_project
}

check_room() {
  local bytes root free_kb
  bytes=$(docker info --format '{{.MemTotal}}' 2>/dev/null || echo 0)
  if is_digits "$bytes" && [ "$bytes" -gt 0 ]; then
    # Binary gigabytes, a little under what is printed, since firmware takes a share.
    if [ "$bytes" -lt 1900000000 ]; then die "Docker has only $((bytes / 1048576)) MB of memory. Correl8 needs at least 2 GB, and 8 GB for large files."; fi
    if [ "$bytes" -lt 7500000000 ]; then warn "Docker has $((bytes / 1048576)) MB of memory. Correl8 runs, but large files may fail below 8 GB."; fi
  fi
  root=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)
  { [ -n "$root" ] && [ -d "$root" ]; } || root=$DIR
  free_kb=$(df -Pk "$root" 2>/dev/null | awk 'NR == 2 { print $4 }')
  if is_digits "$free_kb"; then
    if [ "$free_kb" -lt 5242880 ]; then die "Only $((free_kb / 1048576)) GB of disk is free where Docker keeps its data ($root). Free at least 5 GB."; fi
    if [ "$free_kb" -lt 20971520 ]; then warn "Only $((free_kb / 1048576)) GB of disk is free. Evidence and backups grow; plan for more."; fi
  fi
}

check_docker_tcp() {
  local open=0
  docker info --format '{{json .Warnings}}' 2>/dev/null | grep -qi "without encryption" && open=1
  case ${DOCKER_HOST:-} in tcp://*) [ -n "${DOCKER_TLS_VERIFY:-}" ] || open=1 ;; esac
  if command -v ss >/dev/null 2>&1 && ss -ltnH 2>/dev/null | awk '{print $4}' | grep -q ':2375$'; then open=1; fi
  [ "$open" = 0 ] || warn "Docker is listening on the network without TLS. Anyone who can reach that port controls this machine, and with it every Correl8 secret. Turn it off."
}

# .env is readable by its owner alone, and nobody else may replace the files this script runs.
check_files() {
  local mode
  mode=$(mode_of "$DIR")
  if [ $((8#$mode & 2)) -ne 0 ]; then
    chmod o-w "$DIR" 2>/dev/null || true
    mode=$(mode_of "$DIR")
    [ $((8#$mode & 2)) -eq 0 ] || die "Every account on this machine can write to $DIR, and that could not be changed.
Under WSL this happens on Windows drives (/mnt/c). Move the folder into your Linux home, for example ~/correl8, and run it there."
    say "Closed $DIR to other accounts' writes."
  fi
  [ -f "$ENV_FILE" ] || return 0
  if [ "$(owner_of "$ENV_FILE")" != "$OWNER_UID" ]; then
    chown "$OWNER_UID:$OWNER_GID" "$ENV_FILE" 2>/dev/null || die "$ENV_FILE belongs to another account. Make it yours: sudo chown $OWNER_UID:$OWNER_GID '$ENV_FILE'"
  fi
  if [ "$(mode_of "$ENV_FILE")" != 600 ]; then
    chmod 600 "$ENV_FILE" 2>/dev/null || true
    [ "$(mode_of "$ENV_FILE")" = 600 ] || die "$ENV_FILE holds every secret and cannot be closed to other accounts here. Move the folder into your Linux home."
    say "Closed .env to other accounts (mode 600)."
  fi
}

# An address that is not this machine's can keep a connection waiting for minutes, so the try is timed where it can be.
port_busy() { # port_busy ADDRESS PORT
  if command -v timeout >/dev/null 2>&1; then
    # shellcheck disable=SC2016  # $1 and $2 belong to the inner shell
    timeout 3 bash -c 'exec 3<>"/dev/tcp/$1/$2"' _ "$1" "$2" 2>/dev/null
  else
    case $1 in 127.*) (exec 3<>"/dev/tcp/$1/$2") 2>/dev/null ;; *) return 1 ;; esac
  fi
}

# Plain HTTP stays on this machine. Another address is only for a proxy, which an https:// address announces.
check_bind() {
  [ "$ACCESS" = network ] && return 0
  case $BIND in 127.*) ;; *) die "--bind $BIND would put plain HTTP on the network. Another address is only for a reverse proxy: give --base-url https://... with it." 2 ;; esac
}

port_is_ours() { # the app container of this project already publishes it
  docker ps --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=app" \
    --format '{{.Ports}}' 2>/dev/null | grep -q ":$1->"
}

# -- docker -------------------------------------------------------------------------------------------------------

PROJECT=correl8

containers() { docker ps -a --filter "label=com.docker.compose.$1" --format "{{.Label \"com.docker.compose.$2\"}}" 2>/dev/null | sort -u; }

# The name Docker keeps this folder's data under. It is in .env, so that a new terminal finds the same installation again.
find_project() {
  local asked=${COMPOSE_PROJECT_NAME:-} kept
  kept=$(env_get COMPOSE_PROJECT_NAME)
  [ -n "$kept" ] || kept=$(containers "project.working_dir=$DIR" project | head -n 1)        # installed before the name was kept
  if [ -n "$asked" ] && [ -n "$kept" ] && [ "$asked" != "$kept" ]; then
    die "The installation in $DIR is called $kept, and COMPOSE_PROJECT_NAME says $asked. Nothing was done. Run: unset COMPOSE_PROJECT_NAME" 2
  fi
  PROJECT=${kept:-${asked:-correl8}}
  export COMPOSE_PROJECT_NAME=$PROJECT
}

keep_project() { [ "$(env_get COMPOSE_PROJECT_NAME)" = "$PROJECT" ] || env_set COMPOSE_PROJECT_NAME "$PROJECT"; }

# Two folders can ask for one name. The one whose containers are there, with a key that is not ours, is another installation.
only_ours() {
  local from theirs
  while read -r from; do
    if [ -z "$from" ] || [ ! -d "$from" ] || [ "$from" -ef "$DIR" ]; then continue; fi
    theirs=$(sed -n 's/^CORREL8_KEK=//p' "$from/.env" 2>/dev/null | tail -n 1)
    if [ -n "$theirs" ] && [ "$theirs" = "$(env_get CORREL8_KEK)" ]; then continue; fi
    if [ ! -e "$from/.env" ] && [ -x "$from" ] && [ -f "$ENV_FILE" ]; then continue; fi            # the folder was moved here
    die "The Correl8 on this machine called $PROJECT was installed from $from, and not from $DIR. Nothing was done.
Run this in $from instead. To have a second installation here, give it a name of its own: COMPOSE_PROJECT_NAME=second ./install.sh" 2
  done < <(containers "project=$PROJECT" project.working_dir)
}

compose() {
  if [ -f "$DIR/compose.override.yml" ]; then
    docker compose -p "$PROJECT" --project-directory "$DIR" -f "$DIR/compose.yml" -f "$DIR/compose.override.yml" "$@"
  else
    docker compose -p "$PROJECT" --project-directory "$DIR" -f "$DIR/compose.yml" "$@"
  fi
}

has_data() { docker volume inspect "${PROJECT}_database" >/dev/null 2>&1; }

if [ -f "$DIR/Dockerfile" ]; then MODE=source; else MODE=package; fi

image_ref() {
  local ref
  ref=${CORREL8_IMAGE:-$(env_get CORREL8_IMAGE)}
  # shellcheck disable=SC2016  # the ${...} is compose's, matched as written
  [ -n "$ref" ] || ref=$(sed -n 's/^  image: \${CORREL8_IMAGE:-\(.*\)}[[:space:]]*$/\1/p' "$DIR/compose.yml" | head -n 1)
  [ -n "$ref" ] || die "compose.yml names no image. Unpack the release again, or restore the file."
  printf '%s' "$ref"
}

get_image() { # get_image [fresh]
  IMAGE=$(image_ref)
  if [ "$MODE" = source ]; then
    if [ "${1:-}" = fresh ] || ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
      head1 "Building Correl8 (a few minutes the first time)"
      docker build -t "$IMAGE" "$DIR" || die "The build failed; the reason is above. Check the internet connection and disk space, then run ./install.sh again."
    fi
  elif ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
    head1 "Downloading Correl8"
    docker pull "$IMAGE" || die "The image could not be downloaded: $IMAGE
Check the internet connection (and any proxy Docker needs), then run ./install.sh again."
  fi
}

make_env() {
  [ ! -f "$ENV_FILE" ] || return 0
  head1 "Making new secrets"
  TMP_ENV=$ENV_FILE.tmp.$$
  # In a container with no network, written to its own /tmp and read back, so no folder of yours is mounted and no user
  # number has to match. The log driver is off: otherwise Docker would keep a copy of the secrets in its logs.
  (umask 077; docker run --rm --network none --log-driver none "$IMAGE" \
      sh -c 'correl8 setup --path /tmp/new.env >/dev/null && cat /tmp/new.env' > "$TMP_ENV") ||
    die "The secrets could not be made. Nothing was written."
  grep -q '^CORREL8_KEK=.' "$TMP_ENV" || die "The secrets could not be made. Nothing was written."
  [ ! -e "$ENV_FILE" ] || die "$ENV_FILE appeared while this ran. Run ./install.sh again."
  chmod 600 "$TMP_ENV"
  mv "$TMP_ENV" "$ENV_FILE"
  TMP_ENV=""
  check_files
  say "Wrote $ENV_FILE, readable by you alone."
}

# -- configure ----------------------------------------------------------------------------------------------------

# The settings as they will be: what was given now, else what .env holds, else the default.
load_settings() {
  PORT=${IN_PORT:-$(env_get CORREL8_PORT)}; PORT=${PORT:-8080}
  BIND=${IN_BIND:-$(env_get CORREL8_BIND)}; BIND=${BIND:-127.0.0.1}
  BASE_URL=${IN_BASE_URL:-$(env_get CORREL8_BASE_URL)}
  case $BASE_URL in https://*) ACCESS=network ;; *) ACCESS=local ;; esac
  if [ "$IN_LOCAL" = 1 ]; then ACCESS=local; BIND=127.0.0.1; fi
  BACKUP_DIR=${IN_BACKUP_DIR:-$(env_get CORREL8_BACKUP_DIR)}; BACKUP_DIR=${BACKUP_DIR:-$HOME/correl8-backups}
  BACKUP_EVERY=${IN_BACKUP_EVERY:-$(env_get CORREL8_BACKUP_EVERY_HOURS)}; BACKUP_EVERY=${BACKUP_EVERY:-24}
  BACKUP_KEEP=${IN_BACKUP_KEEP:-$(env_get CORREL8_BACKUP_KEEP)}; BACKUP_KEEP=${BACKUP_KEEP:-14}
}

open_url() { if [ "$ACCESS" = network ]; then printf '%s' "$BASE_URL"; else printf 'http://localhost:%s' "$PORT"; fi; }

# A setting given on the command line must not be silently ignored on an installation that already has its own.
refuse_changes() {
  local wrong=""
  if [ -n "$IN_BACKUP_DIR" ]; then absolute_folder "$IN_BACKUP_DIR"; IN_BACKUP_DIR=$FOLDER; fi
  differs() { [ -n "$1" ] && [ "$1" != "$2" ]; }
  ! differs "$IN_PORT" "$(env_get CORREL8_PORT)" || wrong="$wrong --port"
  ! differs "$IN_BASE_URL" "$(env_get CORREL8_BASE_URL)" || wrong="$wrong --base-url"
  ! differs "$IN_BIND" "$(env_get CORREL8_BIND)" || wrong="$wrong --bind"
  ! differs "$IN_BACKUP_DIR" "$(env_get CORREL8_BACKUP_DIR)" || wrong="$wrong --backup-dir"
  ! differs "$IN_BACKUP_EVERY" "$(env_get CORREL8_BACKUP_EVERY_HOURS)" || wrong="$wrong --backup-every"
  ! differs "$IN_BACKUP_KEEP" "$(env_get CORREL8_BACKUP_KEEP)" || wrong="$wrong --backup-keep"
  case $(env_get CORREL8_BASE_URL) in https://*) [ "$IN_LOCAL" = 0 ] || wrong="$wrong --local" ;; esac
  [ -z "$wrong" ] || die "Correl8 is already set up here with other settings. To change them add --configure (given now:$wrong)." 2
}

choose_access() {
  if [ "$INTERACTIVE" = 1 ]; then
    say ""
    say "1. Who should be able to reach Correl8?"
    say "   1) only this machine (safest)"
    say "   2) other machines, through an HTTPS reverse proxy that you run"
    local current=1
    [ "$ACCESS" = local ] || current=2
    while :; do
      ask "   Choose 1 or 2" "$current"
      case $REPLY_VALUE in 1) ACCESS=local; BIND=127.0.0.1; break ;; 2) ACCESS=network; break ;; esac
    done
    if [ "$ACCESS" = network ]; then
      case $BASE_URL in https://*) ;; *) BASE_URL="" ;; esac
      while :; do
        ask "   The https:// address people will type" "$BASE_URL"
        if valid_url "$REPLY_VALUE"; then BASE_URL=${REPLY_VALUE%/}; break; fi
        say "   It must start with https:// and have no path, for example https://correl8.example.org"
      done
    fi
  fi
  if [ "$ACCESS" = local ]; then
    check_bind
    BASE_URL=http://localhost:$PORT
    env_set CORREL8_TRUSTED_PROXIES 0
  else
    env_set CORREL8_TRUSTED_PROXIES 1
    case $BIND in 127.*) ;; *) warn "Correl8 will answer plain HTTP on $BIND:$PORT. Let only your proxy reach that port (firewall), and only over a network you trust." ;; esac
  fi
  env_set CORREL8_BASE_URL "$BASE_URL"
  env_set CORREL8_BIND "$BIND"
  env_set CORREL8_PORT "$PORT"
}

proxy_lines() {
  say "   Your reverse proxy holds the certificate and needs these lines (nginx):"
  say "     proxy_pass http://$BIND:$PORT;"
  say "     proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;"
  say "   Also set client_max_body_size 520m; or large files are refused. Caddy needs only: reverse_proxy $BIND:$PORT"
}

# Turns what was typed into an absolute folder name, or stops with the reason.
absolute_folder() { # absolute_folder TYPED -> FOLDER
  local typed=$1
  # shellcheck disable=SC2088  # a literal ~ that was typed at a prompt
  case $typed in "~") typed=$HOME ;; "~/"*) typed=$HOME/${typed#"~/"} ;; esac
  case $typed in *[\$\"\'\\\#:]*) die "The backup folder's name may not hold \$ \" ' \\ # or : ($typed)." 2 ;; esac
  case $typed in *$'\n'*) die "The backup folder's name may not hold a line break." 2 ;; esac
  case $typed in /*) ;; *) typed=$PWD/$typed ;; esac
  case $typed in */../*|*/..) die "Give the backup folder without '..' in it: $typed" 2 ;; esac
  while [ "$typed" != / ] && [ "${typed%/}" != "$typed" ]; do typed=${typed%/}; done
  if [ -d "$typed" ]; then typed=$(cd "$typed" 2>/dev/null && pwd -P || printf '%s' "$typed"); fi
  FOLDER=$typed
}

# The group that may read and copy the backups: that of the person installing, when nobody else is in it. They hold the key in .env
# already, and the backups are encrypted. Empty when the group is shared.
backup_group() {
  local user group
  user=${SUDO_USER:-$(id -un)}
  group=$(id -gn "$user" 2>/dev/null) || return 0
  [ "$group" = "$user" ] || return 0
  [ -z "$(getent group "$group" 2>/dev/null | cut -d: -f4)" ] || return 0
  printf '%s' "$OWNER_GID"
}

# The folder belongs to uid 10001, the user inside the image, so that only the backup service can write.
prepare_backup_dir() {
  absolute_folder "$BACKUP_DIR"
  BACKUP_DIR=$FOLDER
  local root mode
  root=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || echo /var/lib/docker)
  case $BACKUP_DIR in
    /|"$HOME") die "Give the backups a folder of their own, not $BACKUP_DIR." 2 ;;
    "$root"|"$root"/*) die "$BACKUP_DIR is inside Docker's own storage, which --uninstall and Docker's clean-up destroy. Choose another folder." 2 ;;
    "$DIR"|"$DIR"/*) die "$BACKUP_DIR is inside the Correl8 folder, and would go when that folder does. Choose another folder, ideally on another disk." 2 ;;
  esac
  if [ -e "$BACKUP_DIR" ]; then
    [ -d "$BACKUP_DIR" ] || die "$BACKUP_DIR is a file, not a folder." 2
    mode=$(mode_of "$BACKUP_DIR")
    [ $((8#$mode & 7)) -eq 0 ] || die "$BACKUP_DIR can be read by every account on this machine (mode $mode). Run: chmod 700 '$BACKUP_DIR'   or choose another folder." 2
    # A folder with other things in it is never taken over: its owner and mode are about to change.
    if [ "$BACKUP_DIR" != "$(env_get CORREL8_BACKUP_DIR)" ] && [ "$(owner_of "$BACKUP_DIR")" != 10001 ]; then
      local inside
      inside=$(ls -A "$BACKUP_DIR" 2>/dev/null) || die "$BACKUP_DIR cannot be looked into. Choose a folder of your own." 2
      [ -z "$inside" ] || [ -e "$BACKUP_DIR/.correl8-backup" ] ||
        die "$BACKUP_DIR already holds other files. Give an empty or new folder, for example $BACKUP_DIR/correl8" 2
    fi
  else
    (umask 077; mkdir -p "$BACKUP_DIR") || die "$BACKUP_DIR could not be created. Create it yourself (sudo mkdir -p '$BACKUP_DIR' && sudo chown $OWNER_UID '$BACKUP_DIR') and run this again." 2
    chmod 700 "$BACKUP_DIR"
  fi
  # Backups carried over from another machine are in the name of whoever copied them.
  local group rights=700
  group=$(backup_group)
  [ -z "$group" ] || rights=2750
  docker run --rm --network none --user 0:0 --security-opt label=disable -v "$BACKUP_DIR":/backup "$IMAGE" \
    sh -c "find /backup ! -user 10001 -exec chown -h 10001:${group:-10001} {} + ; chown 10001:${group:-10001} /backup && chmod $rights /backup" \
    >/dev/null 2>&1 || true
  docker run --rm --network none --user 10001:10001 --security-opt label=disable -v "$BACKUP_DIR":/backup "$IMAGE" \
    sh -c 'touch /backup/.correl8-backup' >/dev/null 2>&1 ||
    die "Correl8 cannot write to $BACKUP_DIR. Network shares and Windows drives often refuse this. Choose a folder on a Linux disk." 2
  mode=$(mode_of "$BACKUP_DIR")
  [ $((8#$mode & 7)) -eq 0 ] || die "$BACKUP_DIR could not be closed to other accounts (mode $mode). Choose a folder on a Linux disk." 2
}

choose_backups() {
  if [ "$INTERACTIVE" = 1 ]; then
    say ""
    say "2. Backups. A copy on another disk survives the failure of this one."
    if [ -n "$(backup_group)" ]; then
      say "   Only Correl8 will be able to write there, and only you to read it, so you can copy it elsewhere."
    else
      say "   The folder will be closed to every account but Correl8's own (reading it later needs sudo)."
    fi
    say "   Backups are encrypted with the key of step 3, and the key is never in them."
    ask "   Backup folder" "$BACKUP_DIR"; BACKUP_DIR=$REPLY_VALUE
    while :; do
      ask "   Hours between backups, 0 for none" "$BACKUP_EVERY"
      valid_number "$REPLY_VALUE" || continue
      BACKUP_EVERY=$REPLY_VALUE
      if [ "$((10#$BACKUP_EVERY))" -eq 0 ]; then
        say "   With no backups, a failed disk or a wrong command loses every case and every piece of evidence."
        ask "   Type NO BACKUPS to accept that, or press Enter to go back"
        [ "$REPLY_VALUE" = "NO BACKUPS" ] || { BACKUP_EVERY=24; continue; }
        NO_BACKUPS=1
      fi
      break
    done
    while :; do
      ask "   Copies to keep" "$BACKUP_KEEP"
      if valid_number "$REPLY_VALUE" && [ "$((10#$REPLY_VALUE))" -ge 1 ]; then BACKUP_KEEP=$REPLY_VALUE; break; fi
    done
  elif [ "$((10#$BACKUP_EVERY))" -eq 0 ] && [ "$NO_BACKUPS" = 0 ] && [ "$(env_get CORREL8_BACKUP_EVERY_HOURS)" != 0 ]; then
    die "Turning backups off has to be confirmed: a failed disk would lose every case. Add --no-backups if you mean it." 3
  fi
  case $BACKUP_DIR in *[![:space:]]*) ;; *) die "The backup folder may not be empty." 2 ;; esac
  prepare_backup_dir
  env_set CORREL8_BACKUP_DIR "$BACKUP_DIR"
  env_set CORREL8_BACKUP_EVERY_HOURS "$((10#$BACKUP_EVERY))"
  env_set CORREL8_BACKUP_KEEP "$((10#$BACKUP_KEEP))"
  local here there
  here=$(df -Pk "$DIR" 2>/dev/null | awk 'NR == 2 { print $1 }')
  there=$(df -Pk "$BACKUP_DIR" 2>/dev/null | awk 'NR == 2 { print $1 }')
  [ -z "$here" ] || [ "$here" != "$there" ] || warn "The backup folder is on the same disk as Correl8. Move it to another disk when you can (./install.sh --configure)."
}

# The short check value of the key in .env, which names the key without showing it. Nothing if it cannot be worked out.
key_check() {
  docker run --rm --network none --log-driver none --user "$(id -u):$(id -g)" -v "$ENV_FILE":/tmp/installed.env:ro "$IMAGE" \
    python -c "from pathlib import Path; from correl8.cli import _check_of; print(_check_of(Path('/tmp/installed.env')))" 2>/dev/null |
    tr -cd '0-9a-f' | cut -c1-16
}

confirm_key() {
  if [ -n "$(env_get CORREL8_KEY_CONFIRMED)" ]; then return 0; fi
  case $IN_KEY_SAVED in 1|yes|true) env_set CORREL8_KEY_CONFIRMED "$(date -u +%Y-%m-%d)"; return 0 ;; esac
  say ""
  say "3. The key. Every stored file is encrypted under CORREL8_KEK, a line in $ENV_FILE."
  say "   Without it no stored file and no backup can ever be opened, and nobody can recover it for you."
  say "   Keep a copy somewhere safe and apart from the backups: a password manager, or a sealed envelope."
  say "   To see it:  grep '^CORREL8_KEK=' '$ENV_FILE'"
  local check
  check=$(key_check)
  [ -z "$check" ] || say "   Its check value is $check. Write that on the copy: Settings, Health shows the same value, never the key."
  if [ "$INTERACTIVE" = 1 ]; then
    local try
    for try in 1 2 3; do
      ask "   When you have stored a copy, type: $KEY_PHRASE"
      if [ "$(printf '%s' "$REPLY_VALUE" | tr '[:upper:]' '[:lower:]')" = "$(printf '%s' "$KEY_PHRASE" | tr '[:upper:]' '[:lower:]')" ]; then
        env_set CORREL8_KEY_CONFIRMED "$(date -u +%Y-%m-%d)"
        return 0
      fi
      [ "$try" = 3 ] || say "   That was not the phrase."
    done
  fi
  die "Stopped before starting Correl8, because the key has not been confirmed as saved. .env is written and kept.
Store a copy of CORREL8_KEK, then run ./install.sh again (without a terminal: add --key-saved)." 3
}

# In words, from .env. An installation made before there were backups has none of these lines.
backup_plan() {
  local every keep
  every=$(env_get CORREL8_BACKUP_EVERY_HOURS); keep=$(env_get CORREL8_BACKUP_KEEP)
  if [ "$(env_get CORREL8_CONFIGURED)" = demo ]; then printf 'OFF (the demonstration makes none)'; return 0; fi
  if ! valid_number "$every" || [ "$((10#$every))" -eq 0 ]; then printf 'OFF (./install.sh --configure turns them on)'; return 0; fi
  if [ "$((10#$every))" -eq 1 ]; then every=hour; else every="$every hours"; fi
  printf 'every %s, %s copies kept' "$every" "${keep:-14}"
}
backup_folder() { local folder; folder=$(env_get CORREL8_BACKUP_DIR); printf '%s' "${folder:-none}"; }
backups_on() { case $(backup_plan) in OFF*) return 1 ;; esac; }

summary() {
  head1 "Your choices"
  if [ "$ACCESS" = network ]; then
    say "  Reached at      $BASE_URL (through your reverse proxy; Correl8 listens on $BIND:$PORT)"
    proxy_lines
  else
    say "  Reached at      $(open_url), from this machine only"
  fi
  say "  Backup folder   $BACKUP_DIR"
  say "  Backups         $(backup_plan)"
  say "  Key             CORREL8_KEK in $ENV_FILE$([ -z "$(env_get CORREL8_KEY_CONFIRMED)" ] || printf ', saved elsewhere (confirmed %s)' "$(env_get CORREL8_KEY_CONFIRMED)")"
}

configure() {
  head1 "Security settings"
  choose_access
  choose_backups
  confirm_key
  env_set CORREL8_CONFIGURED 1
  summary
}

configure_demo() {
  ACCESS=local; BIND=127.0.0.1; BASE_URL=http://localhost:$PORT; BACKUP_EVERY=0
  env_set CORREL8_BASE_URL "$BASE_URL"
  env_set CORREL8_BIND "$BIND"
  env_set CORREL8_PORT "$PORT"
  env_set CORREL8_TRUSTED_PROXIES 0
  prepare_backup_dir
  env_set CORREL8_BACKUP_DIR "$BACKUP_DIR"
  env_set CORREL8_BACKUP_EVERY_HOURS 0
  env_set CORREL8_BACKUP_KEEP "$BACKUP_KEEP"
  env_set CORREL8_CONFIGURED demo
  say "Demonstration: this machine only, no backups, and no questions about the key. Do not put real material in it."
}

# -- running ------------------------------------------------------------------------------------------------------

# A part can pass its first health check and then fall over, so a crash loop is looked for too.
restarts() {
  local id
  for id in $(compose ps -q worker parser backup app 2>/dev/null); do
    docker inspect -f '{{.RestartCount}}' "$id" 2>/dev/null || true
  done
}

stack_failed() {
  printf '\nCorrel8 did not start properly. The state of each part:\n' >&2
  compose ps -a >&2 || true
  local service
  for service in migrate postgres minio app worker parser backup; do
    if compose ps -a --format '{{.Status}}' "$service" 2>/dev/null | grep -Eq 'unhealthy|^Restarting|^Exited \([1-9]|^Created' ||
       [ "$service" = "${1:-}" ]; then
      printf '\nThe last lines from %s:\n' "$service" >&2
      compose logs --no-color --tail 25 "$service" >&2 || true
    fi
  done
  die "
Nothing was deleted. Put right what the lines above name (a port in use, no disk space), then run ./install.sh again.
All the logs: cd '$DIR' && docker compose logs"
}

start_stack() {
  head1 "Starting Correl8"
  compose up -d --wait --wait-timeout 300 --no-build || stack_failed
  local before after service
  before=$(restarts)
  sleep "${CORREL8_SETTLE_SECONDS:-6}"
  after=$(restarts)
  [ "$before" = "$after" ] || stack_failed worker
  for service in app worker parser backup; do
    ! compose ps -a --format '{{.Status}}' "$service" 2>/dev/null | grep -Eq '^Restarting|^Exited' || stack_failed "$service"
  done
}

sql() { compose exec -T postgres psql -U correl8 -d correl8 -tAc "$1" </dev/null | tr -d '[:space:]'; }

in_service() { # in_service NAME COMMAND...: a command inside a running part; its output is not kept in Docker's logs
  if [ -t 0 ] && [ -t 1 ]; then compose exec "$@"; else compose exec -T "$@" </dev/null; fi
}
in_app() { in_service app "$@"; }

next_steps() {
  say ""
  say "Do these three things first:"
  say "  1. Open $(open_url) and sign in with the temporary password and a code from your authenticator app. Choose your own password."
  say "  2. Settings, Declarations: name the person responsible and record the prohibited content policy. Files are refused until both are there."
  say "  3. Users: add your colleagues, including a reviewer. Nobody can approve their own work."
  say ""
  say "KEEP A COPY OF CORREL8_KEK (a line in $ENV_FILE) SOMEWHERE SAFE, APART FROM THE BACKUPS."
  say "WITHOUT IT NO STORED FILE CAN EVER BE OPENED."
}

already_installed() {
  say ""
  say "Correl8 is already installed and running."
  say "  Open it     $(open_url)"
  say "  Update it   ./install.sh --update"
  say "  Settings    ./install.sh --configure"
  say "  State       ./install.sh --status"
  say "  Stop it     cd '$DIR' && docker compose stop      (start again: ./install.sh)"
  say "Lost an administrator's password, authenticator and recovery codes? Give that account new ones, which are shown once:"
  say "  cd '$DIR' && docker compose exec app correl8 reset-user --email THEIR-ADDRESS"
  [ "$(env_get CORREL8_CONFIGURED)" != demo ] || say "This is the DEMONSTRATION installation. Before real work: ./install.sh --uninstall, then ./install.sh"
}

first_account() {
  local admins accounts
  accounts=$(sql "SELECT count(*) FROM app_user") || die "The database did not answer. Run ./install.sh again."
  admins=$(sql "SELECT count(*) FROM app_user WHERE role = 'ADMIN' AND is_active") || die "The database did not answer. Run ./install.sh again."
  if [ "$DEMO" = 1 ]; then
    if [ "$accounts" != 0 ]; then already_installed; say "It already has accounts, so the demonstration was not added to it."; return 0; fi
    head1 "Making the demonstration case (a minute or two)"
    say "THIS IS A THROWAWAY. The demonstration locks files that cannot be deleted before their date. Never use it for real work."
    in_app correl8 demo || die "The demonstration could not be made. The lines above say why."
    say ""
    say "Open $(open_url) and sign in with one of the accounts above. To remove it all: ./install.sh --uninstall"
    return 0
  fi
  if [ "$admins" != 0 ]; then already_installed; return 0; fi
  if [ "$INTERACTIVE" = 1 ]; then
    head1 "The first administrator"
    while ! valid_email "$IN_EMAIL"; do ask "Email"; IN_EMAIL=$REPLY_VALUE; done
    while [ -z "${IN_NAME// /}" ]; do ask "Name"; IN_NAME=$REPLY_VALUE; done
  elif [ -z "$IN_EMAIL" ] || [ -z "${IN_NAME// /}" ]; then
    die "Correl8 is running at $(open_url) but has no administrator yet. Run:
  ./install.sh --email you@example.test --name \"Your name\"" 3
  fi
  say ""
  in_app correl8 create-user --email "$IN_EMAIL" --name "$IN_NAME" --role ADMIN --clearance RED \
    --section BEHAVIOUR --section IDEOLOGY --section IDENTITY || die "The account was not made. The line above says why."
  say ""
  say "Save these now: the password, the authenticator address (or scan the code) and the recovery codes are not shown again."
  next_steps
}

# -- actions ------------------------------------------------------------------------------------------------------

do_install() {
  check_platform; check_docker; only_ours; check_room; check_docker_tcp; check_files
  if [ ! -f "$ENV_FILE" ] && has_data; then
    die "This machine already holds Correl8 data (Docker volume ${PROJECT}_database), but there is no .env here.
New secrets could not open that data. Copy the .env from the folder you first installed from into $DIR and run this again.
Only if the data is to be thrown away: ./install.sh --uninstall"
  fi
  local fresh=0 configured
  configured=$(env_get CORREL8_CONFIGURED)
  # A demonstration that has been removed leaves its answers behind. They are not a real installation's answers.
  if [ "$configured" = demo ] && ! has_data; then
    env_set CORREL8_CONFIGURED ""
    env_set CORREL8_BACKUP_EVERY_HOURS ""
    configured=""
  fi
  if [ -z "$configured" ] && ! has_data; then fresh=1; fi
  if [ "$fresh" = 0 ]; then
    refuse_changes
    [ "$DEMO" = 0 ] || [ "$configured" = demo ] || say "Correl8 is already installed here, so no demonstration is added."
  fi
  load_settings
  check_bind

  if ! port_is_ours "$PORT"; then
    while port_busy "$BIND" "$PORT"; do
      if [ "$INTERACTIVE" = 1 ] && [ "$fresh" = 1 ]; then
        ask "Port $PORT is in use by another program. Which port instead" "$((PORT + 1))"
        valid_port "$REPLY_VALUE" && PORT=$REPLY_VALUE
      else
        die "Port $PORT is in use by another program. Stop it, or choose another: ./install.sh $([ "$fresh" = 1 ] || printf -- '--configure ')--port $((PORT + 1))"
      fi
    done
  fi

  if [ "$fresh" = 1 ]; then get_image fresh; else get_image; fi
  make_env
  keep_project
  if [ "$fresh" = 1 ]; then
    if [ "$DEMO" = 1 ]; then configure_demo; else configure; fi
  elif [ -z "$configured" ]; then
    say "This installation was set up by hand. Its settings are left as they are; ./install.sh --configure reviews them."
    load_settings
    [ "$ACCESS" = network ] || { case $BASE_URL in "") BASE_URL=http://localhost:$PORT ;; esac; }
  fi
  start_stack
  first_account
}

need_installation() {
  check_platform; check_docker; check_files
  [ -f "$ENV_FILE" ] || die "Correl8 is not installed from this folder (there is no .env). Run ./install.sh, or run this in the folder you installed from."
  only_ours
}

do_configure() {
  need_installation; check_docker_tcp
  [ "$(env_get CORREL8_CONFIGURED)" != demo ] || die "This is the demonstration, which keeps its settings. For real work: ./install.sh --uninstall, then ./install.sh"
  load_settings
  [ "$ACCESS" = network ] || BASE_URL=http://localhost:$PORT
  head1 "Current settings"
  say "  Address         $(open_url) (listens on $BIND:$PORT)"
  say "  Backup folder   $(backup_folder)"
  say "  Backups         $(backup_plan)"
  say "  Key confirmed   $(env_get CORREL8_KEY_CONFIRMED)"
  if [ "$INTERACTIVE" = 1 ]; then
    ask "Port" "$PORT"; valid_port "$REPLY_VALUE" && PORT=$REPLY_VALUE
  fi
  if [ "$PORT" != "$(env_get CORREL8_PORT)" ] && ! port_is_ours "$PORT" && port_busy "$BIND" "$PORT"; then
    die "Port $PORT is in use by another program. Choose another."
  fi
  get_image
  keep_project
  configure
  start_stack
  say ""
  say "Settings applied. Open $(open_url)"
  ! backups_on || say "The backup service was started again with them. It makes a backup when the last one is older than that."
}

do_update() {
  need_installation; check_room
  load_settings
  say "Updating keeps all data. The database can only move forwards, so a backup is the way back."
  if ! backups_on; then
    warn "Automatic backups are OFF, so none is made before this update. ./install.sh --configure turns them on."
    if [ "$INTERACTIVE" = 1 ] && [ "$YES" != 1 ] && [ "$(env_get CORREL8_CONFIGURED)" != demo ]; then
      ask "Update without a backup? Type yes to go on, or anything else to stop and turn backups on first" "no"
      [ "$(printf '%s' "$REPLY_VALUE" | tr '[:upper:]' '[:lower:]')" = yes ] || die "Nothing was changed. Turn backups on with ./install.sh --configure, then update." 3
    fi
  elif [ "$NO_BACKUPS" = 1 ]; then
    warn "No backup is made first, as you asked."
  elif [ -n "$(compose ps -q --status running backup 2>/dev/null)" ]; then
    head1 "Making a backup first"
    in_service backup correl8 backup run || die "No backup could be made, for the reason above, so nothing was updated.
Put that right and run this again. To update without one: ./install.sh --update --no-backups"
  else
    die "The backup service is not running, so no backup could be made first, and nothing was updated.
Start it: ./install.sh      Look into it: ./install.sh --status
Then run this again. To update without a backup: ./install.sh --update --no-backups"
  fi
  keep_project
  local old new
  old=$(docker image inspect --format '{{.Id}}' "$(image_ref)" 2>/dev/null || true)
  # A checkout is built from the files as they are (run `git pull` first). A package names its version in compose.yml.
  get_image fresh
  new=$(docker image inspect --format '{{.Id}}' "$IMAGE" 2>/dev/null || true)
  [ "$old" != "$new" ] || say "This is already the version that was here."
  head1 "Stopping the application"
  compose stop app worker parser backup 2>/dev/null || compose stop app worker parser
  start_stack
  say ""
  say "Updated. Open $(open_url)"
}

do_status() {
  need_installation
  load_settings
  head1 "Correl8 $(image_ref)"
  compose ps -a
  say ""
  say "Address         $(open_url) (listens on $BIND:$PORT)"
  say "Installed from  $DIR"
  say "Backup folder   $(backup_folder)"
  say "Backups         $(backup_plan)"
  if backups_on; then
    compose exec -T backup correl8 backup status </dev/null 2>/dev/null || say "                Look into that: cd '$DIR' && docker compose logs --tail 50 backup"
  fi
  say "Key confirmed   $(env_get CORREL8_KEY_CONFIRMED)"
  local admins
  if admins=$(sql "SELECT count(*) FROM app_user WHERE role = 'ADMIN' AND is_active" 2>/dev/null); then
    say "Administrators  $admins"
  else
    say "Administrators  unknown: the database is not running (./install.sh starts it)"
  fi
}

# A new machine: the backup, the key that was stored apart from it, and this. What the backup holds decides everything else.
do_restore() {
  check_platform; check_docker; only_ours; check_room; check_docker_tcp; check_files
  if [ ! -f "$ENV_FILE" ] && has_data; then
    die "This machine already holds Correl8 data (Docker volume ${PROJECT}_database), and a restore only goes into an empty installation.
Only if that data is to be thrown away: ./install.sh --uninstall, and then this again."
  fi
  [ -z "$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=app" 2>/dev/null)" ] ||
    die "Correl8 is running here, and a restore only goes into an empty installation. Use a new machine or a new folder.
Only if what is here is to be thrown away: ./install.sh --uninstall, and then this again."
  absolute_folder "$RESTORE_FROM"
  local from=$FOLDER inside=/restore listed newest kid made_env=0 reader key
  [ -d "$from" ] || die "There is no folder $from." 2
  # One backup shares its files with the others beside it, so the folder above is what has to be seen.
  case $from in */runs/*) inside=/restore/runs/${from##*/}; from=${from%/runs/*} ;; esac
  load_settings
  check_bind
  ! port_busy "$BIND" "$PORT" || die "Port $PORT is in use by another program. Choose another with --port."
  get_image
  # Read as whoever the folder belongs to. It is only read, and nothing is changed in it.
  reader=$(owner_of "$from"):$(stat -c %g "$from" 2>/dev/null || stat -f %g "$from")
  listed=$(docker run --rm --network none --user "$reader" --security-opt label=disable -v "$from":/restore:ro "$IMAGE" correl8 backup list "$inside" 2>&1) ||
    die "$listed
Give the folder that holds .correl8-backup, or a copy of it."
  head1 "Backups in $RESTORE_FROM"
  say "$listed"
  newest=$(printf '%s\n' "$listed" | grep ' key ' | head -n 1)
  kid=${newest##* key }

  if [ ! -f "$ENV_FILE" ]; then
    key=$IN_KEK
    if [ -z "$key" ]; then
      [ "$INTERACTIVE" = 1 ] || die "A restore needs the key you stored when Correl8 was installed. Copy the old .env into $DIR, or give the key in the
environment: CORREL8_KEK=... ./install.sh --restore ..." 3
      say ""
      say "The key. You stored a copy of CORREL8_KEK when Correl8 was installed: 44 characters, ending in =."
      printf '   Paste it here (it is not shown): ' >&2
      IFS= read -rs key || die "No answer could be read." 3
      printf '\n' >&2
    fi
    key=$(printf '%s' "${key#CORREL8_KEK=}" | tr -d '[:space:]')
    printf '%s' "$key" | grep -Eq '^[A-Za-z0-9+/]{43}=$' || die "That is not a key: it has 44 characters and ends in =. Nothing was installed." 2
    make_env
    made_env=1
    env_set CORREL8_KEK "$key"
    env_set CORREL8_KEK_ID "$kid"
    key="" IN_KEK=""
  else
    say "Using the key in $ENV_FILE."
  fi
  # Not through compose, which would make the volumes of an installation that is not wanted yet.
  if ! docker run --rm --network none --log-driver none --user "$reader" --security-opt label=disable --env-file "$ENV_FILE" \
       -v "$from":/restore:ro "$IMAGE" correl8 backup list "$inside" 2>/dev/null | grep ' key ' | head -n 1 | grep -q 'opens'; then
    [ "$made_env" = 0 ] || rm -f "$ENV_FILE"
    die "That is not the key this backup was made under. Nothing was installed.
The key is the CORREL8_KEK line of the .env that the old machine had."
  fi
  [ "$made_env" = 0 ] || env_set CORREL8_KEY_CONFIRMED "$(date -u +%Y-%m-%d)"
  keep_project
  configure                       # an .env brought along names the folders of the old machine

  head1 "Restoring"
  compose up -d --wait --wait-timeout 300 --no-build postgres minio || stack_failed
  compose run --rm -T --no-deps --user "$reader" -v "$from:/restore:ro,z" migrate correl8 restore "$inside" </dev/null || {
    compose stop postgres minio >/dev/null 2>&1 || true
    die "
The restore did not finish, for the reason above. The backup was not changed. Put that right and run the same command again."
  }
  start_stack
  say ""
  say "Restored. Open $(open_url) and sign in with the account, password and authenticator you had before."
  say "  Backups         $(backup_plan)"
}

do_uninstall() {
  local volumes
  check_platform; check_docker; only_ours
  volumes=$(docker volume ls --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Name}}' 2>/dev/null | sort | tr '\n' ' ')
  if [ ! -f "$ENV_FILE" ] && [ "$INTERACTIVE" != 1 ]; then
    die "Nothing was removed. Correl8 is not installed from this folder (there is no .env). Run this in the folder you installed from.
Where that folder is lost, run this in a terminal: it shows what would go and asks." 2
  fi
  say "This removes the Correl8 called $PROJECT and DESTROYS ITS DATA: every case, every account, the audit ledger and all sealed evidence."
  say "What goes, as Docker calls it: ${volumes:-nothing was found}"
  [ -f "$ENV_FILE" ] || warn "There is no .env in $DIR, so nothing shows that this data was installed from here. Make sure that it is the data you mean."
  say "The storage lock that stops anyone deleting sealed evidence does not survive the removal of the whole volume."
  say "Backups already made are not touched. $ENV_FILE is not touched either: it holds the only key that opens them."
  if [ "$INTERACTIVE" = 1 ]; then
    ask "Type the word uninstall to go on"
    [ "$REPLY_VALUE" = uninstall ] || die "Nothing was removed." 3
    ask "Last question. Type DELETE ALL EVIDENCE"
    [ "$REPLY_VALUE" = "DELETE ALL EVIDENCE" ] || die "Nothing was removed." 3
  elif [ "$DELETE_EVERYTHING" = 0 ]; then
    die "Nothing was removed. Without a terminal, add --delete-everything to say that you mean it." 3
  fi
  # compose refuses to read its file without these, and removing needs none of their values.
  POSTGRES_PASSWORD=x CORREL8_APP_PASSWORD=x MINIO_ROOT_USER=x MINIO_ROOT_PASSWORD=x CORREL8_KEK=x compose down -v --remove-orphans
  docker volume rm "${PROJECT}_no-backups" >/dev/null 2>&1 || true      # empty, and not in use where a backup folder is set
  say ""
  say "Removed. Left on this machine, for you to keep or delete:"
  [ ! -f "$ENV_FILE" ] || say "  the key and settings   $ENV_FILE   (delete with: shred -u '$ENV_FILE', only if no backup is wanted again)"
  [ -z "$(env_get CORREL8_BACKUP_DIR)" ] || say "  backups                $(env_get CORREL8_BACKUP_DIR)"
  say "  the program image      $(image_ref)   (delete with: docker image rm)"
  # Installing here again asks the questions again, with these answers offered.
  if [ -f "$ENV_FILE" ] && [ "$(env_get CORREL8_CONFIGURED)" != demo ]; then env_set CORREL8_CONFIGURED ""; fi
}

[ -f "$DIR/compose.yml" ] || die "compose.yml is not beside install.sh. Unpack the whole release, or run it from a complete checkout. $SOURCE_URL"

case $ACTION in
  install) do_install ;;
  configure) do_configure ;;
  update) do_update ;;
  status) do_status ;;
  uninstall) do_uninstall ;;
  restore) do_restore ;;
esac
