"""What a person decides about a waiting job: accept, reply, reject, answer, fix a conflict.

    cmd_accept, cmd_feedback, cmd_reject, cmd_answer, cmd_fix_conflict, cmd_budget_stop
"""

import json
import os
import re
import sys
from pathlib import Path

from factorylib import cli, isolate, jobhealth, jobqueue, reviewed
from factorylib.approvals import actor, blocked, guarded_reasons, review_missing, save_approval
from factorylib.clock import now
from factorylib.files import write
from factorylib.github import gh_json, isolation_problems, isolation_text, operator, repo_name
from factorylib.jobfile import FULL_SHA, HEAD_SHA
from factorylib.jobstore import WAITING, job_dir, save, sync
from factorylib.merging import cmd_merge
from factorylib.moves import advance, already_moved, begin_move, escalate, say
from factorylib.project import APP_MODE, BY_REVIEW, CONFIG, JOBS, MERGING, NO_MERGING
from factorylib.schema import setting
from factorylib.shell import die
from factorylib.transitions import BEFORE_BUILD, DRIVEN, Refused, delivery_of, require
from factorylib.worktrees import check_target_agrees, conflict_files, head_of


def runner_state(job_id):
    return jobhealth.status(JOBS, job_id, CONFIG)


def last_feedback(job):
    """(path, the text you sent) of the newest feedback file, or (None, None)."""
    files = sorted(job_dir(job["id"]).glob("feedback-*.md"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    return (files[-1], files[-1].read_text().split("\n\n", 2)[-1].strip()) if files else (None, None)


def round_untouched(job):
    """Whether no worker was ever given the round this job is in."""
    d = job_dir(job["id"]) / "runner"
    last = d / "last.json"
    return not any((d / n).exists() for n in ("queue.json", "launch.json", "claim.json")) and \
        not (last.exists() and last.stat().st_mtime >= float(job.get("stage_at") or 0))


def write_feedback(job, text):
    """feedback-<k>.md. The same words again after a crash, with no move since, are one file."""
    d = job_dir(job["id"])
    path, said = last_feedback(job)
    if said == text.strip() and path.stat().st_mtime > (d / "decision.md").stat().st_mtime:
        return int(re.sub(r"\D", "", path.stem))
    k = len(list(d.glob("feedback-*.md"))) + 1
    write(d / f"feedback-{k}.md", f"# Feedback {k}\n\nFrom {actor()} after the job escalated.\n\n{text.strip()}\n")
    return k


def cmd_feedback(job, text, queue=False):
    if job["stage"] in {"build", *BEFORE_BUILD} and text.strip() and last_feedback(job)[1] == text.strip() \
            and already_moved(job, job["stage"]) and queue and round_untouched(job):
        jobqueue.queue_round(job["id"], reason="reply", by=actor())  # the move was saved, the round never queued
        return print(f"{job['id']}: round {job['round']}, queued for the runner")
    job.pop("blocked", None)
    if job["stage"] != "needs-human":
        die(f"{job['id']} is in {job['stage']}, not needs-human")
    if not text.strip():
        die("no feedback on stdin")
    k = write_feedback(job, text)
    job = sync(job)
    job["budget_base_usd"] = job["cost_usd"]  # feedback opens a fresh budget window
    save(advance(job, job.get("stopped_in") or "build"))
    queued = ""
    if queue:  # still under the job's lock: the round is queued with the move, never without it
        jobqueue.queue_round(job["id"], reason="reply", by=actor())
        queued = ", queued for the runner"
    print(f"{job['id']}: feedback-{k}.md, round {job['round']}{queued}")


def cmd_budget_stop(job):
    """Park a running job whose spend reached the cap. `job feedback` resumes it
    with a fresh budget window; raise budget.per_job_usd to give every job more."""
    if job["stage"] not in DRIVEN:
        die(f"{job['id']} is in {job['stage']}; budget-stop works in {', '.join(DRIVEN[:-1])} or {DRIVEN[-1]}")
    cap = setting(CONFIG, "budget.per_job_usd")
    spent = job["cost_usd"] - float(job.get("budget_base_usd") or 0)
    by = ", ".join(f"{k} ${v:.2f}" for k, v in job.get("cost_by_provider", {}).items())
    escalate(job, f"The job reached its budget: ${spent:.2f} spent of the ${cap} cap "
                  f"(config.json budget.per_job_usd) in round {job['round']}, while in {job['stage']}. "
                  f"By provider: {by}.\n\nGive feedback to continue with a fresh budget, "
                  f"or reject it.")
    save(advance(job, "needs-human", by="budget"))
    print(f"{job['id']}: needs-human (budget ${spent:.2f} of ${cap})")


def accepting_account():
    """The GitHub account of the person accepting: yours, or on the phone the one the board knows is
    theirs. Never yours for somebody else's tap; an older board that doesn't say whose it is, is refused."""
    via = os.environ.get("FACTORY_ACTOR", "").strip()
    if not via:
        return operator()
    account = os.environ.get("FACTORY_ACTOR_GITHUB", "").strip()
    require(account, f"Factory doesn't know which GitHub account {via} has, so it can't check their role. Sign in with "
                     f"GitHub on the board. Or on the board's computer, run `factory/plugins/tailnet link {via} <their GitHub name>`, or accept it there")
    return account


def check_who_accepts(job, head):
    """config.json `accept`: agents false means only a person on the board or at a terminal may
    accept, and roles lists the GitHub roles that may, checked for the person who accepts. It stops an agent accepting by mistake;
    GitHub's own rules are what stop a program running as you. Returns the head they typed."""
    rule = setting(CONFIG, "accept")
    if rule["agents"] is False:
        if os.environ.get("FACTORY_APPROVAL_VIA") == "board":
            require(cli.started_by_board(), "only the board can accept on the board's behalf")
        else:
            require(not isolate.in_agent_session() and sys.stdin.isatty(),
                    "an agent can't accept a merge here (config.json accept.agents). Accept it on the board, or "
                    "run `factory/bin/job accept` in your own terminal: it asks you to type the head")
            typed = input(f"Type the first 7 or more characters of PR #{job['pr']}'s head to accept it: ")
            head = head or typed.strip().lower()
            require(HEAD_SHA.fullmatch(typed.strip().lower()) and typed.strip().lower()[:7] == head[:7],
                    "that isn't the head; nothing was accepted")
    roles, signed_in = rule["roles"], os.environ.get("FACTORY_ACTOR_GITHUB_ID", "").strip()
    if roles or signed_in:
        repo, account = repo_name(), accepting_account()
        perm = gh_json("api", f"repos/{repo}/collaborators/{account}/permission")
        role = perm.get("role_name") or perm.get("permission") or "none"
        # The account they signed in to, by its number: a name can change hands.
        require(not signed_in or str((perm.get("user") or {}).get("id")) == signed_in,
                f"@{account} isn't the GitHub account that signed in any more; sign out of the board and in again")
        require(roles or perm.get("permission") in {"admin", "write"},
                f"@{account} can't write to {repo}, so they can't accept a merge there")
        require(not roles or role in roles, f"@{account} has the {role} role on {repo}; accepting a merge needs {' or '.join(roles)}")
    return head


def pr_facts(job):
    """What GitHub says about this job's PR right now. ({}, why) when it won't say."""
    try:
        raw = gh_json("pr", "view", str(job["pr"]), "--json",
                      "state,isDraft,headRefOid,mergeable,mergeStateStatus,baseRefName")
    except (Refused, ValueError):
        return {}, f"GitHub didn't answer about PR #{job['pr']}"
    return {"state": (raw.get("state") or "").upper(),
            "draft": bool(raw.get("isDraft")),
            "head": (raw.get("headRefOid") or "").lower(),
            "mergeable": (raw.get("mergeable") or "").upper(),
            "merge_state": (raw.get("mergeStateStatus") or "").upper(),
            "base": raw.get("baseRefName") or ""}, None


def accept_blocker(job, head=None, guarded=False, seen=None):
    """Why an Accept can't mean anything yet, or None. Reads; changes nothing.

    This is the whole gate between a person's decision and a merge: the job has to
    be waiting on a person, it has to have a PR, GitHub has to be answering, the PR
    has to be open, it has to be the exact head that person looked at, GitHub must
    not already know it can't merge, guarded work needs the guarded step approved
    too, and in App mode the isolation check must pass. `seen`, when given, receives
    the facts read (the exact head, the guarded reasons) so the caller records what
    was actually checked rather than reading GitHub a second time."""
    if delivery_of(job):
        return {"what": "delivery",
                "why": f"{job['id']} belongs to delivery group {delivery_of(job)['group']} and has no PR of its own",
                "next": "Accept the group's pull request instead: it is the only one that merges."}
    if not MERGING:
        return {"what": "merging-off", "why": NO_MERGING, "next": "Reply with feedback or reject it here."}
    if job["stage"] != "needs-human":
        return {"what": "stage", "why": f"{job['id']} is in {job['stage']}, not needs-human",
                "next": "Reload the board: this job has already moved on."}
    if not job["pr"]:
        return {"what": "no-pr", "why": f"{job['id']} has no PR yet",
                "next": "Reply with feedback or reject it; there is nothing to merge."}
    if job.get("merge_wait"):
        return {"what": "waiting",
                "why": f"head {str(job['merge_wait'].get('head'))[:7]} is already approved and waiting on its checks",
                "next": f"`job merge {job['id']}` checks it again; reply with feedback to change it."}
    facts, why = pr_facts(job)
    if why:
        return {"what": "github", "why": why,
                "next": "Check the project's GitHub connection (`gh auth status`), then try again."}
    if facts["state"] == "MERGED":
        return {"what": "merged", "why": f"PR #{job['pr']} is already merged",
                "next": "Nothing to do: the job catches up on its next sync."}
    if facts["state"] != "OPEN":
        return {"what": "closed", "why": f"PR #{job['pr']} is {facts['state'].lower()}, not open",
                "next": "Reopen it on GitHub, or reject the job."}
    if not FULL_SHA.match(facts["head"]):
        return {"what": "no-head", "why": f"GitHub didn't say what PR #{job['pr']}'s head is",
                "next": "Try again in a moment; nothing was approved."}
    if head and not facts["head"].startswith(head.lower()):
        return {"what": "stale-head",
                "why": (f"PR #{job['pr']} has moved: you approved {head[:7]}, its head is now "
                        f"{facts['head'][:7]}"),
                "next": "Reload the board, look at the new head and approve the head you can see; an approval is for one head."}
    if Path(job["worktree"]).exists():
        local = head_of(job)
        if not reviewed.reaches(job, local, facts["head"]) and not reviewed.reaches(job, facts["head"], local):
            return {"what": "local-differs",
                    "why": (f"PR #{job['pr']} is at {facts['head'][:7]} but Factory's own copy of the branch is at "
                            f"{local[:7]}"),
                    "next": "Bring the two together (push or pull the branch), or reply with feedback; nothing was approved."}
    if facts["mergeable"] == "CONFLICTING" or facts["merge_state"] == "DIRTY":
        return {"what": "conflict",
                "why": f"GitHub says PR #{job['pr']} conflicts with {facts['base'] or 'its base branch'}",
                "next": ("Reply with what should change, or resolve the conflict on the branch. "
                         "Accept can't merge a conflicting PR, and approving it would not fix it.")}
    if facts["merge_state"] == "BLOCKED":
        return {"what": "rights",
                "why": f"GitHub won't let this PR merge yet (branch protection on {facts['base'] or 'the base'})",
                "next": "A required review or check is missing on GitHub; it merges once GitHub allows it."}
    reasons = guarded_reasons(job, facts["head"])
    if BY_REVIEW and reasons:
        missing = review_missing(job, facts["head"])
        if missing:
            return {"what": "review", "why": f"this is guarded work ({'; '.join(reasons)}), and {missing}",
                    "next": f"An approver approves that exact head in a GitHub review of PR #{job['pr']}, then you Accept."}
    elif reasons and not guarded:
        return {"what": "guarded",
                "why": "this is guarded work: " + "; ".join(reasons),
                "next": "Accepting it needs the guarded step approved too (--guarded, or the board's guarded confirmation)."}
    if APP_MODE and isolation_problems():
        return {"what": "isolation", "why": isolation_text(),
                "next": "Fix the isolation setup (docs/GITHUB-APP.md), then try again."}
    if seen is not None:
        seen.update(head=facts["head"], reasons=reasons)
    return None


def cmd_accept(job, text, head=None, guarded=False, check=False):
    """You accept an escalated job as it is: the merge runs like an approved one,
    so the branch still syncs with the base branch and passes the gate first.

    The decision is bound to one exact PR head and recorded once; with --guarded it
    covers the guarded step too. With --check nothing is written: it answers whether
    this Accept could do what it says, which is what the board asks before it tells
    anyone their click worked."""
    done = job.get("accepted") or {}
    if job["stage"] == "merging" and done.get("head") and not check and done["head"].startswith((head or "").lower()):
        print(f"{job['id']}: head {done['head'][:7]} is already accepted; carrying on with the merge")
        return cmd_merge(job)
    if not check or os.environ.get("FACTORY_APPROVAL_VIA") == "board":  # the board's first look says so too
        head = check_who_accepts(job, head)
    seen = {}
    stop = accept_blocker(job, head, guarded, seen)
    if stop:
        if not check:
            blocked(job, stop["what"], stop["why"], stop["next"])
            save(job)
        die(f"{stop['why']}. {stop['next']}")
    current, reasons = seen["head"], seen["reasons"]
    unread = reviewed.problem(job, current, accepted=False)
    if unread:
        print(f"{job['id']}: WARNING, not reviewed: {unread}. Accept merges it without a review.", flush=True)
    if check:
        print(f"{job['id']}: ready to accept PR #{job['pr']} at head {current[:7]}")
        return
    done = job.get("accepted") or {}
    if done.get("head") == current:
        # The same decision again (a second tab, a double tap): it is already
        # recorded, so re-run the merge rather than recording it twice.
        print(f"{job['id']}: head {current[:7]} is already approved by {done.get('by')}; checking the merge again")
    else:
        note = text.strip() or "Accepted as it is."
        via = "the board" if os.environ.get("FACTORY_APPROVAL_VIA") == "board" else "factory/bin/job"
        job["accepted"] = {"head": current, "by": actor(), "at": now(), "guarded": bool(guarded)}
        write(job_dir(job["id"]) / "accept.md",
            f"ACCEPTED\n\nBy {actor()} while the job was needs-human, for head {current} (via {via}).\n"
            + f"\nHEAD: {current}\n"
            + (f"\nNot reviewed: {unread}.\n" if unread else "")
            + ("\nThe guarded step was approved too.\n" if reasons and guarded else "")
            + f"\n{note}\n")
        save_approval(job, {"kind": "accept", "head": current, "guarded": bool(guarded), "by": actor(),
                            "via": via, "at": now()})
    job["approval_wanted"] = None
    job.pop("blocked", None)
    save(advance(sync(job), "merging"))
    cmd_merge(job)


REPAIR = """The pull request conflicts with `{target}` and cannot merge as it is.

Fix it in this round, on this branch, in your worktree:

1. `git fetch origin {target}` and `git merge origin/{target}`.
2. Resolve every conflict. Keep both sides' intent -- in a changelog or a list,
   that usually means keeping both entries in the right order, not dropping one.
3. Commit the merge and push the branch as you always do.

{where}
Rules, as always: push this branch only -- never force-push, never push to
`{target}`, never open another pull request, and never touch anything outside
this job's worktree. The gate, the reviews and the approval all run again on the
head you push, and the merge happens the way it always does once they pass.
"""


def repair_note(target, files):
    where = ("The conflict is in:\n" + "\n".join(f"- `{f}`" for f in files) + "\n"
             if files else "Git did not name the files; `git merge` will show them.\n")
    return REPAIR.format(target=target, where=where)


def cmd_fix_conflict(job, head=None, queue=False, check=False):
    """Send a conflicting pull request back through the pipeline to have it fixed.

    This is not a merge, a side-channel or a second pull request: the same job goes
    back to build with the conflict as its feedback, so the gate, the reviews and
    the approval run again exactly as they do for any other round, and the merge
    that was already configured picks up the head the builder pushes. One repair per
    head: a second tap while one is in flight changes nothing."""
    if job["stage"] != "needs-human":
        die(f"{job['id']} is in {job['stage']}, not needs-human. "
            "Reload the board: this job is already moving.")
    if not job["pr"]:
        die(f"{job['id']} has no PR yet. There is nothing to merge and nothing to fix.")
    facts, why = pr_facts(job)
    if why:
        die(f"{why}. Check the project's GitHub connection (`gh auth status`), then try again.")
    if facts["state"] != "OPEN":
        die(f"PR #{job['pr']} is {facts['state'].lower()}, not open. "
            "Reopen it on GitHub, or reject the job.")
    if head and not (facts["head"] or "").startswith(head.lower()):
        die(f"PR #{job['pr']} has moved: you were looking at {head[:7]}, its head is now "
            f"{facts['head'][:7]}. Reload the board; nothing was queued.")
    # Four different things look alike on a card, and only one of them is a conflict.
    if facts["mergeable"] == "MERGEABLE" and facts["merge_state"] != "DIRTY":
        state = facts["merge_state"]
        if state == "BLOCKED":
            die(f"PR #{job['pr']} isn't conflicted: GitHub is holding it on "
                f"{facts['base'] or 'its base'} (a required review or check). "
                "Nothing here can repair that; it merges once GitHub allows it.")
        if state in {"UNSTABLE", "BEHIND"}:
            die(f"PR #{job['pr']} isn't conflicted: its checks are the problem "
                f"({state.lower()}). Reply with what should change, or retry the round.")
        die(f"GitHub says PR #{job['pr']} can merge: there is no conflict to fix.")
    if facts["mergeable"] == "UNKNOWN" and facts["merge_state"] != "DIRTY":
        die(f"GitHub is still working out whether PR #{job['pr']} can merge. "
            "Try again in a moment; nothing was queued.")
    try:
        target = check_target_agrees(job)
    except Refused as e:
        die(str(e))
    conflicts, files = conflict_files(job, target)
    if not conflicts:
        die(f"Git can merge {target} into this branch cleanly, whatever GitHub says. "
            "Nothing was queued: wait for GitHub to catch up, or retry the round.")
    done = job.get("repair") or {}
    if done.get("head") == facts["head"] and done.get("state") == "queued":
        print(f"{job['id']}: a repair of head {facts['head'][:7]} is already queued "
              f"(round {done.get('round')}); nothing queued twice")
        return
    if check:
        # One JSON line: the board asks this before it offers the button, so the
        # panel can name the target and the files before anyone commits to anything.
        print(json.dumps({"ok": True, "job": job["id"], "pr": job["pr"], "target": target,
                          "head": facts["head"], "files": files[:50],
                          "queued": done.get("state") == "queued"}))
        return
    k = write_feedback(job, repair_note(target, files))
    job["repair"] = {"head": facts["head"], "base": target, "files": files[:50],
                     "at": now(), "by": actor(), "round": job["round"] + 1, "state": "queued"}
    # The approval was for a head that is about to be replaced. It does not carry.
    job.pop("accepted", None)
    job.pop("blocked", None)
    job = sync(job)
    job["budget_base_usd"] = job["cost_usd"]
    save(advance(job, "build"))
    queued = ""
    if queue:  # under the job's lock, like a reply: the round is queued with the move
        jobqueue.queue_round(job["id"], reason="fix-conflict", by=actor())
        queued = ", queued for the runner"
    print(f"{job['id']}: fixing the conflict with {target} in round {job['round']}"
          f" (feedback-{k}.md){queued}")


def cmd_answer(job, text, queue=False):
    """Answer intake's question for the issue's author: post it on the issue and
    run intake again."""
    if job["stage"] == "intake" and text.strip() and queue and already_moved(job, "intake") and round_untouched(job):
        jobqueue.queue_round(job["id"], reason="answer", by=actor())  # the move was saved, intake never queued
        return print(f"{job['id']}: intake is queued for the runner")
    if job["stage"] != "needs-info":
        die(f"{job['id']} is in {job['stage']}, not needs-info")
    if not text.strip():
        die("no answer on stdin")
    # Posted as you, without the factory's marker, so intake reads it as your reply.
    via = os.environ.get("FACTORY_ACTOR", "").strip()
    job = sync(job)  # first, so nothing is posted if the issue can't be read
    begin_move(job, "intake")
    say(job, "issue", job["issue"], text.strip() + (f"\n\n(sent from the factory board as {via})" if via else ""),
        signed=False)
    save(advance(job, "intake"))
    if queue:
        jobqueue.queue_round(job["id"], reason="answer", by=actor())
    print(f"{job['id']}: answered, back to intake" + (", queued for the runner" if queue else ""))


def cmd_reject(job, text):
    if job["stage"] not in WAITING:
        die(f"{job['id']} is in {job['stage']}, not needs-info or needs-human")
    if not text.strip():
        die("no reason on stdin")
    write(job_dir(job["id"]) / "rejection.md", f"REJECTED\n\nBy {actor()} while the job was {job['stage']}.\n\n{text.strip()}\n")
    save(advance(sync(job), "rejected"))
    print(f"{job['id']}: rejected")
