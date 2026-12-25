"""The Composio CLI on this machine: finding it and running it.

    find_cli(), install_hint(kind), run(...), json_in(text)
    clean(text)     what it printed, with nothing that looks like a key

It never runs a command that changes an account you have (NEVER).
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from factorylib.machine import HOST_LABEL, home, host_kind

INSTALL_SH = "curl -fsSL https://composio.dev/install | sh"
INSTALL_PS = "irm https://raw.githubusercontent.com/ComposioHQ/composio/next/install.ps1 | iex"
# Commands this file must never run, whatever calls it: they change accounts you have.
NEVER = [("connections", "remove"), ("logout",), ("dev", "connected-accounts", "remove")]


class ComposioError(Exception):
    pass


class AlreadyConnected(ComposioError):
    pass


def host(plat=None, env=None, proc_version=None):
    """native Windows, WSL, Mac or Linux: the CLI has to be on the same one as the board."""
    kind = host_kind(plat, env, proc_version)
    distro = (os.environ if env is None else env).get("WSL_DISTRO_NAME")
    return {"kind": kind, "label": f"WSL ({distro})" if kind == "wsl" and distro else HOST_LABEL[kind]}


def install_hint(kind):
    if kind == "windows":
        return {"say": "Install the Composio CLI in PowerShell on this Windows machine (Composio calls Windows "
                       "support experimental), then open a new terminal and restart the board",
                "command": INSTALL_PS}
    where = {"wsl": "in your WSL terminal: the board runs in WSL, so a Windows copy doesn't count",
             "mac": "in Terminal", "linux": "in a terminal"}[kind]
    return {"say": f"Install the Composio CLI {where}, then open a new terminal and restart the board",
            "command": INSTALL_SH}


def find_cli(kind=None):
    """The composio binary on this machine, or None. The board may run without
    your shell's PATH, so the installer's own folders are checked too."""
    override = os.environ.get("FACTORY_COMPOSIO_CLI")
    if override:
        return override if Path(override).is_file() else None
    found = shutil.which("composio")
    if found:
        return found
    kind = kind or host()["kind"]
    home = Path.home()
    names = ([home / ".composio" / "composio.exe", home / ".composio" / "bin" / "composio.exe"] if kind == "windows"
             else [home / ".local" / "bin" / "composio", home / ".composio" / "composio",
                   home / ".composio" / "bin" / "composio"])
    for p in names:
        if p.is_file() and (kind == "windows" or os.access(p, os.X_OK)):
            return str(p)
    return None


def windows_copy_from_wsl():
    """In WSL: is there a Windows composio.exe on PATH? Only to explain why it doesn't count."""
    return bool(shutil.which("composio.exe"))


ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
TOKENISH = re.compile(r"\b(?:uak|ak|sk|pk|key|tok|token)_[A-Za-z0-9_\-]{6,}|\b[A-Za-z0-9_\-]{32,}\b")


def clean(text, limit=300):
    """CLI output made safe to show or log: no colour codes, nothing that looks
    like a key, one short paragraph."""
    text = ANSI.sub("", text or "")
    text = TOKENISH.sub("[hidden]", text)
    text = " ".join(text.split())
    return text[:limit] + ("…" if len(text) > limit else "")


def run(cli, args, input=None, timeout=60):
    for bad in NEVER:
        if tuple(args[:len(bad)]) == bad:
            raise ComposioError(f"refused to run `composio {' '.join(bad)}`: the factory never changes your accounts")
    env = {**os.environ, "NO_COLOR": "1", "FORCE_COLOR": "0"}
    kw = {}
    if sys.platform.startswith("win"):
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = subprocess.run([cli, *args], input=input, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=timeout, env=env, **kw)
    except subprocess.TimeoutExpired:
        raise ComposioError(f"`composio {args[0]}` didn't answer in {timeout} seconds")
    except OSError as e:
        raise ComposioError(f"couldn't run the Composio CLI ({e.strerror or e})")
    return res.returncode, res.stdout or "", res.stderr or ""


def json_in(text):
    """The JSON value in a command's stdout (it may follow other lines)."""
    text = ANSI.sub("", text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                return dec.raw_decode(text[i:])[0]
            except ValueError:
                continue
    return None
