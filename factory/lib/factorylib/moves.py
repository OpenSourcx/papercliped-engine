"""Carrying out a move. transitions.decide says where a job goes; this collects the facts it needs,
does the actions it names and saves the job. A stopped move can be run again: it does nothing twice.

    advance(job, ask=None, by=None)
    begin_move, finish_move, already_moved, say     what makes a move safe to repeat
"""

import hashlib
import json
import time
from pathlib import Path

from factorylib import delivery_store, groupstatus, groupstore, held, reviewed, transitions, verdicts
from factorylib.agentfiles import after_heading, first_line, header, section, set_aside
from factorylib.approvals import (
    approval_problem, guarded_reasons, load_approval, load_member_approval, retire_approval, valid_member_approval,
)
from factorylib.clock import now
from factorylib.files import read_json, write
from factorylib.github import (
    MARKER, app_call, comment, fetch_issue, gh, gh_json, isolation_problems, isolation_text, label, mark_ready,
    pr_info, pr_state,
)
from factorylib.jobcontext import settle, write_issue_md
from factorylib.jobstore import (
    INTEGRATED, TERMINAL, WAITING, all_jobs, job_dir, load, reviewers, round_dir, save, slots_taken, target_of,
)
from factorylib.project import (
    APP_MODE, AS_APP, BASE, BY_REVIEW, CONCURRENCY, CONFIG, LABELS, PUBLISH_MIRROR, REPO,
)
from factorylib.schema import setting
from factorylib.shell import die, names, run
from factorylib.transitions import Refused, delivery_of, require
from factorylib.worktrees import (
    add_worktree, changed_since_review, check_target_agrees, git, guard_member_worktree, head_of, member_start,
    target_problem, uncommitted,
)


def resolve(arg):
    if arg.isdigit():
        matches = [j for j in all_jobs() if j["issue"] == int(arg)]
        matches = matches or [j for j in held.jobs(REPO).values() if j["issue"] == int(arg)]  # load says why not
        if not matches:
            die(f"no job for issue #{arg}")
        arg = matches[0]["id"]
    return finish_move(load(arg))


_moves = {}


def move_path(job):
    if APP_MODE and delivery_of(job):
        return delivery_store.evidence(REPO, "delivery-moves", job["id"])
    return job_dir(job["id"]) / "move.json"


def begin_move(job, stage):
    """Name this move on disk. True if an earlier run started the same one."""
    mid = f"{job['id']}.{job.get('stage_at') or job.get('started')}.{job['round']}.{job['stage']}-{stage}"
    if (_moves.get(job["id"]) or {}).get("id") == mid:
        return _moves[job["id"]]["again"]
    path = move_path(job)
    try:
        again = json.loads(path.read_text()).get("id") == mid
    except (OSError, ValueError, AttributeError):
        again = False
    _moves[job["id"]] = {"id": mid, "again": again}
    write_move(job, asked=stage, now=stage, settled=False)
    return again


def write_move(job, **facts):
    path = move_path(job)
    text = json.dumps({"id": _moves[job["id"]]["id"], **facts}) + "\n"
    if path.exists() and path.read_text() == text:
        return
    write(path, text, private=APP_MODE and bool(delivery_of(job)))
    if APP_MODE and delivery_of(job):
        try:
            write(job_dir(job["id"]) / "move.json", text)
        except OSError:
            pass


def last_move(job):
    """The job's last move if it was saved, else {}."""
    try:
        move = json.loads(move_path(job).read_text())
    except (OSError, ValueError):
        return {}
    return move if isinstance(move, dict) and move.get("now") == job["stage"] else {}


def finish_move(job):
    """Do what a crash right after a move was saved left out: the checklist, memory, backup."""
    move = last_move(job)
    if move and move.get("settled") is False:
        _moves[job["id"]] = {"id": move["id"], "again": True}
        settle(job, job["stage"])
        write_move(job, asked=move["asked"], now=job["stage"], settled=True)
    return job


def already_moved(job, stage):
    """Whether the job's last move was this one, and it was saved."""
    return last_move(job).get("asked") == stage


def say(job, kind, number, body, signed=True):
    """A move's comment, posted once however often the move is run. Your own words
    (not signed) are their own comment: other words are never taken for a repeat."""
    move = _moves[job["id"]]
    key = move["id"] if signed else f"{move['id']}\n{body}"
    mark = f"<!-- factory-move {hashlib.sha256(key.encode()).hexdigest()[:16]} -->"
    if move["again"]:
        there = gh_json(kind, "view", str(number), "--json", "comments").get("comments") or []
        if any(mark in (c.get("body") or "") for c in there):
            return
    body = f"{body}\n\n{mark}"
    comment(kind, number, body, signed)


