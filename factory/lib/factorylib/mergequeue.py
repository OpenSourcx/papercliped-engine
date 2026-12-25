"""The merge queue: one merge at a time per repository and target branch, so two
jobs never land on the same branch at once and neither one lands on a base it was
never tested against.

Usage:
  mergequeue preview <job> [--json]   the job's real target, and whether its head merges
                                      into that target cleanly. Reads only; the gate
                                      runs this before a job is sent for review.
  mergequeue enqueue <job> [--by WHO] put a job a person accepted in its target's queue (FIFO).
                                      Records the approval against the exact head it
                                      was given for.
  mergequeue status [--json]          every queue, head first: position, state, the head
                                      each entry is holding and why anything is waiting
  mergequeue tick [--repo NWO] [--target REF] [--job ID]
                                      look at each queue's head: recheck the exact
                                      candidate against the current base, rerun the
                                      checks when the base has moved, merge it when the
                                      evidence and the approval still hold, and stop on
                                      a conflict or stale evidence
  mergequeue drop <job> [--why TEXT]  take a job out of its queue (merged, rejected,
                                      stopped, or being retried)

What it guarantees

  · Per repository and target branch. Two jobs for `main` are serialized; a job for
    `main` and one for `release/1.x` are in different queues and never wait for each
    other.
  · The target is the one the pull request is actually configured with, read from
    GitHub each time, not config.json's `base_branch`.
  · At the head of a queue the exact candidate commit is rechecked against the base
    as it is now. If the base moved, the checks run again on the combination. If the
    candidate moved, the evidence and the approval it came with are stale and the job
    stops rather than merging on trust.
  · An approval is tied to the head it was given for. The same guarded head keeps it;
    a new head asks for a fresh one.
  · Mutations (marking a PR ready, merging) go through the Factory GitHub App only.
    There is no personal-token fallback and no check bypass: without the App the job
    stops for a human instead.
  · Jobs that touch shared files (a changelog, a lockfile) take a lease on those paths
    across the whole repository, so they are sequenced. Jobs that touch none of them
    are never held up.

State lives in factory/jobs/.merge-queue/<owner>__<name>__<target>.json, one file per
queue, every change under a lock. Nothing here is written anywhere else, and nothing
runs unless config.json `merge_queue.enabled` is true.
"""

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

from factorylib import reviewed
from factorylib.approvals import load_approval, not_accepted
from factorylib.clock import now
from factorylib.gitrepo import git
from factorylib.install import HERE
from factorylib.mergepreview import load_job, merge_preview, pr_target, preview, preview_markdown, round_dir
from factorylib.queueapp import NoMutator, app_identity, merge_entry
from factorylib.queuestore import (
    BIN, BUSY_STATES, DONE_STATES, OPEN_STATES, REPO, all_queues, changing, claim_live, die, find_entry, head_of,
    lease_holder, open_entries, position, queue_path, read_leases, read_queue, release_leases, settings,
    take_leases, write_queue)


def new_entry(job, t, result, by=""):
    return {"job": job["id"], "pr": t.get("pr"), "repo": t.get("repo"), "target": t.get("target"),
            "head": t.get("head_sha"), "base": t.get("base_sha"),
            "approval": {"head": t.get("head_sha"), "by": by or (load_approval(job) or {}).get("by"),
                         "at": now(), "source": "human"},
            "evidence": evidence_of(job, t),
            "shared_paths": result.get("shared_paths") or [],
            "state": "queued", "attempts": 0, "claim": None,
            "enqueued_at": now(), "updated_at": now(), "note": ""}


def evidence_of(job, t):
    """What the gate already proved, and for which pair of commits."""
    checks = round_dir(job) / "merge-checks.md"
    if not checks.exists():
        checks = round_dir(job) / "checks.md"
    verdict, commit = None, None
    if checks.exists():
        for line in checks.read_text().splitlines()[:4]:
            if line.startswith("GATE:"):
                verdict = line.split(":", 1)[1].strip()
            elif line.startswith("COMMIT:"):
                commit = line.split(":", 1)[1].strip()
    return {"gate": verdict, "commit": commit, "base": t.get("base_sha"),
            "round": job.get("round"), "at": now(), "file": checks.name if checks.exists() else None}


