"""The projects on the board: ~/.factory/projects.json.

    Registry().read(), .add(paths, found), .remove(name), .time_zone()
    project_infos(registry)     [{name, path, ok}], with a short name of its own for each
    scan(roots)                 the Factory installs under these folders
    is_install(path)
"""

import fcntl
import json
import os
from pathlib import Path

from factorylib.clock import now
from factorylib.machine import home

LIST = home() / "projects.json"
SCAN_DEPTH = 4
SKIP_DIRS = {
    ".git", ".worktrees", "node_modules", ".cache", ".local", ".npm", ".nvm", ".cargo",
    ".rustup", ".venv", "venv", "env", "__pycache__", "snap", ".vscode-server", ".cursor-server",
    "go", "Library", "site-packages", "dist", "build", "target", ".next", ".turbo", ".factory",
}


def show_source_project(path):
    """Whether you asked to see this Factory checkout's own jobs, by writing its full path in
    ~/.factory/show-source-project. Never guessed: its example jobs aren't real ones."""
    try:
        wanted = (home() / "show-source-project").read_text().strip()
    except (OSError, ValueError):
        return False
    return bool(wanted) and Path(wanted).is_absolute() and Path(wanted).resolve() == Path(path).resolve()


def is_install(path):
    """A project with the factory installed. The fork's own clone (it has the
    example jobs and the design notes) runs no jobs, so it's left out."""
    p = Path(path)
    if not ((p / "factory" / "bin" / "job").is_file() and (p / "factory" / "dashboard.html").is_file()):
        return False
    return show_source_project(p) or not ((p / "examples" / "jobs").is_dir() and (p / "DESIGN.md").is_file())


class Registry:
    def __init__(self, path=LIST):
        self.path = path

    def _locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path.with_suffix(".lock"), "w")
        fcntl.flock(f, fcntl.LOCK_EX)
        return f

    def _data(self):
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            data = {}
        projects = [p for p in data.get("projects", []) if isinstance(p, dict) and p.get("path")]
        hidden = [h for h in data.get("hidden", []) if isinstance(h, str)]
        return projects, hidden

    def read(self):
        return self._data()[0]

    def time_zone(self):
        """The IANA zone Done today and History count days in, or None for the browser's own."""
        try:
            zone = json.loads(self.path.read_text()).get("time_zone")
        except (OSError, ValueError, AttributeError):
            return None
        return zone if isinstance(zone, str) else None

    def _write(self, projects, hidden):
        zone = self.time_zone()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"projects": projects, "hidden": hidden,
                                   **({"time_zone": zone} if zone else {})}, indent=2) + "\n")
        tmp.replace(self.path)

    def add(self, paths, found=False):
        """Add projects; returns the ones that were new. A project you removed
        stays off the list when a scan finds it again (found=True), but comes
        back when you add it yourself."""
        lock = self._locked()
        try:
            projects, hidden = self._data()
            known = {p["path"] for p in projects}
            new = []
            for path in paths:
                path = str(Path(path).expanduser().resolve())
                if path in hidden:
                    if found:
                        continue
                    hidden.remove(path)
                if path not in known:
                    projects.append({"path": path, "added": now()})
                    known.add(path)
                    new.append(path)
            if new:
                self._write(projects, hidden)
            return new
        finally:
            lock.close()

    def remove(self, key):
        lock = self._locked()
        try:
            projects, hidden = self._data()
            names = names_for([p["path"] for p in projects])
            target = str(Path(key).expanduser().resolve()) if key.startswith(("/", ".", "~")) else None
            gone = [p for n, p in zip(names, projects) if n == key or p["path"] == target]
            if not gone:
                return False
            self._write([p for p in projects if p not in gone], hidden + [p["path"] for p in gone])
            return True
        finally:
            lock.close()


def names_for(paths):
    """A short, unique name for each project: its folder's name, or more of its
    path where two folders share a name. Your home folder itself is `~`."""
    home = Path.home().resolve()

    def tail(path, n):
        p = Path(path)
        if p == home:
            return "~"
        try:
            parts = p.relative_to(home).parts
        except ValueError:
            parts = p.parts[1:]
        return "/".join(parts[-n:])

    names = {p: tail(p, 1) for p in paths}
    for n in range(2, 8):
        counts = {}
        for name in names.values():
            counts[name] = counts.get(name, 0) + 1
        clashes = [p for p, name in names.items() if counts[name] > 1]
        if not clashes:
            break
        for p in clashes:
            names[p] = tail(p, n)
    return [names[p] for p in paths]


def scan(roots, depth=SCAN_DEPTH):
    found = []

    def walk(d, level):
        if is_install(d):
            found.append(str(d))
        if level >= depth:
            return
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError:
            return
        for e in entries:
            if e.is_dir(follow_symlinks=False) and e.name not in SKIP_DIRS:
                walk(Path(e.path), level + 1)

    for root in roots:
        root = Path(root).expanduser().resolve()
        if root.is_dir():
            walk(root, 0)
    return found


def project_infos(registry):
    paths = [p["path"] for p in registry.read()]
    infos = []
    for path, name in zip(paths, names_for(paths)):
        infos.append({"name": name, "path": path, "ok": is_install(path)})
    return infos
