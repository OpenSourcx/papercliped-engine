"""Honcho, the optional shared memory server: one workspace, one peer, one session of notes.

    Honcho(base_url, workspace, peer, session, key_name, state_file, ...)
        .problem()              why it can't be used, or None
        .send(messages)         makes the workspace, peer and session first, once per configuration
        .find(query, limit)     the server's matches as they are: the caller decides which are its own
        .cooling(), .retry_now()    after a failure it rests for `cooldown_s`
    Unavailable, Rejected       raised instead of any other error: a job never stops over memory

The key goes only into the Authorization header to the configured server. It is never printed or saved.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from factorylib.clock import now
from factorylib.files import read_json, write
from factorylib.machine import secret

WORKSPACE_RE = re.compile(r"[A-Za-z0-9_-]{1,100}")


class Unavailable(Exception):
    """Honcho can't be used right now; local memory carries on."""


class Rejected(Unavailable):
    """The server refused the key for this call (401 or 403)."""


def secure(address):
    url = urllib.parse.urlparse(address or "")
    return url.scheme == "https" or (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"})


class Honcho:
    def __init__(self, base_url, workspace, peer, session, key_name, state_file, timeout_s=5, cooldown_s=300,
                 private=False):
        self.base_url, self.workspace, self.peer, self.session = base_url, workspace, peer, session
        self.key_name, self.state_file, self.private = key_name, state_file, private
        self.timeout_s, self.cooldown_s = float(timeout_s), float(cooldown_s)

    def problem(self):
        if not WORKSPACE_RE.fullmatch(self.workspace or ""):
            return "no workspace set"
        if not secure(self.base_url):
            return "the server address must be https"
        if not secret(self.key_name):
            return f"no key saved under {self.key_name}"
        return None

    # ---- state: the last error and the cooldown, never the key

    def state(self):
        return read_json(self.state_file) or {}

    def _update(self, **changes):
        write(self.state_file, json.dumps({**self.state(), **changes}, indent=1) + "\n", private=self.private)

    def cooling(self):
        st = self.state()
        return st.get("last_error") if st.get("down_until", 0) > time.time() else None

    def retry_now(self):
        self._update(down_until=0)

    def _failed(self, err):
        self._update(last_error=err, last_error_at=now(), down_until=time.time() + self.cooldown_s)

    def _worked(self):
        self._update(last_ok_at=now(), down_until=0, last_error=None)

    # ---- requests

    def call(self, path, body):
        """POST to /v3/workspaces/<workspace><path>; `path` None makes the workspace."""
        problem = self.problem()
        if problem:
            raise Unavailable(problem)
        why = self.cooling()
        if why:
            raise Unavailable(f"waiting after an earlier failure ({why})")
        url = self.base_url.rstrip("/") + "/v3/workspaces" + (
            f"/{urllib.parse.quote(self.workspace, safe='')}{path}" if path is not None else "")
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
            "Authorization": f"Bearer {secret(self.key_name)}", "Content-Type": "application/json",
            "User-Agent": "software-factory"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as res:
                raw = res.read(2_000_000)
        except urllib.error.HTTPError as e:
            err = {401: "the server rejected the key (401)", 403: "the key can't use this workspace (403)"}.get(
                e.code, f"the server answered {e.code}")
            if e.code in (401, 403, 429) or e.code >= 500:
                self._failed(err)
            raise (Rejected if e.code in (401, 403) else Unavailable)(err) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            err = ("timed out" if isinstance(reason, TimeoutError) or "timed out" in str(reason)
                   else f"unreachable ({reason})")
            self._failed(err)
            raise Unavailable(err) from None
        try:
            return json.loads(raw) if raw.strip() else None
        except ValueError:
            raise Unavailable("the server's answer wasn't JSON") from None

    def ensure(self):
        key = f"{self.base_url}|{self.workspace}|{self.peer}|{self.session}"
        if self.state().get("ensured") == key:
            return
        try:
            self.call(None, {"id": self.workspace})
        except Rejected:
            # A workspace-scoped key may not create workspaces; the peer call below
            # tells us whether it can use this one.
            self._update(down_until=0, last_error=None)
        self.call("/peers", {"id": self.peer})
        self.call("/sessions", {"id": self.session})
        self.call(f"/sessions/{urllib.parse.quote(self.session, safe='')}/peers", {self.peer: {}})
        self._update(ensured=key)

    def send(self, messages):
        if not messages:
            return
        self.ensure()
        self.call(f"/sessions/{urllib.parse.quote(self.session, safe='')}/messages", {"messages": messages})
        self._worked()

    def find(self, query, limit):
        res = self.call("/search", {"query": query, "limit": max(1, min(int(limit), 50)),
                                    "filters": {"session_id": self.session}})
        self._worked()
        items = res.get("items", []) if isinstance(res, dict) else res if isinstance(res, list) else []
        return [it for it in items if isinstance(it, dict)]

    def ours(self, item):
        """Whether a match is one of the factory's own notes in this session: nothing else is ever shown."""
        return (item.get("session_id") or item.get("session_name")) in (None, self.session) \
            and (item.get("metadata") or {}).get("source") == "factory"
