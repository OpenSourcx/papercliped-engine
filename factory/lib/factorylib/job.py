"""The only writer of factory/jobs/<job-id>/job.json.

Every stage change goes through `advance`, which checks the files that justify
it and refuses anything else. GitHub side effects that belong to a transition
(labels, comments, the worktree, the merge) happen here too, so the
orchestrator never improvises them.

Usage:
  job queue                      what /factory run should do with each labeled issue
  job create <issue> [--runner [--drain]]
                                 new job for an open `factory` issue; prints the job id. A label
                                 `factory:type:<type>` gives it a job type of this project. --runner makes
                                 it the Runner's and queues it (factory/bin/runner run)
  job advance <job> [<stage>]    move a job to <stage>, or where its results lead; or refuse
  job merge <job>                APPROVE → sync with the base branch, gate, merge the PR.
                                 With config.json merge_queue.enabled, the job joins its
                                 target's queue instead (factory/bin/mergequeue): one
                                 merge at a time per repository and target branch, the
                                 candidate left as approved, and GitHub App mutations only.
                                 With config.json github.auth "app": the checked merge through
                                 the Factory GitHub App broker (see docs/GITHUB-APP.md), which
                                 holds the job for you whenever a check fails or is missing
  job integrate <job> --human-approved-head SHA [--expect GROUP_HEAD] [--receipt ID]
                                 local integration after guarded ESCALATE, with verified founder receipt
  job integrate <job> [--expect GROUP_HEAD]
                                 a delivery-group member at approve with APPROVE → integrated: its
                                 exact reviewed head is merged onto its group's local branch
                                 (compare-and-set; --expect refuses if the branch is no longer where
                                 you saw it). Never pushes, opens a PR or touches the project branch;
                                 integrated is not merged. Run again, it changes nothing.
  job publish-group <group>      a delivery group whose goal, checks and approval pass on its exact head →
                                 its one pull request, published by the Factory GitHub App only (never a
                                 personal login). Run again, it changes nothing.
  job feedback <job> [--runner]  needs-human → build, with your feedback (stdin) as feedback-<k>.md;
                                 --runner also queues the round for factory/bin/runner (the board's Reply)
  job hold <job>                 approve with decision.md APPROVE → needs-human, for the runner, which
                                 never merges: your Accept merges it (sync, gate, merge) as before
  job reject <job>               needs-info or needs-human → rejected, with your reason (stdin) as rejection.md
  job fix-conflict <job> [--head SHA] [--runner] [--check]
                                 needs-human + a PR git confirms conflicts with its target
                                 → back to build with the conflict as its feedback, so the
                                 same pipeline fixes it; one repair per head
  job accept <job> [--head SHA] [--guarded] [--check]
                                 needs-human → merge its PR anyway (sync, gate, merge), with an
                                 optional note (stdin) as accept.md. --head binds the
                                 decision to the exact head you looked at and refuses if
                                 the PR has moved (the board always sends it); --guarded also
                                 approves a guarded step (deploy, CI, migrations, high risk);
                                 --check only answers whether it could, and writes nothing
  job reconcile [<job>...]       move jobs whose PR was merged on GitHub (by anyone) to merged.
                                 Starts no round, gate, agent or merge
  job answer <job> [--runner]    needs-info → post your answer (stdin) on the issue and rerun intake;
                                 --runner also queues it for factory/bin/runner
  job agents <job> <json>        record the routed agent set (called by factory/bin/route)
  job sync <job>                 refresh reviews, gate and cost from the job's files
  job summary [<job>...]         table of jobs: issue, stage, PR, cost, time
  job types [<type>]             what every job goes through, and this project's job types
  job budget-stop <job>          a running job hit config.json budget.per_job_usd → needs-human

<job> is a job id (004-dark-mode) or an issue number (12).
"""

import fcntl
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

