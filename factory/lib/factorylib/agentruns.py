"""Models running in the background, for an orchestrator without background agents.

    detach(job, role, round, argv), cmd_wait(job, timeout)
"""

import os
import subprocess
import sys
import time

from factorylib import jobfile, models
from factorylib.install import HERE
from factorylib.models import die
from factorylib.project import JOBS, REPO


def runs_dir(job):
    d = HERE.job_dir(job["id"]) / "runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def detach(job, role, rnd, argv):
    label = role + (f"-r{rnd}" if rnd else "")
    d = runs_dir(job)
    for old in d.glob(f"{label}.*"):
        if old.suffix in {".log", ".rc", ".seen", ".pid"}:
            old.unlink()
    log, rc = d / f"{label}.log", d / f"{label}.rc"
    child = [sys.executable, str(HERE.bin / "agent")] + argv
    shell = 'cd "$1" && shift && "$@" > "$LOG" 2>&1; echo $? > "$RC"'
    p = subprocess.Popen(["bash", "-c", shell, "_", str(REPO)] + child, start_new_session=True,
                         env={**os.environ, "LOG": str(log), "RC": str(rc), "FACTORY_HOST": models.HOST},
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (d / f"{label}.pid").write_text(str(p.pid))
    print(f"started {label} for {job['id']} (log: {log.relative_to(REPO)}); collect with `factory/bin/agent wait {job['id']}`")


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def cmd_wait(job_arg, timeout):
    job = jobfile.lookup(JOBS, job_arg, die)
    d = runs_dir(job)
    deadline = time.monotonic() + timeout
    while True:
        done = sorted(d.glob("*.rc"))
        if done:
            for rc in done:
                label = rc.stem
                log = d / f"{label}.log"
                lines = [l for l in (log.read_text().splitlines() if log.exists() else []) if l.strip()]
                code = rc.read_text().strip()
                print(f"{label} exit {code}: {lines[-1] if lines else '(no output)'}")
                rc.rename(rc.with_suffix(".seen"))
            return
        running = [p.stem for p in d.glob("*.pid") if not (d / f"{p.stem}.seen").exists()
                   and alive(int(p.read_text() or 0))]
        if not running:
            lost = [p.stem for p in d.glob("*.pid") if not (d / f"{p.stem}.seen").exists()]
            print(f"nothing running for {job['id']}" + (f" (ended without a result: {', '.join(lost)})" if lost else ""))
            return
        if time.monotonic() >= deadline:
            print(f"still running for {job['id']}: {', '.join(running)}")
            return
        time.sleep(5)
