"""The tailscale command on this machine.

    ask_tailscale(*args)       run it, or stop and say what to do
    run_ts(args)    run it and never stop
    me(), funnel_on(port), port_open(port)
"""

import json
import os
import shutil
import socket
import stat
import subprocess
import sys
from functools import partial
from pathlib import Path

from factorylib.cli import fail

die = partial(fail, "tailnet")


def tailscale_bin():
    """`tailscale`, or on WSL the Windows app's `tailscale.exe` (Windows is
    usually where Tailscale runs; WSL passes localhost through to it)."""
    for name in ("tailscale", "tailscale.exe"):
        found = shutil.which(name)
        if found:
            return found
    return None


def tailscale_socket():
    """Use the system daemon, or a single user-owned Linux daemon socket."""
    if not sys.platform.startswith("linux"):
        return None
    if override := os.environ.get("FACTORY_TAILSCALE_SOCKET"):
        return override
    if any(p.is_socket() for p in (Path("/var/run/tailscale/tailscaled.sock"),
                                    Path("/var/run/tailscaled.sock"))):
        return None
    uid = os.getuid()
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{uid}")
    try:
        if runtime.stat().st_uid != uid or runtime.stat().st_mode & 0o022:
            return None
        matches = []
        for p in runtime.glob("tailscale*/tailscaled.sock"):
            try:
                metadata = p.lstat()
                if (stat.S_ISSOCK(metadata.st_mode) and metadata.st_uid == uid
                        and not p.parent.is_symlink() and p.parent.stat().st_uid == uid
                        and not p.parent.stat().st_mode & 0o022):
                    matches.append(str(p))
            except OSError:
                continue
        return matches[0] if len(matches) == 1 else None
    except OSError:
        return None


def ts_command(exe, args):
    sock = tailscale_socket() if not exe.lower().endswith(".exe") else None
    return [exe, *(["--socket=" + sock] if sock else []), *args]


def ask_tailscale(*args, check=True):
    exe = tailscale_bin()
    if not exe:
        die("the tailscale command isn't installed here. Install Tailscale first:\n"
            "  Linux:          curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up\n"
            "  WSL on Windows: install the Windows app from https://tailscale.com/download and sign in;\n"
            "                  WSL then finds tailscale.exe by itself")
    res = subprocess.run(ts_command(exe, args), capture_output=True, text=True)
    if check and res.returncode != 0:
        msg = (res.stderr or res.stdout).strip()
        hint = ""
        if "access denied" in msg.lower() or "permission" in msg.lower():
            hint = ("\nOn Linux, let your user change Tailscale settings once with:\n"
                    "  sudo tailscale set --operator=$USER")
        die(f"`tailscale {' '.join(args)}` failed: {msg[-600:]}{hint}")
    return res


def me():
    """(login, tailnet DNS name) of this machine's Tailscale."""
    st = json.loads(ask_tailscale("status", "--json").stdout or "{}")
    if st.get("BackendState") != "Running":
        die(f"Tailscale isn't connected here (state: {st.get('BackendState') or 'unknown'}). "
            "Sign in first: `tailscale up` (or the Tailscale app on Windows).")
    me_ = st.get("Self") or {}
    user = (st.get("User") or {}).get(str(me_.get("UserID"))) or {}
    dns = (me_.get("DNSName") or "").rstrip(".")
    return user.get("LoginName"), dns


def funnel_on(port):
    """True if Tailscale Funnel (public) is on for this port."""
    res = ask_tailscale("serve", "status", "--json", check=False)
    try:
        st = json.loads(res.stdout or "{}")
    except ValueError:
        return False
    return any(k.endswith(f":{port}") and v for k, v in (st.get("AllowFunnel") or {}).items())


def port_open(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def run_ts(args, timeout=20):
    """(returncode, stdout, stderr). returncode None: not installed; "timeout": no answer.
    stdin is closed, so a command that wants to ask something fails instead of waiting."""
    exe = tailscale_bin()
    if not exe:
        return None, "", "tailscale isn't installed here"
    try:
        res = subprocess.run(ts_command(exe, args), capture_output=True, text=True, timeout=timeout,
                             stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        return "timeout", out, ""
    except OSError as e:
        return 127, "", str(e)
    return res.returncode, res.stdout or "", res.stderr or ""
