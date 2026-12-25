"""Running git.

    git(folder, *args)              in a repository of ours; the finished process
        check=True                  a failure is an `error` (a Refused, unless you name another)
    worktree_git(folder, *args)     in a job's worktree, which belongs to an agent. In App mode git's own
                                    folders are pinned, and hooks and every other way for the worktree to
                                    run code as this (the coordinator's) account are off.
"""

import subprocess
from pathlib import Path

from factorylib import delivery_store, isolate, jobfile
from factorylib.install import HERE
from factorylib.schema import setting
from factorylib.transitions import Refused


def git(folder, *args, stdin=None, check=False, error=Refused, timeout=None):
    res = subprocess.run(["git", *args], cwd=str(folder), input=stdin, capture_output=True, text=True, timeout=timeout)
    if check and res.returncode != 0:
        raise error(f"git {args[0]} refused: {res.stderr.strip()}")
    return res


def worktree_git(folder, *args):
    cmd, env = ["git", *args], None
    if setting(HERE.config, "github.auth") == "app":
        if setting(HERE.config, "github.app.delivery_store") and jobfile.JOB_ID.fullmatch(Path(folder).name):
            if delivery_store.job_path(HERE.repo, Path(folder).name).exists():
                return delivery_store.worker_git(HERE.repo, folder, *args)
        cmd, env = isolate.safe_git(folder, HERE.repo / ".git", args)
    return subprocess.run(cmd, cwd=folder, capture_output=True, text=True, env=env)