def enqueue(job_id, by="", conf=None):
    conf = conf if conf is not None else HERE.read_config()
    job = load_job(job_id)
    where = job.get("worktree") or REPO
    result = preview(job, cwd=where, conf=conf)
    t = {k: result.get(k) for k in ("repo", "target", "source", "base_sha", "head_sha", "pr", "detail")}
    if not (t["repo"] and t["target"]):
        return {"ok": False, "reason": f"no target to queue for: {t['detail']}"}
    refused = not_accepted(job, t["head_sha"])
    with changing(queue_path(t["repo"], t["target"])):
        queue = read_queue(t["repo"], t["target"])
        entry = find_entry(queue["entries"], job["id"])
        if entry and entry["state"] in OPEN_STATES:
            if entry["head"] != t["head_sha"]:
                # The candidate moved while it waited: the approval and the evidence were
                # for the old head, so both are stale.
                entry.update(head=t["head_sha"], base=t["base_sha"], state="queued",
                             evidence=evidence_of(job, t), updated_at=now(),
                             note="the head changed while it was queued: it needs a fresh approval")
                entry["approval"] = None
                write_queue(queue)
            return {"ok": True, "queued": True, "entry": entry, "position": position(queue, job["id"]),
                    "reason": "already queued"}
        if refused:
            return {"ok": False, "reason": refused}
        entry = new_entry(job, t, result, by=by)
        if entry["state"] == "queued" and entry["evidence"]["gate"] not in ("PASS", None):
            entry["note"] = f"the gate says {entry['evidence']['gate']}"
        queue["entries"] = [e for e in queue["entries"] if e["job"] != job["id"]] + [entry]
        write_queue(queue)
        return {"ok": True, "queued": True, "entry": entry, "position": position(queue, job["id"])}


def drop(job_id, why="", state="dropped"):
    found = []
    for q in all_queues():
        if not find_entry(q["entries"], job_id):
            continue
        with changing(queue_path(q["repo"], q["target"])):
            queue = read_queue(q["repo"], q["target"])
            entry = find_entry(queue["entries"], job_id)
            if entry:
                entry.update(state=state, note=why or entry.get("note") or "", claim=None,
                             updated_at=now())
                write_queue(queue)
                found.append(f"{q['repo']} {q['target']}")
    release_leases(job_id)
    return found


def run_gate(job, target, cwd=None):
    """The repo's own checks on the *combination* of this candidate and the base as the
    base is now, written to the job's round folder as merge-checks.md (the gate's own
    `--merge` mode).

    The base is brought into the job's worktree with `--no-commit --no-ff`, so the
    branch's head never moves: the candidate stays exactly the commit that was
    approved, and the merge is undone before this returns. Nothing is pushed.
    """
    worktree = Path(job.get("worktree") or REPO)
    merged = git(worktree, "merge", "--no-commit", "--no-ff", f"origin/{target}")
    try:
        if merged.returncode != 0:
            return False, f"the base doesn't merge into the candidate: " \
                          f"{(merged.stdout or merged.stderr).strip()[-300:]}"
        res = subprocess.run([sys.executable, str(BIN / "gate"), job["id"], "--merge"],
                             cwd=str(cwd or REPO), capture_output=True, text=True)
        return res.returncode == 0, (res.stdout or res.stderr).strip()[-600:]
    finally:
        # Undo the merge whatever happened, so the candidate's head is untouched. Only a
        # merge that is actually in progress is aborted, and nothing untracked is removed:
        # a checks.sh that installed dependencies keeps them.
        if git(worktree, "rev-parse", "--verify", "--quiet", "MERGE_HEAD").returncode == 0:
            git(worktree, "merge", "--abort")


def target_mismatch(t):
    return t.get("mismatch")


