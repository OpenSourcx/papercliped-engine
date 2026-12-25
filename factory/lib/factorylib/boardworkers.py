"""The work the board starts for its projects: queued rounds, merges that wait, merges made on GitHub.

    kick_runner(project, job)       start a job's worker
    reconcile_merged(...)           notice what GitHub merged
    check_merges(project, jobs)     look again at accepted merges that wait on GitHub
    watch(board)                    keep doing both; it never returns
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from factorylib import delivery_store, group_delivery, jobfile, jobqueue, transitions
from factorylib.install import Install
from factorylib.memorybroker import BROKER
from factorylib.schema import setting

RUNNER_EVERY = 10  # seconds between looks for queued rounds waiting on a free slot
_reconciling, _starting, _merging = {}, {}, {}


def groups_awaiting_merge(root):
    """Ids of delivery groups whose published pull request isn't fully dealt with yet
    (group_delivery.awaiting_merge). Their members have no pull request of their own."""
    if delivery_store.enabled(root):
        if not setting(delivery_store.config(root), "github.app.delivery_store"):
            return
        try:
            folder = delivery_store.evidence(root, "delivery-ledgers", "index").parent
            for path in folder.glob("*.json"):
                if group_delivery.awaiting_merge(group_delivery.read_ledger(root, path.stem)):
                    yield path.stem
        except (OSError, transitions.Refused, group_delivery.DeliveryError):
            return
        return
    for f in (Path(root) / "factory" / "groups").glob("*/delivery.json"):
        try:
            ledger = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(ledger, dict) and ledger.get("published") and not (ledger.get("merged") or {}).get("finished"):
            yield f.parent.name


def readable_jobs(jobs):
    """(id, job) for every job that can be read; one damaged job never hides the others."""
    for f in sorted(Path(jobs).glob("*/job.json")):
        try:
            yield f.parent.name, jobfile.read(f)
        except jobfile.Damaged:
            continue


def reconcile_merged(root, jobs):
    """Start `job reconcile` in the background for a project with open PR jobs or a
    published delivery group, unless the last one is still running. It only reads GitHub and moves merged
    jobs to merged: it starts no round, gate, agent or merge."""
    proc = _reconciling.get(str(root))
    if proc is not None and proc.poll() is None:
        return
    try:
        live = [d for d, j in readable_jobs(jobs) if j.get("pr") and j["stage"] not in transitions.FINISHED]
    except OSError:
        return
    live = [j for j in live if jobfile.JOB_ID.fullmatch(j)]
    if any(groups_awaiting_merge(root)):
        live = []  # with no names it covers the groups and every job
    elif not live:
        return
    try:
        _reconciling[str(root)] = subprocess.Popen(
            [sys.executable, str(Path(root) / "factory" / "bin" / "job"), "reconcile", *live], cwd=root,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def kick_runner(path, job_id=None, retry=False, restart=False):
    """Run a project's own factory/bin/runner kick. {"result", "message"}."""
    runner = Path(path) / "factory" / "bin" / "runner"
    if not runner.is_file():
        return {"result": "off", "message": "this project's factory has no runner yet: update it (factory/bin/update)"}
    argv = [sys.executable, str(runner), "kick"]
    argv += [job_id] + (["--retry"] if retry else []) if job_id else ["--all"] + (["--restart"] if restart else [])
    try:
        res = subprocess.run(argv, cwd=path, capture_output=True, text=True, timeout=60,
                             env={**os.environ, **BROKER.runner_env(path)})
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"result": "error", "message": f"couldn't run factory/bin/runner: {e}"}
    if job_id:
        try:
            return json.loads(res.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {"result": "error", "message": (res.stderr or res.stdout).strip()[-300:] or "factory/bin/runner failed"}
    return {"result": "ok" if res.returncode == 0 else "error", "message": res.stdout.strip()[-500:]}


def start_issues(root):
    """Start `runner run` in the background, unless the last one is still at it."""
    proc = _starting.get(str(root))
    if proc is not None and proc.poll() is None:
        return
    with (Path(root) / "factory" / "jobs" / "start.log").open("w") as log:
        _starting[str(root)] = subprocess.Popen(
            [sys.executable, str(Path(root) / "factory" / "bin" / "runner"), "run", "--no-retry"], cwd=root,
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
            env={**os.environ, **BROKER.runner_env(root)})


def check_merges(root, jobs):
    """Start `job merge` in the background for each accepted job that waits on GitHub, unless its last
    one is still running. When the target branch moved it runs the whole gate again, which takes as
    long as the project's checks do, so nothing here waits for it or stops it."""
    for job_id, j in readable_jobs(jobs):
        proc = _merging.get((str(root), job_id))
        if proc is not None and proc.poll() is None:
            continue
        if (j["stage"] != "merging" or (j.get("merge_wait") or {}).get("state") not in {"checks-pending", "syncing"}
                or not jobfile.JOB_ID.fullmatch(job_id)):
            continue
        logs = Path(jobs) / job_id / "runs"
        logs.mkdir(exist_ok=True)
        with (logs / "check-watch.log").open("ab") as out:
            _merging[(str(root), job_id)] = subprocess.Popen(
                [sys.executable, str(Path(root) / "factory" / "bin" / "job"), "merge", job_id], cwd=root,
                stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)


def watch(board):
    ticks = 0
    while True:
        time.sleep(RUNNER_EVERY)
        ticks += 1
        try:
            for p in board.projects():
                jobs = Path(p["path"]) / "factory" / "jobs"
                conf = Install(p["path"]).read_config()
                app = setting(conf, "github.auth") == "app"
                if ticks % 6 == 1:
                    # A PR merged on GitHub (by hand or by Factory) moves its card to
                    # merged and drops any queued round, before a round could start.
                    # `job reconcile` only reads GitHub: it starts nothing.
                    reconcile_merged(p["path"], jobs)
                    if setting(conf, "runner.watch_issues") and setting(conf, "runner.enabled"):
                        start_issues(p["path"])
                if any(jobqueue.needs_kick(jobs, j, conf) for j in jobqueue.queued_jobs(jobs)):
                    kick_runner(p["path"])
                if ticks % 3 == 0 and (app or setting(conf, "github.wait_for_checks") is True
                                       or setting(conf, "merge.poll_approved_checks")):
                    check_merges(p["path"], jobs)
        except Exception as e:  # noqa: BLE001 - the loop keeps going
            print(f"board: runner: {e}", file=sys.stderr)
