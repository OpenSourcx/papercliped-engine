"""Who may use the board, decided here and nowhere else.

    Door(phone)                 a way in: this computer's own, or the one Tailscale Serve talks to
    door.enter(request)         None, or the answer that turns this visitor away from every address
    door.refuse(who, request)   None, or the answer that refuses this address to them

Each route says who may use it:

    VIEWER   whoever the door let in
    ANSWERS  may answer a job that waits on you: the page on this computer, or a phone whose login
             you allowed by name (not `*`), unless `tailnet actions off` keeps phones read only
    OWNER    this computer, under one of its own names. A change must also come from the board's page:
             it carries the token only that page can read, and no other site's Origin
    RUNNER   a runner this board started, by the secret the board gave it
    AGENT    an agent, by the capability its runner got for one job step

Runners and agents are on this computer and never in a web page.
"""

import secrets
from urllib.parse import urlsplit

from factorylib import tailnetconf
from factorylib.boardrequest import Answer, Page
from factorylib.memorybroker import BROKER
from factorylib.servemode import machine

VIEWER, ANSWERS, OWNER, RUNNER, AGENT = "viewer", "answers", "owner", "runner", "agent"
LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
SELF_SERVE = ("This machine is in self-serve mode: its board opens only on the machine itself. "
              "Switch it to Connected serve in Settings, Machine, to open it from here.")


class Door:
    def __init__(self, phone=False):
        self.phone = phone
        self.token = secrets.token_urlsafe(24)

    def enter(self, request):
        """Every request on the phone's door must carry a Tailscale login you allow. Read each time,
        so a change in the settings needs no restart."""
        if not self.phone:
            return None
        if machine()["serve"] == "self":
            return Answer(403, {"error": SELF_SERVE}) if request.path.startswith("/api/") \
                else Page(403, tailnetconf.self_serve_page())
        cfg = tailnetconf.load()
        request.viewer = tailnetconf.viewer(request.headers, cfg) if cfg["enabled"] else None
        return None if request.viewer else Page(403, tailnetconf.refused_page(request.headers))

    def refuse(self, who, request):
        if who == VIEWER:
            return None
        if who == ANSWERS:
            ok = self.can_answer(request) and self.same_origin(request) and self.has_token(request)
            return None if ok else Answer(403, {"error": "you can't answer jobs from here"})
        if who == OWNER:
            ok = self.local(request) and (request.method != "POST" or self.from_the_page(request))
            return None if ok else Answer(403, {"error": "settings open only on this machine, from the board page"})
        if not self.local(request) or request.headers.get("Origin"):
            return Answer(403, {"error": "memory is reached only from this machine's runner"})
        request.data  # noqa: B018 - a request that can't be read is refused before its credentials are looked at
        kind, _, credential = (request.headers.get("Authorization") or "").partition(" ")
        if who == RUNNER:
            request.caller = BROKER.project_of(credential.strip()) if kind == "Runner" else None
            return None if request.caller else Answer(
                403, {"error": "only a runner this board started can ask for memory access"})
        request.caller = BROKER.identity(credential.strip()) if kind == "Bearer" else None
        return None if request.caller else Answer(
            401, {"error": "no memory access: this needs a capability the runner gets for one job step"})

    # ---- what a request shows about where it comes from

    def local(self, request):
        """From this computer, to one of its own names, so a web page elsewhere can't reach us by
        renaming itself; and not over the tailnet."""
        host = (request.headers.get("Host") or "").lower()
        name = host.split("]")[0] + "]" if host.startswith("[") else host.rsplit(":", 1)[0]
        return not self.phone and request.address in LOOPBACK and name in LOCAL_HOSTS

    def has_token(self, request):
        return secrets.compare_digest(request.headers.get("X-Factory-Token", "").encode(), self.token.encode())

    def from_the_page(self, request):
        origin = request.headers.get("Origin")
        return (not origin or origin == f"http://{request.headers.get('Host')}") and self.has_token(request)

    def same_origin(self, request):
        origin = request.headers.get("Origin")
        # Tailscale Serve may pass the phone's host on as X-Forwarded-Host.
        hosts = {(request.headers.get(h) or "").lower() for h in ("Host", "X-Forwarded-Host")}
        return not origin or urlsplit(origin).netloc.lower() in hosts - {""}

    def can_answer(self, request):
        if not self.phone:
            return self.local(request)
        cfg = tailnetconf.load()
        named = {a.lower() for a in cfg["allow"] if a != "*"}
        return bool(cfg["actions"] != "off" and request.viewer and request.viewer["login"].lower() in named)

    def session(self, request):
        """What this page may do, and the token it needs to do it."""
        local, answers = self.local(request), self.can_answer(request)
        return {"settings": local, "actions": answers, "token": self.token if local or answers else None}
