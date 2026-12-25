"""What a person or the approver approved: one exact head, and why it may need a person.

    load_approval(job), save_approval(job, approval), retire_approval(job, why)
    guarded_reasons(job, head), guard_problem(job, head, approval), review_missing(job, head)
    not_accepted(job, head)     why no person's Accept covers merging this head
    approval_problem(job)       why decision.md can't be acted on
"""

import fnmatch
import hashlib
import json
import os
import re
import stat
from pathlib import Path

from factorylib import cli, delivery_store, group_delivery, groupstore, isolate, reviewed, verdicts
from factorylib.files import read_json, write
from factorylib.agentfiles import header
from factorylib.clock import now
from factorylib.github import app_repo, gh_json, operator
from factorylib.jobfile import FULL_SHA
from factorylib.jobstore import job_dir, target_of
from factorylib.project import APP_MODE, BASE, BY_REVIEW, CONFIG, GUARDED_PATHS, REPO
from factorylib.schema import setting
from factorylib.transitions import Refused, delivery_of, require
from factorylib.worktrees import git

SHA = re.compile(r"^[0-9a-f]{7,40}$")


def approval_problem(job):
    """Why decision.md isn't an approval Factory can act on, or None."""
    path = job_dir(job["id"]) / "decision.md"
    text = path.read_text(errors="replace") if path.exists() else ""
    if verdicts.first_line(text) != "APPROVE":
        return "decision.md doesn't start with APPROVE"
    why = verdicts.problem("approver", text)
    return f"decision.md can't be used: {why}" if why else None


NO_FALLBACK = ("Factory doesn't fall back to a personal token for PR creation or merges, "
               "so nothing was merged.")


def approval_path(job):
    """In app mode approvals live in the coordinator's own store, outside the repo
    and out of the agents' reach (factory/bin/isolate checks that); otherwise in
    the job folder."""
    if APP_MODE:
        return isolate.approvals_dir(CONFIG, app_repo()) / f"{job['id']}.json"
    return job_dir(job["id"]) / "approval.json"


def member_approval_path(job):
    require(APP_MODE, "member approval requires App isolation")
    store = isolate.ensure_store(isolate.approvals_dir(CONFIG, app_repo()))
    require(not isolate.own_private_dir(store, os.getuid()), "member approval store is not private")
    records = isolate.ensure_store(store / "member-integrations")
    require(not isolate.own_private_dir(records, os.getuid()), "member approval records are not private")
    return records / f"{job['id']}.json"


def member_context(job, head, before, decision=None):
    member = delivery_of(job)
    if decision is None:
        decision = (job_dir(job["id"]) / "decision.md").read_text(errors="replace")
    return {"issue": job["issue"], "job": job["id"], "group": member["group"], "head": head,
            "base": member["base"], "target": target_of(job), "group_before": before,
            "round": job["round"], "stage_at": job.get("stage_at"),
            "decision_sha256": hashlib.sha256(decision.encode()).hexdigest()}


def load_member_approval(job):
    path = member_approval_path(job)
    if not os.path.lexists(path):
        return None
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
            and not st.st_mode & 0o077 and st.st_nlink == 1,
            "member approval must be a private coordinator-owned regular file")
    record = read_json(path)
    require(isinstance(record, dict), "unreadable member approval")
    return record


def member_receipt_used(job, receipt):
    return member_approval_path(job).with_name(f"member-receipt-{receipt}.json").exists()


def save_member_approval(job, record):
    path = member_approval_path(job)
    previous = load_member_approval(job)
    if previous and previous.get("receipt") != record["receipt"]:
        archive = path.with_name(f"member-receipt-{previous['receipt']}.json")
        write(archive, json.dumps(previous, indent=2), private=True)
    write(path, json.dumps(record, indent=2), private=True)


