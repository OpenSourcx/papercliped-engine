#!/usr/bin/env bash
# Tests deploy/worker/install.sh on simulated machines: no systemd, no real users. About ten seconds.
#   bash deploy/worker/test/run.sh
# Each scenario is a temporary folder; EPW_TEST=1 and the EPW_* settings point every path into it, and stand-ins for
# useradd, id, chown and getent record what the installer asks for. The packaged bundle really runs (version, caps, config, status).
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
pass=0; fail=0
ok()  { pass=$((pass+1)); echo "  ok   $1"; }
bad() { fail=$((fail+1)); echo "  FAIL $1"; [ -f "$H/out" ] && sed 's/^/       | /' "$H/out" | tail -n 15; }
check() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$d"; else bad "$d"; fi; }
nocheck() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then bad "$d"; else ok "$d"; fi; }

bash "$REPO/scripts/package-worker.sh" "$WORK/release" >"$WORK/pkg.out" 2>&1 || { cat "$WORK/pkg.out"; echo "packaging failed"; exit 1; }
TAR="$(ls "$WORK"/release/epaperclip-worker-*.tar.gz)"; SUM="$(cut -d' ' -f1 "$WORK/release/SHA256SUMS")"

mkdir -p "$WORK/pkg" && tar -xzf "$TAR" -C "$WORK/pkg" && PKG="$(dirname "$(find "$WORK/pkg" -name install.sh | head -1)")"
new_host() {
  H="$WORK/$1"; mkdir -p "$H/bin" "$H/log"
  for c in useradd userdel chown; do printf '#!/bin/sh\necho "%s $*" >> "%s/log/calls"\nexit 0\n' "$c" "$H" > "$H/bin/$c"; chmod +x "$H/bin/$c"; done
  printf '#!/bin/sh\n[ "$1" = "-u" ] && [ -z "$2" ] && { echo 0; exit 0; }\n[ "$1" = "-un" ] && { echo epwtest; exit 0; }\nexit 1\n' > "$H/bin/id"; chmod +x "$H/bin/id"
  printf '#!/bin/sh\nexit 2\n' > "$H/bin/getent"; chmod +x "$H/bin/getent"
  export PATH="$H/bin:$(echo "$PATH" | sed "s|$WORK/[^:]*/bin:||g")"
  export EPW_TEST=1 EPW_PREFIX="$H/opt" EPW_UNIT_DIR="$H/units" EPW_DATA="$H/data" EPW_WORKSPACES="$H/ws" EPW_BIN_DIR="$H/usrbin" EPW_USER=epwtest
  unset EPW_NODE
}
inst() { bash "$PKG/install.sh" "$@" >"$H/out" 2>&1; }
run_in_tmp() { ( cd "$(mktemp -d "$WORK/x.XXXX")" && "$@" ); }

echo "scenario: fresh install from a verified tarball"
new_host fresh
inst --tarball "$TAR" --sha256 "$SUM" --name Orion --ollama-url http://127.0.0.1:11434 --max-context 4096 --slots 1 && ok "install succeeds" || bad "install succeeds"
check "bundle installed" test -s "$H/opt/epaperclip-worker.mjs"
check "account-local Aider installer shipped" test -x "$H/opt/install-aider.sh"
check "unit file filled in" grep -q "ExecStart=.*epaperclip-worker.mjs run" "$H/units/epaperclip-worker.service"
nocheck "no unfilled placeholders in the unit" grep -q "@[A-Z]*@" "$H/units/epaperclip-worker.service"
check "unit runs as the service user" grep -q "^User=epwtest" "$H/units/epaperclip-worker.service"
check "boots with the machine" grep -q "WantedBy=multi-user.target" "$H/units/epaperclip-worker.service"
check "restarts on failure" grep -q "Restart=always" "$H/units/epaperclip-worker.service"
check "system user created, no shell, no home creation" grep -q "useradd --system --user-group --home-dir .* --no-create-home --shell /usr/sbin/nologin epwtest" "$H/log/calls"
check "state folder is private" test "$(stat -c %a "$H/data")" = 750
check "settings written" grep -q '"maxContext": 4096' "$H/data/config.json"
check "name written" grep -q '"name": "Orion"' "$H/data/config.json"
check "prints how to adopt" grep -q "epaperclip-worker adopt" "$H/out"
check "prints ePaperclip Worker ready" grep -q "ePaperclip Worker ready" "$H/out"
check "command wrapper exists" test -x "$H/usrbin/epaperclip-worker"
check "packaged daemon answers status" bash -c "EPW_DIR='$H/data' node '$H/opt/epaperclip-worker.mjs' status | grep -q 'not adopted'"
check "packaged daemon reports capabilities" bash -c "EPW_DIR='$H/data' EPW_WORKSPACES='$H/ws' node '$H/opt/epaperclip-worker.mjs' caps | grep -q '\"workspaceRoot\"'"
check "opens no port (no listen in the unit)" bash -c "! grep -qi 'ListenStream' '$H/units/epaperclip-worker.service'"

