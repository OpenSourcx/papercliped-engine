"""Which exact commit was reviewed, and may this one merge in its place?

`job advance <job> review` records the commit and the worktree's state in job.json:
  reviewed  {"round", "head", "files": {path: fingerprint}, "at"}
  syncs     [{"from", "head"}]  merges of the target that Factory itself made on top
  accepted  {"head", ...}       a head a person accepted

A commit may merge when it is the reviewed one (or one a person accepted), or is reached
from it only through Factory's own syncs. Every merge path asks problem(), so the answer
is the same for a plain merge, the App, the queue, a delivery group and Accept.
"""

import hashlib
import os
import stat
from pathlib import Path


def record(job):
    """This round's record of what was reviewed, or None (a job from an older version)."""
    r = job.get("reviewed")
    return r if isinstance(r, dict) and r.get("head") and r.get("round") == job.get("round") else None


def reaches(job, head, start):
    """Whether `head` is `start`, or Factory's own syncs lead from `start` to it."""
    made = {s["head"]: s["from"] for s in job.get("syncs") or []}
    seen = set()
    while head and head != start and head not in seen:
        seen.add(head)
        head = made.get(head)
    return bool(head) and head == start


def problem(job, head, accepted=True):
    """Why this commit may not merge without a person, or None."""
    r = record(job)
    if r and reaches(job, head, r["head"]):
        return None
    if accepted and reaches(job, head, (job.get("accepted") or {}).get("head")):
        return None
    if not r:
        return (f"Factory has no record of which commit was reviewed in round {job.get('round')}, "
                f"so {str(head)[:7]} needs the gate and the reviews again")
    return f"{str(head)[:7]} is not the commit that was gated and reviewed ({r['head'][:7]})"


def fingerprint(path):
    try:
        st = os.lstat(path)
    except OSError:
        return "gone"
    if stat.S_ISLNK(st.st_mode):
        return "link " + os.readlink(path)
    if not stat.S_ISREG(st.st_mode):
        return "other"
    try:
        with open(path, "rb") as f:
            return f"{stat.S_IMODE(st.st_mode) & 0o111:o} " + hashlib.file_digest(f, "sha256").hexdigest()
    except OSError:
        return "unreadable"


def files(worktree, status):
    """{path: fingerprint} of everything uncommitted, from
    `git status --porcelain=v1 -z --no-renames --untracked-files=all`."""
    return {row[3:]: f"{row[:2]} {fingerprint(Path(worktree) / row[3:])}" for row in status.split("\0") if row}


def differences(before, after):
    return sorted(p for p in {*before, *after} if before.get(p) != after.get(p))