def escalate(job, why):
    """Write decision.md for an escalation the approver didn't make."""
    write(job_dir(job["id"]) / "decision.md", f"ESCALATE\n\n## Why\n{why}\n")


def start_review(job):
    """Pin what is about to be reviewed. A review already in the folder was for something
    else (the gate ran again since), so it is kept under another name and not counted."""
    rd = round_dir(job)
    for path in sorted(rd.glob("review-*.md")):
        set_aside(path)
    job["reviews"] = {r: "pending" for r in reviewers(job)}
    job.pop("delivery_approval_sha256", None)
    job["reviewed"] = {"round": job["round"], "head": head_of(job), "files": uncommitted(job), "at": now()}
    job["syncs"] = []


def advance(job, ask=None, by=None):
    """Move the job where transitions.decide says, or refuse. The caller saves what it returns."""
    if ask:
        transitions.allowed(job, ask, by)
    facts = facts_for(job, ask, by)
    step = transitions.decide(job, ask, facts, by)
    again = begin_move(job, step.asked)
    for name, value in step.changes.items():
        if name == "accepted" and value is None:
            job.pop("accepted", None)
        else:
            job[name] = value
    for name, *args in step.actions:
        ACTIONS[name](job, *args, **({"again": again} if name == "clean_up" else {}))
    write_move(job, asked=step.asked, now=step.stage, settled=False)
    if APP_MODE and delivery_of(job) and job["stage"] == "approve" and step.stage == "needs-human":
        job["delivery_decision_sha256"] = hashlib.sha256(
            (job_dir(job["id"]) / "decision.md").read_text(errors="replace").encode()).hexdigest()
    job["stage"], job["stage_at"] = step.stage, facts.get("integrated_at", time.time())
    job["ended"] = now() if step.stage in TERMINAL | WAITING | INTEGRATED else None
    save(job)
    settle(job, step.stage)
    write_move(job, asked=step.asked, now=step.stage, settled=True)
    return job


def facts_for(job, ask, by):
    """What transitions.decide needs to know about this job (it lists the facts). A fact that a
    refusal before it makes pointless isn't looked up, so nothing runs for a move that can't happen."""
    d, old = job_dir(job["id"]), job["stage"]
    if by == "budget":
        return {"escalated": (d / "decision.md").exists()}
    if by == "human-integrate":
        approval = load_member_approval(job)
        decision = verdicts.first_line(approval["decision"]) if delivery_store.enabled(REPO) and approval else first_line(d / "decision.md")
        return {"decision": decision,
                "human_integration": valid_member_approval(job, approval),
                "integrated_at": (approval or {}).get("integrated_at")}
    if ask == "merged":
        # A delivery member has no PR of its own: reconcile_groups says group-merge only after
        # checking that its group's one PR merged at the head Factory published.
        return {"merged": by != "group-merge" and bool(job["pr"]) and pr_state(job) == "MERGED"}
    if ask == "rejected" and old in WAITING:
        return {"rejected": (d / "rejection.md").exists()}
    return FACTS[old](job, ask, d) if old in FACTS else {}


def intake_facts(job, ask, d):
    return {"decision": header(d / "intake.md").get("DECISION") if (d / "intake.md").exists() else None}


def build_facts(job, ask, d):
    path = d / "build.md"
    out = {"build_old": path.exists() and path.stat().st_mtime < float(job.get("stage_at") or 0) - 0.05,
           "build": first_line(path)}
    if out["build_old"] or out["build"] not in {"STATUS: READY", "STATUS: BLOCKED"}:
        return out
    if out["build"] == "STATUS: BLOCKED":
        return {**out, "blocked": section(path, "Blocked")}
    out["dirty"] = bool(git(job, "status", "--porcelain").stdout.strip())
    if not out["dirty"] and ask != "needs-human":
        member = delivery_of(job)
        start = member.get("start") or member["base"] if member else f"origin/{target_of(job)}"
        out["start"] = start[:7] if member else start
        out["commits"] = int(git(job, "rev-list", "--count", f"{start}..HEAD").stdout)
    return out


def gate_facts(job, ask, d):
    checks = round_dir(job) / "checks.md"
    if not checks.exists():
        return {"checked": None, "gate": None}
    h = header(checks)
    if APP_MODE and delivery_of(job):
        h = read_json(delivery_store.evidence(REPO, "gates", job["id"])) or {}
        if h.get("round") != job["round"] or h.get("stage_at") != job.get("stage_at"):
            h = {}
    return {"checked": h.get("COMMIT", ""), "gate": h.get("GATE"), "head": head_of(job)}