def recheck(entry, conf=None):
    """Is this exact candidate still the thing that was approved and tested, and does it
    still merge into the base as the base is now?

    {"verdict": ready|moved|conflict|stale-evidence|blocked|error, "detail", ...}
    """
    job = load_job(entry["job"])
    where = job.get("worktree") or REPO
    t = pr_target(job, cwd=where)
    if target_mismatch(t):
        return {"verdict": "target-mismatch",
                "detail": f"{t['mismatch']}. Retarget the pull request or start a new job; "
                          "the queue won't merge into a branch the job wasn't built against.",
                "head": t.get("head_sha"), "base": t.get("base_sha")}
    if t.get("target") and entry.get("target") and t["target"] != entry["target"]:
        return {"verdict": "moved", "detail": f"the pull request now targets {t['target']}, not "
                                              f"{entry['target']}: it belongs in that queue",
                "target": t["target"], "head": t.get("head_sha")}
    if not t.get("head_sha"):
        return {"verdict": "error", "detail": f"no head commit to check: {t['detail']}"}
    if entry.get("head") and t["head_sha"] != entry["head"]:
        return {"verdict": "moved", "detail": f"the candidate moved from {entry['head'][:7]} to "
                                              f"{t['head_sha'][:7]} after it was queued; its approval "
                                              "and its checks were for the old commit",
                "head": t["head_sha"], "base": t.get("base_sha")}
    local = git(where, "rev-parse", "HEAD").stdout.strip()
    dirty = git(where, "status", "--porcelain").stdout.strip()
    why = reviewed.problem(job, t["head_sha"]) or (
        f"Factory's copy of the branch is at {local[:7]}, not {t['head_sha'][:7]}"
        if job.get("worktree") and local != t["head_sha"] else
        "the worktree has uncommitted changes" if job.get("worktree") and dirty else None)
    if why:
        return {"verdict": "stale-evidence", "detail": why, "head": t["head_sha"], "base": t.get("base_sha")}
    approval = entry.get("approval") or {}
    if not approval.get("head"):
        return {"verdict": "stale-evidence", "detail": "this candidate has no approval for its current "
                                                       "head; it needs a fresh one",
                "head": t["head_sha"], "base": t.get("base_sha")}
    if approval["head"] != t["head_sha"]:
        return {"verdict": "stale-evidence",
                "detail": f"the approval was given for {approval['head'][:7]}, the head is "
                          f"{t['head_sha'][:7]}: it needs a fresh approval",
                "head": t["head_sha"], "base": t.get("base_sha")}
    why = not_accepted(job, t["head_sha"])
    if why:
        return {"verdict": "stale-evidence", "detail": why, "head": t["head_sha"], "base": t.get("base_sha")}

    pv = merge_preview(t["base_sha"], t["head_sha"], cwd=where)
    if pv["state"] == "conflict":
        return {"verdict": "conflict", "detail": pv["detail"], "files": pv["files"],
                "head": t["head_sha"], "base": t.get("base_sha")}

    evidence = entry.get("evidence") or {}
    base_moved = evidence.get("base") != t.get("base_sha")
    if evidence.get("commit") and evidence["commit"] != t["head_sha"]:
        base_moved = True       # evidence for another commit is no evidence at all
    if base_moved:
        ok, out = run_gate(job, t["target"], cwd=REPO)
        fresh = evidence_of(job, t)
        if fresh.get("commit") != t["head_sha"]:
            ok, out = False, f"the checks ran on {str(fresh.get('commit'))[:7]}, not {t['head_sha'][:7]}"
        if not ok or fresh.get("gate") != "PASS":
            return {"verdict": "stale-evidence",
                    "detail": f"the base moved to {str(t.get('base_sha'))[:7]} and the checks no longer "
                              f"pass on the combination: {out.splitlines()[-1] if out else 'gate failed'}",
                    "head": t["head_sha"], "base": t.get("base_sha"), "evidence": fresh}
        return {"verdict": "ready", "detail": f"the base moved to {str(t.get('base_sha'))[:7]}; the checks "
                                              "were run again on the combination and pass",
                "head": t["head_sha"], "base": t.get("base_sha"), "evidence": fresh, "rechecked": True}
    if evidence.get("gate") != "PASS":
        return {"verdict": "stale-evidence", "detail": f"the gate's verdict is {evidence.get('gate')!r}, "
                                                       "not PASS", "head": t["head_sha"],
                "base": t.get("base_sha")}
    return {"verdict": "ready", "detail": f"{t['head_sha'][:7]} is approved, tested against "
                                          f"{str(t.get('base_sha'))[:7]} and merges cleanly",
            "head": t["head_sha"], "base": t.get("base_sha"), "rechecked": False}


def stop(entry, queue, why, state="stopped"):
    entry.update(state=state, note=why, claim=None, updated_at=now())
    write_queue(queue)
    release_leases(entry["job"])
    return {"job": entry["job"], "action": state, "detail": why}


