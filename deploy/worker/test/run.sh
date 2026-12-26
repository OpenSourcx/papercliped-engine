#!/usr/bin/env bash
# Tests deploy/worker/install.sh, install-manage.sh and the root helper epw-admin on simulated machines: no systemd, no real
# users, no root. About half a minute.
#   bash deploy/worker/test/run.sh
# Each scenario is a temporary folder; EPW_TEST=1 and the EPW_* settings point every path into it, and stand-ins for
# useradd, id, chown and getent record what the installer asks for. The packaged bundle really runs (version, caps, config, status).
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
# On disk: /tmp is often a small memory disk that everything on the machine shares.
WORK="$(mktemp -d -p "${TMPDIR:-/var/tmp}")"; trap 'rm -rf "$WORK"' EXIT
# One pnpm download for all stand-in home folders, not 21 MB in each.
export COREPACK_HOME="$WORK/corepack"
pass=0; fail=0
ok()  { pass=$((pass+1)); echo "  ok   $1"; }
bad() { fail=$((fail+1)); echo "  FAIL $1"; [ -f "$H/out" ] && sed 's/^/       | /' "$H/out" | tail -n 15; }
check() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$d"; else bad "$d"; fi; }
nocheck() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then bad "$d"; else ok "$d"; fi; }

bash "$REPO/scripts/package-worker.sh" "$WORK/release" >"$WORK/pkg.out" 2>&1 || { cat "$WORK/pkg.out"; echo "packaging failed"; exit 1; }
TAR="$(ls "$WORK"/release/epaperclip-worker-*.tar.gz)"; SUM="$(cut -d' ' -f1 "$WORK/release/SHA256SUMS")"

