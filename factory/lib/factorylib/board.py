"""The main factory board: every project on this machine that has the factory,
on one page.

Usage:
  factory/bin/board                serve the main board (default port 8700)
  factory/bin/board --here         serve this project's board only
  factory/bin/board add [DIR]      add a project to the list (default: this one)
  factory/bin/board remove NAME    take a project off the list (name or path); scans
                                   leave it off until you add it again
  factory/bin/board list           the projects on the list
  factory/bin/board scan [DIR...]  find factory installs under DIR (default: your
                                   home folder) and add them to the list
  factory/bin/board service [status | enable | disable | restart]
                                   the main board as a service of your account: it starts when
                                   you sign in. Installing Factory turns it on. `enable` takes
                                   --port, --no-runner, --no-scan and --no-tailnet

Options for serving:
  --port N       port to listen on (default 8700)
  --host H       address to listen on (default 127.0.0.1, this machine only)
  --no-scan      don't look for new installs; show only the list
  --no-tailnet   don't serve the phone view, even with the tailnet plugin on
  --no-runner    don't start runner workers (a Reply still queues the round)

The runner: a Reply on a job that waits on you queues its next round, and the
board starts a worker for it at once (factory/bin/runner), so it builds without
/factory run. When the board starts, it also starts workers for rounds queued
before a restart. Each card's status dot shows the worker: Queued, Running (a
live heartbeat), or Stalled (the worker died or couldn't start, with why).

The list is ~/.factory/projects.json (FACTORY_HOME moves it). `update --install`,
`update` and `job create` add their project to it, and the main board scans
your home folder every few minutes, so new installs show up on their own.

The server serves the board page and each project's factory/jobs/, read only.
On this machine (localhost) the board also has a settings window: each project's
config.json, its role models and its providers. Nothing reached over the tailnet
or another address can open it. Each project still has its own board: `factory/bin/board --here`, or
`cd factory && python3 -m http.server` as before.

Phone access: with the tailnet plugin on (Settings, Machine, Enable sharing, or
`factory/plugins/tailnet on`), the
main board also serves your phone over your private Tailscale network, on
127.0.0.1:8701 behind Tailscale Serve, for the Tailscale users you allow.
That needs this machine in Connected serve (Settings, Machine, or
`factory/bin/settings serve connected`); in Self serve the phone listener turns
every request away, checked on each request, so switching needs no restart.
"""

import json
import sys
import threading
import time
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

from factorylib import held, jobfile, jobhealth, service, tailnetconf
from factorylib.boardhttp import make_handler
from factorylib.boardworkers import kick_runner, watch
from factorylib.cli import fail
from factorylib.install import HERE, Install
from factorylib.memorybroker import BROKER
from factorylib.projectlist import LIST, Registry, is_install, names_for, project_infos, scan

SCAN_EVERY = 300  # seconds
die = partial(fail, "board")


class Board:
    def __init__(self, registry, only=None, auto_scan=True):
        self.registry = registry
        self.only = only  # serve just this project (--here)
        self.auto_scan = auto_scan and only is None
        self.last_scan = 0.0
        self.scan_lock = threading.Lock()
        self.tailnet_listening = False  # set when the phone listener starts
        self.tailnet_server = None
        self.tailnet_allowed = True  # False with --here or --no-tailnet
        self.tailnet_lock = threading.Lock()
        self.probes = set()  # nonces the phone listener answers while Enable checks the link
        self.runner_on = False  # True once start_runner runs (not with --no-runner)

    def runner_states(self, public=False):
        """{"<project>/<job>": status} for every unfinished job, from each job's
        runner/ files: what the cards' status dots show."""
        out = {}
        home = str(Path.home())
        for p in self.projects():
            jobs = Path(p["path"]) / "factory" / "jobs"
            if not jobs.is_dir():
                continue
            conf = Install(p["path"]).read_config()
            for d in sorted(jobs.iterdir()):
                if not (d / "job.json").is_file():
                    continue
                try:
                    # health(): the one state the cards, the graph and the job detail
                    # all show, computed from the latest attempt and a live lease.
                    st = jobhealth.health(jobs, d.name, conf)
                except Exception as e:  # noqa: BLE001 - one bad job never hides the rest
                    st = {"state": "idle", "label": "", "detail": f"couldn't read its runner files: {e}", "error": None}
                try:
                    kept = held.job(p["path"], d.name)
                    if kept:  # its own line at the top, never a card with buttons
                        st = {**st, "problem": f"{d.name} is {kept['state']}: {kept['why']}"}
                    else:
                        jobfile.read(d / "job.json")
                except jobfile.Damaged as e:  # said on the page, in place of its card
                    st = {**st, "problem": str(e)}
                except OSError:
                    continue
                # A finished job keeps its row: its health is what the card's static
                # green dot is drawn from. Everything else about it is unchanged.
                st = {k: v for k, v in st.items() if k != "pid"}
                if public:  # the phone view never sees this machine's folders
                    st = json.loads(json.dumps(st).replace(p["path"], p["name"]).replace(home, "~"))
                out[f"{p['name']}/{d.name}"] = st
        return out

    def start_runner(self):
        """Start workers for rounds queued before a restart, then keep starting
        queued rounds as slots free up."""
        self.runner_on = True
        for p in self.projects():
            kick_runner(p["path"], restart=True)
        threading.Thread(target=watch, args=(self,), daemon=True).start()

    def start_tailnet(self, cfg):
        """Listen where Tailscale Serve sends phone traffic, now, without a restart.
        Only on 127.0.0.1: Tailscale is the only way in from outside. (ok, why)."""
        with self.tailnet_lock:
            if self.tailnet_server is not None:
                if self.tailnet_server.server_address[1] == int(cfg["port"]):
                    return True, ""
                self.tailnet_server.shutdown()
                self.tailnet_server.server_close()
                self.tailnet_server, self.tailnet_listening = None, False
            if not self.tailnet_allowed:
                return False, "this board was started with --here or --no-tailnet, so it can't share itself"
            try:
                server = ThreadingHTTPServer(("127.0.0.1", int(cfg["port"])), make_handler(self, phone=True))
            except OSError as e:
                return False, f"can't listen on 127.0.0.1:{cfg['port']}: {e.strerror} (is another board running?)"
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.tailnet_server, self.tailnet_listening = server, True
            return True, ""

    def stop_tailnet(self):
        with self.tailnet_lock:
            server, self.tailnet_server, self.tailnet_listening = self.tailnet_server, None, False
        if server is not None:
            server.shutdown()
            server.server_close()

    def projects(self):
        if self.only:
            return [{"name": names_for([str(self.only)])[0], "path": str(self.only), "ok": True}]
        if self.auto_scan and time.time() - self.last_scan > SCAN_EVERY and self.scan_lock.acquire(False):
            # The first scan finishes before the board starts; later ones run behind it.
            first = self.last_scan == 0
            self.last_scan = time.time()
            t = threading.Thread(target=self._scan, daemon=True)
            t.start()
            if first:
                t.join()
        return [p for p in project_infos(self.registry) if p["ok"]]

    def _scan(self):
        try:
            self.registry.add(scan([Path.home()]), found=True)
        finally:
            self.scan_lock.release()


