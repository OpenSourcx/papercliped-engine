#!/usr/bin/env bash
# Lets your ePaperclip host manage this worker: restart Ollama, read two service logs and install signed worker updates as root.
# Nothing else installs this, and install.sh never does. Run it from the unpacked worker release, after the worker was adopted:
#
#   sudo ./install-manage.sh --worker-id ID --host-key FINGERPRINT     both are shown on the worker's Manage tab in the console
#   sudo ./install-manage.sh --remove                                  take it all away again
#
# It installs one root-owned folder, /opt/epaperclip-worker-admin, and one sudo rule that lets the worker's user start the
# helper in it, with no arguments. The helper acts only on requests signed by the host key pinned here. A new release's helper
# needs this step again.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PREFIX="${EPW_PREFIX:-/opt/epaperclip-worker}"
UNIT="${EPW_UNIT_DIR:-/etc/systemd/system}/epaperclip-worker.service"
DIR="${EPW_ADMIN_DIR:-/opt/epaperclip-worker-admin}"
RULE="${EPW_SUDOERS_DIR:-/etc/sudoers.d}/epaperclip-worker"
say() { echo "epaperclip-worker: $*"; }
die() { echo "epaperclip-worker: $* Nothing was installed." >&2; exit 1; }

MODE=install WORKER_ID="" HOST_KEY=""
while [ $# -gt 0 ]; do
  case "$1" in
    --worker-id) WORKER_ID="${2:?--worker-id needs a value}"; shift ;;
    --host-key) HOST_KEY="${2:?--host-key needs a value}"; shift ;;
    --remove) MODE=remove ;;
    -h|--help) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option $1 (see --help)." ;;
  esac
  shift
done
[ "$(id -u)" = 0 ] || die "run as root (sudo)."

# An update started from the console works in this folder. The helper holds the lock until the update's own unit runs, so
# looking at the lock first and the unit second leaves no gap between them.
no_update() {
  if [ ! -d "$DIR" ] || { exec 8>>"$DIR/update.lock" && flock -n 8; }; then
    systemctl is-active --quiet epaperclip-worker-update.service || return 0
  fi
  echo "epaperclip-worker: a worker update is running. Nothing was changed. Try again in a few minutes." >&2
  exit 1
}

if [ "$MODE" = remove ]; then
  no_update
  rm -f "$RULE"; rm -rf "$DIR"
  say "removed the root helper and its sudo rule. The worker keeps running; the host can no longer manage this machine."
  exit 0
fi

# ---- checks (nothing is changed before all of them pass)
[[ "$WORKER_ID" =~ ^wrk_[0-9a-f]{12}$ ]] || die "--worker-id must be the id from the worker's Manage tab."
[[ "$HOST_KEY" =~ ^[0-9a-f]{32}$ ]] || die "--host-key must be the 32 character fingerprint from the worker's Manage tab."
for c in sudo visudo openssl curl flock systemctl systemd-run journalctl; do command -v "$c" >/dev/null || die "$c is needed and not installed."; done
openssl pkeyutl -help 2>&1 | grep -q -- -rawin || die "openssl 3 or newer is needed to check signatures."
for f in epw-admin verify-release.sh release-signing.pub; do [ -s "$HERE/$f" ] || die "$f is not next to this script; run it from the unpacked worker release."; done
[ -f "$UNIT" ] || die "there is no system-wide worker service ($UNIT). A worker installed with --user can't be managed: its own user could change the program that root would trust."

# Whether only root can change this path: the file and every folder above it, as written and with links followed.
only_root() {
  local p owner mode
  for p in "$1" "$(readlink -f -- "$1")"; do
    while :; do
      read -r owner mode < <(stat -L -c '%u %a' -- "$p") || return 1
      [ "$owner" = 0 ] && [ $((8#$mode & 8#022)) = 0 ] || return 1
      [ "$p" != / ] || break
      p="$(dirname -- "$p")"
    done
  done
}
for f in "$PREFIX" "$PREFIX/epaperclip-worker.mjs" "$UNIT" "$(dirname "$DIR")" "$(dirname "$RULE")"; do only_root "$f" || die "$f is missing, or someone other than root can change it."; done
grep -q "^ExecStart=.* $PREFIX/epaperclip-worker.mjs run\$" "$UNIT" || die "the worker service doesn't run $PREFIX/epaperclip-worker.mjs."

SVC_USER="$(sed -n 's/^User=//p' "$UNIT" | head -n 1)"
[[ "$SVC_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] && [ "$SVC_USER" != root ] || die "the worker service has no ordinary user of its own."
DATA="$(sed -n 's/^Environment=EPW_DIR=//p' "$UNIT" | head -n 1)"

# The worker's user can change config.json, so what it says counts only if it matches what the administrator read in the console.
from_config() { head -c 65536 "$DATA/config.json" 2>/dev/null | sed -n "s/^ *\"$1\": *\"\([A-Za-z0-9_-]*\)\".*/\1/p" | head -n 1; }
KEY="$(from_config hostKey)"
[[ "$KEY" =~ ^[A-Za-z0-9_-]{43}$ ]] || die "this worker hasn't been adopted yet, so it has no host key."
KEY="$(printf '%s=' "$KEY" | tr '_-' '/+')"
[ "$(printf '%s' "$KEY" | base64 -d | sha256sum | cut -c 1-32)" = "$HOST_KEY" ] || die "this worker's host key doesn't match that fingerprint. Compare it with the console."
[ "$(from_config workerId)" = "$WORKER_ID" ] || die "this machine was adopted under another worker id than $WORKER_ID."

# ---- install: everything is prepared beside its place, and the sudo rule comes last
no_update
NEW="$(mktemp -d "$DIR.new.XXXXXX")"
trap 'rm -rf "$NEW" "$RULE.new"' EXIT
chmod 0755 "$NEW"
install -m 0755 "$HERE/epw-admin" "$NEW/epw-admin"
install -m 0644 "$HERE/verify-release.sh" "$HERE/release-signing.pub" "$NEW/"
# An Ed25519 public key in PEM form is a fixed 12 byte header and the raw key.
printf -- '-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEA%s\n-----END PUBLIC KEY-----\n' "$KEY" >"$NEW/host.pem"
echo "$WORKER_ID" >"$NEW/worker-id"
# Used requests stay used when this is run again. The first time, everything signed before now counts as used.
if [ -f "$DIR/last" ]; then cp "$DIR/last" "$NEW/last"; else date +%s%3N >"$NEW/last"; fi
chmod 0644 "$NEW/host.pem" "$NEW/worker-id"; chmod 0600 "$NEW/last"
# "" means: with no arguments at all. sudo ignores files with a dot in their name, so the unchecked rule is never live.
printf '%s ALL=(root) NOPASSWD: %s ""\n' "$SVC_USER" "$DIR/epw-admin" >"$RULE.new"
chmod 0440 "$RULE.new"
visudo -cf "$RULE.new" >/dev/null 2>&1 || die "the sudo rule didn't pass visudo's check."
rm -rf "$DIR"; mv "$NEW" "$DIR"; mv -f "$RULE.new" "$RULE"
say "the host with key $HOST_KEY can now manage this worker ($WORKER_ID)."
say "Choose Refresh capabilities on the worker's page in the console. To take this away: sudo $0 --remove"