from factorylib import group as groups, groupstatus, groupstore, held, jobqueue, jobtypes, transitions
from factorylib.answers import (
    cmd_accept, cmd_answer, cmd_budget_stop, cmd_feedback, cmd_fix_conflict, cmd_reject, runner_state,
)
from factorylib.approvals import actor
from factorylib.clock import now
from factorylib.github import fetch_issue, gh_json, replied_since_question
from factorylib.groupwork import cmd_human_integrate, cmd_integrate, cmd_publish_group
from factorylib.jobcontext import write_group, write_issue_md, write_style
from factorylib.jobfile import HEAD_SHA
from factorylib.jobstore import TERMINAL, WAITING, all_jobs, job_dir, running, save, slots_taken, sync
from factorylib.merging import cmd_hold, cmd_merge, cmd_reconcile, reconcile
from factorylib.moves import advance, already_moved, resolve
from factorylib.project import AUTH, BASE, BIN, CONCURRENCY, CONFIG, JOBS, LABELS, REPO
from factorylib.schema import setting
from factorylib.shell import die
from factorylib.transitions import Refused
from factorylib.worktrees import target_problem


TYPE_LABEL = LABELS["queue"] + ":type:"


def creating():
    """One `job create` at a time per project, so two starts of the same issue
    (two sessions, a retry) can't both pass the check and make two jobs."""
    JOBS.mkdir(parents=True, exist_ok=True)
    f = open(JOBS / ".create.lock", "a")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def slugify(title):
    words = re.findall(r"[a-z0-9]+", title.lower())[:4]
    return "-".join(words) or "issue"


def cmd_create(number, queue=False, drain=False):
    lock = creating()  # held until this process exits
    kept = list(held.jobs(REPO).values())
    existing = [j for j in all_jobs() + kept if j["issue"] == int(number)]
    if existing:
        die(f"issue #{number} already has job {existing[0]['id']} ({existing[0]['stage']})")
    try:
        transitions.check_slot(slots_taken(), CONCURRENCY)
    except Refused as e:
        die(str(e))
    issue = fetch_issue(number)
    if issue["state"] != "OPEN":
        die(f"issue #{number} is {issue['state'].lower()}")
    if LABELS["queue"] not in {l["name"] for l in issue["labels"]}:
        die(f"issue #{number} isn't labeled {LABELS['queue']}")
    try:
        kind = jobtypes.resolve(CONFIG, jobtypes.named([l["name"] for l in issue["labels"]], TYPE_LABEL))
    except Refused as e:
        die(f"issue #{number} can't start: {e}")
    # A member of a task group starts only when the group allows it: every
    # dependency merged, its start time come, a needed approval given. Fails closed.
    ok, why, gid, _key = groupstatus.start_check(REPO, issue=int(number))
    if not ok:
        die(f"issue #{number} can't start yet: {why}")
    try:
        target, target_source = groupstatus.target_branch(REPO, issue=int(number), default=BASE)
        target, target_source = jobtypes.target_for(kind, target, target_source)
    except Exception as e:  # noqa: BLE001 - Refused, or an unreadable group file
        die(f"issue #{number} can't start: {e}")
    # Resolved once, checked once, then recorded for the job's whole life. A target that
    # isn't on origin stops the job here with the reason; nothing falls back to the
    # project's default branch.
    problem = target_problem(target, target_source)
    if problem:
        where = (f"task group {gid} names it (`factory/bin/group set {gid} --target-branch <ref>`)"
                 if target_source.startswith("group:") else f"config.json job_types.{kind.name}.target_branch names it"
                 if target_source.startswith("type:") else "config.json base_branch names it")
        die(f"issue #{number} can't start: {problem}. {where}. Create the branch or change the "
            "setting; the factory doesn't fall back to another branch.")
    delivery = None
    if gid:
        grp = groupstore.load(REPO, gid)
        if grp is not None and groupstore.delivery_mode(grp):
            delivery = {"mode": "group", "group": gid, "base": grp["governance"]["delivery"]["base"]}
    try:
        jobtypes.check_start(kind, all_jobs() + [{**j, "stage": j["state"]} for j in kept], bool(delivery))
    except Refused as e:
        die(f"issue #{number} can't start yet: {e}")
    JOBS.mkdir(parents=True, exist_ok=True)
    numbers = [int(p.name.split("-")[0]) for p in JOBS.iterdir() if p.name[:3].isdigit()]
    # "issue": two checkouts of one repository never give two jobs the same number.
    number = issue["number"] if setting(CONFIG, "job_ids") == "issue" else max(numbers, default=0) + 1
    job_id = f"{number:03d}-{slugify(issue['title'])}"
    job_dir(job_id).mkdir(exist_ok=True)  # there already only if an earlier create was cut short
    job = {
        "id": job_id, "issue": issue["number"], "title": issue["title"], "issue_url": issue["url"],
        "requested_by": (issue.get("author") or {}).get("login"),  # memory access: whose job this is
        "pr": None, "pr_url": None,
        "branch": f"factory/{job_id}",
        "worktree": str(REPO / ".worktrees" / job_id),
        "target_branch": target, "target_source": target_source,
        "stage": transitions.FIRST, "round": 0, "round_limit": setting(CONFIG, "max_rounds"),
        "intake": None, "agents": None, "gate": None, "reviews": {},
        "cost_usd": 0.0, "started": now(), "ended": None,
    }
    if kind.name != jobtypes.DEFAULT:
        job["type"] = kind.name  # absent for every job without one
    if delivery:
        job["delivery"] = delivery  # absent for every job that isn't in a delivery group
    if gid:
        job["round_limit"] = groupstatus.round_limit(REPO, issue["number"], job["round_limit"])
    print(f"target branch: {target} ({target_source})", file=sys.stderr)
    write_issue_md(job)
    write_style(job)
    if queue:  # before the job itself, so it never exists without being the Runner's
        jobqueue.queue_round(job_id, reason="run", by=groupstore.who()[0] if os.environ.get("FACTORY_AGENT") else actor(), drain=drain, job=job)
    save(job)
    if gid:
        groups.bind(REPO, issue["number"], job_id)
        write_group(job)
    list_on_main_board()
    print(job_id)


