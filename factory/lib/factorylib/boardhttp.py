"""The board's web server: its pages, its routes, and each project's job files, read only.

    make_handler(board, phone=False)    a handler for http.server; phone=True for the listener that
                                        Tailscale Serve talks to
    ROUTES                              every address under /api/ and /oauth/, with who may use it
    route_for(method, path)

A request goes in at the door (boardaccess), then to its route, and the door refuses it there if the
route isn't for them.
"""

import html
import io
import json
import os
import posixpath
from http.server import SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from factorylib import routes_composio, routes_jobs, routes_library, routes_memory, routes_settings, routes_signin, tailnetlink
from factorylib.boardaccess import Door, OWNER
from factorylib.boardrequest import Answer, Page, Request, Route
from factorylib.install import HERE
from factorylib.jobactions import ActionError
from factorylib.memaccess import AccessError
from factorylib.settingsfile import SettingsError

ROUTES = [*routes_jobs.ROUTES, *routes_library.ROUTES, *routes_memory.ROUTES, *routes_settings.ROUTES, *routes_composio.ROUTES,
          *routes_signin.ROUTES]
PAGES = {"/": "dashboard.html", "/dashboard.html": "dashboard.html", "/index.html": "dashboard.html",
         "/graph": "graph.html", "/graph.html": "graph.html",
         "/skills": "library.html", "/signin": "signin.html"}
PARTS = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}
NOWHERE = "/nonexistent"


def unknown(request):
    return Answer(404, {"error": "no such address"})


def route_for(method, path):
    """An address nobody knows is refused like a setting, so it says nothing to a stranger."""
    for r in ROUTES:
        if r.method == method and (path == r.path or r.path.endswith("/") and path.startswith(r.path)):
            return r
    return Route(method, path, OWNER, unknown)


def page_part(path):
    """(file, type) of one of the page's own scripts or its style, by its address; or None."""
    name = path.removeprefix("/dashboard/")
    kind = PARTS.get(Path(name).suffix)
    folder = HERE.factory / "dashboard"
    return (folder / name, kind) if path.startswith("/dashboard/") and kind and "/" not in name \
        and (folder / name).is_file() else None


def make_handler(board, phone=False):
    door = Door(phone)

    class Handler(SimpleHTTPRequestHandler):
        server_version = "factory-board"

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            super().end_headers()

        def log_message(self, *args):
            pass

        def send_bytes(self, status, ctype, body, headers=()):
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def send_json(self, status, data, headers=()):
            self.send_bytes(status, "application/json", json.dumps(data).encode(), headers)

        def send(self, answer):
            if isinstance(answer, Page):
                self.send_bytes(answer.status, "text/html; charset=utf-8", answer.html)
            elif isinstance(answer, Answer):
                self.send_json(answer.status, answer.data, answer.headers)
            else:
                self.send_json(200, answer)

        def send_file(self, file, ctype):
            try:
                body = file.read_bytes()
            except OSError:
                return self.send_error(404)
            self.send_bytes(200, ctype, body)

        def answer_probe(self):
            """Enable checks the HTTPS link by asking for a one-time nonce here,
            through Tailscale Serve. Only the nonce comes back; nothing else."""
            path = urlsplit(self.path).path
            if not phone or not path.startswith(tailnetlink.PROBE_PREFIX):
                return False
            nonce = path[len(tailnetlink.PROBE_PREFIX):]
            if nonce in board.probes or nonce == "ping":
                body = f"factory-probe {nonce if nonce != 'ping' else ''}".encode()
                self.send_bytes(200, "text/plain; charset=utf-8", body)
            else:
                self.send_response(404)
                self.send_header("Content-Length", "9")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(b"not found")
            return True

        def asked(self, method):
            parts = urlsplit(self.path)
            return Request(board, door, method, parts.path, {k: v[-1] for k, v in parse_qs(parts.query).items()},
                           self.headers, self.client_address[0], self.rfile.read)

        def answer(self, request):
            route = route_for(request.method, request.path)
            request.limit = route.limit
            try:
                self.send(door.refuse(route.who, request) or route.answer(request))
            except (SettingsError, ActionError, AccessError, KeyError, ValueError, OSError) as e:
                self.send_json(400, {"error": str(e)})

        def do_POST(self):
            request = self.asked("POST")
            refused = door.enter(request)
            if refused:
                return self.send(refused)
            if request.path.startswith("/api/"):
                return self.answer(request)
            self.send_error(405)

        def do_GET(self):
            if self.answer_probe():
                return
            request = self.asked("GET")
            refused = door.enter(request)
            if refused:
                return self.send(refused)
            path = request.path
            if path.startswith(("/api/", "/oauth/")):
                return self.answer(request)
            if path == "/projects.json":
                return self.send_json(200, projects(request))
            if path in PAGES:
                return self.send_file(HERE.factory / PAGES[path], "text/html; charset=utf-8")
            part = page_part(path)
            if part:
                return self.send_file(*part)
            super().do_GET()

        def do_HEAD(self):
            self.do_GET()

        # ---- a project's job files

        def translate_path(self, path):
            """/p/<project>/jobs/<rest> → <project>/factory/jobs/<rest>. Nothing
            else on disk is served."""
            parts = [unquote(s) for s in posixpath.normpath(urlsplit(path).path).split("/") if s]
            if len(parts) < 3 or parts[0] != "p" or parts[2] != "jobs":
                return NOWHERE
            # A job's runner folder holds the worker's claim, and the claim holds that
            # worker's token. The page reads worker state from /api/runner, which is
            # sanitized; the files themselves are never served.
            if "runner" in parts[3:]:
                return NOWHERE
            project = next((p for p in board.projects() if p["name"] == parts[1]), None)
            if not project:
                return NOWHERE
            jobs = os.path.realpath(Path(project["path"]) / "factory" / "jobs")
            target = os.path.realpath(os.path.join(jobs, *parts[3:]))
            if target != jobs and not target.startswith(jobs + os.sep):
                return NOWHERE
            return target + ("/" if path.endswith("/") else "")

        def list_directory(self, path):
            # The page reads job folders from this listing, like python -m http.server's.
            try:
                names = sorted(os.listdir(path))
            except OSError:
                self.send_error(404)
                return None
            links = "".join(
                f'<li><a href="{quote(n)}{"/" if os.path.isdir(os.path.join(path, n)) else ""}">'
                f"{html.escape(n)}</a></li>"
                for n in names if not n.startswith(".")
            )
            body = f"<!doctype html><ul>{links}</ul>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return io.BytesIO(body)

        def guess_type(self, path):
            if str(path).endswith((".md", ".log", ".jsonl")):
                return "text/plain; charset=utf-8"
            return super().guess_type(path)

    return Handler


def projects(request):
    """What the page starts from. The phone view doesn't need your folders' paths."""
    board = request.board
    return {"mode": "here" if board.only else "main", "viewer": request.viewer, "time_zone": board.registry.time_zone(),
            "projects": [{"name": p["name"], **({} if request.door.phone else {"path": p["path"]}),
                          "base": f"p/{quote(p['name'], safe='')}/"} for p in board.projects()]}
