"""Composio: Google Drive sign-in for job backups, through the Composio CLI.

The factory holds no Composio key. It runs the `composio` CLI that you install
and sign in to on the machine the board runs on (in WSL if the board runs in
WSL, in Windows if it runs in Windows), and asks it:

  composio whoami                                    are you signed in?
  composio connections list --toolkit googledrive    is Google Drive connected?
  composio link googledrive                          Google's consent, only when no
                                                     Drive account is connected yet
  composio execute <TOOL> -d - --account <id>        run a Drive tool as that account

It never runs `composio connections remove`, `composio logout`, or anything
else that changes an account you already have, and it never turns backups on.
config.json keeps only the id of the Drive account to use (not a secret), in
backups.composio.connected_account_id, and only after you picked it or it was
the only one.

Usage:
  factory/bin/composio status      where things stand and what to do next
  factory/bin/composio connect     connect Google Drive (Google's consent page opens
                                   in your browser); does nothing if one is connected
  factory/bin/composio use <id>    pick which connected Drive account backups use,
                                   when you have more than one
"""

import json
import re
import subprocess
import sys
from pathlib import Path

from factorylib import settingsfile
from factorylib.composiocli import (
    ANSI, AlreadyConnected, ComposioError, clean, find_cli, host, install_hint, json_in, run,
    windows_copy_from_wsl)
from factorylib.install import HERE
from factorylib.machine import home
from factorylib.schema import setting
from factorylib.settingscheck import write_config

TOOLKIT = "googledrive"
LEGACY_KEY_ENV = "COMPOSIO_API_KEY"  # the pasted key of early v2.1: no longer read
STATES = {
    "cli_missing": "Composio CLI isn't installed",
    "signed_out": "Signed out of Composio",
    "drive_disconnected": "Google Drive isn't connected",
    "drive_choose": "More than one Google Drive account",
    "drive_connected": "Google Drive connected",
    "error": "Couldn't check Composio",
    "unknown": "Not checked yet",
}


def signed_out_message(text):
    t = (text or "").lower()
    return any(s in t for s in ("not logged in", "composio login", "log in", "login required", "logged out"))


def legacy_key_saved():
    """Is the old pasted key still in ~/.factory/secrets.json? Only whether: never its value."""
    try:
        return bool(json.loads((home() / "secrets.json").read_text()).get(LEGACY_KEY_ENV))
    except (OSError, ValueError, AttributeError):
        return False


def drive_accounts(cli):
    """Your ACTIVE Google Drive accounts, as `connections list` shows them."""
    rc, out, err = run(cli, ["connections", "list", "--toolkit", TOOLKIT])
    if rc != 0:
        if signed_out_message(err + out):
            raise ComposioError("signed out")
        raise ComposioError(clean(err or out) or f"`composio connections list` exited {rc}")
    data = json_in(out)
    if isinstance(data, dict) and isinstance(data.get("items"), list):  # `link --list` shape
        items = data["items"]
    elif isinstance(data, dict):
        items = data.get(TOOLKIT) or []
    elif isinstance(data, list):
        items = data
    else:
        raise ComposioError("`composio connections list` didn't print the JSON this factory expects")
    accounts = []
    for a in items:
        if not isinstance(a, dict) or not isinstance(a.get("id"), str):
            continue
        if str(a.get("status", "")).upper() != "ACTIVE":
            continue
        slug = ((a.get("toolkit") or {}).get("slug") if isinstance(a.get("toolkit"), dict) else None) or TOOLKIT
        if slug != TOOLKIT:
            continue
        accounts.append({k: a.get(k) for k in ("id", "alias", "word_id", "display_name") if a.get(k) is not None})
    return accounts


def pick(accounts, saved):
    """(account id to use, state). Reuses the saved one, or the only one; never
    picks among several on its own."""
    ids = [a["id"] for a in accounts]
    if saved and saved in ids:
        return saved, "drive_connected"
    if saved and ids:
        return None, "drive_choose"  # the saved account is gone: a silent switch would be a pick
    if not saved and len(ids) == 1:
        return ids[0], "drive_connected"
    if len(ids) > 1:
        return None, "drive_choose"
    return None, "drive_disconnected"


def next_step(state, kind, enabled):
    if state == "cli_missing":
        return {**install_hint(kind), "action": None}
    if state == "signed_out":
        return {"say": "Sign in to Composio: your browser opens Composio’s sign-in", "command": "composio login",
                "action": "login"}
    if state == "drive_disconnected":
        return {"say": "Connect Google Drive: Google’s consent page opens in your browser",
                "command": "factory/bin/composio connect", "action": "connect"}
    if state == "drive_choose":
        return {"say": "Pick which Google Drive account job backups use", "command": "factory/bin/composio use <id>",
                "action": "choose"}
    if state == "drive_connected":
        return None if enabled else {"say": "Ready. Job backups stay off until you turn them on", "command": None,
                                     "action": None}
    if state == "error":
        return {"say": "Run `composio whoami` in a terminal on this machine to see what’s wrong",
                "command": "composio whoami", "action": None}
    return None


