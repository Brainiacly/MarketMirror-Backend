#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(pwd)"
SERVICE="marketmirror.service"
RESET_SQL="db/reset_to_week1.sql"
MYSQL_USER=""
ASSUME_YES=false
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP_DIR="$HOME/week4-backup-$STAMP"

usage() {
  cat <<'TEXT'
Usage: bash deploy_week1.sh [options]

Replaces the running Week 4 backend with the Week 1 build on origin/main.

  --app-dir PATH     backend folder on the server (default: current folder)
  --service NAME     systemd service (default: marketmirror.service)
  --full-reset       also drop the admins table
  --mysql-user NAME  run mysql as this user with a password prompt instead of sudo
  --yes              do not ask before each step
  -h, --help         show this help
TEXT
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --app-dir) APP_DIR="$(cd "$2" && pwd)"; shift 2 ;;
    --service) SERVICE="$2"; shift 2 ;;
    --full-reset) RESET_SQL="db/reset_to_week1_full.sql"; shift ;;
    --mysql-user) MYSQL_USER="$2"; shift 2 ;;
    --yes) ASSUME_YES=true; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1"; usage; exit 2 ;;
  esac
done

step() { printf '\n== %s\n' "$*"; }
fail() { printf '\nSTOPPED: %s\n' "$*" >&2; exit 1; }

confirm() {
  $ASSUME_YES && return 0
  local answer
  read -r -p "$1 Type yes to continue: " answer
  [[ "$answer" == "yes" ]] || fail "Cancelled. Nothing after this point was changed."
}

env_value() {
  local line
  line="$(grep -E "^(export )?$1=" "$APP_DIR/.env" | tail -n 1 || true)"
  line="${line#*=}"
  line="${line%\"}"; line="${line#\"}"
  line="${line%\'}"; line="${line#\'}"
  printf '%s' "$line"
}

mysql_cmd() {
  if [[ -n "$MYSQL_USER" ]]; then mysql -u "$MYSQL_USER" -p "$@"; else sudo mysql "$@"; fi
}

mysqldump_cmd() {
  if [[ -n "$MYSQL_USER" ]]; then mysqldump -u "$MYSQL_USER" -p "$@"; else sudo mysqldump "$@"; fi
}

check_prerequisites() {
  step "Checking the server"
  cd "$APP_DIR"
  git rev-parse --is-inside-work-tree >/dev/null 2>&1 || fail "$APP_DIR is not a Git checkout."
  [[ -f .env ]] || fail "No .env in $APP_DIR."
  [[ -x .venv/bin/python ]] || fail "No virtual environment at $APP_DIR/.venv."
  systemctl cat "$SERVICE" >/dev/null 2>&1 || fail "Service $SERVICE was not found."
  DB_NAME="$(env_value MM_DB_NAME)"; DB_NAME="${DB_NAME:-marketmirror}"
  API_PORT="$(env_value MM_API_PORT)"; API_PORT="${API_PORT:-8000}"
  echo "Backend folder: $APP_DIR"
  echo "Service:        $SERVICE"
  echo "Database:       $DB_NAME"
  echo "Reset script:   $RESET_SQL"
}

show_incoming() {
  step "Checking GitHub"
  git fetch --quiet origin
  echo "Currently running: $(git log -1 --format='%h %s' HEAD)"
  echo "Will switch to:    $(git log -1 --format='%h %s' origin/main)"
  git cat-file -e origin/main:marketmirror/app.py 2>/dev/null || fail "origin/main does not contain the Week 1 backend yet. Push it first."
  confirm "This replaces the running backend with the commit above."
}