echo "scenario: upgrade keeps settings and the machine key, and rolls back"
new_host upgrade
inst && ok "first install" || bad "first install"
EPW_DIR="$H/data" node "$H/opt/epaperclip-worker.mjs" config name=Keep >/dev/null
echo '{"privatePem":"KEEP-ME","publicKey":"x"}' > "$H/data/identity.json"
cp "$H/opt/epaperclip-worker.mjs" "$H/v1.mjs"
D2="$WORK/pkg2"; mkdir -p "$D2"; cp "$PKG/install.sh" "$PKG/epaperclip-worker.service" "$D2/"; ( cat "$H/v1.mjs"; echo "// v2" ) > "$D2/epaperclip-worker.mjs"
bash "$D2/install.sh" >"$H/out" 2>&1 && ok "upgrade succeeds" || bad "upgrade succeeds"
check "settings preserved" grep -q '"name": "Keep"' "$H/data/config.json"
check "machine key untouched" grep -q KEEP-ME "$H/data/identity.json"
check "previous version kept" test -f "$H/opt/epaperclip-worker.mjs.prev"
check "new version in place" grep -q "// v2" "$H/opt/epaperclip-worker.mjs"
inst --rollback && ok "rollback succeeds" || bad "rollback succeeds"
nocheck "rolled back to v1" grep -q "// v2" "$H/opt/epaperclip-worker.mjs"
check "re-running the same install is harmless" bash "$PKG/install.sh"

echo "scenario: refuses before changing anything"
new_host badsum
inst --tarball "$TAR" --sha256 0000000000000000000000000000000000000000000000000000000000000000 && bad "wrong checksum refused" || ok "wrong checksum refused"
check "says nothing was installed" grep -q "Nothing was installed" "$H/out"
nocheck "no files written after a checksum failure" test -e "$H/opt/epaperclip-worker.mjs"
inst --tarball "$TAR" && bad "tarball without checksum refused" || ok "tarball without checksum refused"
new_host oldnode
printf '#!/bin/sh\ncase "$*" in *versions*) echo 18;; *-v*) echo v18.0.0;; *) exit 0;; esac\n' > "$H/oldnode"; chmod +x "$H/oldnode"
EPW_NODE="$H/oldnode" inst && bad "old Node refused" || ok "old Node refused"
check "explains the Node requirement" grep -q "Node.js 22 or newer" "$H/out"
nocheck "nothing created for an old Node" test -e "$H/opt"
new_host nonode
PATH="$H/bin:/usr/bin-nonexistent" EPW_NODE=/no/such/node inst && bad "missing Node refused" || ok "missing Node refused"
new_host checkonly
inst --check && ok "--check passes on a good machine" || bad "--check passes on a good machine"
nocheck "--check changes nothing" test -e "$H/opt"

echo "scenario: uninstall"
new_host remove
inst && ok "install" || bad "install"
echo secret > "$H/data/identity.json"; mkdir -p "$H/ws/co/agent/run"; echo work > "$H/ws/co/agent/run/f"
inst --uninstall && ok "uninstall succeeds" || bad "uninstall succeeds"
nocheck "service files gone" test -e "$H/units/epaperclip-worker.service"
nocheck "program gone" test -e "$H/opt"
check "key and settings kept by default" test -f "$H/data/identity.json"
check "workspaces kept by default" test -f "$H/ws/co/agent/run/f"
inst && inst --uninstall --purge && ok "purge succeeds" || bad "purge succeeds"
nocheck "purge removes the key" test -e "$H/data"
check "purge keeps workspaces" test -d "$H/ws"
check "purge removes the user" grep -q "userdel epwtest" "$H/log/calls"
inst && inst --uninstall --purge-workspaces && ok "purge workspaces" || bad "purge workspaces"
nocheck "workspaces removed" test -e "$H/ws"