def review_facts(job, ask, d):
    rd = round_dir(job)
    out = {"recorded": bool(reviewed.record(job)), "unusable": None, "moved": None,
           "missing": [r for r in reviewers(job) if not (rd / f"review-{r}.md").exists()]}
    if out["missing"]:
        return out
    bad = [r for r, v in job["reviews"].items() if v not in {"PASS", "CHANGES"}]
    if bad:
        why = verdicts.problem(f"reviewer-{bad[0]}", (rd / f"review-{bad[0]}.md").read_text(errors="replace"))
        out["unusable"] = f"round-{job['round']}/review-{bad[0]}.md can't be used: {why}"
    elif out["recorded"] and "CHANGES" not in job["reviews"].values():
        out["moved"] = changed_since_review(job)
    return out


def approve_facts(job, ask, d):
    if APP_MODE and delivery_of(job) and ask == "integrated":
        txn = read_json(delivery_store.evidence(REPO, "transactions", job["id"])) or {}
        decision = txn.get("decision", "")
        return {"recorded": bool(reviewed.record(job)), "decision": verdicts.first_line(decision),
                "approval_problem": verdicts.problem("approver", decision), "approved": False}
    return {"recorded": bool(reviewed.record(job)), "decision": first_line(d / "decision.md"),
            "approval_problem": approval_problem(job), "approved": bool(load_approval(job))}


def needs_human_facts(job, ask, d):
    if ask == "merging":
        # A head the approver approved for the checked auto-merge can be checked again
        # (same head, no new push) without anyone's Accept; anything else needs accept.md.
        return {"accepted": (d / "accept.md").exists(),
                "recheck": (load_approval(job) or {}).get("kind") == "auto"}
    feedback = sorted(d.glob("feedback-*.md"))
    rounds = setting(CONFIG, "max_rounds")
    rounds = groupstatus.round_limit(REPO, job["issue"], rounds)
    return {"replied": bool(feedback) and feedback[-1].stat().st_mtime > (d / "decision.md").stat().st_mtime,
            "rounds": rounds}


FACTS = {
    "intake": intake_facts, "build": build_facts, "gate": gate_facts, "review": review_facts, "approve": approve_facts,
    "needs-human": needs_human_facts, "spec": lambda job, ask, d: {"spec": (d / "spec.md").exists()},
    "needs-info": lambda job, ask, d: {"running": slots_taken(job["id"]), "slots": CONCURRENCY},
}


def move_label(job, how, *names):
    label("issue", job["issue"], **{how: ",".join(LABELS[n] for n in names)})


def set_aside_results(job):
    set_aside(round_dir(job) / "checks.md")
    set_aside(job_dir(job["id"]) / "decision.md")


def announce_accept(job):
    note = after_heading(job_dir(job["id"]) / "accept.md")
    say(job, "issue", job["issue"], f"### Factory: accepted, merging PR #{job['pr']}\n\n{note}")


def announce_rejection(job):
    say(job, "issue", job["issue"], f"### Factory: rejected\n\n{after_heading(job_dir(job['id']) / 'rejection.md')}")


def close_pr(job):
    if AS_APP:
        app_call("close_pr", pr=job["pr"])  # and its branch
    else:
        gh("pr", "close", str(job["pr"]))
        run(["git", "push", "origin", "--delete", job["branch"]], check=False)


def announce_intake(job):
    path = job_dir(job["id"]) / "intake.md"
    title = f"### Factory intake: {header(path).get('DECISION')}"
    if header(path).get("DECISION") == "ACCEPT":
        i = job["intake"]
        title += f" (risk {i['risk']}, surfaces: {', '.join(i['surfaces']) or 'none'})"
    body = "\n".join(path.read_text().split("\n\n", 1)[1:]).strip()
    say(job, "issue", job["issue"], f"{title}\n\n{body}")


