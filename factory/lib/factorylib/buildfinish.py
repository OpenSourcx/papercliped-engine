"""After a builder that isn't Claude Code: commit, push and open the draft PR for it.

    finish_build(job, build_md)     as far as this project lets it: a group's member never pushes
    checks_fail_tail(job)           the end of factory/checks.sh's output when it fails, else None
"""

import re
import subprocess

from factorylib.agentcli import as_worker
from factorylib.gitrepo import worktree_git
from factorylib.jobstore import target_of
from factorylib.project import APP_MODE, CONFIG, FACTORY
from factorylib.provider import Failed
from factorylib.schema import setting


def sh(cwd, *cmd, check=True):
    res = subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise Failed(f"`{' '.join(cmd)}` failed: {(res.stderr or res.stdout).strip()[-400:]}")
    return res


def wt_git(wt, *args):
    """git on the worktree; in app mode as gitrepo.worktree_git runs it: a group member's own
    repository as the worker, any other with git's folders pinned and hooks off."""
    if not APP_MODE:
        return sh(wt, "git", *args)
    res = worktree_git(wt, *args)
    if res.returncode != 0:
        raise Failed(f"`git {' '.join(args)}` failed: {(res.stderr or res.stdout).strip()[-400:]}")
    return res


def finish_build(job, build_md):
    """What the Claude builder does itself: commit, push, open the draft PR."""
    wt = job["worktree"]
    branch = wt_git(wt, "branch", "--show-current").stdout.strip()
    if branch != job["branch"]:
        raise Failed(f"the worktree is on {branch!r}, not {job['branch']}")
    title = next((l[2:].strip() for l in build_md.splitlines() if l.startswith("# ")), job["title"])
    title = title.removeprefix("Build:").strip() or job["title"]
    if wt_git(wt, "status", "--porcelain").stdout.strip():
        wt_git(wt, "add", "-A")
        wt_git(wt, "commit", "-q", "-m", f"{title} (round {job['round']})")
    delivery = job.get("delivery") if isinstance(job.get("delivery"), dict) else None
    if delivery and delivery.get("mode") == "group":
        # A member of a delivery group is built and reviewed locally, from its group's pinned
        # base. It never pushes and never opens a PR: the group's one PR is opened by the App.
        if int(wt_git(wt, "rev-list", "--count", f"{delivery.get('start') or delivery['base']}..HEAD").stdout or 0) == 0:
            raise Failed("the builder changed nothing")
        return
    base = target_of(job)
    if int(wt_git(wt, "rev-list", "--count", f"origin/{base}..HEAD").stdout or 0) == 0:
        raise Failed("the builder changed nothing")
    if APP_MODE and setting(CONFIG, "github.app.publish_mirror"):
        return  # the App pushes the branch at the gate step
    wt_git(wt, "push", "-u", "origin", job["branch"])
    if APP_MODE:
        return  # Factory opens the draft PR as the Factory GitHub App at the gate step, never with your gh
    if sh(wt, "gh", "pr", "view", job["branch"], "--json", "number", check=False).returncode != 0:
        summary = re.search(r"^## Summary\n(.*?)(?=^## |\Z)", build_md, re.M | re.S)
        body = f"Closes #{job['issue']}\n\n" + (summary.group(1).strip() if summary else "")
        sh(wt, "gh", "pr", "create", "--draft", "--base", base, "--head", job["branch"],
           "--title", title, "--body", body)


def checks_fail_tail(job):
    res = subprocess.run(as_worker(["bash", str(FACTORY / "checks.sh")]), cwd=job["worktree"], capture_output=True,
                         text=True)
    if res.returncode == 0:
        return None
    return "\n".join((res.stdout + res.stderr).rstrip().splitlines()[-40:])
