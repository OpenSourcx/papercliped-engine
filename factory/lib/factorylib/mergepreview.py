"""Would this job's branch merge into its target as both are now? Answered without touching a worktree.

    preview(job), preview_markdown(preview)     what the gate asks before a job goes to review
    pr_target(job)                              the target its pull request really has, and both commits
    merge_preview(base, head)                   the conflicts between two commits
    gh_api(path)                                one read through gh
"""

import fnmatch
import json
import os
import re
import subprocess

from factorylib import jobfile
from factorylib.gitrepo import git
from factorylib.install import HERE
from factorylib.queuestore import REPO, die, settings
from factorylib.schema import setting



def gh_api(path, cwd=None, token=None):
    """A read through gh. Returns (ok, payload_or_message)."""
    env = {**os.environ, **({"GH_TOKEN": token, "GITHUB_TOKEN": token} if token else {})}
    res = subprocess.run(["gh", "api", "--method", "GET", path], cwd=str(cwd or REPO),
                         capture_output=True, text=True, env=env)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout).strip().splitlines()[-1][:200] if (res.stderr or res.stdout).strip() \
            else f"gh exited {res.returncode}"
    try:
        return True, json.loads(res.stdout)
    except ValueError:
        return False, "gh returned something that isn't JSON"


def origin_nwo(cwd=None):
    """owner/name from `origin`. Read from the config rather than with `remote get-url`,
    which applies url.<...>.insteadOf rewriting and would hide the GitHub address."""
    for args in (("config", "--get", "remote.origin.url"), ("remote", "get-url", "origin")):
        res = git(cwd or REPO, *args)
        m = re.search(r"github\.com[:/](.+?)(?:\.git)?/?$", res.stdout.strip()) if res.returncode == 0 else None
        if m:
            return m.group(1)
    return None


def load_job(job_id):
    return jobfile.load(HERE.jobs, job_id, die)


def round_dir(job):
    return HERE.job_dir(job["id"]) / f"round-{job['round']}"


def pr_target(job, cwd=None):
    """The target this pull request is *actually* configured with, read from GitHub,
    plus the exact commits on both sides. config.json's base_branch is only a fallback
    for a job that has no pull request yet.

    {"target", "source": pr|config, "base_sha", "head_sha", "pr", "detail"}
    """
    nwo = origin_nwo(cwd)
    out = {"repo": nwo, "target": None, "source": None, "base_sha": None, "head_sha": None,
           "pr": job.get("pr"), "detail": ""}
    if not nwo:
        out["detail"] = "this checkout has no GitHub `origin`"
        return out
    number = job.get("pr")
    if not number:
        ok, prs = gh_api(f"repos/{nwo}/pulls?state=open&head={nwo.split('/')[0]}:{job['branch']}", cwd)
        if ok and prs:
            number = prs[0].get("number")
    if number:
        ok, pr = gh_api(f"repos/{nwo}/pulls/{number}", cwd)
        if ok:
            out.update(pr=number, target=(pr.get("base") or {}).get("ref"),
                       head_sha=(pr.get("head") or {}).get("sha"), source="pr",
                       detail=f"PR #{number} targets {(pr.get('base') or {}).get('ref')}")
        else:
            out["detail"] = f"could not read PR #{number}: {pr}"
    recorded = job.get("target_branch")
    if not out["target"]:
        # No pull request yet: the branch the job was created against, which is its task
        # group's own target when the group names one. config.json's base_branch is only
        # for a job from before targets were recorded.
        out.update(target=recorded or setting(HERE.read_config(), "base_branch"),
                   source="job" if recorded else "config",
                   detail=(out["detail"] + "; " if out["detail"] else "")
                          + (f"using the target recorded for the job, {recorded!r}" if recorded
                             else f"falling back to config.json base_branch "
                                  f"{setting(HERE.read_config(), 'base_branch')!r}"))
    elif recorded and out["target"] != recorded:
        # Two components name different branches: say so and let the caller stop. Nothing
        # here quietly merges into whichever one GitHub happens to report.
        out["mismatch"] = (f"PR #{out['pr']} targets {out['target']!r}, but the job was created "
                           f"against {recorded!r} ({job.get('target_source') or 'project'})")
        out["detail"] += f"; {out['mismatch']}"
    if out["target"]:
        git(cwd or REPO, "fetch", "origin", out["target"])
        res = git(cwd or REPO, "rev-parse", f"origin/{out['target']}")
        out["base_sha"] = res.stdout.strip() if res.returncode == 0 else None
    if not out["head_sha"]:
        git(cwd or REPO, "fetch", "origin", job["branch"])
        res = git(cwd or REPO, "rev-parse", f"origin/{job['branch']}")
        if res.returncode != 0:
            res = git(job.get("worktree") or cwd or REPO, "rev-parse", "HEAD")
        out["head_sha"] = res.stdout.strip() if res.returncode == 0 else None
    return out


