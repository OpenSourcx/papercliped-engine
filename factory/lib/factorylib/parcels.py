"""What travels with a step to a worker that doesn't share this computer's disk, and back.

    pack(job, role)                       {"files", "config", "base", "commits"}: all the step reads, and no credential
    take(job, role, commit, message)      checks what came back, then puts it where the agent would have; or Rejected
    count(job, role, message)             what the step cost, on the job's record

Everything is plain text (commits are a git bundle in base64). Only the role's own file comes back, and from a
builder new commits on top of the one it was offered. The Runner pushes them; the other machine never does.
"""

import base64
import binascii
import math
import tempfile
from pathlib import Path

from factorylib import skillcatalog
from factorylib.agentanswer import output_name, output_problem
from factorylib.buildfinish import finish_build
from factorylib.gitrepo import worktree_git
from factorylib.install import HERE
from factorylib.jobstore import target_of
from factorylib.provider import Failed
from factorylib.schema import setting
from factorylib.spending import log_usage
from factorylib.stops import why_text

READS = ("*.md", "job.json", "usage.jsonl", "adapt.jsonl", "round-*/*.md", "round-*/checks.log", "skills/kept.json",
         "skills/*/*/*.md")
# Named one by one: github, memory and backups say where credentials are, and a new setting stays home until listed.
SETTINGS = ("base_branch", "roles", "routing", "surface_reviewers", "skills", "skill_choice", "permissions", "adaptive", "providers",
            "prices_usd_per_mtok", "output", "protected_paths")
PROVIDER = ("type", "bin", "timeout_s", "permissions", "sandbox_read", "sandbox_write", "approval_policy", "base_url", "free",
            "api_key_env", "max_tokens")
FILE_MAX, COMMITS_MAX = 1_000_000, 100_000_000
SPEND = {"provider": str, "model": str, "model_used": str, "input": int, "output": int, "cached": int,
         "cost_usd": (int, float), "priced": bool, "seconds": int, "ok": bool, "kind": str, "handoff_to": str}


class Rejected(Exception):
    pass


def git(folder, *args):
    res = worktree_git(folder, *args)
    if res.returncode != 0:
        raise Rejected(f"git {args[0]}: {(res.stderr or res.stdout).strip()[-300:]}")
    return res.stdout.strip()


def pack(job, role):
    folder, base = HERE.job_dir(job["id"]), target_of(job)
    skillcatalog.allowed(job, role)  # the job takes its copy here, so every machine uses the same
    files = {str(f.relative_to(folder)): f.read_text(errors="replace") for kind in READS for f in sorted(folder.glob(kind))}
    whole = HERE.read_config()
    config = {k: v for k, v in whole.items() if k in SETTINGS}
    # A provider's variables, headers and arguments can hold a key.
    config.update(providers={name: {k: v for k, v in conf.items() if k in PROVIDER} for name, conf in
                             setting(whole, "providers").items() if isinstance(conf, dict)})
    built = Path(job["worktree"]).exists()
    with tempfile.TemporaryDirectory(prefix="sf-parcel-") as tmp:
        bundle = Path(tmp) / "commits"
        git(job["worktree"] if built else HERE.repo, "bundle", "create", "-q", str(bundle),
            f"refs/remotes/origin/{base}", *([f"refs/heads/{job['branch']}"] if built else []))
        return {"files": files, "config": config, "base": base, "commits": base64.b64encode(bundle.read_bytes()).decode()}


def take(job, role, commit, message):
    name, files, commits = output_name(role, job.get("round") or 0), message.get("files"), message.get("commits")
    if not isinstance(files, dict) or set(files) != {name} or not isinstance(files[name], str):
        raise Rejected(f"a {role} sends {name} and nothing else")
    text = files[name]
    why = "it is too long" if len(text) > FILE_MAX else output_problem(role, text)
    if why:
        raise Rejected(f"{name}: {why}")
    if commits is not None and role != "builder":
        raise Rejected(f"a {role} changes no code")
    if commits is not None:
        add_commits(job, commit, commits)
    if role == "builder" and text.startswith("STATUS: READY"):
        try:
            finish_build(job, text)
        except Failed as e:
            raise Rejected(str(e)) from None
    dest = HERE.job_dir(job["id"]) / name  # last: with this file there, the step is done
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text)


def add_commits(job, commit, commits):
    ref, tree = f"refs/heads/{job['branch']}", job["worktree"]
    if not isinstance(commits, str) or len(commits) > COMMITS_MAX:
        raise Rejected("the commits aren't text, or are too large")
    with tempfile.TemporaryDirectory(prefix="sf-parcel-") as tmp:
        bundle = Path(tmp) / "commits"
        try:
            bundle.write_bytes(base64.b64decode(commits, validate=True))
        except (binascii.Error, ValueError):
            raise Rejected("the commits can't be read") from None
        heads = [line.split(" ", 1) for line in git(tree, "bundle", "list-heads", str(bundle)).splitlines()]
        if [h[1:] for h in heads] != [[ref]]:
            raise Rejected(f"the commits aren't for {job['branch']} alone")
        git(tree, "-c", "fetch.fsckObjects=true", "fetch", "-q", "--no-tags", str(bundle), ref)
    new = heads[0][0]
    if git(tree, "rev-parse", "HEAD") != commit:
        raise Rejected(f"the branch is no longer at {commit[:9]}")
    if git(tree, "merge-base", commit, new) != commit:
        raise Rejected(f"the commits don't start from {commit[:9]}")
    git(tree, "merge", "-q", "--ff-only", new)


def count(job, role, message):
    evidence = message.get("evidence")
    rows = evidence.get("usage") if isinstance(evidence, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        said = {k: row[k] for k, kind in SPEND.items() if isinstance(row.get(k), kind)}
        cost = said.get("cost_usd")
        if cost is None or not math.isfinite(cost) or cost < 0:
            said.update(cost_usd=0, priced=False)
        if "kind" in said:  # the board shows this: Factory's words, never the other machine's
            said["error"] = why_text(said["kind"])
        log_usage(job, {"role": role, "round": job.get("round") or 0, **said})