echo "scenario: per-user install with no root (--user)"
new_host userinst
unset EPW_PREFIX EPW_UNIT_DIR EPW_DATA EPW_WORKSPACES EPW_BIN_DIR EPW_USER
export HOME="$H/home"; mkdir -p "$HOME"
inst --user --name Orion --max-context 4096 && ok "user install succeeds" || bad "user install succeeds"
check "files under ~/.local" test -s "$HOME/.local/epaperclip-worker/epaperclip-worker.mjs"
check "user unit written" test -f "$HOME/.config/systemd/user/epaperclip-worker.service"
nocheck "user unit has no User= line" grep -q "^User=" "$HOME/.config/systemd/user/epaperclip-worker.service"
check "user unit starts with the user manager" grep -q "WantedBy=default.target" "$HOME/.config/systemd/user/epaperclip-worker.service"
check "workspaces default to ~/epaperclip-workspaces" grep -q "$HOME/epaperclip-workspaces" "$HOME/.config/systemd/user/epaperclip-worker.service"
check "key and settings in ~/.local/share" test -f "$HOME/.local/share/epaperclip-worker/config.json"
nocheck "no system user created" test -s "$H/log/calls"
check "wrapper in ~/.local/bin" test -x "$HOME/.local/bin/epaperclip-worker"
inst --user --uninstall && ok "user uninstall succeeds" || bad "user uninstall succeeds"
nocheck "user program gone" test -e "$HOME/.local/epaperclip-worker"
check "user settings kept" test -f "$HOME/.local/share/epaperclip-worker/config.json"
nocheck "no Node and no --fetch-node: refused" env PATH="$H/bin:/nonexistent" EPW_NODE=/no/node bash "$PKG/install.sh" --user --check

echo "scenario: epaperclip --worker (the npm command): verify the signed worker release, install it, pair"
# A throwaway signing key (made fresh, never kept) and the worker release signed with it, laid out the way
# npm/epaperclip/scripts/prepack.mjs packs it.
KD="$WORK/wkeys"; mkdir -p "$KD"
node --input-type=module -e '
import { generateReleaseKey } from "'"$REPO"'/scripts/release-lib.mjs";
import { writeFileSync } from "node:fs";
for (const n of ["k", "other"]) { const g = generateReleaseKey(); writeFileSync(process.argv[1] + "/" + n + ".pem", g.privatePem); writeFileSync(process.argv[1] + "/" + n + ".pub", g.publicPem); }
' "$KD"
RELEASE_SIGNING_KEY="$(cat "$KD/k.pem")" node "$REPO/scripts/sign-worker-release.mjs" --dir "$WORK/release" --public "$KD/k.pub" >"$WORK/sign.out" 2>&1 && ok "the worker release signs" || { bad "the worker release signs"; cat "$WORK/sign.out"; }
NW="$WORK/npmw"; mkdir -p "$NW/bin" "$NW/payload"; cp "$REPO/npm/epaperclip/bin/epaperclip.js" "$NW/bin/"
TARNAME="$(basename "$TAR")"
for f in "$TARNAME" epaperclip-worker.manifest.json epaperclip-worker.manifest.sig; do cp "$WORK/release/$f" "$NW/payload/"; done; cp "$KD/k.pub" "$NW/payload/release-signing.pub"
new_host npmworker
wk() { node "$NW/bin/epaperclip.js" --worker "$@" >"$H/out" 2>&1; RC=$?; }
refused() { check "$1" bash -c "[ '$RC' -ne 0 ] && grep -q -- \"\$2\" '$H/out' && [ ! -e '$H/opt' ] && [ ! -e '$H/usrbin/epaperclip-worker' ]" _ "$2"; }
echo tampered >>"$NW/payload/$TARNAME"; wk
refused "a tampered worker release is refused, nothing installed" "doesn.t match its signed checksum"
cp "$WORK/release/$TARNAME" "$NW/payload/"
mv "$NW/payload/epaperclip-worker.manifest.sig" "$WORK/sig.bak"; wk
refused "a worker release with no signature is refused" "incomplete or unsigned"
mv "$WORK/sig.bak" "$NW/payload/epaperclip-worker.manifest.sig"
cp "$KD/other.pub" "$NW/payload/release-signing.pub"; wk
refused "a worker release signed by another key is refused" "signature is not valid"
cp "$KD/k.pub" "$NW/payload/release-signing.pub"
# A manifest the project really signed, but for the host release: it must not pass as the worker's.
node --input-type=module -e '
import { buildManifest, privateKeyFrom, signManifest } from "'"$REPO"'/scripts/release-lib.mjs";
import { readFileSync, writeFileSync } from "node:fs";
const m = buildManifest({ version: "1.0.0", tarball: Buffer.from("host release") });
writeFileSync(process.argv[1] + "/epaperclip-worker.manifest.json", m);
writeFileSync(process.argv[1] + "/epaperclip-worker.manifest.sig", signManifest(m, privateKeyFrom(readFileSync(process.argv[2], "utf8"))));
' "$NW/payload" "$KD/k.pem"; wk
refused "a manifest signed for the host release does not pass as the worker's" "not for this worker release file"
for f in epaperclip-worker.manifest.json epaperclip-worker.manifest.sig; do cp "$WORK/release/$f" "$NW/payload/"; done
rm "$NW/payload/release-signing.pub"; wk
refused "a package with no pinned key says to run release-keygen" "release-keygen"
cp "$KD/k.pub" "$NW/payload/release-signing.pub"
wk --bogus; check "an unknown option is refused before anything happens" bash -c "[ '$RC' -eq 2 ] && grep -q 'unknown option --bogus' '$H/out' && [ ! -e '$H/opt' ]"
wk --name; check "an option missing its value is refused" bash -c "[ '$RC' -eq 2 ] && grep -q -- '--name needs a value' '$H/out'"