mkdir -p "$WORK/pkg" && tar -xzf "$TAR" -C "$WORK/pkg" && PKG="$(dirname "$(find "$WORK/pkg" -name install.sh | head -1)")"
# Bash reads this before every script. It stops the two installers, before their first line, if any system path they would use
# (each \${EPW_NAME:-/default} in the script) isn't inside this test's folder. With --user most of them come from HOME instead.
cat >"$WORK/guard" <<'SH'
if [[ "${0##*/}" =~ ^install(-manage)?\.sh$ ]]; then
  _text="$(<"$0")"
  while [[ "$_text" =~ \$\{(EPW_[A-Z_]+):-/ ]]; do
    _name="${BASH_REMATCH[1]}" _text="${_text#*"${BASH_REMATCH[0]}"}"
    [[ "${!_name:-}" != "$EPW_TEST_ROOT"/* ]] || continue
    [[ " $* " != *" --user "* || "$HOME" != "$EPW_TEST_ROOT"/* || "$_name" =~ ^EPW_(ADMIN|SUDOERS)_DIR$ ]] || continue
    echo "${0##*/} $*: $_name is not in the test's folder" | tee -a "$EPW_TEST_ROOT/real-paths" >&2
    exit 97
  done
  unset _text _name
fi
SH
export EPW_TEST_ROOT="$WORK" BASH_ENV="$WORK/guard"

new_host() {
  H="$WORK/$1"; mkdir -p "$H/bin" "$H/log"
  for c in useradd userdel chown; do printf '#!/bin/sh\necho "%s $*" >> "%s/log/calls"\nexit 0\n' "$c" "$H" > "$H/bin/$c"; chmod +x "$H/bin/$c"; done
  printf '#!/bin/sh\n[ "$1" = "-u" ] && [ -z "$2" ] && { echo 0; exit 0; }\n[ "$1" = "-un" ] && { echo epwtest; exit 0; }\nexit 1\n' > "$H/bin/id"; chmod +x "$H/bin/id"
  printf '#!/bin/sh\nexit 2\n' > "$H/bin/getent"; chmod +x "$H/bin/getent"
  export PATH="$H/bin:$(echo "$PATH" | sed "s|$WORK/[^:]*/bin:||g")"
  export EPW_TEST=1 EPW_PREFIX="$H/opt" EPW_UNIT_DIR="$H/units" EPW_DATA="$H/data" EPW_WORKSPACES="$H/ws" EPW_BIN_DIR="$H/usrbin" EPW_USER=epwtest
  export EPW_ADMIN_DIR="$H/admin" EPW_SUDOERS_DIR="$H/sudoers"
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
cp "$NW/payload/epaperclip-worker.manifest.json" "$NW/hostman.json"; cp "$NW/payload/epaperclip-worker.manifest.sig" "$NW/hostman.sig"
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

echo "scenario: the installed version is recorded, and rollback restores the matching one"
V="$(cat "$PKG/VERSION")"
new_host versions
inst && ok "install" || bad "install"
check "the version is recorded in the program folder" test "$(cat "$H/opt/VERSION")" = "$V"
D3="$WORK/pkg3"; cp -r "$PKG" "$D3"; echo "// newer" >>"$D3/epaperclip-worker.mjs"; echo 7.0.0 >"$D3/VERSION"
bash "$D3/install.sh" >"$H/out" 2>&1; check "an upgrade records its own version" grep -qx 7.0.0 "$H/opt/VERSION"
inst --rollback; check "rollback records the version it went back to" test "$(cat "$H/opt/VERSION")" = "$V"
bash "$D2/install.sh" >"$H/out" 2>&1; nocheck "a folder that doesn't say its version leaves it unknown" test -e "$H/opt/VERSION"
inst --rollback; check "and rollback brings the known one back" test "$(cat "$H/opt/VERSION")" = "$V"

echo "scenario: the root helper for management (stand-ins for sudo's neighbours, systemd, curl and the journal)"
# Host keys and signed requests, made with the same code the host uses.
cat >"$WORK/sign.mjs" <<'JS'
import { existsSync, readFileSync, writeFileSync } from "node:fs";
const [, , repo, keyFile, worker, ago, action, arg] = process.argv;
const { generateIdentity, fingerprint, manageText, signWith } = await import(`${repo}/packages/worker-fabric/src/index.ts`);
if (!existsSync(keyFile)) { const id = generateIdentity(); writeFileSync(keyFile, JSON.stringify(id)); writeFileSync(`${keyFile}.fp`, fingerprint(id.publicKey)); writeFileSync(`${keyFile}.raw`, id.publicKey); }
if (worker) { const text = manageText({ workerId: worker, at: Date.now() - Number(ago), action, arg }); process.stdout.write(`${text}${signWith(JSON.parse(readFileSync(keyFile, "utf8")), Buffer.from(text))}\n`); }
JS
signer() { node --experimental-strip-types --no-warnings "$WORK/sign.mjs" "$REPO" "$@"; }
signer "$WORK/host.key"; signer "$WORK/other.key"
WID=wrk_0123456789ab; FP="$(cat "$WORK/host.key.fp")"
# The release package, but trusting the throwaway release key.
MP="$WORK/mpkg"; cp -r "$PKG" "$MP"; cp "$KD/k.pub" "$MP/release-signing.pub"
adopted() { # writes config.json as the daemon does
  node -e 'const fs=require("fs");const [,f,key,id]=process.argv;fs.writeFileSync(f,JSON.stringify({version:1,hostKey:key,workerId:id,name:"Keep"},null,2))' "$H/data/config.json" "$1" "$2"
}
managed_host() { # a worker with a workspace folder of its own; root's checks are answered by stand-ins
  new_host "$1"
  mkdir -p "$H/sudoers" "$H/rel"; : >"$H/notroot"; : >"$H/log/system"
  # Owner and mode of a path: root's, unless the test listed the path.
  printf '#!/bin/sh\nfor p; do :; done\ngrep -qxF -- "$p" "%s/notroot" && echo "1000 755" || echo "0 755"\n' "$H" >"$H/bin/stat"
  printf '#!/bin/sh\n[ -e "%s/badrule" ] && exit 1\ncp -f "$2" "%s/log/checked-rule"\n' "$H" "$H" >"$H/bin/visudo"
  printf '#!/bin/sh\nexit 0\n' >"$H/bin/sudo"; cp "$H/bin/sudo" "$H/bin/sleep"
  # systemctl: the restart count says whether the program that is in place now stays up.
  cat >"$H/bin/systemctl" <<SH
#!/bin/sh
echo "systemctl \$*" >>"$H/log/system"
case "\$*" in
  *is-active*epaperclip-worker-update*) [ -e "$H/updating" ] ;;
  *NRestarts*) if grep -q BROKEN "$H/opt/epaperclip-worker.mjs"; then echo 3; else echo 0; fi ;;
  "restart ollama.service") [ ! -e "$H/ollama-broken" ] ;;
esac
SH
  cat >"$H/bin/journalctl" <<SH
#!/bin/sh
echo "journalctl \$*" >>"$H/log/system"
cat "$H/journal"
SH
  cat >"$H/bin/curl" <<SH
#!/bin/sh
echo "curl \$*" >>"$H/log/system"
for u; do :; done
while [ -e "$H/slow" ]; do /bin/sleep 0.1; done
case "\$u" in https://github.com/OpenSourcx/papercliped-engine/releases/download/v9.9.9/*) exec cat "$H/rel/\${u##*/}" ;; esac
exit 22
SH
  # What systemd would start on its own, with an environment of its own.
  cat >"$H/bin/systemd-run" <<SH
#!/bin/sh
echo "systemd-run \$*" >>"$H/log/system"
while [ "\$1" != /bin/bash ]; do shift; done
env EPW_TEST=1 EPW_PREFIX="$H/opt" EPW_UNIT_DIR="$H/units" EPW_DATA="$H/data" EPW_WORKSPACES="$H/ws" EPW_BIN_DIR="$H/usrbin" EPW_ADMIN_DIR="$H/admin" EPW_SUDOERS_DIR="$H/sudoers" \\
  EPW_TEST_ROOT="$WORK" BASH_ENV="$WORK/guard" PATH="$H/bin:\$PATH" "\$@" >"$H/log/update" 2>&1
exit 0
SH
  chmod +x "$H"/bin/*
  bash "$MP/install.sh" --workspaces "$H/my work" >"$H/out" 2>&1 || bad "install the worker"
  adopted "$(cat "$WORK/host.key.raw")" "$WID"
  echo MACHINE-KEY >"$H/data/identity.json"
}
grant() { bash "$MP/install-manage.sh" "$@" >"$H/out" 2>&1; }
# The installed helper has fixed paths and its own PATH. The test runs a copy with only those lines pointed at this folder.
helper() {
  sed -e "s|^DIR=.*|DIR=$H/admin|" -e "s|^PREFIX=.*|PREFIX=$H/opt|" -e "s|^export PATH=|export PATH=$H/bin:$(dirname "$(command -v node)"):|" "$H/admin/epw-admin" >"$H/helper"; chmod +x "$H/helper"
  "$H/helper" "$@" >"$H/out" 2>"$H/err"
}
ask() { signer "$WORK/${KEY:-host}.key" "${W4:-$WID}" "${AGO:-0}" "$1" "${2:--}"; }
quiet() { [ ! -s "$H/log/system" ]; }
says() { grep -q -- "$1" "$H/err"; }

managed_host nohelper
nocheck "a fresh install puts in no helper" test -e "$H/admin"
check "and no sudo rule" test -z "$(ls "$H/sudoers")"

echo "  the installer of the helper"
clean() { check "$1: refused, saying why" bash -c "[ $RC -ne 0 ] && grep -q -- \"\$1\" '$H/out'" _ "$2"; check "$1: nothing left behind" bash -c "! ls -d '$H'/admin* 2>/dev/null && [ -z \"\$(ls '$H/sudoers')\" ]"; }
grant --worker-id "$WID" --host-key "$(cat "$WORK/other.key.fp")"; RC=$?; clean "wrong fingerprint" "doesn't match that fingerprint"
grant --worker-id wrk_ffffffffffff --host-key "$FP"; RC=$?; clean "wrong worker id" "adopted under another worker id"
echo "$H/opt" >"$H/notroot"; grant --worker-id "$WID" --host-key "$FP"; RC=$?; clean "a program folder root doesn't own" "someone other than root can change it"
echo "$H/units/epaperclip-worker.service" >"$H/notroot"; grant --worker-id "$WID" --host-key "$FP"; RC=$?; clean "a unit root doesn't own" "someone other than root can change it"
: >"$H/notroot"
touch "$H/badrule"; grant --worker-id "$WID" --host-key "$FP"; RC=$?; clean "a sudo rule that doesn't validate" "didn't pass visudo"; rm "$H/badrule"
mkdir "$H/few"; for c in bash env dirname id sed grep; do ln -s "$(PATH="${PATH#"$H/bin:"}" command -v $c)" "$H/few/$c"; done; ln -sf "$H/bin/id" "$H/few/id"
PATH="$H/few" /bin/bash "$MP/install-manage.sh" --worker-id "$WID" --host-key "$FP" >"$H/out" 2>&1; RC=$?; clean "missing tools" "is needed and not installed"
mv "$H/units/epaperclip-worker.service" "$H/unit.bak"; grant --worker-id "$WID" --host-key "$FP"; RC=$?; clean "a --user install" "installed with --user can't be managed"; mv "$H/unit.bak" "$H/units/epaperclip-worker.service"
grant --worker-id "$WID" --host-key "$FP" && ok "it installs with the right id and fingerprint" || bad "it installs with the right id and fingerprint"
check "the sudo rule is one user, one path and no arguments, and nothing else" test "$(cat "$H/sudoers/epaperclip-worker")" = "epwtest ALL=(root) NOPASSWD: $H/admin/epw-admin \"\""
check "visudo checked exactly that rule" cmp "$H/log/checked-rule" "$H/sudoers/epaperclip-worker"
if [ -x /usr/sbin/visudo ]; then check "the real visudo accepts it" bash -c "/usr/sbin/visudo -cf - <'$H/sudoers/epaperclip-worker'"; fi

echo "  requests the helper must refuse"
: >"$H/log/system"
printf '' | helper; RC=$?; check "empty input" bash -c "[ $RC -ne 0 ]"; check "  says it is malformed" says malformed
{ ask restart-ollama; head -c 2000 /dev/zero | tr '\0' a; } | helper; check "oversized input" says "too large"
ask restart-ollama | sed '$d' | helper; check "unsigned input" says malformed
ask restart-ollama | sed '$s/.*/'"$(printf 'A%.0s' $(seq 86))"'/' | helper; check "a made-up signature" says "isn't signed by the host"
KEY=other; ask restart-ollama | helper; KEY=host; check "another key" says "isn't signed by the host"
W4=wrk_ffffffffffff; ask restart-ollama | helper; W4=; check "another worker's id" says "for another worker"
AGO=121000; ask restart-ollama | helper; check "an expired request" says "older than 2 minutes"
AGO=-40000; ask restart-ollama | helper; AGO=0; check "a request from the future" says "in the future"
ask restart-ollama | sed 's/^restart-ollama$/logs/; s/^-$/worker/' | helper; check "a changed action" says "isn't signed by the host"
ask logs worker | sed 's/^worker$/ollama/' | helper; check "a changed argument" says "isn't signed by the host"
for a in restart-worker "model-pull llama3.2:1b" "model-remove llama3.2:1b" shell; do ask $a | helper; check "the action ${a%% *}" says "doesn't do this action"; done
ask logs "--since=today" | helper; check "a bad log name" says "Bad argument"
ask update "v1.0.0/../../evil" | helper; check "a bad tag" says "Bad argument"
ask restart-ollama >"$WORK/request"; helper restart-ollama <"$WORK/request"; check "any command line argument" says "takes no arguments"
cp "$H/data/config.json" "$H/config.bak"; adopted "$(cat "$WORK/other.key.raw")" wrk_ffffffffffff
KEY=other; W4=wrk_ffffffffffff; ask restart-ollama | helper; check "another host's key and id, although config.json names them now" says "isn't signed by the host"; KEY=host; W4=
cp "$H/config.bak" "$H/data/config.json"
check "none of these ran a system command" quiet

echo "  requests it carries out, once"
ask restart-ollama >"$H/req"; helper <"$H/req" && ok "restart-ollama" || bad "restart-ollama"
check "it restarts that one service" grep -qx "systemctl restart ollama.service" "$H/log/system"
: >"$H/log/system"; helper <"$H/req"; check "the same request in a new process" says "already used"; check "  and nothing runs" quiet
ask restart-ollama >"$H/req"; helper </dev/null; "$H/helper" <"$H/req" >/dev/null 2>"$H/e1" & "$H/helper" <"$H/req" >/dev/null 2>"$H/e2"; wait $!
check "two copies started together run once" test "$(grep -c "restart ollama.service" "$H/log/system")" = 1
check "  and one of them is told so" test "$(cat "$H/e1" "$H/e2" | grep -c "already used")" = 1
touch "$H/ollama-broken"; ask restart-ollama | helper; check "an Ollama that doesn't restart is a failure" says "didn't restart"; rm "$H/ollama-broken"
: >"$H/log/system"; echo "one line" >"$H/journal"; ask logs worker | helper; check "logs prints the log" grep -qx "one line" "$H/out"
check "it reads at most 200 lines of that service" grep -qx "journalctl -u epaperclip-worker.service -n 200 --no-pager -o short-iso" "$H/log/system"
{ echo CUT-OFF-SECRET; head -c 262000 /dev/zero | tr '\0' b; echo; for i in $(seq 40); do echo "line $i"; done; } >"$H/journal"
sed -i '1s/$/'"$(head -c 3000 /dev/zero | tr '\0' s)"'/' "$H/journal"; ask logs ollama | helper
check "a very long log is cut at a line, never in one" bash -c "! grep -q s '$H/out' && grep -qx 'line 40' '$H/out' && [ \$(wc -c <'$H/out') -le 262144 ]"
: >"$H/log/system"; echo oops >"$H/admin/last"; ask restart-ollama | helper; check "an unreadable record of used requests refuses" says "can't read its record"
rm "$H/admin/last"; ask restart-ollama | helper; check "a missing one too" says "can't read its record"; check "  and nothing runs" quiet
echo 0 >"$H/admin/last"
printf '#!/bin/sh\necho EVIL >>"%s/log/system"\n' "$H" >"$H/evil"; chmod +x "$H/evil"
ask logs worker >"$H/req"; echo hi >"$H/journal"
env "BASH_ENV=$H/evil" "BASH_FUNC_journalctl%%=() { $H/evil; }" "BASH_FUNC_openssl%%=() { true; }" PATH="$H" OPENSSL_CONF=/nonexistent TAR_OPTIONS=x "$H/helper" <"$H/req" >"$H/out" 2>&1
check "the caller's environment changes nothing" bash -c "grep -qx hi '$H/out' && ! grep -q EVIL '$H/log/system'"

echo "  updates"
release() { # <version> [extra line]: a signed worker release at the tag v9.9.9
  local d="$H/build/epaperclip-worker-$1"; rm -rf "$H/build" "$H/rel"; mkdir -p "$H/build" "$H/rel"; cp -r "$PKG" "$d"
  echo "$1" >"$d/VERSION"; echo "// build $1 ${2:-}" >>"$d/epaperclip-worker.mjs"
  tar -czf "$H/rel/epaperclip-worker-$1.tar.gz" -C "$H/build" "epaperclip-worker-$1"
  RELEASE_SIGNING_KEY="$(cat "$KD/${RKEY:-k}.pem")" node "$REPO/scripts/sign-worker-release.mjs" --dir "$H/rel" --public "$KD/${RKEY:-k}.pub" >/dev/null || echo "signing failed"
}
kept() { check "$1" says "$2"; check "  and the old version stays" bash -c "cmp -s '$H/opt/epaperclip-worker.mjs' '$H/before.mjs' && [ \"\$(cat '$H/opt/VERSION' 2>/dev/null)\" = '$3' ] && ! grep -q systemd-run '$H/log/system'"; }
cp "$H/units/epaperclip-worker.service" "$H/unit.before"
release 8.0.0; : >"$H/log/system"; ask update v9.9.9 | helper && ok "a signed newer release installs" || { bad "a signed newer release installs"; cat "$H/err"; }
check "the new program is in place" grep -q "// build 8.0.0" "$H/opt/epaperclip-worker.mjs"
check "and its version is recorded" grep -qx 8.0.0 "$H/opt/VERSION"
check "it runs in a unit of its own" grep -q "^systemd-run .*--unit=epaperclip-worker-update " "$H/log/system"
check "it asks only for HTTPS, with a time limit" bash -c "! grep '^curl' '$H/log/system' | grep -qv -- '--proto =https --proto-redir =https --max-time [0-9]* https://github.com/OpenSourcx/'"
check "the unit, with its custom workspace folder, is untouched" bash -c "cmp '$H/unit.before' '$H/units/epaperclip-worker.service' && grep -q 'EPW_WORKSPACES=$H/my work' '$H/units/epaperclip-worker.service'"
check "the machine key is untouched" grep -qx MACHINE-KEY "$H/data/identity.json"
check "the settings are untouched" cmp "$H/config.bak" "$H/data/config.json"
cp "$H/opt/epaperclip-worker.mjs" "$H/before.mjs"
: >"$H/log/system"; ask update v9.9.9 | helper; kept "an equal version" "already installed" 8.0.0
release 7.9.9; : >"$H/log/system"; ask update v9.9.9 | helper; kept "an older version" "is older than" 8.0.0
RKEY=other; release 8.1.0; RKEY=k; : >"$H/log/system"; ask update v9.9.9 | helper; kept "a release signed by another key" "signature is not valid" 8.0.0
release 8.1.0; echo x >>"$H/rel/epaperclip-worker-8.1.0.tar.gz"; : >"$H/log/system"; ask update v9.9.9 | helper; kept "a changed tarball" "doesn't match the signed manifest" 8.0.0
release 8.1.0; cp "$NW/hostman.json" "$H/rel/epaperclip-worker.manifest.json"; cp "$NW/hostman.sig" "$H/rel/epaperclip-worker.manifest.sig"; : >"$H/log/system"; ask update v9.9.9 | helper; kept "a manifest signed for the host release" "isn't for a worker release" 8.0.0
release 8.1.0; : >"$H/log/system"; ask update v9.9.8 | helper; kept "a release that isn't there" "couldn't be downloaded" 8.0.0
head -c 20000 /dev/zero >"$H/rel/epaperclip-worker.manifest.json"; : >"$H/log/system"; ask update v9.9.9 | helper; kept "a manifest over the size limit" "couldn't be downloaded" 8.0.0
release 8.1.0; touch "$H/updating"; : >"$H/log/system"; ask update v9.9.9 | helper; kept "a second update at the same time" "already running" 8.0.0; rm "$H/updating"
mv "$H/opt/VERSION" "$H/version.bak"; : >"$H/log/system"; ask update v9.9.9 | helper; kept "an unknown installed version" "version is unknown" ""; mv "$H/version.bak" "$H/opt/VERSION"
release 8.2.0 BROKEN; ask update v9.9.9 | helper
check "a version that doesn't stay up was tried" grep -q "going back" "$H/log/update"
check "  and ends on the previous program" cmp "$H/before.mjs" "$H/opt/epaperclip-worker.mjs"
check "  with the matching recorded version" grep -qx 8.0.0 "$H/opt/VERSION"
release 8.1.0; : >"$H/log/system"; touch "$H/slow"
ask update v9.9.9 >"$H/req"; "$H/helper" <"$H/req" >/dev/null 2>"$H/e1" & first=$!
for i in $(seq 100); do grep -q '^curl' "$H/log/system" && break; /bin/sleep 0.1; done
ask update v9.9.9 >"$H/req2"; "$H/helper" <"$H/req2" >/dev/null 2>"$H/e2" & second=$!
for i in $(seq 100); do [ -s "$H/e2" ] && break; /bin/sleep 0.1; done
check "a second update while the first is still downloading is refused" grep -q "already running" "$H/e2"
check "  and downloads nothing" test "$(grep -c '^curl' "$H/log/system")" = 1
ask logs worker >"$H/req"; "$H/helper" <"$H/req" >"$H/out" 2>"$H/err"; check "  while logs can still be read" grep -qx hi "$H/out"
busy() { grant "$@"; [ $? -ne 0 ] && grep -q "a worker update is running" "$H/out" && [ -x "$H/admin/epw-admin" ] && [ -d "$H/admin/update" ] && [ -s "$H/sudoers/epaperclip-worker" ]; }
check "  and the helper isn't replaced under it" busy --worker-id "$WID" --host-key "$FP"
check "  or removed" busy --remove
rm "$H/slow"; wait $first $second
check "  and the first one installs, once" bash -c "grep -q '// build 8.1.0' '$H/opt/epaperclip-worker.mjs' && [ \$(grep -c systemd-run '$H/log/system') = 1 ]"
touch "$H/updating"
check "while an update is installing, the helper isn't replaced" busy --worker-id "$WID" --host-key "$FP"
check "  or removed" busy --remove
rm "$H/updating"
. "$REPO/deploy/verify-release.sh"
release 8.1.0; R="$H/rel"
check "the verifier takes a worker release only when asked to" epc_verify_release "$R/epaperclip-worker-8.1.0.tar.gz" "$R/epaperclip-worker.manifest.json" "$R/epaperclip-worker.manifest.sig" "$KD/k.pub" "" "" worker
nocheck "  never as a host release" epc_verify_release "$R/epaperclip-worker-8.1.0.tar.gz" "$R/epaperclip-worker.manifest.json" "$R/epaperclip-worker.manifest.sig" "$KD/k.pub"
printf 'host release' >"$H/host.tar"
check "a host release still passes as one" epc_verify_release "$H/host.tar" "$NW/hostman.json" "$NW/hostman.sig" "$KD/k.pub"
nocheck "  never as a worker release" epc_verify_release "$H/host.tar" "$NW/hostman.json" "$NW/hostman.sig" "$KD/k.pub" "" "" worker

echo "  installing it again, and taking it away"
ask logs worker >"$H/req"; helper <"$H/req"; check "installing over an earlier one works" grant --worker-id "$WID" --host-key "$FP"; helper <"$H/req"; check "a used request stays used after installing again" says "already used"
grant --remove && ok "--remove succeeds" || bad "--remove succeeds"
check "the helper and the rule are gone" bash -c "[ ! -e '$H/admin' ] && [ -z \"\$(ls '$H/sudoers')\" ]"
check "the worker is still installed" test -f "$H/opt/epaperclip-worker.mjs"
ask logs worker >"$H/req"; check "it installs again after a removal" grant --worker-id "$WID" --host-key "$FP"; helper <"$H/req"; check "a request from before the first install counts as used" says "already used"
printf '#!/bin/sh\ncase "$*" in *"%s"*) echo "rm: cannot remove the rule: Permission denied" >&2; exit 1 ;; esac\nexec /bin/rm "$@"\n' "$H/sudoers" >"$H/bin/rm"; chmod +x "$H/bin/rm"
check "an uninstall that can't remove the sudo rule fails and says so" bash -c "! bash '$MP/install.sh' --uninstall >'$H/out' 2>&1 && grep -q 'cannot remove the rule' '$H/out' && ! grep -q 'removed the service' '$H/out'"
/bin/rm "$H/bin/rm"
bash "$MP/install.sh" --uninstall >"$H/out" 2>&1; check "install.sh --uninstall removes both too" bash -c "[ ! -e '$H/admin' ] && [ -z \"\$(ls '$H/sudoers')\" ] && [ ! -e '$H/opt' ]"
for f in epw-admin install-manage.sh verify-release.sh release-signing.pub; do check "the release contains $f" test -s "$PKG/$f"; done
check "the packed public key is the project's" cmp "$PKG/release-signing.pub" "$REPO/deploy/release-signing.pub"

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

echo "scenario: no real system path was used"
check "no installer was started with a real system path" test ! -e "$WORK/real-paths"; cat "$WORK/real-paths" 2>/dev/null
# --help changes nothing, so these are safe even if the guard didn't work.
for s in install.sh install-manage.sh; do
  check "  $s runs with every path in the test's folder" bash "$PKG/$s" --help
  for v in EPW_PREFIX EPW_ADMIN_DIR EPW_SUDOERS_DIR; do check "  $s is stopped without $v" bash -c "env -u $v bash '$PKG/$s' --help >'$H/out' 2>&1; [ \$? = 97 ] && ! grep -q sudo '$H/out'"; done
done
check "  and so is a --user one without the helper's paths" bash -c "env -u EPW_ADMIN_DIR bash '$PKG/install.sh' --user --help >/dev/null 2>&1; [ \$? = 97 ]"

echo; echo "worker installer: $pass passed, $fail failed"
[ "$fail" = 0 ]