def list_on_main_board():
    """Make sure the main board (factory/bin/board) knows this project. Best effort."""
    board = BIN / "board"
    if board.exists():
        subprocess.run([sys.executable, str(board), "add", "--quiet", str(REPO)], capture_output=True)


def cmd_queue():
    """Rows in the order to start them. `resume` and `new` rows fit in the
    concurrency slots; the rest show as `hold` until a running job finishes."""
    jobs = {j["issue"]: j for j in all_jobs()}
    kept = {j["issue"]: j for j in held.jobs(REPO).values()}
    # A job is done once its PR is merged on GitHub (by Factory or by hand), which
    # also closes the issue. Reconciling starts nothing.
    for j in jobs.values():
        reconcile(j)
    issues = gh_json("issue", "list", "--label", LABELS["queue"], "--state", "open",
                     "--limit", "200", "--json", "number,title")
    open_numbers = {i["number"] for i in issues}
    running_rows, replied_rows, new_rows, other_rows = [], [], [], []
    for issue in sorted(issues, key=lambda i: i["number"]):
        n = issue["number"]
        if n in kept:
            continue
        j = jobs.get(n)
        if not j:
            ok, why, _g, _m = groupstatus.start_check(REPO, issue=n)
            if ok:
                new_rows.append(("new", n, "-", "-", issue["title"]))
            else:
                other_rows.append(("hold", n, "-", "-", why))
        elif j["stage"] == "needs-info":
            if replied_since_question(fetch_issue(n)):
                replied_rows.append(("resume", n, j["id"], j["stage"], "author replied"))
            else:
                other_rows.append(("wait", n, j["id"], j["stage"], "waiting for the author"))
        elif j["stage"] == "needs-human" and j.get("merge_wait"):
            w = j["merge_wait"]
            other_rows.append(("wait", n, j["id"], j["stage"], f"approved head {str(w.get('head'))[:7]} of PR "
                               f"#{j['pr']} didn't merge: {w['text'].splitlines()[0]}; check again, or give feedback"))
        elif j["stage"] == "needs-human":
            other_rows.append(("wait", n, j["id"], j["stage"], f"merge PR #{j['pr']}, or give feedback"
                               if j["pr"] else "give feedback"))
        elif j["stage"] == "merging" and (j.get("merge_wait") or {}).get("state") in {"checks-pending", "syncing"}:
            w = j["merge_wait"]
            other_rows.append(("skip", n, j["id"], j["stage"], f"approved head {str(w.get('head'))[:7]} waits "
                               f"for GitHub: {w['text'].splitlines()[0]}"))
        elif j["stage"] == "rejected":
            other_rows.append(("skip", n, j["id"], j["stage"], f"rejected; delete factory/jobs/{j['id']} to retry"))
        elif j["stage"] == "merged":
            other_rows.append(("skip", n, j["id"], j["stage"], "merged"))
        else:
            worker = runner_state(j["id"])
            if worker and worker["state"] == "running":
                other_rows.append(("skip", n, j["id"], j["stage"],
                                   f"round {j['round']}: the runner is on it ({worker['detail']})"))
            else:
                running_rows.append(("resume", n, j["id"], j["stage"], f"round {j['round']}" + (
                    "; queued for the runner: `factory/bin/runner take` it first" if worker and worker["state"] in {"queued", "stalled"} else "")))
    for n, j in sorted(kept.items()):  # with or without an open issue, so it can't be missed
        other_rows.append(("hold", n, j["id"], j["state"], f"{j['why']}; it was at {j['stage']}"))
    for n, j in sorted(jobs.items()):
        if n not in open_numbers and j["stage"] not in TERMINAL | WAITING:
            other_rows.append(("skip", n, j["id"], j["stage"], f"issue is closed or no longer labeled {LABELS['queue']}"))
    # Jobs already in a running stage hold a slot whether or not an agent is on them.
    slots = CONCURRENCY - len(running(jobs.values()))
    rows = list(running_rows)
    for row in replied_rows + new_rows:
        if slots > 0:
            rows.append(row)
            slots -= 1
        else:
            rows.append(("hold",) + row[1:4] + (f"concurrency {CONCURRENCY} reached",))
    for row in rows + other_rows:
        print("\t".join(str(c) for c in row))


