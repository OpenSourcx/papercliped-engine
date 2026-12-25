"""The jobs in this project: finding, loading and saving them, and what follows from their files.

    load(id), save(job)     under the job's lock; the format is jobfile's
    all_jobs(), running(jobs), slots_taken(but)     never a held job (held.py)
    sync(job)               refresh the fields derived from files: intake, gate, reviews, cost
"""

import fcntl
import json
import os
import re
from pathlib import Path

from factorylib import delivery_store, held, jobfile, transitions, verdicts
from factorylib.files import open_lock, read_json
from factorylib.agentfiles import header
from factorylib.project import BASE, CONFIG, JOBS, REPO
from factorylib.schema import setting
from factorylib.shell import die
from factorylib.transitions import delivery_of

TERMINAL, WAITING, INTEGRATED = transitions.FINISHED, transitions.WAITING, transitions.INTEGRATED


def job_dir(job_id):
    return JOBS / job_id


_locks = {}


def load(job_id):
    """Read a job, holding its lock until this process exits."""
    path = job_dir(job_id) / "job.json"
    if path.parent.name != job_id:  # a path is not a job's id; refused before the protected store is looked at
        die(f"no job {job_id}")
    protected = delivery_store.evidence(REPO, "delivery-jobs", job_id) if delivery_store.enabled(REPO) and setting(CONFIG, "github.app.delivery_store") else None
    authoritative = delivery_store.job_path(REPO, job_id) if protected else None
    if not path.exists() and not (authoritative and authoritative.exists()):
        die(f"no job {job_id}")
    if job_id not in _locks:
        _locks[job_id] = open_lock(protected.with_suffix(".lock") if authoritative and authoritative.exists() else job_dir(job_id) / ".lock")
        fcntl.flock(_locks[job_id], fcntl.LOCK_EX)
    try:
        if authoritative and authoritative.exists():
            job = jobfile.read(authoritative)
            if delivery_store.evidence(REPO, "migrations", job["delivery"]["group"]).exists():
                die("Complete the interrupted owner-managed migration")
            # Never open the worker-controlled projection for a decision (it can
            # even be a FIFO). Repair it from the authoritative snapshot.
            try:
                jobfile.save(path, job)
            except OSError:
                pass
            return job
        job = jobfile.read(path)
        if delivery_store.enabled(REPO):
            if delivery_of(job):
                die("Legacy delivery job requires owner-managed revalidation")
            if protected:
                for group_path in delivery_store.evidence(REPO, "groups", "index").parent.glob("*.json"):
                    group = read_json(group_path) or {}
                    if any(m.get("job") == job_id or m.get("issue") == job["issue"] for m in group.get("members", [])):
                        die("Delivery member has no protected job evidence")

        return job
    except jobfile.Damaged as e:
        die(str(e))


def save(job):
    path = job_dir(job["id"]) / "job.json"
    authoritative = None
    if delivery_store.enabled(REPO) and delivery_of(job):
        authoritative = delivery_store.job_path(REPO, job["id"], create=True)
    previous = authoritative if authoritative and authoritative.exists() else path
    if previous.exists():
        try:
            was = json.loads(previous.read_text()).get("target_branch")
        except ValueError:
            was = None
        # The target a job was created against is fixed for its whole life: a group
        # retargeted later moves the next job, never this one.
        if was and job.get("target_branch") != was:
            die(f"{job['id']}: its target branch is {was!r} and can't be changed to "
                f"{job.get('target_branch')!r}; start a new job for the new target")
    try:
        if authoritative:
            jobfile.save(authoritative, job)
        try:
            jobfile.save(path, job)
        except OSError:
            if not authoritative:
                raise
    except jobfile.Damaged as e:
        die(f"{e}; nothing was saved")


def target_of(job):
    """The branch this job branches from, is tested against and opens its PR against.
    Recorded when the job was created (a task group's own target branch, or the
    project default). A job from before this existed has none recorded: it keeps the
    project default, which is what it was created with."""
    return job.get("target_branch") or BASE


def all_jobs():
    ids = {p.name for p in JOBS.iterdir() if (p / "job.json").exists()} if JOBS.exists() else set()
    if delivery_store.enabled(REPO) and setting(CONFIG, "github.app.delivery_store"):
        folder = delivery_store.evidence(REPO, "delivery-jobs", "index").parent
        ids.update(p.name for p in folder.iterdir() if jobfile.JOB_ID.fullmatch(p.name) and (p / "job.json").exists())
    return [load(job_id) for job_id in sorted(ids - set(held.jobs(REPO)))]


def running(jobs):
    """Jobs holding a concurrency slot: every job not finished or waiting. A job
    whose approved head only waits for GitHub's checks holds none."""
    return [j for j in jobs if j["stage"] not in TERMINAL | WAITING | INTEGRATED
            and (j.get("merge_wait") or {}).get("state") not in {"checks-pending", "syncing"}]


def slots_taken(job_id=None):
    """The other jobs holding a slot."""
    return [j["id"] for j in running(all_jobs()) if j["id"] != job_id]


def round_dir(job, n=None):
    return job_dir(job["id"]) / f"round-{n or job['round']}"