def status(config, live=True):
    """For the settings window, `backup status` and `composio status`: never raises,
    and never holds a key, a token or a sign-in link."""
    c = setting(config, "backups.composio")
    h = host()
    saved = c.get("connected_account_id") or None
    info = {"state": "unknown", "host": h["kind"], "host_label": h["label"], "cli": None, "signed_in": None,
            "email": None, "accounts": [], "connected_account_id": saved, "using": None, "folder": c["folder"],
            "connected": False, "message": "", "next": None, "error": None, "note": None,
            "legacy_key_saved": legacy_key_saved()}
    enabled = bool(setting(config, "backups.enabled"))

    def done(state, error=None, note=None):
        info["state"], info["message"] = state, STATES[state]
        info["error"], info["note"] = error, note
        info["connected"] = state == "drive_connected"
        info["next"] = next_step(state, h["kind"], enabled)
        return info

    cli = find_cli(h["kind"])
    if not cli:
        note = ("There is a Windows copy (composio.exe), but this board runs in WSL and can’t use it."
                if h["kind"] == "wsl" and windows_copy_from_wsl() else None)
        return done("cli_missing", note=note)
    info["cli"] = cli
    if not live:
        return done("unknown")
    try:
        rc, out, err = run(cli, ["whoami"], timeout=30)
    except ComposioError as e:
        return done("error", str(e))
    if rc != 0:
        if signed_out_message(err + out):
            info["signed_in"] = False
            return done("signed_out")
        return done("error", clean(err or out) or f"`composio whoami` exited {rc}")
    info["signed_in"] = True
    me = json_in(out)
    if isinstance(me, dict) and isinstance(me.get("email"), str):
        info["email"] = me["email"]
    try:
        info["accounts"] = drive_accounts(cli)
    except ComposioError as e:
        if str(e) == "signed out":
            info["signed_in"] = False
            return done("signed_out")
        return done("error", str(e))
    info["using"], state = pick(info["accounts"], saved)
    note = None
    if saved and not info["using"]:
        note = "The Drive account this project used isn’t connected any more."
    return done(state, note=note)


def need_cli():
    cli = find_cli()
    if not cli:
        raise ComposioError("the Composio CLI isn't installed on this machine: " + install_hint(host()["kind"])["command"])
    return cli


def start_link():
    """Google's consent for a new Drive connection, without waiting: the link to
    open and the pending account's id. Call only when no Drive account is ACTIVE;
    the CLI itself also refuses a second account that has no alias."""
    cli = need_cli()
    rc, out, err = run(cli, ["link", TOOLKIT, "--no-wait", "--no-browser"], timeout=90)
    if rc != 0:
        if "already exists" in (err + out).lower():
            raise AlreadyConnected("a Google Drive account is already connected; nothing was changed")
        if signed_out_message(err + out):
            raise ComposioError("signed out of Composio: run `composio login` first")
        raise ComposioError(clean(err or out) or f"`composio link` exited {rc}")
    data = json_in(out)
    url = data.get("redirect_url") if isinstance(data, dict) else None
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ComposioError("`composio link` didn't print a consent link")
    return {"redirect_url": url, "connected_account_id": data.get("connected_account_id")}


_login = []  # the board's background `composio login --poll`, so it starts only once


def start_login():
    """Composio's sign-in, for the board: the link to open in the browser, and a
    background `composio login --poll` that finishes it once you've signed in.
    The CLI keeps the credential (in your OS keyring); the factory never sees it."""
    cli = need_cli()
    rc, out, err = run(cli, ["login", "--no-wait", "--no-browser"], timeout=60)
    text = ANSI.sub("", out + "\n" + err)
    if "already logged in" in text.lower():
        return {"url": None, "already": True}
    urls = re.findall(r"https://[^\s'\"<>()]+", text)
    if rc != 0 or not urls:
        raise ComposioError("the CLI didn't give a sign-in link here: run `composio login` in a terminal on this machine")
    if not (_login and _login[0].poll() is None):
        kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform.startswith("win"):
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            kw["start_new_session"] = True
        _login[:] = [subprocess.Popen([cli, "login", "--poll", "--timeout", "600"], **kw)]
    return {"url": urls[0], "already": False}


_account_cache = {}


