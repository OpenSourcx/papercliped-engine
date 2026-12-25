"""Who may open the board from the tailnet: ~/.factory/tailnet.json.

    load(), save(cfg)
    viewer(headers, cfg)    the Tailscale user behind a request, if you allow them; else None
    github_login(cfg, login)    their own GitHub account, when it is known; else ""
    refused_page(headers), self_serve_page()    what anyone else sees
"""

import json
import re

from factorylib.machine import home

CONFIG = home() / "tailnet.json"
DEFAULTS = {"enabled": False, "port": 8701, "https_port": 8443, "allow": [], "actions": "allowed", "github": {},
            "sign_in": "optional"}
GITHUB_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")


def load():
    try:
        data = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        data = {}
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in data.items() if k in DEFAULTS})
    cfg["allow"] = [str(a).strip() for a in cfg.get("allow") or [] if str(a).strip()]
    links = cfg["github"] if isinstance(cfg["github"], dict) else {}
    cfg["github"] = {str(k).strip().lower(): v for k, v in links.items() if isinstance(v, str) and GITHUB_NAME.fullmatch(v)}
    # required: a phone shows nothing until its person signs in with GitHub. Anything but a plain "optional" is that.
    cfg["sign_in"] = "optional" if cfg["sign_in"] == "optional" else "required"
    return cfg


def save(cfg):
    home().mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n")
    tmp.replace(CONFIG)


def viewer(headers, cfg):
    """The Tailscale user behind a request, if they may see the board; else None.
    Tailscale Serve sets Tailscale-User-Login (and strips any copy the client
    sent). Tagged devices and Funnel traffic get no login, so they're refused."""
    login = (headers.get("Tailscale-User-Login") or "").strip()
    if not login:
        return None
    allow = {a.lower() for a in cfg["allow"]}
    if "*" not in allow and login.lower() not in allow:
        return None
    return {"login": login, "name": (headers.get("Tailscale-User-Name") or "").strip() or login}


def github_login(cfg, login):
    """The GitHub account of a Tailscale user: the one you linked, or the one they sign in to
    Tailscale with (Tailscale names those people name@github). Anyone else's isn't known: ""."""
    login = login.strip().lower()
    name, _, provider = login.rpartition("@")
    own = name if provider == "github" and GITHUB_NAME.fullmatch(name) else ""
    return cfg["github"].get(login) or own


def refused_page(headers):
    login = (headers.get("Tailscale-User-Login") or "").strip()
    if login:
        why = (f"<p>{esc(login)} isn't allowed to see this board.</p>"
               f"<p>The board's owner can let you in with:</p>"
               f"<pre style='white-space:pre-wrap;word-break:break-all'>factory/plugins/tailnet allow {esc(login)}</pre>")
    else:
        why = ("<p>This board opens only through Tailscale Serve, for a person signed in "
               "to the tailnet. Tagged devices and public links can't open it.</p>")
    return ("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>Factory board</title><body style='background:#14151b;color:#e4e5ea;"
            "font:15px/1.5 -apple-system,sans-serif;padding:28px'>"
            f"<h1 style='font-size:18px'>Not allowed</h1>{why}</body>").encode()


def self_serve_page():
    """What a phone sees while this machine is in self-serve mode."""
    return ("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>Factory board</title><body style='background:#14151b;color:#e4e5ea;"
            "font:15px/1.5 -apple-system,sans-serif;padding:28px'>"
            "<h1 style='font-size:18px'>Self-serve mode</h1>"
            "<p>This machine serves its board only to itself, on localhost. To open it from "
            "your phone or another device, switch it to Connected serve: Settings, Machine, on "
            "the desktop board, or <code>factory/bin/settings serve connected</code>.</p></body>").encode()


def esc(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))
