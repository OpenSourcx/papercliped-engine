"""A job as saved in factory/jobs/<id>/job.json: its fields, its checks, reading and saving.

    read(path)         the job, or raises Damaged naming the job, the field and what is wrong
    save(path, job)    checks it, then replaces the file in one step
    problem(job)       (field, what is wrong) for the first bad field, or None
    load(jobs, job_id, stop)   for a command: stop(message) ends it when there is no such job
    find(jobs, what)   the id of the job named by an id or an issue number, or None

Only jobstore calls save. Reading never writes: a job from an older version stays as it is
until its next move. A field an older job lacks is not an error, and fields this version doesn't
know are kept, so versions before and after this one can read each other's jobs.
"""

import json
import re
from pathlib import Path
from typing import Any, TypedDict

from factorylib.files import write_json
from factorylib.transitions import Refused

JOB_ID = re.compile(r"^\d{3,}-[a-z0-9][a-z0-9-]*$")
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
HEAD_SHA = re.compile(r"[0-9a-f]{7,40}")  # a commit as a person types it
SCHEMA = 1  # raise it only when an older Factory would misread the job; it then refuses to touch it
TYPED = 2   # what a job with a type is saved as: an older Factory would run it without its type's checks
STAGES = ("intake", "needs-info", "spec", "build", "gate", "review", "approve", "merging", "needs-human",
          "integrated", "merged", "rejected")
REQUIRED = ("id", "issue", "title", "stage", "round", "branch", "worktree")


class Job(TypedDict, total=False):
    """Every field Factory writes. REQUIRED names the ones no job may lack."""
    schema: int
    id: str
    issue: int
    title: str
    issue_url: str | None
    requested_by: str | None
    pr: int | None
    pr_url: str | None
    branch: str
    worktree: str
    target_branch: str | None
    target_source: str | None
    type: str                           # its job type, when it isn't the default (jobtypes.py)
    stage: str
    stage_at: float | None              # when it got there, in seconds
    round: int
    round_limit: int
    intake: dict | None                 # decision, rescoped, risk, surfaces, size
    agents: dict | None                 # reviewers, roles, notes
    gate: str | None
    reviews: dict                       # this round's verdict by reviewer
    reviewed: dict | None               # round, head, files, at (reviewed.py)
    syncs: list                         # from, head: merges of the target Factory made since
    accepted: dict | None               # head, by, at, guarded
    approval_wanted: dict | None        # head, guarded, unreviewed
    merge_wait: dict | None             # state, head, text, checks, human, at
    merged: dict | None                 # via, commit, by, at
    integrated: dict | None             # group, head, group_head, at, optional human_approval
    local_integration_approvals: list   # exact-head human authorizations, recorded before ref updates
    delivery: dict | None               # mode, group, base, start
    stopped_in: str | None              # intake or spec: where its budget stopped it, and it goes on
    blocked: dict | None                # what, why, next, at, head
    repair: dict | None                 # head, base, files, at, by, round, state
    cost_usd: float
    cost_by_provider: dict
    cost_unpriced_runs: int
    budget_base_usd: float
    started: str
    ended: str | None
    updated: str | None


COMMITS = {"reviewed": ("head",), "accepted": ("head",), "merge_wait": ("head",), "approval_wanted": ("head",),
           "merged": ("commit",), "integrated": ("head", "group_head"), "repair": ("head",),
           "delivery": ("base", "start"), "blocked": ("head",)}
WORDS = {str: "text", int: "a whole number", float: "a number", dict: "an object", list: "a list"}


class Damaged(Refused, ValueError):
    """A job file nothing should act on. str() says which job, which field and what is wrong."""

    def __init__(self, job_id, field, why):
        self.job_id, self.field, self.why = job_id, field, why
        super().__init__(f"{job_id}: job.json is damaged: {field} {why}")


def _kinds(hint):
    return getattr(hint, "__args__", (hint,))


_FIELDS = {name: _kinds(hint) for name, hint in Job.__annotations__.items()}


def _is(value, kind):
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float)) if kind is float else isinstance(value, kind)


def _bad_commit(value):
    return value and not (isinstance(value, str) and re.fullmatch(r"[0-9a-f]{7,64}", value))


def newest(job):
    """The highest schema this version reads for such a job."""
    return TYPED if job.get("type") else SCHEMA


def newer(job):
    return _is(job.get("schema"), int) and job["schema"] > newest(job)


def problem(job):
    if not isinstance(job, dict):
        return "the file", "isn't an object"
    if newer(job):
        return "schema", f"is {job['schema']}, from a newer Factory than this one ({newest(job)}); update this install"
    for name in REQUIRED:
        if job.get(name) is None:
            return name, "is missing"
    for name, kinds in _FIELDS.items():
        if name in job and not any(_is(job[name], k) for k in kinds):
            return name, f"is {json.dumps(job[name])[:60]}, not {WORDS[kinds[0]]}"
    if job["stage"] not in STAGES:
        return "stage", f"is {job['stage']!r}, which isn't a stage"
    if job["round"] < 0:
        return "round", f"is {job['round']}, below zero"
    for name, parts in COMMITS.items():
        for part in parts:
            if _bad_commit((job.get(name) or {}).get(part)):
                return f"{name}.{part}", f"is {job[name][part]!r}, which isn't a commit"
    for sync in job.get("syncs") or []:
        if not isinstance(sync, dict) or any(not sync.get(k) or _bad_commit(sync[k]) for k in ("from", "head")):
            return "syncs", f"has {json.dumps(sync)[:60]}, which isn't a pair of commits"
    return None


def read(path) -> Job:
    path = Path(path)
    name = path.parent.name
    try:
        job: Any = json.loads(path.read_text())
    except ValueError:  # cut short, not JSON, or not text
        raise Damaged(name, "the file", "isn't valid JSON") from None
    bad = problem(job)
    if bad is None and job["id"] != name:
        bad = "id", f"is {job['id']!r}, in the folder of {name}"
    if bad:
        raise Damaged(name, *bad)
    return job


def save(path, job: Job):
    path = Path(path)
    job = {**job, "schema": TYPED if job.get("type") else SCHEMA}
    bad = problem(job)
    if bad:
        raise Damaged(str(job.get("id") or path.parent.name), *bad)
    write_json(path, job)


def load(jobs, job_id, stop):
    """One job, for a command: `stop(message)` ends it when the job isn't there or is damaged."""
    path = Path(jobs) / job_id / "job.json"
    if Path(job_id).name != job_id:
        stop(f"{job_id!r} is a path, not a job's id")
    try:
        return read(path)
    except Damaged as e:
        stop(str(e))
    except OSError:
        stop(f"no job {job_id} (looked for {path})")


def lookup(jobs, what, stop):
    """One job, by its id or its issue number, for a command."""
    job_id = find(jobs, what)
    if job_id is None:
        stop(f"no job for issue #{what}" if what.isdigit() else f"no job {what}")
    try:
        return read(Path(jobs) / job_id / "job.json")
    except Damaged as e:
        stop(str(e))


def find(jobs, what):
    jobs = Path(jobs)
    if not str(what).isdigit():
        return what if Path(what).name == what and (jobs / what / "job.json").is_file() else None
    for path in sorted(jobs.glob("*/job.json")):
        try:
            if read(path)["issue"] == int(what):
                return path.parent.name
        except Damaged:  # another job's trouble; naming the damaged one itself says so
            continue
    return None