back_up() {
  step "Backing up Week 4 to $BACKUP_DIR"
  mkdir -p "$BACKUP_DIR"
  chmod 700 "$BACKUP_DIR"
  mysqldump_cmd --single-transaction --routines --triggers --databases "$DB_NAME" > "$BACKUP_DIR/marketmirror.sql"
  tail -n 1 "$BACKUP_DIR/marketmirror.sql" | grep -q "Dump completed" || fail "The database backup did not finish. Nothing was changed."
  cp -a .env "$BACKUP_DIR/env.production"
  git rev-parse HEAD > "$BACKUP_DIR/week4-commit.txt"
  tar czf "$BACKUP_DIR/backend.tgz" --exclude=.venv --exclude=node_modules --exclude=__pycache__ .
  systemctl cat "$SERVICE" > "$BACKUP_DIR/service.txt" 2>/dev/null || true
  chmod 600 "$BACKUP_DIR"/*
  ls -la "$BACKUP_DIR"
}

stop_services() {
  step "Stopping Market Mirror services"
  sudo systemctl stop "$SERVICE"
  local others
  others="$(systemctl list-units --all --no-legend --plain 'marketmirror*' 'market-mirror*' 2>/dev/null | awk '{print $1}' | grep -v "^${SERVICE}$" | sort -u || true)"
  if [[ -n "$others" ]]; then
    echo "Other Market Mirror units (Week 1 has no worker):"
    echo "$others"
    confirm "Stop and disable these units?"
    while read -r unit; do
      [[ -z "$unit" ]] && continue
      sudo systemctl disable --now "$unit" || true
      echo "$unit" >> "$BACKUP_DIR/disabled-units.txt"
    done <<< "$others"
  fi
}

update_code() {
  step "Switching the code to origin/main"
  git checkout --quiet --force -B main origin/main
  git reset --hard origin/main
  git log -1 --format='Now running: %h %s'
  [[ -f start.py && -f marketmirror/app.py ]] || fail "The Week 1 files are missing after the reset."
}

purge_local_history() {
  step "Removing the Week 4 history from this server's copy"
  git fetch --quiet --prune --prune-tags origin
  git stash clear
  local branch ref
  branch="$(git branch --show-current)"
  while read -r ref; do
    case "$ref" in
      "refs/heads/$branch"|refs/remotes/origin/main|refs/remotes/origin/HEAD) ;;
      *) git update-ref -d "$ref" ;;
    esac
  done < <(git for-each-ref --format='%(refname)')
  rm -f .git/ORIG_HEAD .git/FETCH_HEAD
  git reflog expire --expire=now --all
  git gc --prune=now --quiet
  echo "Commits in this copy: $(git rev-list --all | wc -l)"
}

reduce_env() {
  step "Reducing .env to the Week 1 settings"
  .venv/bin/python scripts/reduce_env.py --start production
  confirm "Apply this .env change? The original is kept beside it."
  .venv/bin/python scripts/reduce_env.py --start production --write
}

reset_database() {
  step "Dropping the Week 4 tables in $DB_NAME"
  confirm "This drops the tables listed in $RESET_SQL. MySQL accounts and permissions are not touched."
  mysql_cmd "$DB_NAME" < "$RESET_SQL"
}

install_requirements() {
  step "Installing Week 1 requirements"
  .venv/bin/python -m pip install --quiet -r requirements.txt
  .venv/bin/python -m pip check || true
}

check_service_command() {
  step "Checking how $SERVICE starts"
  local exec_start
  exec_start="$(systemctl show -p ExecStart --value "$SERVICE")"
  echo "$exec_start"
  if [[ "$exec_start" == *start.py* ]]; then
    echo "The service already runs start.py."
    return
  fi
  confirm "The service does not run start.py. Add an override so it runs $APP_DIR/start.py?"
  sudo mkdir -p "/etc/systemd/system/${SERVICE}.d"
  printf '[Service]\nWorkingDirectory=%s\nExecStart=\nExecStart=%s/.venv/bin/python %s/start.py\n' "$APP_DIR" "$APP_DIR" "$APP_DIR" \
    | sudo tee "/etc/systemd/system/${SERVICE}.d/week1.conf" >/dev/null
  sudo systemctl daemon-reload
}

start_and_verify() {
  step "Starting $SERVICE"
  sudo systemctl start "$SERVICE"
  local body=""
  for _ in $(seq 1 30); do
    body="$(curl -fsS "http://127.0.0.1:${API_PORT}/api/health" 2>/dev/null || true)"
    [[ -n "$body" ]] && break
    sleep 1
  done
  if [[ -z "$body" ]]; then
    sudo journalctl -u "$SERVICE" -n 40 --no-pager || true
    fail "The backend did not answer on port ${API_PORT}. The log is above; the Week 4 backup is in $BACKUP_DIR."
  fi
  echo "$body"
  [[ "$body" == *'"week":1'* && "$body" == *'"database":"connected"'* ]] || fail "The health check did not report Week 1 with a connected database."
}

print_rollback() {
  step "Done"
  cat <<TEXT
Week 1 is running. Week 4 is backed up in $BACKUP_DIR.
Copy that folder to your computer, for example:
  scp -r $(whoami)@<server>:$BACKUP_DIR C:\\Users\\Atdtu\\MarketMirror-Backups\\

To go back to Week 4:
  sudo systemctl stop $SERVICE
  sudo rm -f /etc/systemd/system/${SERVICE}.d/week1.conf && sudo systemctl daemon-reload
  sudo mysql < $BACKUP_DIR/marketmirror.sql
  cd $APP_DIR && tar xzf $BACKUP_DIR/backend.tgz && cp $BACKUP_DIR/env.production .env
  sudo systemctl start $SERVICE
TEXT
}

check_prerequisites
show_incoming
back_up
stop_services
update_code
purge_local_history
reduce_env
reset_database
install_requirements
check_service_command
start_and_verify
print_rollback
