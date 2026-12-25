"""Who is working on a job: the worker's claim, its heartbeat, and stopping what a lost worker left.

    rdir(jobs, id)                      <job>/runner/, where the claim, the queue entry and the last result are
    claim_live(claim, stale_after)      (live, why not)
    claim_id(claim)                     which worker, without its token
    fence(claim, job_id)                stop the steps a lost worker left behind
    retire(folder, claim, job_id)       that, before anyone takes over: its leases end and its claim is put aside
    busy_slots(jobs, settings)            jobs with a worker now, and how many may have one
    settings(conf)                      config.json runner, with its defaults
"""

import hashlib
import os
import signal
import socket
import subprocess
import time
from functools import partial
from pathlib import Path

from factorylib import cli, delivery_store, isolate, jobfile
from factorylib.clock import ts
from factorylib.files import locked, read_json
from factorylib.install import HERE
from factorylib.leases import Leases
from factorylib.schema import default, setting
from factorylib.transitions import Refused

die = partial(cli.fail, "runner")
REPO = HERE.repo
FACTORY = REPO / "factory"
JOBS = FACTORY / "jobs"
BIN = FACTORY / "bin"
LAUNCH_GRACE = 30  # seconds a launched worker has to write its claim


def settings(conf=None):
    conf = conf if conf is not None else HERE.read_config()
    r = setting(conf, "runner")
    beat = max(1, int(r["heartbeat_seconds"] or default("runner.heartbeat_seconds")))
    return {"enabled": r["enabled"] is not False,
            "heartbeat": beat,
            "stale_after": max(beat * 2, int(r["stale_after_seconds"] or default("runner.stale_after_seconds"))),
            "concurrency": int(setting(conf, "concurrency") or 1)}


def rdir(jobs, job_id):
    return Path(jobs) / job_id / "runner"


def project_lock(jobs):
    return locked(Path(jobs) / ".runner.lock")


def pid_alive(pid, needle=None):
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        os.kill(pid, 0)
    except (OSError, ValueError, TypeError):
        return False
    # A recycled pid isn't our worker: on Linux, check what it runs.
    cmdline = Path(f"/proc/{pid}/cmdline")
    if needle and cmdline.exists():
        try:
            return needle in cmdline.read_bytes()
        except OSError:
            return True
    return True


def claim_id(claim):
    """Which *worker*, not which lease.

    A worker process declares this once (`worker` below) and keeps it for as long as
    it lives, through every heartbeat and every re-claim, so the same worker coming
    back is the same worker. A different worker process never shares it. Anything
    that watches for a handoff compares this; comparing a digest of the lease would
    call a renewed lease a new worker and ring for nothing.

    Nothing secret: the worker's token stays in the runner. Claims written by an
    older runner have no `worker`, so fall back to the host and pid -- the process,
    not the moment it took the job."""
    if not claim:
        return None
    if claim.get("worker"):
        return str(claim["worker"])[:32]
    raw = f"{claim.get('host')}|{claim.get('pid')}"
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


FENCE_WAIT = 10.0


