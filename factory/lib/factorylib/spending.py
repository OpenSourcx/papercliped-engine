"""What a job has spent, and its cap.

    spent(job)                      (dollars since the budget last reset, the job as it is now)
    over_budget(job, role, what)    exits 2 when the cap is reached
    log_usage(job, entry)           one line in usage.jsonl
"""

import json
import subprocess
import sys

from factorylib import jobfile
from factorylib.clock import now
from factorylib.install import HERE
from factorylib.models import die
from factorylib.project import BIN, CONFIG, JOBS
from factorylib.schema import setting


def spent(job):
    """Job cost since the budget last reset, after a fresh `job sync`."""
    result = subprocess.run([str(BIN / "job"), "sync", job["id"]], capture_output=True, text=True)
    if result.returncode:
        die("cannot refresh job cost; resolve the job sync error before running another model")
    job = jobfile.lookup(JOBS, job["id"], die)
    return float(job.get("cost_usd") or 0) - float(job.get("budget_base_usd") or 0), job


def budget_cap():
    return setting(CONFIG, "budget.per_job_usd")


def log_usage(job, entry):
    entry = {"ts": now(), **entry}
    with (HERE.job_dir(job["id"]) / "usage.jsonl").open("a") as f:
        f.write(json.dumps(entry) + "\n")


def over_budget(job, role, what):
    """True when the job hit its cap before `what` could start -- an attempt, a
    handoff or a repair pass. The cap belongs to the job, not to one model or one
    attempt, so every one of those three measures the spend again on the way in."""
    cap = budget_cap()
    if cap is None:
        return False
    used, _ = spent(job)
    if used < cap:
        return False
    print(f"budget: {job['id']} has spent ${used:.2f} of its ${cap:.2f} cap "
          f"(config.json budget.per_job_usd), so the {role} did not {what}")
    sys.exit(2)
