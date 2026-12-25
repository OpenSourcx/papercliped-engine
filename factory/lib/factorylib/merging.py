"""Merging an approved job at exactly the reviewed commit, by gh, by the App or through the queue.

    cmd_merge(job)          sync with the target, gate, merge; or hold it for a person
    reconcile(job), cmd_reconcile(args)     notice what was merged on GitHub
    cmd_hold(job, why)      an approved job waits for a person's Accept
    queue_on()              whether merges go through the merge queue
"""

import subprocess
import sys

from factorylib import group_delivery, groupstore, groupstatus, jobqueue, mergequeue
from factorylib.agentfiles import first_line, header, section
from factorylib.approvals import (
    NO_FALLBACK, approval_problem, blocked, guard_problem, guarded_reasons, load_approval, not_accepted, retire_approval,
    save_approval,
)
from factorylib.clock import now
from factorylib.github import (
    app_call, gh, gh_json, github_checks, isolation_problems, isolation_text, pr_info, pr_state,
)
from factorylib.jobstore import (
    TERMINAL, all_jobs, job_dir, member_jobs, refuse_delivery, round_dir, save, sync, target_of,
)
from factorylib.moves import advance, escalate, resolve
from factorylib.project import APP_MODE, BIN, CONFIG, JOBS, MERGING, NO_MERGING, REPO
from factorylib.schema import setting
from factorylib.shell import die, run
from factorylib.transitions import Refused, delivery_of, require
from factorylib.worktrees import check_target_agrees, git, head_of, record_sync, unmergeable


def merge_wait(job, state, head, text, checks=None, human=False):
    """Record where the approved head stands. human: back to needs-human for you
    (the head stays approved: Check again once it's fixed). Otherwise it waits in
    merging, holding no slot, and the board checks it again."""
    job["merge_wait"] = {"state": state, "head": head, "text": text, "checks": checks or [],
                         "human": human, "at": now()}
    if human:
        escalate(job, f"{text}\n\nThe approved head {str(head or '')[:7]} stays approved: Check again once "
                      "it's fixed, reply with feedback, or reject it.")
        save(advance(sync(job), "needs-human"))
        print(f"{job['id']}: needs-human: {text.splitlines()[0]}")
    else:
        save(job)
        print(f"{job['id']}: {state}: {text.splitlines()[0]}")


def refuse_approval(job, text):
    """The approval no longer covers what would merge: end it, back to you."""
    retire_approval(job, text.splitlines()[0])
    job["merge_wait"] = None
    escalate(job, f"{text}\n\nApprove the PR's current head again (Accept), reply with feedback, or reject it.")
    save(advance(sync(job), "needs-human"))
    print(f"{job['id']}: needs-human: {text.splitlines()[0]}")


def adopt_sync(job, approval, head):
    """Is `head` the up-to-date merge GitHub made when Factory asked the App to bring
    an approved head up to date? Only then is it approved too: two parents, the
    first an approved head, the second already on the base branch, and exactly the
    tree a clean merge of the two gives."""
    req = approval.get("sync_requested") or {}
    try:
        target = target_of(job)
        git(job, "fetch", "origin", target, job["branch"])
        parents = git(job, "rev-list", "--parents", "-n", "1", head).stdout.split()[1:]
        if len(parents) != 2 or parents[0] != req.get("from"):
            return False
        if parents[0] not in {approval["head"], *approval.get("syncs", [])}:
            return False
        if git(job, "merge-base", "--is-ancestor", parents[1], f"origin/{target}", check=False).returncode != 0:
            return False
        tree = git(job, "merge-tree", "--write-tree", parents[0], parents[1], check=False)
        if tree.returncode != 0 or tree.stdout.split()[0] != git(job, "rev-parse", f"{head}^{{tree}}").stdout.strip():
            return False
    except (Refused, IndexError):
        return False
    record_sync(job, parents[0], head)
    approval.setdefault("syncs", []).append(head)
    approval["sync_requested"] = None
    save_approval(job, approval)
    return True