def account_for(c):
    """The Drive account to run tools as: the saved one, or the only one."""
    saved = c.get("connected_account_id") or None
    if saved in _account_cache:
        return _account_cache[saved]
    cli = need_cli()
    try:
        accounts = drive_accounts(cli)
    except ComposioError as e:
        if str(e) == "signed out":
            raise ComposioError("signed out of Composio: run `composio login`")
        raise
    use, state = pick(accounts, saved)
    if state == "drive_choose":
        raise ComposioError("more than one Google Drive account is connected: pick one in the settings window "
                            "or with `factory/bin/composio use <id>`")
    if not use:
        raise ComposioError("Google Drive isn't connected: connect it in the settings window or with "
                            "`factory/bin/composio connect`")
    _account_cache[saved] = use
    return use


def execute(c, slug, arguments):
    """Run one of Composio's Drive tools through the CLI. Arguments go in on
    stdin, so a large backup never hits the command-line length limit."""
    cli = need_cli()
    account = account_for(c)
    rc, out, err = run(cli, ["execute", slug, "-d", "-", "--account", account],
                       input=json.dumps(arguments), timeout=180)
    res = json_in(out)
    if isinstance(res, dict) and res.get("storedInFile") and isinstance(res.get("outputFilePath"), str):
        try:  # the CLI keeps answers over 40 KB in a file and prints where
            res = json.loads(Path(res["outputFilePath"]).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ComposioError(f"{slug}: couldn't read the answer the CLI saved")
    if not isinstance(res, dict):
        if signed_out_message(err + out):
            raise ComposioError("signed out of Composio: run `composio login`")
        raise ComposioError(f"{slug} failed: {clean(err or out) or f'exit {rc}'}")
    if rc != 0 or not res.get("successful", False):
        why = res.get("error") or clean(err) or "no reason given"
        raise ComposioError(f"{slug} failed: {clean(why if isinstance(why, str) else json.dumps(why))}")
    return res.get("data") or {}


def save_account(project, account_id):
    """Write the chosen Drive account's id (not a secret) to config.json. Touches
    nothing else: backups stay on or off as they were."""
    config, version = settingsfile.read_config(project)
    config.setdefault("backups", {}).setdefault("composio", {})["connected_account_id"] = account_id
    return write_config(project, config, version)


def choose(project, account_id):
    """Pick one of your ACTIVE Drive accounts for this project."""
    accounts = drive_accounts(need_cli())
    if account_id not in [a["id"] for a in accounts]:
        raise ComposioError(f"{account_id} isn't one of your connected Google Drive accounts")
    _account_cache.clear()
    return save_account(project, account_id)


def describe(a):
    extra = [x for x in (a.get("alias"), a.get("display_name"), a.get("word_id")) if x]
    return a["id"] + (f" ({', '.join(extra)})" if extra else "")


def print_status(s):
    print(f"{s['message']} (board host: {s['host_label']})")
    if s.get("email"):
        print(f"composio account: {s['email']}")
    if s["state"] == "drive_connected":
        print(f"google drive account: {s['using']}")
    if s["state"] == "drive_choose":
        for a in s["accounts"]:
            print(f"  {describe(a)}")
    for line in (s.get("note"), s.get("error")):
        if line:
            print(line)
    if s.get("next"):
        print(f"next: {s['next']['say']}" + (f"\n  {s['next']['command']}" if s["next"].get("command") else ""))
    if s.get("legacy_key_saved"):
        print(f"an old pasted {LEGACY_KEY_ENV} is still saved in ~/.factory/secrets.json; the factory no longer "
              f"uses it (remove it with: factory/bin/settings key remove {LEGACY_KEY_ENV})")


def main(argv):
    if not argv or argv[0] in {"-h", "--help", "help"}:
        print(__doc__.strip())
        return 0
    try:
        config = HERE.read_config()
        if argv[0] == "status":
            s = status(config)
            print_status(s)
            return 0 if s["connected"] else 1
        if argv[0] == "use":
            if len(argv) != 2:
                print("usage: factory/bin/composio use <connected account id>", file=sys.stderr)
                return 2
            choose(HERE.repo, argv[1])
            print(f"job backups will use Google Drive account {argv[1]}")
            return 0
        if argv[0] == "connect":
            s = status(config)
            if s["state"] == "drive_connected":
                print(f"Google Drive is already connected ({s['using']}); nothing to do.")
                return 0
            if s["state"] != "drive_disconnected":
                print_status(s)
                return 1
            # The CLI's own flow: it opens Google's consent and waits until the account is ACTIVE.
            rc = subprocess.call([s["cli"], "link", TOOLKIT])
            after = status(HERE.read_config())
            if after["state"] == "drive_connected":
                if not after["connected_account_id"]:
                    save_account(HERE.repo, after["using"])
                print(f"Google Drive is connected ({after['using']}). Job backups can use it once you turn them on.")
                return 0
            print_status(after)
            return rc or 1
        print(f"unknown command {argv[0]!r}\n\n{__doc__.strip()}", file=sys.stderr)
        return 2
    except ComposioError as e:
        print(f"composio: {e}", file=sys.stderr)
        return 1