def valid_member_approval(job, record, *, completed=False):
    """Check the protected consumption against the exact integration and escalation."""
    if (not isinstance(record, dict) or record.get("consumed") is not True
            or type(record.get("integrated_at")) not in (int, float)):
        return False
    context = record.get("context") or {}
    done = job.get("integrated") or {}
    member = delivery_of(job)
    if not member or record.get("repo") != app_repo() or not record.get("by") or not record.get("receipt"):
        return False
    decision = record.get("decision") if delivery_store.enabled(REPO) else None
    if delivery_store.enabled(REPO) and (not isinstance(decision, str) or
            hashlib.sha256(decision.encode()).hexdigest() != job.get("delivery_decision_sha256")):
        return False
    expected = member_context(job, done.get("head"), context.get("group_before"), decision)
    if completed:
        if job.get("stage_at") != record["integrated_at"]:
            return False
        expected["stage_at"] = context.get("stage_at")
    group = groupstore.load(REPO, member["group"])
    if not group or groupstore.delivery_mode(group) != "group" or group["governance"]["delivery"]["base"] != member["base"]:
        return False
    gov = group["governance"]
    target = gov.get("target_branch") or gov["delivery"].get("target_branch") or target_of(job)
    tip = group_delivery.tip(REPO, member["group"])
    after = record.get("after")
    before = context.get("group_before")
    if not group_delivery.OID.fullmatch(str(after)):
        return False
    if before != after:
        parents = group_delivery.git(REPO, "show", "-s", "--format=%P", after, check=False)
        if parents.returncode or parents.stdout.split() != [before or member["base"], done.get("head")]:
            return False
    return bool(context == expected and isinstance(record.get("decision"), str)
                and hashlib.sha256(record["decision"].encode()).hexdigest() == expected["decision_sha256"]
                and target == BASE == expected["target"]
                and any(m.get("job") == job["id"] or (not m.get("job") and m.get("issue") == job["issue"])
                        for m in group["members"])
                and done.get("group") == member["group"] and done.get("group_head") == after
                and tip
                and (tip == after or (group_delivery.git(
                    REPO, "merge-base", "--is-ancestor", after, tip, check=False).returncode == 0))
                and group_delivery.contains(REPO, after, job))


def load_approval(job):
    """The live approval, or None. An unreadable or partial one approves nothing."""
    p = approval_path(job)
    if not p.exists():
        return None
    try:
        a = json.loads(p.read_text())
    except ValueError:
        return None
    if not isinstance(a, dict) or a.get("kind") not in {"accept", "auto"} or not FULL_SHA.match(str(a.get("head", ""))):
        return None
    if a["kind"] == "accept" and not (job_dir(job["id"]) / "accept.md").exists():
        return None
    return a


def save_approval(job, approval):
    p = approval_path(job)
    if APP_MODE:
        isolate.ensure_store(p.parent)
    approval.setdefault("pr", job.get("pr"))
    write(p, json.dumps(approval, indent=2) + "\n", private=APP_MODE)


def retire_approval(job, why):
    """End the live approval and Accept note, kept for the record."""
    d = job_dir(job["id"])
    k = len(list(d.glob("accept-retired-*.md")) + list(d.glob("approval-retired-*.json"))) + 1
    if approval_path(job).exists():
        try:
            data = json.loads(approval_path(job).read_text())
        except ValueError:
            data = {"unreadable": True}
        data["retired"] = {"at": now(), "why": why}
        keep = approval_path(job).with_name(f"{job['id']}-retired-{k}.json") if APP_MODE else \
            d / f"approval-retired-{k}.json"
        write(keep, json.dumps(data, indent=2) + "\n", private=APP_MODE)
        approval_path(job).unlink()
    if (d / "accept.md").exists():
        (d / "accept.md").rename(d / f"accept-retired-{k}.md")