def gate_merge(job, approval, head):
    """The gate on `head` merged with the latest base branch, in the job's worktree,
    never pushed. (ok, why). A pass is remembered per head and base commit."""
    try:
        target = target_of(job)
        git(job, "fetch", "origin", target, job["branch"])
        base = git(job, "rev-parse", f"origin/{target}").stdout.strip()
        key = f"{head}:{base}"
        if key in approval.get("gated", []):
            return True, ""
        require(not git(job, "status", "--porcelain").stdout.strip(), "the job's worktree has uncommitted changes")
        git(job, "reset", "--hard", head)
        merged = git(job, "merge", "--no-edit", f"origin/{target}", check=False)
        if merged.returncode != 0:
            git(job, "merge", "--abort", check=False)
            git(job, "reset", "--hard", head, check=False)
            return False, f"Head {head[:7]} conflicts with {target}:\n\n```\n{merged.stdout.strip()}\n```"
        gate = subprocess.run([str(BIN / "gate"), job["id"], "--merge", "--head", head],
                              capture_output=True, text=True)
        git(job, "reset", "--hard", head, check=False)
    except Refused as e:
        return False, f"Factory couldn't run the gate on head {head[:7]}: {e}"
    if gate.returncode != 0:
        return False, (f"The gate failed on head {head[:7]} merged with the latest {target}. "
                       f"See round-{job['round']}/merge-checks.md.\n\n{gate.stdout.strip()}")
    approval.setdefault("gated", []).append(key)
    save_approval(job, approval)
    return True, ""


def finish_merged(job, via, commit=None, by=None):
    job["merged"] = {"via": via, "commit": commit, "by": by, "at": now()}
    job["merge_wait"] = None
    jobqueue.drop_queue(JOBS, job["id"], why=f"PR #{job['pr']} was merged ({via})")
    save(advance(sync(job), "merged"))


def approve_app(job):
    """The approver approved, in app mode. With github.auto_merge on and every one
    of Factory's own checks met for one exact head, that head is approved for the
    checked merge; otherwise the job waits for your Accept, as with the runner."""
    d = job_dir(job["id"])
    if setting(CONFIG, "github.auto_merge") is not True:
        return cmd_hold(job)
    if isolation_problems():
        return cmd_hold(job, why=isolation_text())
    problems = []
    head = git(job, "rev-parse", "HEAD").stdout.strip()
    if approval_problem(job):
        problems.append(approval_problem(job))
    checks = round_dir(job) / "checks.md"
    h = header(checks) if checks.exists() else {}
    if h.get("GATE") != "PASS" or h.get("COMMIT") != head:
        problems.append(f"the gate didn't pass on head {head[:7]}")
    if not job["reviews"] or any(v != "PASS" for v in job["reviews"].values()):
        problems.append("not every review passed")
    if unmergeable(job, accepted=False):
        problems.append(unmergeable(job, accepted=False))
    try:
        pr = pr_info(job)
        if pr["headRefOid"] != head:
            problems.append(f"the PR's head is {pr['headRefOid'][:7]}, not the reviewed {head[:7]}")
    except Refused as e:
        problems.append(f"Factory couldn't read the PR ({e})")
    reasons = guarded_reasons(job, head)
    if reasons:
        problems.append("it's guarded work, which never merges on its own: " + "; ".join(reasons))
    if problems:
        return cmd_hold(job, why="Factory didn't merge it on its own: " + "; ".join(problems) + ".")
    save_approval(job, {"kind": "auto", "head": head, "guarded": False, "by": "approver", "at": now()})
    save(advance(job, "merging"))
    merge_app(job)


