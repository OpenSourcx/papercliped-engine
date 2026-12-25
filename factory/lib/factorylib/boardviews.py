"""What the page reads about jobs and groups. Each returns (HTTP status, body) and changes nothing.

    progress_view, conflict_preview, graph_data, group_data
"""

import json
import re
import subprocess
import sys
from pathlib import Path

from factorylib import groupstatus, groupstore, jobfile, transitions
from factorylib.jobactions import last_line_of
from factorylib.progress import record_of


def progress_view(board, project, job_id):
    """(code, body) for /api/progress: the checklist as the coordinator itself kept it.

    The copy in the job folder is a mirror: on a one-user install anything that can
    write the repository can write that file, the `authority` label in it included.
    The coordinator's own record lives outside the repository, and this serves that.
    With no record the answer is 404 and the page falls back to the mirror, marked,
    so it says the states were not being recorded rather than vouch for a file it
    cannot check. Read-only: it only reads one JSON file."""
    spec = next((p for p in board.projects() if p["name"] == project), None)
    if not spec or not jobfile.JOB_ID.fullmatch(job_id or ""):
        return 404, {"error": "no such job on the board"}
    try:
        data = json.loads(record_of(spec["path"], job_id).read_text())
    except (OSError, ValueError):
        return 404, {"error": "no coordinator record for this job"}
    if not isinstance(data, dict) or not data:
        return 404, {"error": "no coordinator record for this job"}
    return 200, data


def conflict_preview(board, project, job_id, head):
    """(code, body) for /api/conflict: would a repair run, and what would it touch?

    Read-only, and the same code the button runs: factory/bin/job works the merge
    out in memory and answers with the target and the conflicting files, or with the
    one reason there is nothing to repair -- GitHub still deciding, a policy hold, a
    failing check, or no conflict at all."""
    spec = next((p for p in board.projects() if p["name"] == project), None)
    if not spec or not jobfile.JOB_ID.fullmatch(job_id or ""):
        return 404, {"error": "no such job on the board"}
    if head and not re.fullmatch(r"[0-9a-f]{7,40}", head.lower()):
        return 400, {"error": "that is not a head"}
    root = Path(spec["path"])
    argv = [sys.executable, str(root / "factory" / "bin" / "job"), "fix-conflict", job_id]
    argv += (["--head", head.lower()] if head else []) + ["--check"]
    try:
        res = subprocess.run(argv, cwd=root, input="", capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return 200, {"conflict": False, "why": "the factory couldn't check this job's branch"}
    if res.returncode != 0:
        return 200, {"conflict": False, "why": last_line_of(res) or "nothing to repair"}
    try:
        out = json.loads((res.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return 200, {"conflict": False, "why": "the factory couldn't read its own answer"}
    return 200, {"conflict": True, **out}


def graph_data(board, only=None):
    """(code, body) for /api/graph: projects, and for each the task groups,
    standalone jobs and running jobs, all read from engine state."""
    projects = board.projects()
    if only and not any(p["name"] == only for p in projects):
        return 404, {"error": "no such project on the board"}
    out = []
    for p in projects:
        if only and p["name"] != only:
            continue
        has = (Path(p["path"]) / "factory" / "bin" / "group").is_file()
        entry = {"name": p["name"], "groups_supported": has}
        try:
            entry.update(groupstatus.graph(p["path"]))
        except Exception as e:  # noqa: BLE001 - one bad project never hides the rest
            entry.update(groups=[], standalone=[], running=[], problems=[], error=f"couldn't read it: {e}")
        out.append(entry)
    return 200, {"projects": out, "project": only, "available": True}


def group_data(board, project_name, gid, viewer=None, acts=False):
    """(code, body) for /api/group: one group's own view. A group is looked up
    only inside the named project, so another project's group is never found. `may_approve`
    is whether this viewer may let a member start; the action checks it again."""
    project = next((p for p in board.projects() if p["name"] == project_name), None)
    if not project:
        return 404, {"error": "no such project on the board"}
    if not gid or not groupstore.ID.match(str(gid)):
        return 404, {"error": "no such group in this project"}
    try:
        v = groupstatus.view(project["path"], gid)
    except transitions.Refused:
        v = None
    if v is None:
        return 404, {"error": "no such group in this project"}
    login = (viewer or {}).get("login")
    approvers = groupstore.rules(project["path"])["approvers"]
    return 200, {"project": project["name"], "group": v, "approvers": approvers,
                 "may_approve": bool(acts and groupstore.listed(f"tailnet:{login}" if login else "local", approvers))}