def start_tailnet(board, args):
    """With the tailnet plugin on, also listen where Tailscale Serve sends phone
    traffic. Only on 127.0.0.1: Tailscale is the only way in from outside."""
    if args.get("--here") or args.get("--no-tailnet"):
        board.tailnet_allowed = False
        return
    cfg = tailnetconf.load()
    if not cfg["enabled"]:
        return
    ok, why = board.start_tailnet(cfg)
    if not ok:
        print(f"phone view: {why}", file=sys.stderr)
        return
    allow = ", ".join(cfg["allow"]) or "nobody yet"
    print(f"phone view on your tailnet (factory/plugins/tailnet status for the address); allowed: {allow}")


def serve(args):
    registry = Registry()
    only = HERE.repo if args.get("--here") else None
    if only and not is_install(only):
        die(f"{only} has no factory installed")
    board = Board(registry, only=only, auto_scan=not args.get("--no-scan"))
    projects = board.projects()
    host, port = args.get("--host", "127.0.0.1"), int(args.get("--port", 8700))
    try:
        server = ThreadingHTTPServer((host, port), make_handler(board))
    except OSError as e:
        die(f"can't listen on {host}:{port}: {e.strerror} (try --port)")
    BROKER.url = f"http://127.0.0.1:{server.server_address[1]}"
    shown = "localhost" if host in {"127.0.0.1", "0.0.0.0", "::"} else host
    what = "this project's board" if only else f"the main board, {len(projects)} project(s)"
    print(f"{what}: http://{shown}:{port}/")
    for p in projects:
        print(f"  {p['name']:<24} {p['path']}")
    if not projects:
        print("  no projects yet: install the factory in one, or run factory/bin/board scan DIR")
    start_tailnet(board, args)
    if not args.get("--no-runner"):
        board.start_runner()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()


def cmd_add(args, quiet=False):
    paths = args or [str(HERE.repo)]
    bad = [p for p in paths if not is_install(Path(p).expanduser().resolve())]
    if bad:
        die("no factory installed in: " + ", ".join(bad))
    new = Registry().add(paths)
    if not quiet:
        for p in paths:
            p = str(Path(p).expanduser().resolve())
            print(f"{'added' if p in new else 'already listed'}: {p}")


def cmd_list():
    infos = project_infos(Registry())
    if not infos:
        print(f"no projects in {LIST} yet")
    for p in infos:
        print(f"{p['name']:<24} {p['path']}" + ("" if p["ok"] else "   (no factory there any more)"))


def cmd_scan(roots):
    found = scan(roots or [Path.home()])
    reg = Registry()
    new = reg.add(found, found=True)
    listed = {p["path"] for p in reg.read()}
    for p in found:
        print(f"{'added' if p in new else 'listed' if p in listed else 'skipped (you removed it)'}: {p}")
    print(f"{len(found)} install(s) found, {len(new)} new")


def main(argv):
    if argv and argv[0] in {"-h", "--help", "help"}:
        print(__doc__.strip())
        return
    cmd = argv[0] if argv and not argv[0].startswith("-") else "serve"
    rest = argv[1:] if cmd != "serve" or (argv and argv[0] == "serve") else argv
    if cmd == "add":
        quiet = "--quiet" in rest
        return cmd_add([a for a in rest if a != "--quiet"], quiet=quiet)
    if cmd == "remove":
        if len(rest) != 1:
            die("usage: factory/bin/board remove NAME")
        if not Registry().remove(rest[0]):
            die(f"no project called {rest[0]!r} on the list (see factory/bin/board list)")
        print(f"removed {rest[0]}")
        return
    if cmd == "list":
        return cmd_list()
    if cmd == "service":
        return service.main(rest)
    if cmd == "scan":
        return cmd_scan(rest)
    if cmd != "serve":
        die(f"unknown command {cmd!r}\n\n{__doc__.strip()}")
    args = {}
    while rest:
        a = rest.pop(0)
        if a in {"--here", "--no-scan", "--no-tailnet", "--no-runner"}:
            args[a] = True
        elif a in {"--port", "--host"} and rest:
            args[a] = rest.pop(0)
        else:
            die(f"bad argument {a}\n\n{__doc__.strip()}")
    serve(args)
