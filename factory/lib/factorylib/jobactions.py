"""Answering a job that waits on you: accept, reject, reply, retry, fix a conflict, close a group, let one start.

    run_action(board, data, viewer)     through the project's own commands, as if you typed it
    ActionError                         why not, for the person who pressed the button
"""

import os
import re
import subprocess
import sys
from pathlib import Path

from factorylib import groupstatus, groupstore, jobfile, jobhealth, tailnetconf
from factorylib.boardworkers import kick_runner
from factorylib.install import Install


def last_line_of(res):
    """The last thing a factory/bin/job run said -- its reason, not its whole log."""
    text = (res.stderr or res.stdout or "").strip()
    line = text.splitlines()[-1].strip() if text else ""
    return re.sub(r"^job:\s*", "", line)[:400]


class ActionError(Exception):
    pass


def who_pressed(viewer):
    """The person at the board, for the command that does the work. FACTORY_ACTOR_GITHUB_ID is there only
    for someone who signed in with GitHub; without that, their account is what the owner linked."""
    viewer = viewer or {}
    login = viewer.get("login", "")
    return {"FACTORY_ACTOR": login, "FACTORY_ACTOR_GITHUB_ID": str(viewer.get("github_id") or ""),
            "FACTORY_ACTOR_GITHUB": viewer.get("github") or tailnetconf.github_login(tailnetconf.load(), login)}


