"""The queue of rounds waiting for a worker, and starting one.

    queue_round(id, reason, by)     queue the job's current round; asking twice queues it once
    kick(id), kick_all()            start a worker if a slot is free
    take(id)                        a session takes the job instead
    stop(id)                        stop its worker
    driver_of(id)                   who runs the job: "runner", "session", or None from an older Factory
    drop_queue(jobs, id, why)       the job finished some other way
"""

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from factorylib import held, isolate
from factorylib.claims import (
    BIN, JOBS, REPO, busy_slots, claim_live, die, job_json, launch_pending, log_tail, project_lock, rdir, retire,
    settings)
from factorylib.clock import now, ts
from factorylib.files import locked, read_json, write_json
from factorylib.install import HERE
from factorylib.jobhealth import status
from factorylib.schema import setting
from factorylib.workerenv import broker_env


def queued_jobs(jobs):
    """Queued job ids, oldest first."""
    rows = []
    jobs = Path(jobs)
    if jobs.exists():
        for p in jobs.iterdir():
            q = read_json(p / "runner" / "queue.json")
            if q and (p / "job.json").exists():
                rows.append((ts(q.get("queued_at")), p.name))
    return [j for _, j in sorted(rows)]


def needs_kick(jobs, job_id, conf=None, restart=False):
    """True when a kick would start a worker: queued, no live or starting worker,
    and (unless restart) no failed attempt since it was queued."""
    st = status(jobs, job_id, conf)
    if st["state"] == "queued":
        return st["detail"] != "starting a worker" and "runner is off" not in st["detail"]
    return restart and st["state"] == "stalled"


def driver_of(job_id):
    d = rdir(JOBS, job_id)
    said = (read_json(d / "driver.json") or {}).get("driver")
    return said or ("runner" if (d / "queue.json").exists() or (d / "claim.json").exists() else None)


def set_driver(d, driver, **more):
    before = read_json(d / "driver.json") or {}
    write_json(d / "driver.json", {"driver": driver, **more, "since": now(),  # current: whose model that word means
                                   "current": os.environ.get("FACTORY_CURRENT") or before.get("current")})


def queue_round(job_id, reason="reply", by="", drain=False, job=None):
    """Queue the job's current round, which makes it the Runner's. Idempotent: queuing the same
    round again keeps the first entry. `job` is one that isn't saved yet; with `drain` the worker
    looks for more work in the issue queue when it is done."""
    job = job or job_json(JOBS, job_id)
    if not job:
        die(f"no job {job_id}")
    d = rdir(JOBS, job_id)
    with locked(d / ".lock"):
        q = read_json(d / "queue.json")
        kept = q and q.get("round") == job.get("round")
        if drain or not kept or driver_of(job_id) != "runner":
            set_driver(d, "runner", drain=drain)
        if kept:
            return q
        q = {"round": job.get("round"), "stage": job.get("stage"), "reason": reason,
             "by": by, "queued_at": now()}
        write_json(d / "queue.json", q)
        return q


