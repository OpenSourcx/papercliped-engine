"""The deterministic gate: does the job's branch pass the repo's checks?

Usage:
  gate <job-id>            write round-N/checks.md; exit 0 on PASS, 1 on FAIL
  gate <job-id> --merge [--head SHA]
                           same, as round-N/merge-checks.md (job merge runs it). --head names
                           the commit that will merge when the tree here is a trial merge of it
  gate --hook              builder SubagentStop hook: run the checks once, exit 2 on failure

The checks run with FACTORY_TARGET_BRANCH and FACTORY_BASE_REF (origin/<target>)
in the environment: the job's own target branch, which is its task group's when the
group names one. A check that compares against the base should read those instead
of hardcoding origin/main.

A job with a type (jobtypes.py) also gets its type's checks, once checks.sh has passed.
A required one that fails fails the gate; an optional one is only reported.

The gate runs the main checkout's factory/checks.sh inside the job's worktree,
so a branch can't change the checks it is judged by. It also fails when the
branch modifies or deletes a file matching config.json `protected_paths`
(fnmatch patterns, where `*` also matches `/`). Adding new files is fine.

With config.json `merge_queue.enabled`, it also previews the merge before a job
is sent for review: it reads the target the pull request is actually configured
with (not config.json `base_branch`), tries the branch's head against that base
without touching any working tree, and fails with the conflicting files listed.
A FAIL goes back to the builder the way any other gate failure does, in the same
job, with the round's history intact.

With github.auth "app", checks.sh runs as the agents' account (github.app.worker_user,
through worker_exec), because the worktree's tests and package scripts are the
agents' code; git on the worktree runs with its folders pinned and hooks off.
"""

import fnmatch
import json
import os
import subprocess
import sys
import time
from functools import partial
from pathlib import Path

from factorylib import cli, delivery_store, isolate, jobfile, jobtypes, mergepreview, target as targets
from factorylib.gitrepo import worktree_git
from factorylib.files import write
from factorylib.install import HERE
from factorylib.schema import setting
from factorylib.transitions import Refused

CONFIG = HERE.config
CHECKS = HERE.factory / "checks.sh"
TAIL = 80
APP_MODE = setting(CONFIG, "github.auth") == "app"


die = partial(cli.fail, "gate", code=2)


def git(worktree, *args):
    res = worktree_git(worktree, *args)
    if res.returncode != 0:
        die(f"`git {' '.join(args)}` failed: {res.stderr.strip()}")
    return res.stdout


def load_job(job_id):
    if APP_MODE and setting(CONFIG, "github.app.delivery_store"):
        path = delivery_store.job_path(HERE.repo, job_id)
        if path.exists():
            return jobfile.read(path)
    return jobfile.load(HERE.jobs, job_id, die)


def base_ref(job):
    return targets.base(job, setting(CONFIG, "base_branch"))


def protected_changes(worktree, target, ref=None):
    """Existing files under protected_paths that the branch modified or deleted."""
    diff = git(worktree, "diff", "--name-status", f"{ref or 'origin/' + target}...HEAD")
    hits = []
    for line in diff.splitlines():
        status, *paths = line.split("\t")
        if status.startswith("A"):
            continue
        old = paths[0]  # for renames and copies, the original path
        if any(fnmatch.fnmatch(old, pattern) for pattern in setting(CONFIG, "protected_paths")):
            hits.append(f"{status[0]} {old}")
    return hits


def merge_preview(job):
    """(ok, markdown). ok is False on a real conflict with the configured target, or when
    the pull request's target isn't the branch the job was created against:
    a git that can't preview a merge, or a job with no target yet, never fails the gate."""
    if not setting(CONFIG, "merge_queue.enabled") or (APP_MODE and job.get("delivery")):
        return True, None
    try:
        result = mergepreview.preview(job)
        ok = result["preview"]["state"] != "conflict" and not result.get("mismatch")
        return ok, mergepreview.preview_markdown(result)
    except Exception as e:  # noqa: BLE001 - report it, don't fail the branch for it
        return True, f"Merge preview didn't run: {e}"


def run_checks(worktree, target=None, ref=None, command=None):
    """The repo's own checks, or one command of a job type, with the job's target branch in the environment so a check
    that diffs against the base (a release policy, a changelog rule) uses this job's
    target instead of hardcoding origin/main."""
    start = time.monotonic()
    env = dict(os.environ)
    target_env = {}
    if target:
        target_env = {"FACTORY_TARGET_BRANCH": target, "FACTORY_BASE_REF": ref or f"origin/{target}"}
        env.update(target_env)
    cmd = ["bash", "-c", command] if command else ["bash", str(CHECKS)]
    if APP_MODE:
        wrapper = isolate.worker_exec(CONFIG)
        if not wrapper:
            die("github.auth is \"app\" but github.app.worker_user isn't set, so the checks would run the "
                "agents' code as the coordinator; see docs/GITHUB-APP.md")
        if Path(worktree).parent == HERE.repo / ".factory-group-checks":
            target_env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="safe.directory",
                              GIT_CONFIG_VALUE_0=str(worktree))
        # The wrapper (sudo by default) resets the environment, so the job's target travels as
        # arguments to env(1) and the checks still see FACTORY_TARGET_BRANCH and FACTORY_BASE_REF.
        cmd = wrapper + ["env", *[f"{k}={v}" for k, v in target_env.items()]] + cmd
    res = subprocess.run(cmd, cwd=worktree, capture_output=True, text=True, env=env)
    return res.returncode, res.stdout + res.stderr, int(time.monotonic() - start)


