"""What GitHub's checks say about a job's pull request, for the card and the job's page.

    github_job_checks(board, project, job)      asked at most once at a time for each job, and kept a little
"""

import json
import re
import subprocess
import threading
import time
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from factorylib import jobfile
from factorylib.jobactions import ActionError

_github_ci_cache = {}
_github_ci_lock = threading.Lock()
_github_ci_inflight = set()
_github_ci_slots = threading.BoundedSemaphore(3)
_GH_ACTIVE = {"QUEUED", "IN_PROGRESS", "PENDING", "REQUESTED", "WAITING", "EXPECTED"}
_GH_SHA = re.compile(r"[a-fA-F0-9]{40}")
_GH_REPO = re.compile(r"/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/[1-9][0-9]*")
_GH_WORKFLOW_LIMIT = 6


def github_link(value):
    parts = urlsplit(value or "")
    return value if parts.scheme == "https" and parts.netloc == "github.com" else None


def github_api(root, path, deadline):
    return json.loads(subprocess.run(["gh", "api", "--method", "GET", path], cwd=root,
                                    capture_output=True, text=True, check=True,
                                    timeout=max(0.1, min(7, deadline - time.monotonic()))).stdout)


def github_actions(root, pr_url, head, previous):
    pr_repo = _GH_REPO.fullmatch(urlsplit(pr_url or "").path)
    if not github_link(pr_url) or not pr_repo or not _GH_SHA.fullmatch(head or ""):
        return [], False, "GitHub Actions details are unavailable for this PR.", False
    repo = pr_repo[1]
    deadline = time.monotonic() + 10
    workflows, partial, retry = [], False, False
    try:
        raw = github_api(root, f"repos/{repo}/actions/runs?head_sha={head}&per_page=20", deadline)
        runs = [r for r in raw.get("workflow_runs", []) if r.get("head_sha") == head]
    except (OSError, subprocess.SubprocessError, ValueError):
        return [], False, "GitHub Actions details unavailable. Existing checks are shown below.", True
    active = any(str(r.get("status", "")).upper() in _GH_ACTIVE for r in runs)
    # Prioritize active workflows when a head has many independent triggers.
    runs.sort(key=lambda r: str(r.get("status", "")).upper() not in _GH_ACTIVE)
    same_head = previous.get("head") == head
    old = {(r["id"], r["attempt"]): r for r in previous.get("workflows", [])} if same_head else {}
    partial = len(runs) > _GH_WORKFLOW_LIMIT or raw.get("total_count", 0) > 20
    for r in runs[:_GH_WORKFLOW_LIMIT]:
        run_id, attempt = r.get("id"), r.get("run_attempt")
        if not (type(run_id) is int and run_id > 0 and type(attempt) is int and attempt > 0):
            partial = True
            continue
        prior = old.get((run_id, attempt), {})
        item = {"id": run_id, "name": str(r.get("name") or "Workflow")[:150], "attempt": attempt,
                "status": str(r.get("status") or "").upper(),
                "conclusion": str(r.get("conclusion") or "").upper(),
                "url": github_link(r.get("html_url")), "jobs": []}
        workflows.append(item)
        if (item["status"] == "COMPLETED" and item["status"] == prior.get("status")
                and item["conclusion"] == prior.get("conclusion") and prior.get("loaded")):
            item.update(jobs=prior["jobs"], loaded=True)
            partial |= prior.get("truncated", False)
            item["truncated"] = prior.get("truncated", False)
            continue
        if time.monotonic() >= deadline:
            partial = retry = True
            continue
        try:
            payload = github_api(root, f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=40", deadline)
        except (OSError, subprocess.SubprocessError, ValueError):
            partial = retry = True
            continue
        item["loaded"] = True
        item["truncated"] = payload.get("total_count", 0) > 40
        for j in payload.get("jobs", [])[:40]:
            if j.get("head_sha") != head or j.get("run_id") != run_id:
                continue
            item["jobs"].append({
                "name": str(j.get("name") or "Job")[:150], "url": github_link(j.get("html_url")),
                "status": str(j.get("status") or "").upper(), "conclusion": str(j.get("conclusion") or "").upper(),
                "started": j.get("started_at"), "completed": j.get("completed_at"),
                "steps": [{"name": str(x.get("name") or "Step")[:150],
                           "status": str(x.get("status") or "").upper(),
                           "conclusion": str(x.get("conclusion") or "").upper(),
                           "started": x.get("started_at"), "completed": x.get("completed_at")}
                          for x in j.get("steps", [])[:60]],
            })
            item["truncated"] |= len(j.get("steps", [])) > 60
        partial |= item["truncated"]
    note = "Some workflow details are unavailable; open GitHub for the full list." if partial else None
    return workflows, active, note, retry


def github_job_checks(board, project, job_id):
    if not jobfile.JOB_ID.fullmatch(job_id):
        raise ActionError("Job not found")
    spec = next((p for p in board.projects() if p["name"] == project), None)
    if not spec:
        raise ActionError("Project not found")
    root = Path(spec["path"]).resolve()
    jobs = (root / "factory" / "jobs").resolve()
    job_path = (jobs / job_id / "job.json").resolve()
    if job_path != jobs / job_id / "job.json":
        raise ActionError("Job not found")
    try:
        pr = jobfile.read(job_path).get("pr")
    except jobfile.Damaged as e:
        raise ActionError(str(e))
    except OSError:
        raise ActionError("Job not found")
    if not isinstance(pr, int) or isinstance(pr, bool) or pr < 1:
        return {"checks": [], "head": None}
    key = (str(root), pr)
    with _github_ci_lock:
        entry = _github_ci_cache.get(key)
        if entry and time.monotonic() - entry[0] < 18:
            return entry[1]
        previous = entry[1] if entry else {}
        if key in _github_ci_inflight or not _github_ci_slots.acquire(blocking=False):
            return {"checks": [], "head": None, "error": "GitHub checks are being refreshed."}
        _github_ci_inflight.add(key)
    try:
        try:
            result = subprocess.run(["gh", "pr", "view", str(pr), "--json",
                                     "headRefOid,statusCheckRollup,url,state,isDraft,"
                                     "mergeable,mergeStateStatus,baseRefName"], cwd=root,
                                    capture_output=True, text=True, timeout=7, check=True)
            raw = json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            data = {"checks": [], "head": None, "error": "GitHub checks unavailable. Check the project's GitHub connection."}
        else:
            checks = []
            for c in (raw.get("statusCheckRollup") or [])[:80]:
                status = c.get("status") or c.get("state") or ""
                conclusion = c.get("conclusion") or (status if c.get("context") else "")
                checks.append({"name": str(c.get("name") or c.get("context") or "Check")[:150],
                               "status": status, "conclusion": conclusion,
                               "url": github_link(c.get("detailsUrl") or c.get("targetUrl")),
                               "started": c.get("startedAt"), "completed": c.get("completedAt")})
            head, pr_url = raw.get("headRefOid"), github_link(raw.get("url"))
            workflows, active, actions_note, retry = github_actions(root, pr_url, head, previous)
            active |= any(str(c["status"]).upper() in _GH_ACTIVE for c in checks)
            data = {"head": head, "pr": pr_url, "pr_state": raw.get("state"), "checks": checks,
                    "workflows": workflows, "active": active, "actions_note": actions_note,
                    "actions_retry": retry,
                    # What the card's Accept needs to tell the truth: the exact head a
                    # person is looking at, and whether GitHub already knows it can't merge.
                    "mergeable": (raw.get("mergeable") or "").upper() or None,
                    "merge_state": (raw.get("mergeStateStatus") or "").upper() or None,
                    "base": raw.get("baseRefName") or None, "draft": bool(raw.get("isDraft"))}
        with _github_ci_lock:
            if len(_github_ci_cache) >= 128 and key not in _github_ci_cache:
                _github_ci_cache.pop(next(iter(_github_ci_cache)))
            _github_ci_cache[key] = (time.monotonic(), data)
        return data
    finally:
        with _github_ci_lock:
            _github_ci_inflight.discard(key)
            _github_ci_slots.release()