def adopt_target(job):
    """Older jobs still in intake have not branched yet. Adopt their group's
    target once now; any job with existing work keeps its original base."""
    if job.get("target_branch") or job.get("pr") or Path(job["worktree"]).exists():
        return
    try:
        target, source = groupstatus.target_branch(REPO, issue=job["issue"], default=BASE)
        if source.startswith("group:"):
            groups_now, problems = groupstatus.unread(REPO)
            require(not problems, "the task group could not be read")
            group, member = groupstore.find_member(groups_now, issue=job["issue"])
            require(group and group["state"] == "open" and member.get("job") == job["id"],
                    "the open group does not bind this existing job")
            require(not groupstore.needs_approval(group, member) or member.get("approval"),
                    "the grouped job is missing its start approval")
        require(not target_problem(target, source), f"cannot start against {target!r}")
    except Exception as exc:
        raise Refused(f"cannot bind the target branch for {job['id']}: {exc}") from exc
    job.update(target_branch=target, target_source=source)


def start_member(job):
    """A delivery member builds from its group's tip (or the pinned base) and is guarded
    against pushing. No fetch, and no fallback to a moving upstream branch."""
    member = delivery_of(job)
    start = member_start(member)
    if APP_MODE:
        pin = delivery_store.evidence(REPO, "member-starts", job["id"])
        context = {"group": member["group"], "base": member["base"], "target": target_of(job)}
        if pin.exists():
            prior = read_json(pin) or {}
            require(all(prior.get(k) == v for k, v in context.items()), "Member start context differs")
            start = prior["start"]
        else:
            write(pin, json.dumps({**context, "start": start}), private=True)
        wt = Path(job["worktree"])
        require(wt == REPO / ".worktrees" / job["id"], "Unexpected member checkout path")
        wt.parent.mkdir(exist_ok=True)
        if not wt.exists():
            staging = wt.with_name(wt.name + ".starting")
            delivery_store.worker_remove(REPO, staging)
            delivery_store.worker_mkdir(REPO, staging)
            delivery_store.export_copy(REPO, start, staging, initialize_copy=True)
            result = delivery_store.worker_git(REPO, staging, "checkout", "-b", job["branch"], start)
            require(result.returncode == 0, "Cannot create member branch")
            require(delivery_store.worker_git(REPO, staging, "update-ref",
                    "refs/remotes/origin/" + target_of(job), member["base"]).returncode == 0,
                    "Cannot record member base")
            identity = setting(CONFIG, "github.app.commit_identity")
            for key in ("name", "email"):
                if identity[key]:
                    require(delivery_store.worker_git(REPO, staging, "config", "user." + key, identity[key]).returncode == 0,
                            "Cannot configure member identity")
            require(delivery_store.worker_git(REPO, staging, "config", "remote.origin.pushurl",
                    "/refused: group member cannot publish").returncode == 0, "Cannot disable member publishing")
            delivery_store.worker_rename(REPO, staging, wt)
        result = delivery_store.worker_git(REPO, wt, "rev-parse", "HEAD")
        branch = delivery_store.worker_git(REPO, wt, "symbolic-ref", "--short", "HEAD")
        require(result.returncode == 0 and result.stdout.strip() == start
                and branch.returncode == 0 and branch.stdout.strip() == job["branch"]
                and not delivery_store.worker_git(REPO, wt, "status", "--porcelain").stdout.strip(),
                "Existing member copy differs")
    else:
        add_worktree(job, start)
        guard_member_worktree(job)
    member["start"] = start


def start_branch(job):
    target, source = target_of(job), job.get("target_source") or "project"
    problem = target_problem(target, source)
    require(not problem, f"{problem} ({source}); nothing is started against "
            "a branch that doesn't exist, and the factory never falls back to the project default")
    run(["git", "fetch", "origin", target])
    add_worktree(job, f"origin/{target}")


def keep_old_intake(job):
    d = job_dir(job["id"])
    if (d / "intake.md").exists():  # gone when an earlier run of this move renamed it
        k = len(list(d.glob("intake-*.md"))) + 1
        (d / "intake.md").rename(d / f"intake-{k}.md")


def publish(job):
    """Push the branch and find or open its one pull request."""
    target = target_of(job)
    publish_branch(job)
    branch = job["branch"]
    remote_ref = f"refs/remotes/origin/{branch}"
    # Single-branch clones otherwise fetch the job branch only into FETCH_HEAD.
    fetched = git(job, "fetch", "--no-tags", "origin", f"+refs/heads/{branch}:{remote_ref}", check=False)
    require(fetched.returncode == 0, f"{branch} isn't pushed: could not fetch its branch from origin")
    head = git(job, "rev-parse", "HEAD").stdout.strip()
    res = git(job, "rev-parse", "--verify", remote_ref, check=False)
    remote = res.stdout.strip() if res.returncode == 0 else ""
    require(head and head == remote, f"{branch} isn't pushed: local {head[:7]}, origin {remote[:7] or 'missing'}")
    if job["pr"]:
        check_target_agrees(job)
    elif APP_MODE:
        open_app_pr(job)
    else:
        prs = gh_json("pr", "list", "--head", job["branch"], "--state", "open", "--json", "number,url,baseRefName")
        require(len(prs) == 1, f"expected one open PR from {job['branch']}, found {len(prs)}")
        require(prs[0].get("baseRefName") in (None, target),
                f"PR #{prs[0]['number']} targets {prs[0].get('baseRefName')!r}, but this job builds "
                f"against {target!r} ({job.get('target_source') or 'project'}); retarget it before "
                "the gate runs")
        job["pr"], job["pr_url"] = prs[0]["number"], prs[0]["url"]