def merge_app(job):
    """The checked merge through the Factory GitHub App. Any failed, missing or
    stale check holds the job for you; nothing falls back to a personal token."""
    approval = load_approval(job)
    if not approval:
        return refuse_approval(job, "Factory has no approval for this PR's head, so it didn't merge it.")
    if isolation_problems():
        return merge_wait(job, "refused", approval["head"], isolation_text(), human=True)
    if approval.get("pr") != job["pr"]:
        return refuse_approval(job, f"The approval was for PR #{approval.get('pr')}, not PR #{job['pr']}, so "
                                    "Factory didn't merge it.")
    try:
        pr = gh_json("pr", "view", str(job["pr"]), "--json", "state,headRefOid,isDraft,mergeCommit")
    except Refused as e:
        return merge_wait(job, "error", approval["head"], f"Factory couldn't read PR #{job['pr']}: {e}", human=True)
    if pr["state"] == "MERGED":
        finish_merged(job, "github", (pr.get("mergeCommit") or {}).get("oid"))
        return print(f"{job['id']}: PR #{job['pr']} was already merged")
    if pr["state"] != "OPEN":
        return merge_wait(job, "refused", approval["head"], f"PR #{job['pr']} is {pr['state'].lower()}", human=True)
    head = pr["headRefOid"]
    if head not in {approval["head"], *approval.get("syncs", [])} and not adopt_sync(job, approval, head):
        return refuse_approval(job, f"PR #{job['pr']}'s head moved to {head[:7]} after head "
                                    f"{approval['head'][:7]} was approved. A new push needs a fresh approval.")
    why = unmergeable(job, head)
    if why:
        return refuse_approval(job, f"{why}.")
    why = guard_problem(job, head, approval)
    if why:
        return refuse_approval(job, why)
    ok, why = gate_merge(job, approval, head)
    if not ok:
        return merge_wait(job, "gate-failed", head, why, human=True)
    if pr["isDraft"]:
        try:
            app_call("ready", pr=job["pr"])
        except Refused as e:
            return merge_wait(job, "error", head, f"{e}\n\n{NO_FALLBACK}", human=True)
    try:
        res = app_call("merge", pr=job["pr"], head=head, method=setting(CONFIG, "merge_method"))
    except Refused as e:
        return merge_wait(job, "error", head, f"{e}\n\n{NO_FALLBACK}", human=True)
    v = res.get("verdict") or {}
    if res.get("merged"):
        approval["merged"] = {"head": head, "commit": res.get("sha"), "at": now()}
        save_approval(job, approval)
        finish_merged(job, "factory-app", res.get("sha"), by="Factory GitHub App")
        return print(f"{job['id']}: merged PR #{job['pr']} at {head[:7]} as the Factory GitHub App")
    state, text = v.get("state"), "; ".join(v.get("reasons") or []) or "GitHub didn't merge it"
    checks = v.get("checks") or []
    if state == "merged":
        finish_merged(job, "github", v.get("merge_commit"), v.get("merged_by"))
        return print(f"{job['id']}: PR #{job['pr']} was already merged")
    if state == "behind":
        try:
            up = app_call("update_branch", pr=job["pr"], head=head)
        except Refused as e:
            return merge_wait(job, "error", head, f"{e}\n\n{NO_FALLBACK}", checks, human=True)
        if up.get("updated"):
            approval["sync_requested"] = {"from": head, "at": now()}
            save_approval(job, approval)
            return merge_wait(job, "syncing", head, f"{text}: the Factory GitHub App asked GitHub to bring it "
                                                    "up to date; the new head's checks come next", checks)
        v = up.get("verdict") or v
        state, text = v.get("state"), "; ".join(v.get("reasons") or []) or text
    if state == "pending":
        return merge_wait(job, "checks-pending", head, f"Waiting for GitHub: {text}", checks)
    if state == "failed":
        return merge_wait(job, "checks-failed", head, f"GitHub's checks didn't pass on {head[:7]}: {text}",
                          checks, human=True)
    merge_wait(job, "refused", head, f"Factory didn't merge PR #{job['pr']}: {text}", checks, human=True)