def guarded_reasons(job, head):
    """Why this work is guarded (deploy, CI, migrations, Factory's own checks, high
    risk), if it is. Unsure counts as guarded."""
    d = job_dir(job["id"])
    reasons = []
    for path in sorted(d.glob("approver-decision-*.md")) + [d / "decision.md"]:
        if path.exists():
            g = header(path).get("GUARDED")
            if g and g.lower() not in {"no", "none"}:
                reasons.append(f"the approver marked it guarded: {g}")
                break
    if (job.get("intake") or {}).get("risk") == "high":
        reasons.append("intake rated it high risk")
    try:
        require(Path(job["worktree"]).exists(), "the job's worktree is gone")
        target = target_of(job)
        git(job, "fetch", "origin", target, job["branch"])
        files = git(job, "diff", "--name-only", f"origin/{target}...{head}").stdout.split()
    except (Refused, OSError) as e:
        return reasons + [f"Factory couldn't list the files it changes ({e})"]
    hits = sorted({f for f in files if any(fnmatch.fnmatch(f, p) for p in GUARDED_PATHS)})
    if hits:
        reasons.append("it changes " + ", ".join(hits[:8]) + (f" and {len(hits) - 8} more" if len(hits) > 8 else ""))
    return reasons


def review_missing(job, head):
    """None when an approver's GitHub review approves this exact head, else why not. Read live
    from GitHub: each person's latest deciding review counts, and never the PR author's own."""
    approvers = {a.lower() for a in setting(CONFIG, "github.approvers") if isinstance(a, str) and a}
    if not approvers:
        return "config.json github.approvers names nobody who may approve it"
    try:
        pr = gh_json("pr", "view", str(job["pr"]), "--json", "author,reviews")
    except (Refused, ValueError) as e:
        return f"Factory couldn't read the PR's reviews ({e})"
    latest = {}
    for r in pr.get("reviews") or []:  # oldest first
        if r.get("state") in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
            latest[str((r.get("author") or {}).get("login") or "").lower()] = r
    for login in approvers - {str((pr.get("author") or {}).get("login") or "").lower()}:
        r = latest.get(login) or {}
        if r.get("state") == "APPROVED" and (r.get("commit") or {}).get("oid") == head:
            return None
    return (f"no approver ({', '.join(sorted(approvers))}) has approved head {head[:7]} in a GitHub review of "
            f"PR #{job['pr']}")


def guard_problem(job, head, approval):
    """Why guarded work may not merge at this head yet, or None."""
    reasons = guarded_reasons(job, head)
    if not reasons:
        return None
    if BY_REVIEW:
        missing = review_missing(job, head)
        return f"This is guarded work ({'; '.join(reasons)}), and {missing}." if missing else None
    if (approval or {}).get("guarded"):
        return None
    return "This is guarded work, so it needs its guarded step approved too: " + "; ".join(reasons) + "."


def not_accepted(job, head):
    """Why no person's Accept covers merging this head, or None. The approver's yes is never one."""
    approval = load_approval(job)
    if not approval or approval["kind"] != "accept" or approval.get("pr") != job["pr"]:
        return f"No person has accepted PR #{job['pr']} yet, and the approver's yes alone never merges it."
    if not reviewed.reaches(job, head, approval["head"]):
        return (f"PR #{job['pr']}'s head moved to {str(head)[:7]} after head {approval['head'][:7]} was accepted. "
                "A new push needs a fresh Accept.")
    return guard_problem(job, head, approval)


def actor():
    """Who acted: you, the person who signed in to the board with GitHub, or the Tailscale user it names."""
    via = os.environ.get("FACTORY_ACTOR", "").strip()
    if via and os.environ.get("FACTORY_ACTOR_GITHUB_ID") and cli.started_by_board():
        return f"@{os.environ['FACTORY_ACTOR_GITHUB']} (signed in with GitHub on the board)"
    return f"@{operator()}" + (f" (on the board, as {via})" if via else "")




def blocked(job, what, why, nxt):
    """Record, on the job, exactly what stopped it and what to do next.

    A person pressing Accept is owed the truth: the board reads this back onto the
    card, so a click that could not do what it said never looks as if it did."""
    job["blocked"] = {"what": what, "why": why, "next": nxt, "at": now(),
                      "head": (job.get("accepted") or {}).get("head")}
    return job["blocked"]