def hand_over(job):
    """Tell the person what is needed, and note which head an Accept would approve."""
    body = f"### Factory: needs a human\n\n{after_heading(job_dir(job['id']) / 'decision.md')}"
    if job["pr"]:
        pr = pr_info(job)
        if pr["isDraft"]:
            body += mark_ready(job)
        if not job.get("merge_wait") and pr.get("headRefOid"):  # what Accept would approve: this exact head
            reasons = guarded_reasons(job, pr["headRefOid"])
            unread = reviewed.problem(job, pr["headRefOid"], accepted=False)
            job["approval_wanted"] = {"head": pr["headRefOid"], "guarded": reasons, "unreviewed": unread}
            if BY_REVIEW and reasons:
                job["approval_wanted"]["review_by"] = setting(CONFIG, "github.approvers")
            if unread:
                body += f"\n\nNot reviewed: {unread}. Accept would merge it without a review."
            if reasons:
                body += ("\n\nThis is guarded work, so " + ("it merges only once an approver approves head "
                         f"{pr['headRefOid'][:7]} in a GitHub review of this PR: " if BY_REVIEW else
                         "Accept needs its guarded step approved too: ") + "; ".join(reasons) + ".")
        say(job, "pr", job["pr"], body)
    else:
        say(job, "issue", job["issue"], body)
    label("issue", job["issue"], add=LABELS["needs_human"])


def clean_up(job, again):
    there = Path(job["worktree"]).exists()
    if there:
        if APP_MODE and delivery_of(job):
            delivery_store.worker_remove(REPO, Path(job["worktree"]))
        else:
            run(["git", "worktree", "remove", "--force", job["worktree"]])
    if there or again:
        run(["git", "branch", "-D", job["branch"]], check=False)


ACTIONS = {
    "label": move_label, "set_aside_results": set_aside_results, "announce_accept": announce_accept,
    "announce_rejection": announce_rejection, "announce_intake": announce_intake, "close_pr": close_pr,
    "adopt_target": adopt_target, "start_member": start_member, "start_branch": start_branch,
    "keep_old_intake": keep_old_intake, "read_issue": lambda job: write_issue_md(job), "publish": publish,
    "open_round": lambda job: round_dir(job).mkdir(exist_ok=True), "start_review": start_review,
    "escalate": escalate, "retire_approval": lambda job, why: retire_approval(job, why),
    "hand_over": hand_over, "clean_up": clean_up,
}


def open_app_pr(job):
    """Open the job's draft PR as the Factory GitHub App (or find the one it opened)."""
    require(not delivery_of(job), f"{job['id']} is in a delivery group and never opens its own PR")
    require(not isolation_problems(), isolation_text())
    d = job_dir(job["id"])
    summary = section(d / "build.md", "Summary") or ""
    title = (fetch_issue(job["issue"]).get("title") or job["branch"]) if job.get("issue") else job["branch"]
    res = app_call("open_pr", base=target_of(job), head=job["branch"], title=title,
                   body=f"Closes #{job['issue']}\n\n{summary}".strip() + f"\n\n{MARKER}")
    require(res.get("factory_owned"),
            f"PR #{res.get('number')} from {job['branch']} was opened by @{res.get('author')}, not the Factory "
            "GitHub App, so Factory won't adopt it for automated merging. Close it and run the gate step again.")
    job["pr"], job["pr_url"] = res["number"], res["url"]


def publish_branch(job):
    """With a publish mirror, put the job's exact commit there and have the App push it. The
    builder then needs no GitHub login. Without one, the builder pushes, as before."""
    if not PUBLISH_MIRROR:
        return
    require(not isolation_problems(), isolation_text())
    head = head_of(job)
    git(job, "push", "-q", PUBLISH_MIRROR, f"+{head}:refs/heads/{job['branch']}")
    app_call("push", branch=job["branch"], head=head)
