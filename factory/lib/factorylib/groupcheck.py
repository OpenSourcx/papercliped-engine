"""The checks of a delivery group's exact head: running factory/checks.sh on it, and the evidence of a
review or an approval.

    run_group_check(root, group, name)      in a throwaway worktree, like the gate does for a job
    check_evidence(...)                     a pass must come with the file it was read from
"""

import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from factorylib import delivery_store, gate, group_delivery, isolate, jobtypes, verdicts
from factorylib.groupstatus import delivery_facts
from factorylib.groupstore import all_jobs, config
from factorylib.transitions import Refused


def check_evidence(what, status, decision, text):
    """A passing review or approval is recorded with the file it came from, and that file
    must agree with itself and with what is being recorded."""
    if what.startswith("review-"):
        role, want = "reviewer-" + what.removeprefix("review-"), {"pass": "PASS", "fail": "CHANGES"}.get(status)
    elif what == "approver" and status == "pass" and decision == "app":
        role, want = "approver", "APPROVE"
    else:
        return
    if status == "fail" and not text.strip():
        return  # a reviewer that couldn't finish: a failure needs no file
    why = verdicts.problem(role, text)
    said = verdicts.first_line(text).split(":")[-1].strip()
    if why or (want and said != want):
        raise Refused(f"{what} --status {status} needs --evidence with its file, and it can't be used: "
                      + (why or f"it says {said}"))


def staging_worktree(root, gid):
    """An empty, private folder for a throwaway worktree, next to the jobs' own: in App
    mode the worker account shares that place (docs/GITHUB-APP.md)."""
    parent = root / ".worktrees"
    parent.mkdir(exist_ok=True)
    if gate.APP_MODE:
        parent = root / ".factory-group-checks"
        parent.mkdir(mode=0o755, exist_ok=True)
        st = parent.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o022:
            raise Refused("Unsafe group staging parent")
    return Path(tempfile.mkdtemp(prefix=f"group-{gid}-", dir=parent))


def open_to_worker(wt):
    """Give a filled staging worktree the access its parent folder has: the shared group
    may write in it when the jobs' folder is shared. The top folder comes last, so no
    worker can be inside, swapping files for links, while the rest is changed."""
    shared = wt.parent.parent / ".worktrees"
    st = shared.stat()
    mode = st.st_mode & 0o7777
    if mode & 0o020:
        os.chown(wt, -1, st.st_gid)
        for folder, dirs, files in os.walk(wt, followlinks=False):
            for name in dirs + files:
                os.chown(Path(folder) / name, -1, st.st_gid, follow_symlinks=False)
    else:
        # Git was created with a restrictive umask. Grant read-only access to the copy.
        for folder, dirs, files in os.walk(wt, followlinks=False):
            for name in dirs + files:
                path = Path(folder) / name
                if not path.is_symlink():
                    path.chmod(path.stat().st_mode | (0o055 if path.is_dir() else 0o044))
    if mode & 0o020:
        for folder, _, files in os.walk(wt, topdown=False):
            for name in files:
                path = os.path.join(folder, name)
                if not os.path.islink(path):
                    os.chmod(path, os.stat(path).st_mode | 0o060)
            if Path(folder) != wt:
                os.chmod(folder, os.stat(folder).st_mode | 0o070)
    wt.chmod(mode)


def run_group_check(root, g, name):
    """factory/checks.sh against the exact group head in a throwaway detached worktree,
    through gate's own run_checks (so App-mode isolation is the same as for a job)."""
    f = delivery_facts(root, g)
    head = f["head"]
    if head is None:
        raise Refused("no member is integrated into this group yet")
    # What a member's type checks has to hold for the combined work too.
    jobs = all_jobs(root)
    names = {jobs[m["job"]].get("type") for m in g["members"] if m["key"] in f["integrated"]}
    kinds = [jobtypes.resolve(gate.CONFIG, n) for n in sorted(names - {None})]
    wt = staging_worktree(root, g["id"])
    try:
        if gate.APP_MODE:
            delivery_store.staging_copy(root, head, wt)
            open_to_worker(wt)
        else:
            group_delivery.git(root, "worktree", "add", "--detach", str(wt), head)
        gov = g["governance"]
        target = gov.get("target_branch") or gov["delivery"].get("target_branch") or config(root).get("base_branch")
        code, log, seconds = gate.run_checks(str(wt), target, f["base"])
        failed, more, _ = gate.run_type_checks(kinds if code == 0 else [], str(wt), target, f["base"])
        log += more
    finally:
        if gate.APP_MODE:  # what the checks made belongs to the worker, so only it can remove that
            wrapper = isolate.worker_exec(gate.CONFIG)
            if wrapper:
                subprocess.run([*wrapper, "rm", "-rf", "--", str(wt)], cwd="/", capture_output=True)
            shutil.rmtree(wt, ignore_errors=True)
            try:
                wt.parent.rmdir()
            except OSError:
                pass
        else:
            group_delivery.git(root, "worktree", "remove", "--force", str(wt), check=False)
            shutil.rmtree(wt, ignore_errors=True)
    tail = "\n".join(log.rstrip().splitlines()[-40:])
    group_delivery.record(root, g["id"], "check", repo=f["repo"], head=head, name=name,
              status="pass" if code == 0 and not failed else "fail",
              detail=f"exit {code}{', failed: ' + ', '.join(failed) if failed else ''} in {seconds}s\n{tail}")
    return code == 0 and not failed, head
