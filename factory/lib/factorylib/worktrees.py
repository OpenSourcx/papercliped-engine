"""A job's worktree and branch: making them, reading them, and what changed since the review.

    git(job, *args)             git in the worktree (pinned and without hooks in App mode)
    add_worktree(job, start), member_start(d), guard_member_worktree(job)
    reading_copy(job)           a `with` block: a checkout to read, for a job that has no worktree yet
    head_of(job), uncommitted(job), changed_since_review(job), unmergeable(job)
    target_problem(target)      why a target branch can't be used
"""

from contextlib import contextmanager
from pathlib import Path

from factorylib import group_delivery, reviewed
from factorylib.github import pr_base
from factorylib.gitrepo import worktree_git
from factorylib.jobstore import save, target_of
from factorylib.project import APP_MODE, CONFIG, REPO
from factorylib.schema import setting
from factorylib.shell import names, run
from factorylib.transitions import Refused, require


def branch_state(ref):
    """present, absent, or unknown when origin can't be asked (no remote, no network).
    A target we can't verify is only accepted when it is the project's own default: a
    task group's target branch is never assumed to exist."""
    res = run(["git", "ls-remote", "--heads", "origin", ref], check=False)
    if res.returncode != 0:
        return "unknown"
    return "present" if res.stdout.strip() else "absent"


def target_problem(target, source):
    """Why this target can't be used, or None."""
    if target == setting(CONFIG, "release_branch"):
        return f"{target!r} is the release branch, which only a person's separate release updates"
    state = branch_state(target)
    if state == "absent":
        return f"{target!r} isn't a branch on origin"
    if state == "unknown" and str(source).startswith(("group:", "type:")):
        return (f"origin couldn't be asked whether {target!r} exists, and a task group's or job type's target "
                "branch is never assumed")
    return None


def check_target_agrees(job):
    """Every component must name the same target. Disagreement fails closed with the
    two values, rather than carrying on against whatever the other one says."""
    target = target_of(job)
    base = pr_base(job)
    require(base is None or base == target,
            f"{job['id']}: PR #{job.get('pr')} targets {base!r}, but the job was created against "
            f"{target!r} ({job.get('target_source') or 'project'}). Retarget the pull request to "
            f"{target}, or start a new job; the factory won't merge into another branch.")
    problem = target_problem(target, job.get("target_source") or "project")
    require(not problem,
            f"{job['id']}: {problem} ({job.get('target_source') or 'project'}). Restore the branch "
            "or start a new job for one that exists; the factory never falls back to the project "
            "default.")
    return target


def add_worktree(job, start):
    """The job's worktree on its new branch at `start`. One an earlier run made is used if
    nothing was committed or changed in it; anything else there is refused, never replaced."""
    wt, branch = Path(job["worktree"]), job["branch"]
    wt.parent.mkdir(parents=True, exist_ok=True)
    tip = run(["git", "rev-parse", "--verify", "-q", f"refs/heads/{branch}^{{commit}}"], check=False).stdout.strip()
    if tip:
        require(run(["git", "merge-base", "--is-ancestor", tip, start], check=False).returncode == 0,
                f"the branch {branch} already exists with commits of its own; it isn't this job's fresh start. "
                "Rename or remove it yourself, then run this again")
    if wt.exists():
        there = run(["git", "worktree", "list", "--porcelain"]).stdout.split("\n\n")
        mine = any(f"worktree {wt.resolve()}" in t.splitlines() and f"branch refs/heads/{branch}" in t.splitlines()
                   for t in there)
        require(mine and not git(job, "status", "--porcelain").stdout.strip(),
                f"{wt} already exists and isn't this job's fresh worktree; Factory won't replace it. "
                "Move it away yourself, then run this again")
    else:
        run(["git", "worktree", "add", *([str(wt), branch] if tip else ["-b", branch, str(wt), start])])
    if tip:  # made by an earlier run: the start may have moved on since
        git(job, "merge", "--ff-only", start)
    who = setting(CONFIG, "github.app.commit_identity")
    if APP_MODE and who["name"] and who["email"]:  # this worktree alone; the checkout keeps its own
        run(["git", "config", "extensions.worktreeConfig", "true"])
        for key in ("name", "email"):
            run(["git", "config", "--worktree", f"user.{key}", str(who[key])], cwd=wt)


