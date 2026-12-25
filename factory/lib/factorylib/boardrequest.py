"""One request to the board's addresses under /api/, and what a route can answer.

A route gets a Request and returns a dict (sent as JSON with 200), Answer(status, dict) or
Page(status, html). It raises SettingsError or ValueError, with the words to show, for a 400.

    request.query, .data        the address's `?a=b`, and the JSON that was sent
    request.project             the folder of the project they name
    request.config              that project's config.json
    request.viewer              the Tailscale user, on the phone; with "github" and "github_id" once
                                that device is signed in
    request.caller              the project of the runner, or the agent, that is asking
"""

import json
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from factorylib import settingsfile
from factorylib.settingsfile import SettingsError


@dataclass
class Answer:
    status: int
    data: Any
    headers: list = field(default_factory=list)  # [(name, value)], besides the usual ones


@dataclass
class Page:
    status: int
    html: bytes


@dataclass(frozen=True)
class Route:
    method: str
    path: str       # one that ends in / takes everything below it
    who: str        # who may use it: boardaccess
    answer: Any     # function(request)
    limit: int = 1_000_000  # bytes of JSON


@dataclass
class Request:
    board: Any
    door: Any
    method: str
    path: str
    query: dict
    headers: Any
    address: str
    body: Any       # function(bytes) that reads what was sent
    limit: int = 0
    viewer: dict | None = None
    caller: Any = field(default=None, repr=False)

    @cached_property
    def data(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > self.limit or "json" not in (self.headers.get("Content-Type") or ""):
            raise ValueError("send JSON")
        data = json.loads(self.body(n) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("send a JSON object")
        return data

    @cached_property
    def project(self):
        name = (self.query if self.method == "GET" else self.data).get("project", "")
        found = next((p for p in self.board.projects() if p["name"] == name), None)
        if not found:
            raise SettingsError(f"no project called {name!r} on the board")
        return found["path"]

    @property
    def config(self):
        """As it is now: a route may have just changed it."""
        return settingsfile.read_config(self.project)[0]

    @property
    def live(self):
        """Whether to ask the outside world, or only this computer's files."""
        return self.query.get("live", "1") != "0"