def merge_preview(base_sha, head_sha, cwd=None):
    """Does head merge into base? Answered without touching any working tree, with
    `git merge-tree --write-tree`.

    {"state": clean|conflict|unsupported|unknown, "files": [...], "detail"}
    """
    if not (base_sha and head_sha):
        return {"state": "unknown", "files": [], "detail": "no base or head commit to compare"}
    res = git(cwd or REPO, "merge-tree", "--write-tree", "--name-only", base_sha, head_sha)
    err = (res.stderr or "").strip()
    if res.returncode > 1 or "unknown option" in err or "usage: git merge-tree" in err.lower():
        return {"state": "unsupported", "files": [],
                "detail": f"git here can't preview a merge ({err.splitlines()[0][:120] if err else 'merge-tree failed'}); "
                          "the merge-time check still catches a conflict"}
    if res.returncode == 0:
        return {"state": "clean", "files": [],
                "detail": f"{head_sha[:7]} merges into {base_sha[:7]} cleanly"}
    lines = [l for l in res.stdout.splitlines() if l.strip()]
    files = []
    for line in lines[1:]:                      # the first line is the written tree
        if line.startswith(("Auto-merging", "CONFLICT", "warning:", "hint:")):
            break
        files.append(line)
    return {"state": "conflict", "files": files,
            "detail": f"{head_sha[:7]} conflicts with {base_sha[:7]} in "
                      f"{len(files)} file(s): {', '.join(files[:8])}"}


def changed_files(base_sha, head_sha, cwd=None):
    if not (base_sha and head_sha):
        return []
    res = git(cwd or REPO, "diff", "--name-only", f"{base_sha}...{head_sha}")
    return [l for l in res.stdout.splitlines() if l.strip()] if res.returncode == 0 else []


def shared_touched(files, conf=None):
    """The shared files this branch changes: a changelog, a lockfile, anything else
    config.json `merge_queue.shared_paths` names."""
    patterns = settings(conf)["shared_paths"]
    return sorted({f for f in files if any(fnmatch.fnmatch(f, p) for p in patterns)})


def preview(job_id, cwd=None, conf=None):
    """What the gate asks before a job is sent for review."""
    job = load_job(job_id) if isinstance(job_id, str) else job_id
    where = cwd or job.get("worktree") or REPO
    t = pr_target(job, cwd=where)
    pv = merge_preview(t["base_sha"], t["head_sha"], cwd=where)
    files = changed_files(t["base_sha"], t["head_sha"], cwd=where)
    return {"job": job["id"], **t, "preview": pv, "changed": len(files),
            "recorded": job.get("target_branch"), "target_source": job.get("target_source"),
            "shared_paths": shared_touched(files, conf)}


def preview_markdown(result):
    """The section the gate puts in checks.md, and the builder reads next round."""
    pv = result["preview"]
    lines = [f"Target: `{result['target']}` ({result['detail']})",
             f"Recorded for the job: `{result.get('recorded') or '(none)'}` "
             f"({result.get('target_source') or 'project'})",
             f"Candidate: `{(result['head_sha'] or '')[:7]}` against base "
             f"`{(result['base_sha'] or '')[:7]}`",
             f"Merge preview: {pv['state']} — {pv['detail']}"]
    if result.get("mismatch"):
        lines.append("")
        lines.append(f"**Target mismatch.** {result['mismatch']}. Retarget the pull request to "
                     f"`{result.get('recorded')}`, or start a new job for `{result['target']}`.")
    if pv["state"] == "conflict":
        lines.append("")
        lines.append("Conflicting files:")
        lines += [f"- `{f}`" for f in pv["files"]]
        lines.append("")
        lines.append(f"Merge `origin/{result['target']}` into this branch, resolve these files and "
                     "push again. The round's history stays as it is.")
    if result["shared_paths"]:
        lines.append("")
        lines.append("Shared files this branch changes (merges touching these are sequenced): "
                     + ", ".join(f"`{f}`" for f in result["shared_paths"]))
    return "\n".join(lines)
