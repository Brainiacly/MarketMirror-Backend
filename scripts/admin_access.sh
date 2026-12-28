#!/usr/bin/env bash
# /scripts/admin_access.sh — opens or closes the admin at this server's own address (MM_ADMIN_SHELL_ONLY in .env).
# Usage: bash scripts/admin_access.sh check | close | open [--restart]
#   check  shows how many MM_ADMIN_SHELL_ONLY lines .env has and their values; changes nothing
#   close  leaves exactly one line, MM_ADMIN_SHELL_ONLY=true (admin only from GitHub Pages)
#   open   leaves exactly one line, MM_ADMIN_SHELL_ONLY=false
# Copies, blank values and spacing like "MM_ADMIN_SHELL_ONLY = true" are all replaced by the one line. Other settings are not touched.
# A backup is kept as .env.admin-access.bak (never commit it). With --restart the service restarts and the script waits until it is up.
set -euo pipefail
cd "$(dirname "$0")/.."
ENV_FILE=.env
KEY=MM_ADMIN_SHELL_ONLY
action=${1:-check}
restart=${2:-}

[ -f "$ENV_FILE" ] || { echo "No $ENV_FILE in $(pwd)"; exit 1; }
pattern="^[[:space:]]*(export[[:space:]]+)?${KEY}[[:space:]]*="

show() {
  local count
  count=$(grep -cE "$pattern" "$ENV_FILE" || true)
  echo "$KEY lines in $ENV_FILE: $count"
  grep -nE "$pattern" "$ENV_FILE" | sed 's/^/  line /' || true
  [ "$count" -gt 1 ] && echo "  More than one copy: the last one is used. Run close or open to leave one."
  return 0
}

write() {
  local value=$1
  cp -p "$ENV_FILE" "$ENV_FILE.admin-access.bak"
  chmod 600 "$ENV_FILE.admin-access.bak"
  # Same owner and permissions as .env: the file is rewritten in place, not replaced.
  local kept
  kept=$(grep -vE "$pattern" "$ENV_FILE" || true)
  { [ -n "$kept" ] && printf '%s\n' "$kept"; echo "$KEY=$value"; } > "$ENV_FILE.tmp"
  cat "$ENV_FILE.tmp" > "$ENV_FILE"
  rm -f "$ENV_FILE.tmp"
  echo "Set $KEY=$value (one line)."
}

case "$action" in
  check) show; exit 0 ;;
  close) show; write true ;;
  open) show; write false ;;
  *) echo "Usage: bash scripts/admin_access.sh check | close | open [--restart]"; exit 2 ;;
esac
show

if [ "$restart" = "--restart" ]; then
  sudo systemctl restart marketmirror
  echo "Restarted. Waiting for the startup tests (up to 5 minutes)..."
  for _ in $(seq 1 60); do
    sleep 5
    state=$(systemctl is-active marketmirror || true)
    if [ "$state" = "failed" ]; then
      echo "The service failed to start. Last lines of the log:"
      journalctl -u marketmirror -n 15 --no-pager -q || true
      exit 1
    fi
    if curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1/api/health 2>/dev/null | grep -q 200; then
      echo "Up: the public API answers."
      code=$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1/admin || true)
      echo "The server's own /admin address answers $code (404 = closed, 200 or 303 = open)."
      exit 0
    fi
  done
  echo "Still starting after 5 minutes. Check: systemctl is-active marketmirror"
  exit 1
fi