def tick_queue(nwo, target, conf=None, merge=True):
    """One look at this queue's head."""
    conf = conf if conf is not None else HERE.read_config()
    with changing(queue_path(nwo, target)):
        queue = read_queue(nwo, target)
        entry = head_of(queue, conf)
        if entry is None:
            write_queue(queue)
            return {"repo": nwo, "target": target, "action": "empty", "detail": "nothing waiting"}
        if entry["state"] in BUSY_STATES and claim_live(entry, conf):
            return {"repo": nwo, "target": target, "job": entry["job"], "action": "busy",
                    "detail": f"a worker already has it ({entry['state']}, pid "
                              f"{(entry.get('claim') or {}).get('pid')})"}
        blocker = lease_holder(entry, conf)
        if blocker:
            entry.update(state="queued", updated_at=now(),
                         note=f"waiting for {blocker['job']}, which holds a shared file it changes")
            write_queue(queue)
            return {"repo": nwo, "target": target, "job": entry["job"], "action": "waiting",
                    "detail": entry["note"]}
        # Claim it before the lock is released: the recheck below can take a while (it
        # may rerun the repo's checks), and a second tick must leave it alone.
        entry.update(state="checking", updated_at=now(),
                     claim={"pid": os.getpid(), "host": socket.gethostname(), "at": now()})
        write_queue(queue)

    result = recheck(entry, conf)

    with changing(queue_path(nwo, target)):
        queue = read_queue(nwo, target)
        entry = find_entry(queue["entries"], entry["job"]) or entry
        verdict = result["verdict"]
        if result.get("evidence"):
            entry["evidence"] = result["evidence"]
        if result.get("head"):
            entry["head"] = result["head"]
        if result.get("base"):
            entry["base"] = result["base"]
        if verdict in ("conflict", "stale-evidence", "moved", "error", "target-mismatch"):
            retargeted = result.get("target") and result["target"] != target
            # A pull request now aimed at another branch belongs in that branch's queue, so
            # it leaves this one. Anything else stops here: a human decides, and `job merge`
            # turns that into needs-human with the reason.
            out = stop(entry, queue, result["detail"], state="dropped" if retargeted else "stopped")
            out.update(repo=nwo, target=target, verdict=verdict, files=result.get("files") or [])
            if retargeted:
                out["action"] = "requeue"
            return out
        blocker = take_leases(entry, conf)
        if blocker:
            entry.update(state="queued", updated_at=now(),
                         note=f"waiting for {blocker['job']}, which holds a shared file it changes")
            write_queue(queue)
            return {"repo": nwo, "target": target, "job": entry["job"], "action": "waiting",
                    "detail": entry["note"]}
        if not merge:
            entry.update(state="ready", updated_at=now(), note=result["detail"], claim=None)
            write_queue(queue)
            return {"repo": nwo, "target": target, "job": entry["job"], "action": "ready",
                    "verdict": verdict, "detail": result["detail"]}
        entry.update(state="merging", attempts=entry.get("attempts", 0) + 1, updated_at=now(),
                     claim={"pid": os.getpid(), "host": socket.gethostname(), "at": now()},
                     note=result["detail"])
        write_queue(queue)
        attempts, limit = entry["attempts"], settings(conf)["max_attempts"]

    try:
        outcome = merge_entry(entry, conf)
    except NoMutator as e:
        with changing(queue_path(nwo, target)):
            queue = read_queue(nwo, target)
            entry = find_entry(queue["entries"], entry["job"]) or entry
            out = stop(entry, queue, f"not merged: {e}")
            out.update(repo=nwo, target=target, verdict="no-mutator")
            return out

    with changing(queue_path(nwo, target)):
        queue = read_queue(nwo, target)
        entry = find_entry(queue["entries"], entry["job"]) or entry
        if outcome["ok"]:
            entry.update(state="merged", claim=None, updated_at=now(), note=outcome["reason"])
            write_queue(queue)
            release_leases(entry["job"])
            return {"repo": nwo, "target": target, "job": entry["job"], "action": "merged",
                    "detail": outcome["reason"]}
        if attempts >= limit:
            out = stop(entry, queue, f"{outcome['reason']} (gave up after {attempts} attempt(s))")
            out.update(repo=nwo, target=target, verdict="failed")
            return out
        entry.update(state="queued", claim=None, updated_at=now(),
                     note=f"attempt {attempts} of {limit} failed: {outcome['reason']}")
        write_queue(queue)
        release_leases(entry["job"])
        return {"repo": nwo, "target": target, "job": entry["job"], "action": "retry",
                "detail": entry["note"]}


def tick(nwo=None, target=None, job_id=None, conf=None, merge=True):
    conf = conf if conf is not None else HERE.read_config()
    if job_id:
        for q in all_queues():
            if find_entry(q["entries"], job_id):
                nwo, target = q["repo"], q["target"]
                break
        else:
            return [{"action": "empty", "detail": f"{job_id} isn't in a queue"}]
    queues = [(q["repo"], q["target"]) for q in all_queues()
              if (nwo in (None, q["repo"])) and (target in (None, q["target"]))]
    return [tick_queue(r, t, conf, merge=merge) for r, t in queues] or \
           [{"action": "empty", "detail": "no queues"}]


