"""Map intake's risk and surfaces to the job's agent set.

Usage: route <job-id>

Reads `risk` and `surfaces` from intake.md (through job.json), looks them up in
config.json's `routing` and `surface_reviewers` tables, and records the result
in job.json with `job agents`, together with the model chains config.json
`roles` gives the spec writer, builder and approver. The job's type (jobtypes.py) may add
reviewers and choose those three models. Each value is a model ref
(`provider:model`) or a list of them; `factory/bin/agent` runs them. Prints the
agent set.
"""

import json
import subprocess
from functools import partial

from factorylib import jobfile, jobtypes
from factorylib.cli import fail
from factorylib.install import HERE
from factorylib.schema import setting
from factorylib.transitions import Refused

CONFIG = HERE.config
die = partial(fail, "route")


def fit_to_job(intake, roles, reviewers):
    """config.json adaptive.by_risk and adaptive.by_size: per-role model overrides
    for this job's risk and intake's size estimate (size wins). Keys are a fixed
    role (spec-writer, builder, approver) or reviewer-<lens> for a routed lens."""
    adaptive = setting(CONFIG, "adaptive")
    if adaptive["enabled"] is False:
        return []
    notes = []
    for kind, key in (("by_risk", intake.get("risk")), ("by_size", intake.get("size"))):
        for role, value in (adaptive[kind].get(key) or {}).items():
            if role in roles:
                roles[role] = value
            elif role.startswith("reviewer-") and role.removeprefix("reviewer-") in reviewers:
                reviewers[role.removeprefix("reviewer-")] = value
            else:
                continue
            notes.append(f"{role}: {value if isinstance(value, str) else ' → '.join(value)} "
                         f"({kind.removeprefix('by_')} {key})")
    return notes


def main(argv):
    if len(argv) != 1:
        die("usage: route <job-id>")
    job_id = argv[0]
    job_bin = str(HERE.bin / "job")
    res = subprocess.run([job_bin, "sync", job_id], capture_output=True, text=True)
    if res.returncode != 0:
        die(res.stderr.strip())
    job = jobfile.read(HERE.job_dir(job_id) / "job.json")
    intake = job["intake"] or die(f"{job_id} has no intake.md")
    routing, by_surface, models = (setting(CONFIG, k) for k in ("routing", "surface_reviewers", "roles"))
    risk = routing.get(intake["risk"]) or die(
        f"risk {intake['risk']!r} isn't in config.json routing ({', '.join(routing)})")
    reviewers = dict(risk)
    for surface in intake["surfaces"]:
        extra = by_surface.get(surface)
        if extra is None:
            die(f"surface {surface!r} isn't in config.json surface_reviewers ({', '.join(by_surface)})")
        reviewers.update(extra)
    try:
        kind = jobtypes.resolve(CONFIG, job.get("type"))
    except Refused as e:
        die(f"{job_id}: {e}")
    reviewers = {**kind.reviewers, **reviewers}  # a type adds reviewers; the routed ones stay as they are
    names = ("spec-writer", "builder", "approver")
    fitted = {r: models[r] for r in names if r not in kind.roles}  # a model the type names is its choice
    notes = fit_to_job(intake, fitted, reviewers)
    roles = {r: kind.roles.get(r) or fitted[r] for r in names}
    agents = {"reviewers": reviewers, "roles": roles, "notes": notes}
    res = subprocess.run([job_bin, "agents", job_id, json.dumps(agents)], capture_output=True, text=True)
    if res.returncode != 0:
        die(res.stderr.strip())
    show = lambda v: v if isinstance(v, str) else " → ".join(v)
    if notes:
        print(f"{job_id}: fitted to the job: " + "; ".join(notes))
    print(f"{job_id}: reviewers " + ", ".join(f"{k} {show(v)}" for k, v in reviewers.items())
          + "; " + ", ".join(f"{k} {show(v)}" for k, v in roles.items()))