def reconcile(job):
    """A PR merged on GitHub, by anyone: record it and move the job to merged.
    Starts no round, gate, agent or merge. True if it moved."""
    if job["stage"] in TERMINAL or not job["pr"]:
        return False
    pr = gh_json("pr", "view", str(job["pr"]), "--json", "state,mergedBy,mergeCommit")
    if pr.get("state") != "MERGED":
        return False
    approval = load_approval(job) or {}
    via = "factory-app" if approval.get("merged") else "github"
    finish_merged(sync(job), via, (pr.get("mergeCommit") or {}).get("oid"),
                  (pr.get("mergedBy") or {}).get("login"))
    return True


def reconcile_groups():
    """A delivery group whose one PR merged on GitHub, at exactly the head Factory published:
    the members in that head are merged now. A PR that merged at some other head (someone pushed
    to the branch) is left alone and reported: that is not what was reviewed. The merge is
    recorded first and marked finished last, so a run that stops halfway is picked up again."""
    found, _ = groupstore.all_groups(REPO)
    for g in found:
        if groupstore.delivery_mode(g) != "group":
            continue
        if not group_delivery.awaiting_merge(group_delivery.read_ledger(REPO, g["id"])):
            continue
        members = member_jobs(g)
        with groupstore.changing(REPO):
            if groupstore.load(REPO, g["id"]) == g:
                reconcile_group_locked(g, members)


def reconcile_group_locked(g, members):
    ledger = group_delivery.read_ledger(REPO, g["id"])
    pub = ledger.get("published")
    if not group_delivery.awaiting_merge(ledger):
        return
    try:
        facts = groupstatus.delivery_facts(REPO, g)
        target = facts["target"]
        goal = ledger.get("goal") or {}
        require(goal.get("repo") == facts["repo"] and goal.get("group") == g["id"]
                and goal.get("head") == pub["head"], "group publication ledger scope differs")
        require(APP_MODE and facts["target_ok"] and pub.get("target") in (None, target),
                "group publication target cannot be verified")
        pr = app_call("group_pr", group=g["id"], pr=pub["number"], head=pub["head"], base=target)
        if not pr.get("merged"):
            return
        commit = pr.get("commit")
        require(commit and group_delivery.OID.fullmatch(commit), "missing group merge commit")
        if not pub.get("target"):
            group_delivery.verify_published_target(REPO, g["id"], pub, target)
        recorded = ledger.get("merged")
        if recorded:
            require(recorded.get("commit") == commit and recorded.get("head") == pub["head"]
                    and recorded.get("number") == pub["number"], "live group merge differs from ledger")
        else:
            group_delivery.mark_merged(REPO, g["id"], pub["head"], number=pub["number"], commit=commit)
    except (Refused, group_delivery.DeliveryError) as e:
        print(f"job: group {g['id']}: couldn't verify PR #{pub['number']}: {e}", file=sys.stderr)
        return
    finished = True
    for m, j in members:
        if j["stage"] != "integrated" or not group_delivery.contains(REPO, pub["head"], j) or (
                pub.get("members") is not None and j["id"] not in pub["members"]):
            continue  # done already, or not part of what merged
        if APP_MODE and setting(CONFIG, "github.app.delivery_store") and not group_delivery.verified_integration(
                REPO, CONFIG, facts["repo"], g, j, pub["head"]):
            finished = False
            continue
        j["merged"] = {"via": f"group PR #{pub['number']}", "commit": commit, "by": None, "at": now()}
        try:
            save(advance(sync(j), "merged", by="group-merge"))
        except Refused as e:  # the others still finish; this one is tried again next time
            finished = False
            print(f"job: {j['id']}: {e}", file=sys.stderr)
    if finished:
        group_delivery.mark_merged(REPO, g["id"], pub["head"], number=pub["number"], commit=commit, finished=True)
        print(f"{g['id']}: merged on GitHub (group PR #{pub['number']})")


