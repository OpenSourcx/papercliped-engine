"""Starting what may start: the issues in the queue, answered questions and the Runner's own jobs.

    start_work(only, retry)     one pass over `job queue`; prints a line for each row
    give(id)                    a session hands its job to the Runner
    wait(ids, seconds)          until one of them, or of all running jobs, is finished or needs someone

`job queue` and `job create` decide what may start: the label, a group's order and approvals, and
the free slots. This only carries that out, so there is one place for those rules. A job is started
here only if it is new or the Runner's own; a session's job is named and left alone.
"""

import subprocess
import sys
import time

from factorylib.claims import BIN, JOBS, REPO, die, job_json, rdir, settings
from factorylib.clock import ts
from factorylib.files import locked, read_json
from factorylib.jobhealth import DRIVES, health, status
from factorylib.jobqueue import driver_of, kick, queue_round
from factorylib.transitions import FIRST

OFF = ("the runner is off (config.json runner.enabled is false). Factory starts nothing by itself: no issue from the "
       "queue, no answered question, and a Reply is only kept in line. Nothing is lost. Turn it on in Settings, or "
       "with factory/bin/settings, and run this again")


def job_command(*args):
    res = subprocess.run([sys.executable, str(BIN / "job"), *args], cwd=REPO, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True)
    said = (res.stdout if res.returncode == 0 else res.stderr or res.stdout).strip()
    return res.returncode == 0, said


def start_work(only=None, retry=True):
    """Start or resume everything that may. `only` is one issue number; `retry` also restarts jobs
    whose worker failed. After a pass over the whole queue, each worker that finishes makes the next."""
    if not settings()["enabled"]:
        die(OFF)
    drain = only is None
    ready = []
    JOBS.mkdir(parents=True, exist_ok=True)
    with locked(JOBS / ".start.lock"):  # one pass at a time: two never start the same issue
        ok, said = job_command("queue")
        if not ok:
            die(said)
        rows = [line.split("\t", 4) for line in said.splitlines()]
        rows = [r for r in rows if len(r) == 5 and only in (None, r[1])]
        if only and not rows:  # `job create` knows why it isn't in the queue
            rows = [["new", only, "-", "-", ""]]
        for action, issue, job_id, stage, note in rows:
            if action not in {"new", "resume"}:
                say(issue, job_id, stage, note)
            elif action == "new":
                ok, said = job_command("create", issue, "--runner", *(["--drain"] if drain else []))
                if ok:
                    ready.append((issue, said.splitlines()[-1]))
                else:
                    say(issue, job_id, stage, said)
            elif (why := not_ours(job_id, stage)):
                say(issue, job_id, stage, why)
            else:
                if stage == "needs-info":
                    ok, said = job_command("advance", job_id, FIRST)  # with the answer
                    if not ok:
                        say(issue, job_id, stage, said)
                        continue
                st = status(JOBS, job_id)
                if st["state"] == "stalled" and not retry:
                    say(issue, job_id, stage, f"stopped: {st['detail']}; Retry on the board, or `runner run {issue}`")
                    continue
                queue_round(job_id, reason="run", drain=drain)
                ready.append((issue, job_id))
    for issue, job_id in ready:
        res = kick(job_id, restart=retry and status(JOBS, job_id)["state"] == "stalled")
        say(issue, job_id, (job_json(JOBS, job_id) or {}).get("stage"), res["message"])


def not_ours(job_id, stage):
    """Why the Runner leaves this job alone, or None."""
    if stage == "merging":
        return f"approved, and its merge was cut short: `factory/bin/job merge {job_id}` checks everything again"
    if stage != "needs-info" and driver_of(job_id) != "runner":
        return (f"a session runs this job. Finish it there, or hand it over with `factory/bin/runner give {job_id}`")
    return None


def give(job_id):
    if not settings()["enabled"]:
        die(OFF)
    stage = (job_json(JOBS, job_id) or {}).get("stage")
    if stage not in DRIVES:
        die(f"{job_id} is in {stage}; only a job in {', '.join(DRIVES)} can be handed over")
    st = status(JOBS, job_id)
    if st["state"] == "running":
        die(f"{job_id} is being worked on now ({st['detail']}); let that finish, then hand it over", 3)
    queue_round(job_id, reason="handed over")
    print(f"{job_id}: the Runner has it; {kick(job_id, restart=True)['message']}")


def active(job_id):
    state = status(JOBS, job_id)["state"]  # a worker still has things to finish after the job's last move
    return state == "running" or state == "queued" and (job_json(JOBS, job_id) or {}).get("stage") in {*DRIVES, "merging"}


def untold(job_id):
    """Its worker ended within the last day and no `wait` has said so: it may end between two of them."""
    d = rdir(JOBS, job_id)
    ended = ts((read_json(d / "last.json") or {}).get("ended_at"))
    told = d / "told"
    return time.time() - ended < 86400 and not (told.exists() and told.stat().st_mtime >= ended) and not active(job_id)


def wait(ids, seconds):
    until = time.monotonic() + seconds
    every = ids or [d.parent.name for d in sorted(JOBS.glob("*/job.json"))]
    ids = ids or [j for j in every if active(j) or untold(j)]
    if not ids:
        return print("nothing is running")
    while time.monotonic() < until and all(active(j) for j in ids):
        time.sleep(1)
    running = [j for j in ids if active(j)]
    for job_id in ids:
        if job_id not in running:
            job, h = job_json(JOBS, job_id) or {}, health(JOBS, job_id)
            pr = f" (PR #{job['pr']})" if job.get("pr") else ""
            say(job.get("issue"), job_id, job.get("stage"), f"{h['health_label']}: {h['reason']}{pr}")
            if (told := rdir(JOBS, job_id) / "told").parent.exists():
                told.touch()
    if running:
        print("still running: " + ", ".join(running))


def say(issue, job_id, stage, text):
    print("  ".join(x for x in (f"#{issue}", job_id, stage) if x and x != "-") + f": {text}", flush=True)