def run_type_checks(kinds, worktree, target, ref):
    """What these job types check besides checks.sh, the same way: (failed, log, a line for each).
    `failed` names the required ones that didn't pass."""
    failed, log, lines = [], "", []
    for kind in kinds:
        for name, command, required in kind.checks:
            code, said, seconds = run_checks(worktree, target, ref, command)
            how = "passed" if code == 0 else f"failed with exit {code}"
            lines.append(f"{kind.name} check {name} ({'required' if required else 'optional'}) {how} in {seconds}s")
            log += f"\n== {lines[-1]}\n{said}"
            failed += [name] if code and required else []
    return failed, log, lines


def gate(job_id, merge, head=None):
    job = load_job(job_id)
    try:
        kind = jobtypes.resolve(CONFIG, job.get("type"))
    except Refused as e:
        die(f"{job_id}: {e}")
    worktree = job["worktree"]
    if job["round"] < 1:
        die(f"{job_id} hasn't started a build round")
    round_dir = HERE.job_dir(job_id) / f"round-{job['round']}"
    tested = git(worktree, "rev-parse", "HEAD").strip()
    commit = head or tested
    target = targets.branch(job, setting(CONFIG, "base_branch"))
    protected = protected_changes(worktree, target, base_ref(job))
    code, log, seconds = run_checks(worktree, target, base_ref(job))
    failed, more, lines = run_type_checks([kind] if code == 0 else [], worktree, target, base_ref(job))
    log += more
    mergeable, preview_md = merge_preview(job)
    verdict = "PASS" if code == 0 and not failed and not protected and mergeable else "FAIL"
    name = "merge-checks" if merge else "checks"
    (round_dir / f"{name}.log").write_text(log)
    tail = "\n".join(log.rstrip().splitlines()[-TAIL:])
    summary = [
        f"checks.sh {'passed' if code == 0 else f'failed with exit {code}'} in {seconds}s",
        *(lines or ([f"The checks of job type {kind.name} didn't run"] if kind.checks else [])),
        f"Protected paths: {'changed: ' + ', '.join(protected) if protected else 'none changed'}",
        f"Commit {commit[:7]}" + (f", synced with the latest {target} before merging" if merge else ""),
        *([f"Tested as {tested[:7]}, a trial merge with {target} that is never pushed"] if tested != commit else []),
        f"Target branch: {target} ({job.get('target_source') or 'project'})",
    ]
    if preview_md is not None:
        summary.append("Merge preview: " + ("clean" if mergeable else "CONFLICT with the configured target"))
    (round_dir / f"{name}.md").write_text(
        f"GATE: {verdict}\nCOMMIT: {commit}\n\n"
        "## Summary\n" + "\n".join(f"- {s}" for s in summary) + "\n\n"
        "## Protected paths\n"
        + ("\n".join(f"- {p}" for p in protected) if protected else "None changed.")
        + (f"\n\n## Merge preview\n{preview_md}\n" if preview_md is not None else "")
        + f"\n\n## checks.sh\nExit {code} in {seconds}s. Last {TAIL} lines of {name}.log:\n\n```\n{tail}\n```\n"
    )
    if APP_MODE and job.get("delivery") and not merge:
        if tested != commit or git(worktree, "rev-parse", "HEAD").strip() != commit:
            verdict = "FAIL"
        write(delivery_store.evidence(HERE.repo, "gates", job_id),
              json.dumps({"round": job["round"], "stage_at": job.get("stage_at"), "COMMIT": commit, "GATE": verdict}), private=True)
    print(f"GATE: {verdict} ({job_id} round {job['round']}, checks.sh exit {code} in {seconds}s"
          + (f", failed: {', '.join(failed)}" if failed else "")
          + (f", protected paths changed: {', '.join(protected)}" if protected else "")
          + ("" if mergeable else ", conflicts with the configured target") + ")")
    sys.exit(0 if verdict == "PASS" else 1)


def hook():
    event = json.load(sys.stdin)
    if event.get("stop_hook_active"):
        sys.exit(0)  # one nudge per stop; the gate decides
    with open(Path(event["agent_transcript_path"]).expanduser()) as f:
        content = json.loads(f.readline())["message"]["content"]
    prompt = content if isinstance(content, str) else " ".join(b.get("text", "") for b in content)
    job_id = prompt.split("Job: ", 1)[1].split(".", 1)[0]
    job = jobfile.load(HERE.jobs, job_id, die)
    code, log, _ = run_checks(job["worktree"], targets.branch(job, setting(CONFIG, "base_branch")), base_ref(job))
    if code != 0:
        tail = "\n".join(log.rstrip().splitlines()[-40:])
        print(f"factory/checks.sh fails in your worktree (exit {code}). The gate will reject this "
              f"build. Fix it, or write STATUS: BLOCKED in build.md if you can't.\n\n{tail}",
              file=sys.stderr)
        sys.exit(2)


def main(argv):
    if argv == ["--hook"]:
        hook()
    elif len(argv) == 1 and not argv[0].startswith("-"):
        gate(argv[0], merge=False)
    elif len(argv) == 2 and argv[1] == "--merge":
        gate(argv[0], merge=True)
    elif len(argv) == 4 and argv[1:3] == ["--merge", "--head"]:
        gate(argv[0], merge=True, head=argv[3])
    else:
        die(__doc__.strip())