def cmd_reconcile(args):
    if not args:
        reconcile_groups()
    jobs = [resolve(a) for a in args] if args else all_jobs()
    for j in jobs:
        try:
            if reconcile(j):
                print(f"{j['id']}: merged on GitHub (PR #{j['pr']})")
        except Refused as e:
            print(f"job: {j['id']}: {e}", file=sys.stderr)


def queue_on():
    return bool(setting(CONFIG, "merge_queue.enabled"))


def merge_through_queue(job, fail, by=""):
    """One merge at a time per repository and target branch. The candidate commit is
    left exactly as it was approved: the queue tests it against the base as the base is
    now, and GitHub does the merge through the Factory GitHub App. Nothing here pushes
    to the job's branch, so an approval keeps holding for the same head."""
    out = mergequeue.enqueue(job["id"], by=by)
    if not out["ok"]:
        return fail(f"The merge queue couldn't take this job: {out['reason']}")
    entry = out["entry"]
    if out.get("position", 1) > 1:
        print(f"{job['id']}: queued at position {out['position']} for "
              f"{entry['repo']} → {entry['target']}; it merges when the ones before it are done "
              f"(factory/bin/mergequeue status)")
        return
    results = [r for r in mergequeue.tick(job_id=job["id"]) if r.get("job") == job["id"]] or \
              [{"action": "empty", "detail": "the queue lost the job"}]
    result = results[0]
    if result["action"] == "merged":
        job.pop("blocked", None)
        job.pop("repair", None)
        save(advance(sync(job), "merged"))
        print(f"{job['id']}: {result['detail']}")
        return
    if result["action"] in ("waiting", "busy", "retry", "ready", "requeue"):
        print(f"{job['id']}: {result['action']} — {result['detail']}")
        return
    files = result.get("files") or []
    detail = result["detail"] + ("\n\nConflicting files:\n" + "\n".join(f"- `{f}`" for f in files)
                                if files else "")
    return fail(f"The merge queue stopped this job before it merged:\n\n{detail}")


