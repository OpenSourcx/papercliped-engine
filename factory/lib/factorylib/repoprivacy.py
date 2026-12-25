"""Whether a project's repository is public, and what stays out of git there.

    visibility(project, config)     (public, how we know); unknown counts as public
    privacy(project, config)        each path that matters, and whether git treats it as it should
    privacy_apply(project, config)  make git match; commits nothing
"""

import subprocess
import time
from pathlib import Path

from factorylib.schema import setting

VIS_CACHE = {}


def detect_visibility(project, live=True):
    """PUBLIC, PRIVATE or INTERNAL from GitHub, or None when gh can't say."""
    key = str(project)
    hit = VIS_CACHE.get(key)
    if hit and (not live or time.time() - hit[1] < 600):
        return hit[0]
    if not live:
        return None
    try:
        res = subprocess.run(["gh", "repo", "view", "--json", "visibility", "-q", ".visibility"],
                             cwd=project, capture_output=True, text=True, timeout=10)
        vis = res.stdout.strip().upper() if res.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        vis = None
    vis = vis if vis in {"PUBLIC", "PRIVATE", "INTERNAL"} else None
    VIS_CACHE[key] = (vis, time.time())
    return vis


def visibility(project, config, live=True):
    """(public: bool, how we know). Unknown counts as public: the safe side."""
    chosen = setting(config, "repo.visibility").lower()
    if chosen in {"public", "private"}:
        return chosen == "public", f"set to {chosen} in settings"
    found = detect_visibility(project, live)
    if found is None:
        return True, "GitHub didn't say, so the factory treats it as public"
    return found == "PUBLIC", f"GitHub says {found.lower()}"


def git_quiet(project, *args):
    try:
        res = subprocess.run(["git", *args], cwd=project, capture_output=True, text=True, timeout=10)
        return res.returncode, res.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def privacy(project, config, live=True):
    """What should stay out of git here, and whether it does. Each row:
    path, want (ignored | tracked | either), state, ok, locked, why."""
    public, how = visibility(project, config, live)
    track_config = setting(config, "repo.track_config") and not public
    rows = []
    for path, want, locked, why in [
        ("factory/jobs/", "ignored", True, "job files: issue text, logs, reviews"),
        ("factory/memory/", "ignored", True, "what the factory learned here"),
        (".worktrees/", "ignored", True, "each job's working copy"),
        ("factory/config.json", "tracked" if track_config else "ignored", public,
         "models, providers and every factory setting"),
    ]:
        probe = path + "x" if path.endswith("/") else path
        ignored = git_quiet(project, "check-ignore", "-q", "--no-index", probe)[0] == 0
        rc, out = git_quiet(project, "ls-files", "--", path.rstrip("/"))
        tracked = rc == 0 and bool(out.strip())
        state = "tracked" if tracked else "ignored" if ignored else "untracked"
        ok = (state == "ignored") if want == "ignored" else (state != "ignored")
        rows.append({"path": path, "want": want, "state": state, "ok": ok, "locked": locked, "why": why})
    b = setting(config, "backups")
    return {"public": public, "how": how, "rows": rows, "track_config": track_config,
            "repo_backups_allowed": not public,
            "backups": {"enabled": bool(b["enabled"]), "to": b["to"],
                        "blocked": bool(b["enabled"]) and b["to"] == "repo" and public}}


def privacy_apply(project, config):
    """Make git match: add ignore lines, stop tracking what should be ignored
    (git rm --cached: the files stay on disk). Commits nothing."""
    info = privacy(project, config)
    gitignore = Path(project) / ".gitignore"
    text = gitignore.read_text() if gitignore.exists() else ""
    lines = text.splitlines()
    added, untracked = [], []
    for row in info["rows"]:
        entry = "/" + row["path"]
        if row["want"] == "ignored":
            if row["state"] != "ignored" and entry not in lines:
                added.append(entry)
            if row["state"] == "tracked":
                git_quiet(project, "rm", "-r", "--cached", "--quiet", "--", row["path"].rstrip("/"))
                untracked.append(row["path"])
        elif row["state"] == "ignored" and entry in lines:
            lines.remove(entry)  # private repo that keeps config.json
            text = "\n".join(lines) + "\n"
    if added:
        text = text + ("" if not text or text.endswith("\n") else "\n") + \
            "# software factory: local state, never committed\n" + "\n".join(added) + "\n"
    gitignore.write_text(text)
    return {"added": added, "untracked": untracked, "privacy": privacy(project, config)}