def processes():
    """{pid: (parent, group, session, start time, uid)} for every process that
    hasn't ended, or None where /proc can't tell (not Linux)."""
    if not Path("/proc/self/stat").exists():
        return None
    out = {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            stat = (d / "stat").read_text()
            f = stat[stat.rindex(")") + 2:].split()
            if f[0] != "Z":
                out[int(d.name)] = (int(f[1]), int(f[2]), int(f[3]), f[19], d.stat().st_uid)
        except (OSError, ValueError, IndexError):
            continue
    return out


def with_children(pids, table):
    """These pids and everything below them that still runs, but never ourselves."""
    pids = {p for p in pids if p in table}
    while True:
        more = {p for p, row in table.items() if row[0] in pids} - pids
        if not more:
            return pids - {os.getpid()}
        pids |= more


def worker_account():
    """(uid, wrapper) of the account agents run as in App mode, else (None, None)."""
    conf = HERE.read_config()
    if setting(conf, "github.auth") != "app":
        return None, None
    import pwd
    try:
        return pwd.getpwnam(str(setting(conf, "github.app.worker_user"))).pw_uid, isolate.worker_exec(conf)
    except (OSError, KeyError):
        return None, None


def step_pids(child, job_id, table, worker_uid=None):
    """What still runs of a step this worker recorded: its whole session (timeout(1)
    gives an App-mode agent a group of its own there) and what that started. Empty
    if the number was reused: one of them must carry this job's FACTORY_RUNNER_JOB,
    or, in App mode, belong to the worker account or its sudo, which we can't look into."""
    try:
        pgid = int(child.get("pgid") or 0)
    except (TypeError, ValueError):
        return set()
    if pgid <= 1:
        return set()
    pids = with_children({p for p, row in table.items() if pgid in row[1:3]}, table)
    mark = f"FACTORY_RUNNER_JOB={job_id}".encode()
    for pid in pids:
        try:
            if mark in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
                return pids
        except PermissionError:
            if worker_uid is not None and table[pid][4] in (worker_uid, 0):
                return pids
        except OSError:
            continue
    return set()


def orphans(claim, job_id):
    """Steps a claim recorded that still run on this machine."""
    children = (claim or {}).get("children") or []
    if not children or claim.get("host") != socket.gethostname():
        return []
    table = processes()
    if table is None:
        return [c for c in children if group_alive(c)]
    uid = worker_account()[0]
    return [c for c in children if step_pids(c, job_id, table, uid)]


def group_alive(child):
    """Without /proc: whether the recorded process group exists at all."""
    try:
        if int(child.get("pgid") or 0) <= 1:
            return False
        os.killpg(int(child["pgid"]), 0)
        return True
    except (TypeError, ValueError, OSError):
        return False


def signal_pids(pids, sig, wrapper):
    """Signal each one; those of the worker account through that account, because
    this one may not: sudo passes a SIGTERM on, but killing sudo leaves its agent."""
    refused = []
    for pid in pids:
        try:
            os.kill(pid, sig)
        except PermissionError:
            refused.append(str(pid))
        except OSError:
            pass
    if refused and wrapper:
        try:
            subprocess.run([*wrapper, "sh", "-c", 'kill "$@"', "sh", f"-{int(sig)}", *refused], cwd="/",
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass


def fence(claim, job_id, wait=None):
    """Stop the steps a lost worker left behind. (ok, message): ok is False if
    anything of them still runs after SIGTERM and then SIGKILL."""
    left = orphans(claim, job_id)
    if not left:
        return True, ""
    names = ", ".join(f"{c.get('what') or 'step'} (pid {c.get('pgid')})" for c in left)
    uid, wrapper = worker_account()
    seen = {}  # pid -> start time: once found, followed until it ends, wherever it moves

    def running():
        table = processes()
        if table is None:
            return {-int(c["pgid"]) for c in left if group_alive(c)}  # a negative pid is the group
        found = {p for p, start in seen.items() if p in table and table[p][3] == start}
        for c in left:
            found |= step_pids(c, job_id, table, uid)
        found = with_children(found, table)
        seen.update({p: table[p][3] for p in found})
        return found

    for sig, grace in ((signal.SIGTERM, FENCE_WAIT if wait is None else wait), (signal.SIGKILL, 2.0)):
        told, deadline = set(), time.monotonic() + grace
        while True:
            now_running = running()
            if not now_running:
                return True, f"stopped what the lost worker left running: {names}"
            if time.monotonic() >= deadline and told:
                break
            if now_running - told:
                signal_pids(now_running - told, sig, wrapper)
                told |= now_running
            time.sleep(0.1)
    return False, f"the lost worker's {names} won't stop; stop it, then Retry"


def retire(folder, claim, job_id):
    """Take a job from a lost worker, with its folder's lock held. (ok, message), as fence()."""
    ok, why = fence(claim, job_id)
    if ok:
        Leases(folder).end_all("its worker was lost and another took the job over")
        (folder / "claim.json").replace(folder / f"claim.stale-{int(time.time())}.json")
    return ok, why


def claim_live(claim, stale_after, at=None):
    """(live, why). A claim is live while its heartbeat is fresh and, on this
    machine, its process is still there."""
    if not claim:
        return False, "no claim"
    at = at or time.time()
    age = at - ts(claim.get("heartbeat_at"))
    if claim.get("host") == socket.gethostname() and not pid_alive(claim.get("pid"), b"runner"):
        return False, f"the worker (pid {claim.get('pid')}) is gone"
    if age > stale_after:
        return False, f"no heartbeat for {int(age)}s"
    return True, ""


def launch_pending(launch, at=None):
    at = at or time.time()
    return bool(launch) and at - ts(launch.get("at")) < LAUNCH_GRACE and (
        launch.get("host") != socket.gethostname() or pid_alive(launch.get("pid"), b"runner"))


def log_tail(path, n=1):
    try:
        lines = [l.strip() for l in Path(path).read_text(errors="replace").splitlines() if l.strip()]
    except OSError:
        return ""
    return " / ".join(lines[-n:])


def job_json(jobs, job_id):
    """The job, or None when it can't be read. status() says why."""
    try:
        root = Path(jobs).parent.parent
        app = delivery_store.enabled(root)
        if app and setting(delivery_store.config(root), "github.app.delivery_store"):
            path = delivery_store.job_path(root, job_id)
            if path.exists():
                job = jobfile.read(path)
                if delivery_store.evidence(root, "migrations", job["delivery"]["group"]).exists():
                    return None
                return job
        job = jobfile.read(Path(jobs) / job_id / "job.json")
        return None if app and job.get("delivery") else job
    except (OSError, jobfile.Damaged, Refused):
        return None


def busy_slots(jobs, s, at=None, exclude=None):
    """Jobs with a live worker or a worker starting, and the concurrency cap."""
    busy = []
    jobs = Path(jobs)
    if jobs.exists():
        for p in sorted(jobs.iterdir()):
            if p.name == exclude or not (p / "job.json").exists():
                continue
            d = p / "runner"
            if claim_live(read_json(d / "claim.json"), s["stale_after"], at)[0] or launch_pending(read_json(d / "launch.json"), at):
                busy.append(p.name)
    return busy, s["concurrency"]