def kick(job_id, restart=False, wait=2.0):
    """Start a worker for a queued job if one isn't on it and a slot is free.
    Returns {"result": started|running|waiting|idle|off|error, "message"}."""
    s = settings()
    d = rdir(JOBS, job_id)
    if not (JOBS / job_id / "job.json").exists():
        return {"result": "error", "message": f"no job {job_id}"}
    if kept := held.job(REPO, job_id):
        return {"result": "error", "message": f"{job_id} is {kept['state']}: {kept['why']}"}
    with project_lock(JOBS):
        with locked(d / ".lock"):
            queue = read_json(d / "queue.json")
            claim = read_json(d / "claim.json")
            if claim_live(claim, s["stale_after"])[0]:
                return {"result": "running", "message": f"a worker is already on {job_id} ({claim.get('step')})"}
            if not queue:
                return {"result": "idle", "message": f"{job_id} isn't queued"}
            if not s["enabled"]:
                return {"result": "off", "message": "the runner is off (config.json runner.enabled is false); "
                                                     "the round is kept in line until you turn it on"}
            if setting(HERE.read_config(), "github.auth") == "app" and isolate.in_agent_session():
                return {"result": "waiting", "message": "queued: with the Factory GitHub App on, only the board starts "
                                                        "the workers, never an AI session. It does while it is open"}
            if launch_pending(read_json(d / "launch.json")):
                return {"result": "running", "message": f"a worker for {job_id} is starting"}
            if not restart and status(JOBS, job_id)["state"] == "stalled":
                return {"result": "error", "message": status(JOBS, job_id)["error"]}
            busy, cap = busy_slots(JOBS, s, exclude=job_id)
            if len(busy) >= cap:
                return {"result": "waiting",
                        "message": f"queued: waiting for a worker slot ({len(busy)} of {cap} busy: {', '.join(busy)})"}
            if claim:  # stale: stop what it left running, then keep it for the record
                ok, why = retire(d, claim, job_id)
                if not ok:
                    return {"result": "error", "message": why}
            if restart:
                # A person asked for this round again. The worker passes that on, so
                # the attempt starts at the top of the model chain instead of skipping
                # whatever failed earlier in the round: a provider that was out of
                # quota an hour ago is worth trying again. The budget cap is measured
                # on the way in, exactly as on any other attempt.
                queue = {**queue, "retry": True, "retry_at": now()}
                write_json(d / "queue.json", queue)
            d.mkdir(parents=True, exist_ok=True)
            log = open(d / "worker.log", "w")
            log.write(f"{now()} kick: starting a worker for {job_id} round {queue.get('round')}\n")
            log.flush()
            try:
                proc = subprocess.Popen([sys.executable, str(BIN / "runner"), "start", job_id],
                                        cwd=REPO, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                        start_new_session=True, env={**os.environ, "FACTORY_RUNNER_KICKED": "1",
                                                                     **broker_env()})
            except OSError as e:
                write_json(d / "last.json", {"ok": False, "step": "start", "ended_at": now(),
                                             "error": f"couldn't start the worker: {e}"})
                return {"result": "error", "message": f"couldn't start the worker: {e}"}
            write_json(d / "launch.json", {"pid": proc.pid, "host": socket.gethostname(), "at": now()})
    # Outside the lock: give a worker that fails at once a moment to say why.
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if (d / "claim.json").exists():
            return {"result": "started", "message": f"a worker started on {job_id} round {queue.get('round')}"}
        if proc.poll() is not None:
            last = read_json(d / "last.json") or {}
            if last.get("ok") and last.get("pid") == proc.pid:  # it was done before we looked
                return {"result": "started", "message": f"a worker started on {job_id} and is done"}
            st = status(JOBS, job_id)
            return {"result": "error", "message": st["error"] or log_tail(d / "worker.log")}
        time.sleep(0.05)
    return {"result": "started", "message": f"a worker is starting on {job_id} round {queue.get('round')}"}


def kick_all(restart=False):
    out = {}
    for job_id in queued_jobs(JOBS):
        if needs_kick(JOBS, job_id, restart=restart):
            out[job_id] = kick(job_id, restart=restart, wait=0.5)
    return out


def take(job_id):
    """A session takes the job: drop its queue entry, or refuse if a worker has it."""
    s = settings()
    d = rdir(JOBS, job_id)
    with locked(d / ".lock"):
        claim = read_json(d / "claim.json")
        if claim_live(claim, s["stale_after"])[0]:
            die(f"the runner is working on {job_id} ({claim.get('step')}, pid {claim.get('pid')}); leave it", 3)
        if launch_pending(read_json(d / "launch.json")):
            die(f"a runner worker is starting on {job_id}; leave it", 3)
        if claim:
            ok, why = retire(d, claim, job_id)
            if not ok:
                die(why, 3)
        set_driver(d, "session")
        for name in ("queue.json", "launch.json"):
            (d / name).unlink(missing_ok=True)
    print(f"{job_id}: yours; the runner won't start it")


def stop(job_id):
    """Stop the job's worker where it is. Retry, or `runner run`, goes on from there."""
    claim = read_json(rdir(JOBS, job_id) / "claim.json")
    if not claim_live(claim, settings()["stale_after"])[0]:
        die(f"no worker is on {job_id}")
    if claim.get("host") != socket.gethostname():
        die(f"the worker on {job_id} is on {claim.get('host')}; stop it there")
    os.kill(int(claim["pid"]), signal.SIGTERM)  # it stops its agents, then gives the job up
    print(f"{job_id}: stopping its worker (it was at {claim.get('step')})")


def drop_queue(jobs, job_id, why=""):
    """A job that finished outside the runner (its PR merged on GitHub): drop any
    queued round so no worker starts on it. A live worker is left alone; its next
    step sees the job is merged and stops. Returns True when an entry was dropped."""
    d = rdir(jobs, job_id)
    if not d.exists():
        return False
    with locked(d / ".lock"):
        dropped = False
        for name in ("queue.json", "launch.json"):
            if (d / name).exists():
                (d / name).unlink(missing_ok=True)
                dropped = True
        if dropped:
            write_json(d / "last.json", {"ok": True, "outcome": "merged", "error": None, "step": None,
                                         "round": None, "ended_at": now(), "pid": os.getpid(),
                                         "note": why or "dropped: the job finished outside the runner"})
    return dropped
