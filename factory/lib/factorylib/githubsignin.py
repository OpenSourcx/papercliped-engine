"""Signing in to the board with GitHub, from a phone or another device.

    start(person)               ask GitHub for a code: {"id", "code", "url", "expires_in", "every"}
    check(person, id, device)   has it been approved? {"state": waiting, done, denied or expired}; done
                                comes with "login" and "cookie", which this device keeps
    signed_in(person, cookies)  the GitHub account of the device behind a request, or None
    sign_out(cookies)           forget this device
    devices(), forget(person)   everyone signed in; forget every device of one Tailscale user

GitHub's device flow, through the Factory GitHub App: the person approves the App's code on github.com.
It needs only the App's public client ID, so the App's key stays with the broker. Factory asks GitHub
once who approved, then drops the token: it is never saved, printed or sent on.

`person` is the Tailscale login. A device's cookie works for that login only, and
~/.factory/signins/devices.json keeps its fingerprint, never the cookie.
"""

import hashlib
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookies import CookieError, SimpleCookie

from factorylib import files
from factorylib.machine import home

CLIENT_ID = "Iv23liC2HiMixKhqohAL"  # the KpnWorld Software Factory App's; public, not a secret
SAVED = home() / "signins" / "devices.json"  # a folder of its own, for you alone
COOKIE = "__Host-factory-device"  # __Host-: only over HTTPS, only for this exact address
KEPT = 400 * 24 * 3600  # seconds; the longest a browser keeps a cookie
WAITING_EACH = 5  # codes one person can have open at once

FLOWS = {}
FLOWS_LOCK = threading.Lock()


class SignInError(ValueError):
    """Why not, for the person signing in."""


class Flow:
    def __init__(self, person, said):
        self.person, self.device_code = person, said["device_code"]
        self.every = max(1, int(said.get("interval") or 5))
        self.ends = time.monotonic() + int(said.get("expires_in") or 900)
        self.next = time.monotonic() + self.every
        self.lock = threading.Lock()


def github(url, form=None, token=None):
    """One answer from GitHub. FACTORY_GITHUB_URL is where the tests keep theirs."""
    base = os.environ.get("FACTORY_GITHUB_URL")
    if base:
        url = base.rstrip("/") + urllib.parse.urlsplit(url).path
    headers = {"Accept": "application/json", "User-Agent": "software-factory",
               **({"Authorization": f"Bearer {token}"} if token else {})}
    req = urllib.request.Request(url, headers=headers, data=urllib.parse.urlencode(form).encode() if form else None)
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            said = json.loads(res.read(100_000))
    except (OSError, ValueError) as e:  # its text could hold what was sent, so it isn't repeated
        raise SignInError("GitHub didn't answer; try again in a moment") from e
    if not isinstance(said, dict):
        raise SignInError("GitHub's answer made no sense; try again")
    return said


def start(person):
    said = github("https://github.com/login/device/code", {"client_id": CLIENT_ID})
    if not said.get("device_code") or not said.get("user_code"):
        raise SignInError("GitHub won't start a sign-in: the App's owner must turn on Device Flow in the App's settings"
                          if said.get("error") == "device_flow_disabled" else "GitHub won't start a sign-in right now")
    flow, flow_id = Flow(person, said), secrets.token_urlsafe(24)
    with FLOWS_LOCK:
        for old in [k for k, f in FLOWS.items() if f.ends < time.monotonic()]:
            del FLOWS[old]
        for old in [k for k, f in FLOWS.items() if f.person == person][:-(WAITING_EACH - 1)]:
            del FLOWS[old]
        FLOWS[flow_id] = flow
    # The address is ours, not one an answer names: it is where a person types a code.
    return {"id": flow_id, "code": str(said["user_code"]), "url": "https://github.com/login/device",
            "expires_in": int(flow.ends - time.monotonic()), "every": flow.every}


def check(person, flow_id, device=""):
    with FLOWS_LOCK:
        flow = FLOWS.get(flow_id)
    if flow is None or flow.person != person or flow.ends < time.monotonic():
        return {"state": "expired"}
    if not flow.lock.acquire(blocking=False):
        return {"state": "waiting"}
    try:
        if time.monotonic() < flow.next:
            return {"state": "waiting"}
        flow.next = time.monotonic() + flow.every
        try:
            said = github("https://github.com/login/oauth/access_token", {
                "client_id": CLIENT_ID, "device_code": flow.device_code,
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
        except SignInError:
            return {"state": "waiting"}  # asked again next time
        token, why = said.get("access_token"), said.get("error")
        if not token:
            if why == "slow_down":
                flow.every += 5
                flow.next += 5
            if why in {"authorization_pending", "slow_down"}:
                return {"state": "waiting"}
            FLOWS.pop(flow_id, None)
            return {"state": "denied" if why == "access_denied" else "expired"}
        FLOWS.pop(flow_id, None)  # a code signs in one device, once
        who = github("https://api.github.com/user", token=token)
        if not isinstance(who.get("id"), int) or not isinstance(who.get("login"), str) or who.get("type", "User") != "User":
            raise SignInError("GitHub didn't say whose account that is; sign in again")
        return {"state": "done", "login": who["login"], "cookie": remember(person, who["login"], who["id"], device)}
    finally:
        flow.lock.release()


# ---- the devices that are signed in ----------------------------------------------


def fingerprint(cookie):
    return hashlib.sha256(cookie.encode()).hexdigest()


def saved():
    """{fingerprint: device}. A file that can't be read signs everyone out."""
    data = files.read_json(SAVED)
    return {k: v for k, v in data.items() if isinstance(v, dict) and isinstance(v.get("id"), int)
            and isinstance(v.get("login"), str) and isinstance(v.get("person"), str)
            and isinstance(v.get("at"), (int, float)) and time.time() - v["at"] < KEPT} if isinstance(data, dict) else {}


def change(edit):
    with files.locked(SAVED.with_suffix(".lock")):
        kept = edit(saved())
        files.write(SAVED, json.dumps(kept, indent=2) + "\n", private=True)


def remember(person, login, account_id, device):
    cookie = secrets.token_urlsafe(32)
    row = {"person": person, "login": login, "id": account_id, "at": int(time.time()), "device": device[:200]}
    change(lambda kept: {**kept, fingerprint(cookie): row})
    return cookie


def cookie_in(cookies):
    try:
        found = SimpleCookie(cookies or "").get(COOKIE)
    except CookieError:
        return ""
    return found.value if found else ""


def signed_in(person, cookies):
    cookie = cookie_in(cookies)
    row = saved().get(fingerprint(cookie)) if cookie else None
    return {"login": row["login"], "id": row["id"]} if row and row["person"] == person else None


def sign_out(cookies):
    gone = fingerprint(cookie_in(cookies))
    change(lambda kept: {k: v for k, v in kept.items() if k != gone})


def set_cookie(value):
    """The header that gives a device its cookie, or with "" takes it away."""
    return ("Set-Cookie", f"{COOKIE}={value}; Path=/; Max-Age={KEPT if value else 0}; Secure; HttpOnly; SameSite=Lax")


def devices():
    return sorted(saved().values(), key=lambda d: d["at"])


def forget(person):
    """How many devices of this Tailscale user were signed out."""
    before = [d for d in devices() if d["person"] == person.strip().lower()]
    if before:
        change(lambda kept: {k: v for k, v in kept.items() if v["person"] != person.strip().lower()})
    return len(before)