def status(conf=None):
    conf = conf if conf is not None else HERE.read_config()
    out = {"enabled": settings(conf)["enabled"], "queues": [], "leases": read_leases(),
           "app": app_identity(conf)}
    for q in all_queues():
        rows = []
        for i, e in enumerate(open_entries(q), 1):
            rows.append({"position": i, "job": e["job"], "pr": e.get("pr"), "state": e["state"],
                         "head": (e.get("head") or "")[:7], "base": (e.get("base") or "")[:7],
                         "approval": (e.get("approval") or {}).get("head", "")[:7],
                         "shared_paths": e.get("shared_paths") or [], "attempts": e.get("attempts", 0),
                         "note": e.get("note") or ""})
        done = [{"job": e["job"], "state": e["state"], "note": e.get("note") or ""}
                for e in q["entries"] if e["state"] in DONE_STATES]
        out["queues"].append({"repo": q["repo"], "target": q["target"], "waiting": rows, "finished": done})
    return out


def render_status(data):
    lines = [f"merge queue: {'on' if data['enabled'] else 'off (config.json merge_queue.enabled)'}",
             f"mutations:   {'ok, ' if data['app']['ok'] else 'NOT READY — '}{data['app']['detail']}"]
    if not data["queues"]:
        lines.append("no queues yet")
    for q in data["queues"]:
        lines.append(f"\n{q['repo']} → {q['target']}")
        if not q["waiting"]:
            lines.append("  (nothing waiting)")
        for r in q["waiting"]:
            lines.append(f"  {r['position']}. {r['job']}" + (f" PR #{r['pr']}" if r["pr"] else "")
                         + f"  {r['state']}  head {r['head']} base {r['base']}"
                         + (f"  approval {r['approval']}" if r["approval"] else "  no approval")
                         + (f"  shared: {', '.join(r['shared_paths'])}" if r["shared_paths"] else ""))
            if r["note"]:
                lines.append(f"     {r['note']}")
        for r in q["finished"][-3:]:
            lines.append(f"  · {r['job']}: {r['state']}" + (f" — {r['note']}" if r["note"] else ""))
    return "\n".join(lines)


def main(argv):
    args = list(argv)
    if not args or args[0] in {"-h", "--help"}:
        print(__doc__.strip())
        return 0
    cmd, args = args[0], args[1:]
    opts = {"--json": False, "--by": "", "--why": "", "--repo": None, "--target": None,
            "--job": None, "--no-merge": False}
    rest = []
    while args:
        a = args.pop(0)
        if a in ("--json", "--no-merge"):
            opts[a] = True
        elif a in opts and args:
            opts[a] = args.pop(0)
        elif a.startswith("-"):
            die(f"bad option {a}")
        else:
            rest.append(a)

    if cmd == "preview" and len(rest) == 1:
        result = preview(rest[0])
        print(json.dumps(result, indent=2) if opts["--json"]
              else preview_markdown(result))
        return 0 if result["preview"]["state"] in ("clean", "unsupported", "unknown") else 1
    if cmd == "enqueue" and len(rest) == 1:
        out = enqueue(rest[0], by=opts["--by"])
        print(json.dumps(out, indent=2) if opts["--json"] else
              (f"{rest[0]}: position {out['position']} in {out['entry']['repo']} → "
               f"{out['entry']['target']}" + (f" ({out['entry']['note']})" if out["entry"].get("note") else "")
               if out["ok"] else f"{rest[0]}: {out['reason']}"))
        return 0 if out["ok"] else 1
    if cmd == "status" and not rest:
        data = status()
        print(json.dumps(data, indent=2) if opts["--json"] else render_status(data))
        return 0
    if cmd == "tick" and not rest:
        results = tick(opts["--repo"], opts["--target"], opts["--job"], merge=not opts["--no-merge"])
        print(json.dumps(results, indent=2) if opts["--json"] else
              "\n".join(f"{r.get('job', '-')}: {r['action']} — {r['detail']}" for r in results))
        return 0 if all(r["action"] not in ("stopped", "dropped") for r in results) else 1
    if cmd == "drop" and len(rest) == 1:
        found = drop(rest[0], why=opts["--why"])
        print(f"{rest[0]}: taken out of " + (", ".join(found) if found else "no queue"))
        return 0
    die(f"bad arguments: {cmd} {' '.join(rest)}\n\n{__doc__.strip()}", 2)
