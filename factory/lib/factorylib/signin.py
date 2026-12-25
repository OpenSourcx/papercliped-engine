"""Signing in to a provider from the settings window.

    start_login(name, conf), start_drive_login(remote)   a CLI's own sign-in, which the page can watch
    LOGINS                                               the ones running, by id
    openrouter_start(...), openrouter_finish(state, code)   OpenRouter's, in the browser
"""

import base64
import hashlib
import json
import os
import re
import secrets as pysecrets
import shutil
import subprocess
import threading
import time
import urllib.request

from factorylib.keys import set_secret
from factorylib.settingsfile import SettingsError

CLI_LOGINS = {  # provider type → its own sign-in and status commands
    "claude": {"login": ["claude", "auth", "login"], "status": ["claude", "auth", "status", "--json"]},
    "codex-cli": {"login": ["codex", "login"], "status": ["codex", "login", "status"]},
}
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\r")
URL = re.compile(r"(?:https://|http://(?:127\.0\.0\.1|localhost):\d+/)[^\s\"'<>\x1b]*")


class Login:
    """A CLI's own sign-in, run in a terminal the settings window can see: its
    output, any sign-in link it prints, and a box for a code it asks for."""

    def __init__(self, provider, cmd):
        import pty
        self.id = pysecrets.token_urlsafe(9)
        self.provider = provider
        self.cmd = cmd
        self.output = ""
        self.started = time.time()
        self.lock = threading.Lock()
        import termios
        master, slave = pty.openpty()
        try:  # don't echo what you type (a code) back into the output the page shows
            attrs = termios.tcgetattr(slave)
            attrs[3] &= ~termios.ECHO
            termios.tcsetattr(slave, termios.TCSANOW, attrs)
        except termios.error:
            pass
        env = {**os.environ, "BROWSER": "true", "TERM": "dumb", "NO_COLOR": "1"}
        self.proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave, env=env,
                                     start_new_session=True, close_fds=True)
        os.close(slave)
        self.master = master
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        while True:
            try:
                chunk = os.read(self.master, 4096)
            except OSError:
                break
            if not chunk:
                break
            with self.lock:
                self.output = (self.output + ANSI.sub("", chunk.decode(errors="replace")))[-20000:]
        self.proc.wait()

    def send(self, text):
        if self.proc.poll() is not None:
            raise SettingsError("the sign-in has already finished")
        os.write(self.master, (text.strip() + "\n").encode())

    def cancel(self):
        if self.proc.poll() is None:
            self.proc.terminate()

    def state(self):
        with self.lock:
            out = self.output
        rc = self.proc.poll()
        if rc is None and time.time() - self.started > 900:
            self.cancel()
        return {"id": self.id, "provider": self.provider, "command": " ".join(self.cmd),
                "running": rc is None, "exit": rc, "output": out[-4000:],
                "urls": list(dict.fromkeys(URL.findall(out)))[-3:]}


LOGINS = {}


def start_drive_login(remote):
    """rclone's own Google sign-in, for job backups. drive.file scope: rclone
    sees only the files it makes. The token stays in rclone's config."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", remote or ""):
        raise SettingsError("a remote name is letters, digits, - and _")
    if not shutil.which("rclone"):
        raise SettingsError("rclone isn't installed on this machine (sudo apt install rclone, or rclone.org/install)")
    name = f"drive:{remote}"
    for old in list(LOGINS.values()):
        if old.provider == name:
            old.cancel()
    login = Login(name, ["rclone", "config", "create", remote, "drive", "scope=drive.file"])
    LOGINS[login.id] = login
    return login


def start_login(name, conf):
    kind = conf.get("type")
    spec = CLI_LOGINS.get(kind)
    if not spec:
        raise SettingsError(f"{name} doesn't sign in through a CLI")
    cmd = list(spec["login"])
    if kind == "codex-cli":
        cmd[0] = conf.get("bin") or "codex"
    if not shutil.which(cmd[0]):
        raise SettingsError(f"`{cmd[0]}` isn't installed on this machine")
    for old in list(LOGINS.values()):
        if old.provider == name:
            old.cancel()
    login = Login(name, cmd)
    LOGINS[login.id] = login
    return login


OAUTH = {}  # state → {verifier, provider, key_env, base_url, created}


def openrouter_start(name, conf, callback_base):
    """The link that sends you to OpenRouter to approve a key for the factory.
    OpenRouter sends you back to callback_base/<state> with a code, which
    openrouter_finish trades for the key."""
    verifier = pysecrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = pysecrets.token_urlsafe(18)
    for k in [k for k, v in OAUTH.items() if time.time() - v["created"] > 900]:
        OAUTH.pop(k, None)
    OAUTH[state] = {"verifier": verifier, "provider": name, "created": time.time(),
                    "key_env": conf.get("api_key_env") or "OPENROUTER_API_KEY",
                    "base_url": conf.get("base_url", "https://openrouter.ai/api/v1")}
    site = re.sub(r"/api/v1/?$", "", OAUTH[state]["base_url"].rstrip("/"))
    callback = f"{callback_base.rstrip('/')}/{state}"
    from urllib.parse import urlencode
    return f"{site}/auth?" + urlencode({"callback_url": callback, "code_challenge": challenge,
                                        "code_challenge_method": "S256"})


def openrouter_finish(state, code):
    pending = OAUTH.pop(state, None)
    if not pending or time.time() - pending["created"] > 900:
        raise SettingsError("this sign-in link has expired; start again from Settings")
    if not code or len(code) > 2000:
        raise SettingsError("OpenRouter didn't send a code back")
    body = json.dumps({"code": code, "code_verifier": pending["verifier"],
                       "code_challenge_method": "S256"}).encode()
    req = urllib.request.Request(pending["base_url"].rstrip("/") + "/auth/keys", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            key = json.loads(resp.read()).get("key")
    except urllib.error.HTTPError as e:
        raise SettingsError(f"OpenRouter refused the code (HTTP {e.code})")
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise SettingsError(f"couldn't reach OpenRouter: {e}")
    if not key:
        raise SettingsError("OpenRouter answered without a key")
    set_secret(pending["key_env"], key)
    return pending["provider"], pending["key_env"]