def run_action(board, data, viewer=None):
    """Accept, reject or reply on a job that waits on you, through the project's
    own factory/bin/job, as if you'd typed it. Accept merges, so it needs
    confirm: true, and it runs in the background (sync, gate, merge take a while)."""
    project = next((p for p in board.projects() if p["name"] == data.get("project")), None)
    if not project:
        raise ActionError("no such project on the board")
    if data.get("action") == "close-group":
        return close_group(board, project, data, viewer)
    if data.get("action") == "approve-start":
        return approve_start(board, project, data, viewer)
    job_id = str(data.get("job", ""))
    if not jobfile.JOB_ID.match(job_id):
        raise ActionError("no such job")
    root = Path(project["path"])
    jdir = root / "factory" / "jobs" / job_id
    try:
        job = jobfile.read(jdir / "job.json")
    except jobfile.Damaged as e:
        raise ActionError(str(e))
    except OSError:
        raise ActionError("no such job")
    action, text = data.get("action"), str(data.get("text") or "").strip()
    stage = job.get("stage")
    if len(text) > 20_000:
        raise ActionError("that note is too long")
    if action == "accept":
        if stage != "needs-human" or not job.get("pr"):
            raise ActionError("only a job that waits on you with a PR can be accepted")
        if data.get("confirm") is not True:
            raise ActionError("confirm the merge first")
        if job.get("merge_wait"):
            raise ActionError("this head is already approved: use Check again once it's fixed, or reply")
        head = str(data.get("head") or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{7,40}", head):
            raise ActionError("reload the board: approving needs the exact head you looked at")
        guarded = (job.get("approval_wanted") or {}).get("guarded") or []
        review = "review_by" in (job.get("approval_wanted") or {})  # approved on GitHub, not by a tick here
        if guarded and not review and data.get("guarded") is not True:
            raise ActionError("this is guarded work: tick the box to approve the guarded step too, or reply instead")
        cmd = ["accept", job_id, "--head", head] + (["--guarded"] if data.get("guarded") is True else [])
    elif action == "fix-conflict":
        # Not a merge and not a second PR: the same job goes back through build,
        # gate, review and approve, with the conflict as its feedback.
        if stage != "needs-human" or not job.get("pr"):
            raise ActionError("only a job that waits on you with a PR can be sent back to fix a conflict")
        head = str(data.get("head") or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{7,40}", head):
            raise ActionError("reload the board: fixing needs the exact head you looked at")
        runner = (root / "factory" / "bin" / "runner").is_file()
        cmd = ["fix-conflict", job_id, "--head", head] + (["--runner"] if runner else [])
    elif action == "recheck":
        if not job.get("merge_wait"):
            raise ActionError("this job has no approved head waiting to merge")
        cmd = ["merge", job_id]
    elif action == "reject":
        if stage not in {"needs-human", "needs-info"}:
            raise ActionError("only a job that waits on you can be rejected")
        cmd, text = ["reject", job_id], text or "Rejected from the factory board."
    elif action == "retry":
        st = jobhealth.status(jdir.parent, job_id, Install(root).read_config())
        if not st or st["state"] not in {"stalled", "queued"}:
            raise ActionError("only a queued or stalled job can be started again")
        r = kick_runner(root, job_id, retry=True)
        if r["result"] == "error":
            raise ActionError(r["message"])
        return {"ok": True, "message": runner_message(r)}
    elif action == "reply":
        if not text:
            raise ActionError("write what to send first")
        if stage == "needs-human":
            runner = (root / "factory" / "bin" / "runner").is_file()
            cmd = ["feedback", job_id] + (["--runner"] if runner else [])
        elif stage == "needs-info":
            cmd = ["answer", job_id] + (["--runner"] if (root / "factory" / "bin" / "runner").is_file() else [])
        else:
            raise ActionError("this job isn't waiting on you")
    else:
        raise ActionError("unknown action")
    env = {**os.environ, **who_pressed(viewer)}
    if action == "accept":
        env["FACTORY_APPROVAL_VIA"] = "board"  # job checks that its parent really is this board
    argv = [sys.executable, str(root / "factory" / "bin" / "job")] + cmd
    if action == "accept":
        # The merge itself takes minutes and runs in the background, so nobody would
        # see it refuse. Ask first, with the same code and the same head, and hand
        # back its own words: a click never reports work that cannot happen.
        check = subprocess.run(argv + ["--check"], cwd=root, env=env, input="",
                               capture_output=True, text=True, timeout=30)
        if check.returncode != 0:
            raise ActionError(last_line_of(check) or "this job can't be accepted as it stands")
    if action in {"accept", "recheck"}:
        (jdir / "runs").mkdir(exist_ok=True)
        log = open(jdir / "runs" / f"{action}.log", "w")
        proc = subprocess.Popen(argv, cwd=root, env=env, stdin=subprocess.PIPE, stdout=log,
                                stderr=subprocess.STDOUT, text=True, start_new_session=True)
        proc.stdin.write(text)
        proc.stdin.close()
        if action == "recheck":
            return {"ok": True, "message": f"Checking PR #{job['pr']} again. The card moves when it's done."}
        return {"ok": True, "started": True,
                "message": f"Approved head {head[:7]} of PR #{job['pr']}. Nothing is merged yet: factory "
                           "syncs it with the base branch, runs the gate, waits for GitHub's checks, then "
                           "merges. The card says so when it is done, or what stopped it."}
    try:
        res = subprocess.run(argv, cwd=root, env=env, input=text, capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        raise ActionError("factory/bin/job took too long; check the job with /factory")
    if res.returncode != 0:
        raise ActionError(last_line_of(res) or "factory/bin/job refused")
    done = {"reject": "Rejected. " + ("The PR is closed and the" if job.get("pr") else "The") + " issue is left open.",
            "feedback": "Sent to the builder. The next round starts when the factory runs (/factory run).",
            "answer": "Answer posted on the issue. Intake runs again when the factory runs (/factory run).",
            "fix-conflict": ("Sent back to fix the conflict. The same job runs build, gate, review and "
                             "approve again on this branch; the merge you already configured picks up "
                             "the head it pushes. Nothing was merged and no second PR was opened.")}
    message = done[cmd[0]]
    if cmd[0] == "fix-conflict" and "--runner" in cmd and board.runner_on:
        r = kick_runner(root, job_id, retry=True)
        message = message + " " + runner_message(r)
    if cmd[0] in {"feedback", "answer"} and "--runner" in cmd:
        sent = "Sent to the builder." if cmd[0] == "feedback" else "Answer posted on the issue."
        if board.runner_on:
            r = kick_runner(root, job_id, retry=True)
            message = f"{sent} {runner_message(r)}"
        else:
            message = (f"{sent} The round is queued; this board was started with --no-runner, "
                       "so it starts with /factory run or `factory/bin/runner kick " + job_id + "`.")
    return {"ok": True, "message": message, "output": res.stdout.strip()[-500:]}


def group_tool(project, viewer, *args):
    """Run the project's own factory/bin/group as the person on the board; what it said."""
    env = {**os.environ, "FACTORY_VIA": "board", "FACTORY_ACTOR": (viewer or {}).get("login", "")}
    for k in ("FACTORY_AGENT", "FACTORY_RUNNER_JOB", "FACTORY_JOB_ROLE"):
        env.pop(k, None)
    root = Path(project["path"])
    res = subprocess.run([sys.executable, str(root / "factory" / "bin" / "group"), *args], cwd=root, env=env,
                         capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    if res.returncode != 0:
        msg = (res.stderr or res.stdout).strip().splitlines()
        raise ActionError(msg[-1].removeprefix("group: ") if msg else "factory/bin/group refused")
    return res.stdout.strip()


def the_group(project, data):
    gid, root = str(data.get("group", "")), Path(project["path"])
    if not groupstore.ID.match(gid):
        raise ActionError("no such group in this project")
    if not (root / "factory" / "bin" / "group").is_file():
        raise ActionError("this project's factory has no task groups; update it first")
    if groupstore.load(root, gid) is None:
        raise ActionError("no such group in this project")
    return gid


def close_group(board, project, data, viewer):
    """Close (archive) a complete group. History stays."""
    gid = the_group(project, data)
    if data.get("confirm") is not True:
        raise ActionError("confirm closing the group first")
    note = str(data.get("text") or "").strip()
    said = group_tool(project, viewer, "close", gid, *(["--note", note[:2000]] if note else []))
    return {"ok": True, "message": "Closed. The group and its history stay on the board under Closed."
            if said == "closed" else "It was already closed."}


def approve_start(board, project, data, viewer):
    """Let one member of a group start. It says nothing about its pull request or a merge."""
    gid, key = the_group(project, data), str(data.get("member", ""))
    member = next((m for m in groupstatus.view(project["path"], gid)["members"] if m["key"] == key), None)
    if member is None:
        raise ActionError("no such job in this group")
    if data.get("confirm") is not True:
        raise ActionError("confirm that it may start first")
    if not member["approved"] and member["status"] != "approval-to-start":
        raise ActionError(f"it isn't waiting for approval to start: {member['label']}")
    said = group_tool(project, viewer, "approve", gid, key)
    now = next(m for m in groupstatus.view(project["path"], gid)["members"] if m["key"] == key)
    if not now["approved"]:
        raise ActionError("the approval wasn't saved; look at the group again")
    return {"ok": True, "message": f"{'Approved to start' if said == 'approved' else 'It was already approved to start'}. "
            f"{now['label']}. Its pull request still needs its own review."}


def runner_message(r):
    m = r.get("message") or ""
    return {"started": "A worker is on the round now.",
            "running": "A worker is already on it.",
            "waiting": m[:1].upper() + m[1:] + ".",
            "off": m[:1].upper() + m[1:] + ".",
            "idle": "Nothing is queued for it."}.get(r.get("result"), f"The worker couldn't start: {m}")