def reviewers(job):
    return list(job["agents"]["reviewers"])


def transcripts_dir():
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
    return config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(REPO))


def messages(path):
    """(record, message) for each message in a transcript. Other records, such as the
    attachment some start with, and lines still being written, aren't messages."""
    with path.open(errors="replace") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and isinstance(entry.get("message"), dict):
                yield entry, entry["message"]


def prompt_text(message):
    content = message.get("content")
    if isinstance(content, str):
        return content
    return " ".join(str(b.get("text", "")) for b in content if isinstance(b, dict)) if isinstance(content, list) else ""


def cost_usd(job):
    """API-equivalent cost of every subagent whose prompt names this job's folder.

    Claude Code writes each subagent's messages, with model and token usage, to
    <config>/projects/<project>/<session>/subagents/agent-<id>.jsonl. Every
    factory prompt starts with `Job folder: <path>`, which ties a transcript to
    its job across sessions.
    """
    needle = f"Job folder: {job_dir(job['id'])}/"
    prices = setting(CONFIG, "prices_usd_per_mtok")
    total = 0.0
    for path in transcripts_dir().glob("*/subagents/agent-*.jsonl"):
        found = messages(path)
        _, prompt = next(found, (None, {}))  # the first message is the prompt
        if needle not in prompt_text(prompt):
            continue
        usage_by_message = {}
        for entry, msg in found:
            if entry.get("type") == "assistant" and msg.get("usage"):
                usage_by_message[msg["id"]] = (msg["model"], msg["usage"])
        for model, u in usage_by_message.values():
            tokens = (u.get("input_tokens", 0) + u.get("output_tokens", 0)
                      + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0))
            if tokens == 0:
                continue
            if model not in prices:
                die(f"no price for model {model} in factory/config.json prices_usd_per_mtok")
            p = prices[model]
            split = u.get("cache_creation") or {}
            write_1h = split.get("ephemeral_1h_input_tokens", 0)
            write_5m = u.get("cache_creation_input_tokens", 0) - write_1h
            total += (u.get("input_tokens", 0) * p["input"]
                      + u.get("output_tokens", 0) * p["output"]
                      + write_5m * p["cache_write_5m"]
                      + write_1h * p["cache_write_1h"]
                      + u.get("cache_read_input_tokens", 0) * p["cache_read"]) / 1e6
    return total


def external_costs(job):
    """Dollars per provider from <job folder>/usage.jsonl, which factory/bin/agent
    writes for every run on a non-Claude model. `unpriced` counts runs whose
    model has no price (no `cost` from the API and no entry in prices_usd_per_mtok)."""
    path = job_dir(job["id"]) / "usage.jsonl"
    by, unpriced = {}, 0
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            by[e["provider"]] = by.get(e["provider"], 0.0) + float(e.get("cost_usd") or 0)
            unpriced += 0 if e.get("priced", True) else 1
    return by, unpriced


def sync(job):
    d = job_dir(job["id"])
    intake = d / "intake.md"
    if intake.exists():
        h = header(intake)
        job["intake"] = {
            "decision": h.get("DECISION"),
            "rescoped": h.get("RESCOPED") == "yes",
            "risk": h.get("RISK"),
            "surfaces": [s.strip() for s in h.get("SURFACES", "").split(",")
                         if s.strip() and s.strip() != "none"],
            "size": (h.get("SIZE") or "").lower() or None,
        }
    if job["round"]:
        rd = round_dir(job)
        gate = header(rd / "checks.md").get("GATE") if (rd / "checks.md").exists() else None
        if delivery_store.enabled(REPO) and delivery_of(job):
            proof = read_json(delivery_store.evidence(REPO, "gates", job["id"])) or {}
            gate = proof.get("GATE") if proof.get("round") == job["round"] else None
        job["gate"] = gate
        if job["agents"] and job["stage"] in {"review", "approve", "integrated", "merging", "merged", "needs-human"} and (not delivery_store.enabled(REPO) or not delivery_of(job) or job["stage"] == "review"):
            job["reviews"] = {}
            for r in reviewers(job):
                path = rd / f"review-{r}.md"
                text = path.read_text(errors="replace") if path.exists() else None
                job["reviews"][r] = ("pending" if text is None else
                                     "invalid" if verdicts.problem(f"reviewer-{r}", text) else
                                     verdicts.first_line(text).split(":")[1].strip())
    by = {"claude": cost_usd(job)}
    external, unpriced = external_costs(job)
    for provider, usd in external.items():
        by[provider] = by.get(provider, 0.0) + usd
    job["cost_by_provider"] = {k: round(v, 4) for k, v in by.items() if v or k == "claude"}
    job["cost_unpriced_runs"] = unpriced
    job["cost_usd"] = round(sum(by.values()), 6)
    return job


def refuse_delivery(job, what):
    d = delivery_of(job)
    die(f"{job['id']} belongs to delivery group {d['group']}: it never {what} itself. "
        "Its group ships one pull request for all of its jobs.")


def member_jobs(group):
    """(member, its job) for every member of a group whose job has started."""
    return [(m, load(m["job"])) for m in group["members"]
            if m.get("job") and (job_dir(m["job"]) / "job.json").exists()]