wk --name Orion --max-context 4096 --slots 1
check "a verified worker release installs, passing the options to the installer" bash -c "[ '$RC' -eq 0 ] && grep -q 'worker release .* verified (signature and checksum)' '$H/out' && test -s '$H/opt/epaperclip-worker.mjs' && grep -q '\"name\": \"Orion\"' '$H/data/config.json' && grep -q '\"maxContext\": 4096' '$H/data/config.json'"
check "it leads into pairing: says exactly what to run next" grep -q "epaperclip --worker connect <code>" "$H/out"
check "and the installed service account is the unprivileged one the installer makes" grep -q "useradd --system --user-group" "$H/log/calls"
calls_before="$(wc -l <"$H/log/calls")"
wk
check "running it again doesn't reinstall: it says so and points at upgrade" bash -c "[ '$RC' -eq 0 ] && grep -q 'already installed' '$H/out' && ! grep -q 'verified' '$H/out' && [ \"\$(wc -l <'$H/log/calls')\" = '$calls_before' ]"
wk install
check "install upgrades on request, verifying again" bash -c "[ '$RC' -eq 0 ] && grep -q 'verified (signature and checksum)' '$H/out'"
wk --check
check "--check runs the installer's checks only" bash -c "[ '$RC' -eq 0 ] && ! grep -q 'Installed. Next' '$H/out'"

echo "scenario: epaperclip --worker connect (per-user): installs if needed, then hands over to the real pairing command"
new_host npmworkeruser
unset EPW_PREFIX EPW_UNIT_DIR EPW_DATA EPW_WORKSPACES EPW_BIN_DIR EPW_USER
export HOME="$H/home"; mkdir -p "$HOME"
wk connect --user not-a-real-pairing-code
check "it installs for the user, then runs the worker's own connect (which rejects a bad code)" bash -c "[ '$RC' -ne 0 ] && grep -q 'worker release .* verified' '$H/out' && grep -q '1/4  Looking at this machine' '$H/out' && test -s '$HOME/.local/epaperclip-worker/epaperclip-worker.mjs'"
wk connect --user not-a-real-pairing-code
check "a second connect doesn't reinstall, and still reaches the pairing step" bash -c "[ '$RC' -ne 0 ] && grep -q 'already installed' '$H/out' && ! grep -q 'verified' '$H/out' && grep -q '1/4  Looking at this machine' '$H/out'"

echo "scenario: install-aider links the pinned Aider where the worker looks first"
new_host aider
export HOME="$H/home"; mkdir -p "$HOME/.local/bin" "$H/nodebin"
printf '#!/bin/sh\necho 1000\n' > "$H/bin/id"
# Stand-in for Python: `-m venv DIR` makes a venv whose pip does nothing and whose Aider reports the pinned version.
cat > "$H/bin/python3" <<'PY'
#!/bin/sh
[ "$1 $2" = "-m venv" ] || { echo "Python 3.12.0"; exit 0; }
mkdir -p "$3/bin"
printf '#!/bin/sh\nexit 0\n' > "$3/bin/python"
printf '#!/bin/sh\necho "aider 0.86.2"\n' > "$3/bin/aider"
chmod +x "$3/bin/python" "$3/bin/aider"
PY
chmod +x "$H/bin/python3"
ln -s "$(node -p process.execPath)" "$H/nodebin/node"
for d in "$H/nodebin" "$HOME/.local/bin"; do printf '#!/bin/sh\necho "aider 0.10.0"\n' > "$d/aider"; chmod +x "$d/aider"; done
bash "$PKG/install-aider.sh" >"$H/out" 2>&1 && ok "install-aider succeeds" || bad "install-aider succeeds"
check "the account's own Aider is left alone" grep -q "0.10.0" "$HOME/.local/bin/aider"
PATH="$H/nodebin:$PATH" EPW_DIR="$H/data" node "$PKG/epaperclip-worker.mjs" caps >"$H/out" 2>&1
check "the packaged worker reports the pinned version, not the global one" grep -q '"aider": "0.86.2"' "$H/out"

echo; echo "worker installer: $pass passed, $fail failed"
[ "$fail" = 0 ]