def cmd_merge(job):
    sync(job)
    if delivery_of(job):
        refuse_delivery(job, "merges")
    if not MERGING:
        if job["stage"] == "approve":
            return cmd_hold(job, why=NO_MERGING + ".")
        die(NO_MERGING)
    if APP_MODE:
        if job["stage"] == "approve":
            return approve_app(job)
        if job["stage"] == "needs-human" and job.get("merge_wait"):  # Check again
            save(advance(job, "merging"))
        if job["stage"] != "merging":
            die(f"{job['id']} is in {job['stage']}, not approve or merging")
        return merge_app(job)
    if job["stage"] == "approve":
        why = unmergeable(job, pr_info(job).get("headRefOid"), accepted=False)
        if why:
            escalate(job, f"{why}. Factory merges only what was reviewed. Reply to build, gate and review "
                          "this branch again, or Accept it as it is.")
            save(advance(job, "needs-human"))
            return print(f"{job['id']}: needs-human: {why}")
        return cmd_hold(job)
    if job["stage"] == "needs-human" and job.get("merge_wait"):  # Check again
        save(advance(job, "merging"))
    if job["stage"] != "merging":
        die(f"{job['id']} is in {job['stage']}, not approve or merging")
    if job["pr"] and pr_state(job) == "MERGED":
        finish_merged(job, "github")
        print(f"{job['id']}: merged PR #{job['pr']}")
        return

    def fail(why):
        if queue_on():
            mergequeue.drop(job["id"], why=why.splitlines()[0][:200], state="stopped")
        job["merge_wait"] = None
        escalate(job, why)
        # The person who pressed Accept is waiting on a card somewhere. Say on the
        # job what stopped it, so that card can show it instead of "your call".
        blocked(job, "merge", why.splitlines()[0],
                "Reply with what should change, or fix it on the branch and Accept the new head.")
        save(advance(sync(job), "needs-human"))
        print(f"{job['id']}: needs-human: {why.splitlines()[0]}")

    head = pr_info(job).get("headRefOid") or "unknown"
    why = not_accepted(job, head)
    if why:
        return refuse_approval(job, why)
    why = unmergeable(job, head)
    if why:
        return fail(f"{why}. Factory merges only what was reviewed or accepted.")

    if queue_on():
        return merge_through_queue(job, fail)

    try:
        target = check_target_agrees(job)
    except Refused as e:
        return fail(str(e))
    git(job, "fetch", "origin", target)
    start = head_of(job)
    merged = git(job, "merge", "--no-edit", f"origin/{target}", check=False)
    if merged.returncode != 0:
        git(job, "merge", "--abort", check=False)
        return fail(f"The branch conflicts with {target}:\n\n```\n{merged.stdout.strip()}\n```")
    tested = head_of(job)
    if tested != start:
        record_sync(job, start, tested)
    # Checking again on the same commit: only GitHub's answer can have changed since its gate passed.
    wait = job.get("merge_wait") or {}
    gated = wait.get("head") == tested and str(wait.get("state")).startswith("checks-")
    gate = None if gated else subprocess.run([str(BIN / "gate"), job["id"], "--merge"], capture_output=True, text=True)
    if gate and gate.returncode != 0:
        return fail(f"The gate failed after syncing with {target}. "
                    f"See round-{job['round']}/merge-checks.md.\n\n{gate.stdout.strip()}")
    try:
        # Push and merge only the commit the gate just tested: one made meanwhile, here
        # or on GitHub, is left out or refused, never merged.
        git(job, "push", "origin", f"{tested}:refs/heads/{job['branch']}")
        if setting(CONFIG, "github.wait_for_checks") is True:
            state, text, checks = github_checks(job, tested)
            if state != "green":
                return merge_wait(job, f"checks-{state}", tested, text, checks, human=state == "failed")
        if gh_json("pr", "view", str(job["pr"]), "--json", "isDraft")["isDraft"]:
            gh("pr", "ready", str(job["pr"]))
        gh("pr", "merge", str(job["pr"]), f"--{setting(CONFIG, 'merge_method')}", "--match-head-commit", tested)
    except Refused as e:
        return fail(f"The merge failed:\n\n```\n{e}\n```")
    # GitHub may already have deleted the branch on merge.
    run(["git", "push", "origin", "--delete", job["branch"]], check=False)
    job.pop("blocked", None)
    job.pop("repair", None)
    finish_merged(job, "factory-gh")
    print(f"{job['id']}: merged PR #{job['pr']}")


def cmd_hold(job, why=""):
    """The approver approved, and the runner doesn't merge on its own. Park the
    job in needs-human with the approver's decision, so Accept (or a /factory
    run merge you ask for) does the merge with the usual sync and gate."""
    if job["stage"] != "approve":
        die(f"{job['id']} is in {job['stage']}, not approve")
    d = job_dir(job["id"])
    kept = d / f"approver-decision-{job['round']}.md"
    if kept.exists() and first_line(d / "decision.md") == "ESCALATE" and section(d / "decision.md", "The approver's decision"):
        save(advance(job, "needs-human"))  # an earlier run wrote both files and stopped before the move
        return print(f"{job['id']}: approved; waiting for your Accept")
    if approval_problem(job):
        die(approval_problem(job))
    approver = (d / "decision.md").read_text().split("\n", 1)[1].strip()
    (d / f"approver-decision-{job['round']}.md").write_text((d / "decision.md").read_text())
    (d / "decision.md").write_text(
        "ESCALATE\n\n## Why\nThe approver approved this PR. The factory runner doesn't merge on its own: "
        "Accept merges it (it syncs with the base branch and runs the gate first), "
        "or reply with feedback, or reject it." + (f" {why}" if why else "") + "\n\n"
        f"## The approver's decision\nAPPROVE\n\n{approver}\n")
    save(advance(job, "needs-human"))
    print(f"{job['id']}: approved; waiting for your Accept")