def cmd_types(name=None):
    names = [name] if name else [jobtypes.DEFAULT, *setting(CONFIG, "job_types")]
    kinds = [jobtypes.resolve(CONFIG, n) for n in names]  # all of them first: one bad type prints nothing
    for p in jobtypes.phases(kinds[0]) if name else jobtypes.PHASES:
        print(f"{p.id}: {p.does} ({p.by}; {p.evidence})")
    for k in kinds:
        print(f"\n{k.name}: {k.about or 'no description'}\n  ships: {k.delivery or 'as its group says, else its own pull request'}"
              f"\n  target: {k.target or BASE}")
        for title, found in (("waits for", k.after), ("models", k.roles), ("added reviewers", k.reviewers),
                             ("added checks", [n if required else f"{n} (optional)" for n, _, required in k.checks])):
            if found:
                print(f"  {title}: {', '.join(found)}")


def cmd_agents(job, spec):
    if job["stage"] != "intake" or (job["intake"] or {}).get("decision") != "ACCEPT":
        die(f"{job['id']}: route only an intake job that intake ACCEPTed")
    job["agents"] = json.loads(spec)
    save(job)


def elapsed(job):
    start = datetime.fromisoformat(job["started"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(job["ended"].replace("Z", "+00:00")) if job["ended"] else datetime.now(timezone.utc)
    minutes = int((end - start).total_seconds() // 60)
    return f"{minutes // 60}h{minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"


def cmd_summary(args):
    jobs = [resolve(a) for a in args] if args else all_jobs()
    rows = [("job", "issue", "stage", "round", "pr", "cost", "time")]
    for j in jobs:
        sync(j)  # for display only; the orchestrator owns the saved state
        rows.append((j["id"], f"#{j['issue']}", j["stage"], str(j["round"]),
                     f"#{j['pr']}" if j["pr"] else "-", f"${j['cost_usd']:.2f}", elapsed(j)))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip())
    for j in [] if args else held.jobs(REPO).values():
        print(f"held: {j['id']}  #{j['issue']}  {j['state']} (was {j['stage']}): {j['why']}")
    print(f"total ${sum(j['cost_usd'] for j in jobs):.2f} (API-equivalent, factory agents only)")
    by = {}
    for j in jobs:
        for k, v in j.get("cost_by_provider", {}).items():
            by[k] = by.get(k, 0.0) + v
    if len(by) > 1 or set(by) - {"claude"}:
        print("by provider: " + ", ".join(f"{k} ${v:.2f}" for k, v in sorted(by.items(), key=lambda kv: -kv[1])))
    unpriced = sum(j.get("cost_unpriced_runs", 0) for j in jobs)
    if unpriced:
        print(f"{unpriced} external run(s) had unknown cost; check provider usage and configured prices")


def main(argv):
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__.strip())
        return
    cmd, args = argv[0], argv[1:]
    if AUTH not in {"gh", "app"}:
        die(f"config.json github.auth is {AUTH!r}; it must be \"gh\" or \"app\"")
    try:
        if cmd == "queue" and not args:
            cmd_queue()
        elif cmd == "create" and args and args[0].isdigit() and args[1:] in ([], ["--runner"], ["--runner", "--drain"]):
            cmd_create(args[0], queue="--runner" in args, drain="--drain" in args)
        elif cmd == "advance" and len(args) in {1, 2}:
            job, stage = resolve(args[0]), args[1] if len(args) == 2 else None
            if stage is None or not already_moved(job, stage):
                job = advance(sync(job), stage)
            save(sync(job))
            print(f"{job['id']}: {job['stage']} (round {job['round']})")
        elif cmd == "merge" and len(args) == 1:
            cmd_merge(resolve(args[0]))
        elif cmd == "publish-group" and len(args) == 1:
            cmd_publish_group(args[0])
        elif cmd == "integrate" and len(args) >= 3 and args[1] == "--human-approved-head":
            rest = args[3:]
            if len(rest) % 2 or any(k not in {"--expect", "--receipt"} for k in rest[::2]) or len(set(rest[::2])) != len(rest[::2]):
                die("invalid human integration options")
            opts = dict(zip(rest[::2], rest[1::2]))
            receipt = opts.get("--receipt")
            if receipt is not None and (not receipt.isdecimal() or int(receipt) <= 0):
                die("invalid receipt id")
            cmd_human_integrate(args[0], args[2], opts.get("--expect"), int(receipt) if receipt else None)
        elif cmd == "integrate" and (len(args) == 1 or (len(args) == 3 and args[1] == "--expect")):
            cmd_integrate(resolve(args[0]), args[2] if len(args) == 3 else None)
        elif cmd == "feedback" and len(args) in {1, 2} and args[1:] in ([], ["--runner"]):
            cmd_feedback(resolve(args[0]), sys.stdin.read(), queue=args[1:] == ["--runner"])
        elif cmd == "hold" and len(args) == 1:
            cmd_hold(sync(resolve(args[0])))
        elif cmd == "reject" and len(args) == 1:
            cmd_reject(resolve(args[0]), sys.stdin.read())
        elif cmd == "fix-conflict" and args and not args[0].startswith("-"):
            rest, head, queue, check = args[1:], None, False, False
            while rest:
                if rest[0] == "--head" and len(rest) > 1 and HEAD_SHA.fullmatch(rest[1].lower()):
                    head, rest = rest[1], rest[2:]
                elif rest[0] == "--runner":
                    queue, rest = True, rest[1:]
                elif rest[0] == "--check":
                    check, rest = True, rest[1:]
                else:
                    die(f"bad arguments: fix-conflict {' '.join(args)}\n\n{__doc__.strip()}")
            cmd_fix_conflict(resolve(args[0]), head=head, queue=queue, check=check)
        elif cmd == "accept" and args and not args[0].startswith("-"):
            rest, head, guarded, check = args[1:], None, False, False
            while rest:
                if rest[0] == "--head" and len(rest) > 1 and HEAD_SHA.fullmatch(rest[1].lower()):
                    head, rest = rest[1], rest[2:]
                elif rest[0] == "--guarded":
                    guarded, rest = True, rest[1:]
                elif rest[0] == "--check":
                    check, rest = True, rest[1:]
                else:
                    die(f"bad arguments: accept {' '.join(args)}\n\n{__doc__.strip()}")
            cmd_accept(resolve(args[0]), "" if sys.stdin.isatty() else sys.stdin.read(),
                       head=head, guarded=guarded, check=check)
        elif cmd == "reconcile":
            cmd_reconcile(args)
        elif cmd == "answer" and args and args[1:] in ([], ["--runner"]):
            cmd_answer(resolve(args[0]), sys.stdin.read(), queue=args[1:] == ["--runner"])
        elif cmd == "agents" and len(args) == 2:
            cmd_agents(sync(resolve(args[0])), args[1])
        elif cmd == "sync" and len(args) == 1:
            job = sync(resolve(args[0]))
            save(job)
            reviews = " ".join(f"{k}:{v}" for k, v in job["reviews"].items())
            print(f"{job['id']}: {job['stage']} round {job['round']} gate {job['gate'] or '-'} {reviews}".rstrip())
        elif cmd == "types" and len(args) < 2:
            cmd_types(*args)
        elif cmd == "summary":
            cmd_summary(args)
        elif cmd == "budget-stop" and len(args) == 1:
            cmd_budget_stop(sync(resolve(args[0])))
        else:
            die(f"bad arguments: {' '.join(argv)}\n\n{__doc__.strip()}")
    except Refused as e:
        die(str(e))