@contextmanager
def reading_copy(job):
    """A checkout of the job's target for a step that comes before its worktree (intake). An agent
    that writes there changes nothing of anyone's; it is gone afterwards."""
    wt = Path(job["worktree"])
    copy = wt.with_name(f"{wt.name}.reading")
    copy.parent.mkdir(parents=True, exist_ok=True)
    target = f"origin/{target_of(job)}"
    drop = lambda: run(["git", "worktree", "remove", "--force", str(copy)], check=False)
    drop()  # one that a stopped run left
    known = run(["git", "rev-parse", "--verify", "-q", target], check=False).returncode == 0
    run(["git", "worktree", "add", "--detach", str(copy), target if known else "HEAD"])
    try:
        yield copy
    finally:
        drop()


def git(job, *args, check=True):
    res = worktree_git(job["worktree"], *args)
    if check and res.returncode != 0:
        raise Refused(f"`git {' '.join(args)}` failed: {(res.stderr or res.stdout).strip()}")
    return res


def head_of(job):
    return git(job, "rev-parse", "HEAD").stdout.strip()


def uncommitted(job):
    """{path: fingerprint} of the worktree's uncommitted and untracked files."""
    return reviewed.files(job["worktree"], git(job, "status", "--porcelain=v1", "-z", "--no-renames",
                                               "--untracked-files=all").stdout)


def changed_since_review(job):
    """What is different in the worktree since its review started, in words, or None."""
    r = reviewed.record(job)
    head, said = head_of(job), []
    if head != r["head"]:
        diff = git(job, "diff", "--name-only", "--no-renames", r["head"], head, check=False).stdout.split("\n")
        said.append(f"the branch moved from {r['head'][:7]} to {head[:7]} (it changes "
                    f"{names([p for p in diff if p]) or 'no files'})")
    files = reviewed.differences(r["files"], uncommitted(job))
    if files:
        said.append(f"uncommitted changes in {names(files)}")
    return "; ".join(said) or None


def unmergeable(job, remote=None, accepted=True):
    """Why this job may not merge as it stands, or None: what is on the branch here and on
    the pull request must each be the reviewed commit (or one a person accepted), plus at
    most Factory's own syncs with the target, and nothing may be uncommitted."""
    if Path(job["worktree"]).exists():
        why = reviewed.problem(job, head_of(job), accepted)
        if why:
            return f"The branch in Factory's worktree changed: {why}"
        dirty = uncommitted(job)
        if dirty:
            return f"The worktree has uncommitted changes in {names(sorted(dirty))}"
    if remote:
        why = reviewed.problem(job, remote, accepted)
        if why:
            return f"PR #{job['pr']} changed on GitHub: {why}"
    return None


def record_sync(job, start, head):
    job["syncs"] = [*(job.get("syncs") or []), {"from": start, "head": head}]
    save(job)


def member_start(d):
    """Where a delivery member's worktree starts: its group's branch once members have been
    integrated onto it, else the base commit pinned when the group was created. Never a
    moving upstream branch."""
    return group_delivery.tip(REPO, d["group"]) or d["base"]


def guard_member_worktree(job):
    """Make `git push` fail in a delivery member's worktree, so a member can't publish even
    if an agent tries. Two layers, both local to this one worktree: its pushurl points
    nowhere (this stops `--no-verify` too), and a pre-push hook refuses an explicit URL.
    The main checkout and every other worktree push as before."""
    wt = job["worktree"]
    run(["git", "config", "extensions.worktreeConfig", "true"])
    git_dir = Path(run(["git", "rev-parse", "--absolute-git-dir"], cwd=wt).stdout.strip())
    hooks = git_dir / "factory-hooks"
    hooks.mkdir(exist_ok=True)
    hook = hooks / "pre-push"
    hook.write_text("#!/bin/sh\necho 'refused: this job is in a delivery group, so it never pushes; "
                    "only the Factory GitHub App publishes its group' >&2\nexit 1\n")
    hook.chmod(0o755)
    run(["git", "config", "--worktree", "core.hooksPath", str(hooks)], cwd=wt)
    run(["git", "config", "--worktree", "remote.origin.pushurl",
         "/refused: this job is in a delivery group and never pushes"], cwd=wt)


def conflict_files(job, target):
    """(conflicts, files): would merging `target` into this branch conflict, and where?

    `git merge-tree` works the merge out in memory. Nothing is written, no worktree
    is touched and no branch moves, so asking this can never disturb a worker's own
    edits or a concurrent push."""
    run(["git", "fetch", "origin", target], cwd=job["worktree"], check=False)
    res = run(["git", "merge-tree", "--write-tree", "--name-only", "HEAD", f"origin/{target}"],
              cwd=job["worktree"], check=False)
    if res.returncode == 0:
        return False, []
    lines = res.stdout.splitlines()
    files = []
    for line in lines[1:]:                      # line 0 is the merged tree's oid
        if not line.strip():
            break
        files.append(line.strip())
    return True, files
