"""Coordinator-only staging of reviewed member commits on a group ref.

This module never checks out a branch, contacts a remote, or writes main.
A caller must independently verify its member approval and gate at `head`
before integrating. Publishing and review of the group PR are separate.
"""
import hashlib
import json
import os
import stat
import re
from pathlib import Path

from factorylib import delivery_store, gitrepo, isolate, reviewed, verdicts
from factorylib.clock import now
from factorylib.files import read_json, write
from factorylib.jobfile import JOB_ID
from factorylib.schema import setting


GROUP_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
OID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")


class DeliveryError(RuntimeError):
    pass


def require_oid(text):
    if not isinstance(text, str) or not OID.fullmatch(text):
        raise DeliveryError("An exact commit ID is required.")
    return text


def ref_for(group):
    if not isinstance(group, str) or len(group) > 96 or not GROUP_ID.fullmatch(group):
        raise DeliveryError("Invalid group ID.")
    return f"refs/heads/factory/groups/{group}"


def git(root, *args, **how):
    if delivery_store.enabled(root):
        result = delivery_store.run_git(delivery_store.repository(root), *args,
                                        input=how.get("stdin"), text=True, capture_output=True)
        if how.get("check", True) and result.returncode:
            raise DeliveryError(result.stderr.strip())
        return result
    return gitrepo.git(root, *args, **{"check": True, "error": DeliveryError, "timeout": 60, **how})


def commit_id(root, expr):
    return require_oid(git(root, "rev-parse", "--verify", expr + "^{commit}").stdout.strip())


def integrate(root, group, *, base, expected, member_ref, head, prepare=None):
    """CAS a group branch from expected to a reviewed member integration.

    base: exact commit the group was created from, not a branch supplied by an agent.
    expected: current group head, or None for an initial group update.
    member_ref: full Factory member head ref, not a group or product ref.
    head: exact reviewed member commit. A moved branch is refused, including no-ops.
    """
    ref = ref_for(group)
    base, head = require_oid(base), require_oid(head)
    if member_ref.startswith("refs/heads/factory/groups/") or not re.fullmatch(
            r"refs/heads/factory/[a-z0-9]+(?:-[a-z0-9]+)*", member_ref):
        raise DeliveryError("The member must be a standalone Factory work branch.")
    if commit_id(root, member_ref) != head:
        raise DeliveryError("The member branch moved. Review its new head first.")
    if commit_id(root, base) != base or git(root, "merge-base", "--is-ancestor", base,
                                           head, check=False).returncode:
        raise DeliveryError("The member is not based on this group's pinned project history.")
    before = git(root, "show-ref", "--verify", "--hash", ref, check=False)
    if before.returncode not in (0, 1, 128):
        raise DeliveryError("Could not read the group branch.")
    actual = require_oid(before.stdout.strip()) if before.returncode == 0 else None
    if expected is not None:
        require_oid(expected)
    if actual != expected:
        raise DeliveryError("The group branch moved. Refresh and review its current head.")
    start = actual or base
    if git(root, "merge-base", "--is-ancestor", base, start, check=False).returncode:
        raise DeliveryError("The group ref no longer contains the pinned base.")
    noop = actual and git(root, "merge-base", "--is-ancestor", head, actual,
                          check=False).returncode == 0
    if noop:
        after = actual
    else:
        result = git(root, "merge-tree", "--write-tree", "--no-messages", start, head, check=False)
        if result.returncode == 1:
            raise DeliveryError("The member conflicts with the group. Resolve and review it before integrating.")
        if result.returncode:
            raise DeliveryError("Git could not compute the group integration.")
        tree = require_oid(result.stdout.strip())
        after = require_oid(git(root, "commit-tree", tree, "-p", start, "-p", head,
                                stdin=f"Integrate reviewed member into group {group}\n").stdout.strip())
    if prepare:
        prepare(after)
    updates = f"verify {member_ref} {head}\n"
    updates += f"verify {ref} {actual}\n" if noop else f"update {ref} {after} {actual or '0' * len(base)}\n"
    if git(root, "update-ref", "--stdin", stdin=updates, check=False).returncode:
        raise DeliveryError("A branch moved during integration. Refresh and retry without force.")
    return after


def publish_decision(*, repo, group, head, required_members, integrated_members,
                     goal, required_checks, reports, approver, human_required,
                     human=None):
    """Evaluate a trusted coordinator snapshot; do not publish anything here.

    Reports are independent results of one parallel pass against the combined
    head, supplied by the coordinator. The broker must authenticate publishing
    requests and revalidate the evidence against its own current state.
    """
    ref_for(group)
    require_oid(head)
    if not isinstance(repo, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise DeliveryError("An explicit GitHub repository is required.")
    if type(human_required) is not bool:
        raise DeliveryError("The guarded classification must be known.")
    scope = {"repo": repo, "group": group, "head": head}
    def scoped(evidence):
        return isinstance(evidence, dict) and all(evidence.get(k) == v for k, v in scope.items())

    if not required_members or set(required_members) - set(integrated_members):
        return "hold", "Not all required member jobs are integrated on the group branch."
    if not scoped(goal) or goal.get("status") != "pass":
        return "hold", "The group goal has not passed acceptance on this exact head."
    if not required_checks or len(set(required_checks)) != len(required_checks):
        return "hold", "The required parallel checks have not been defined."
    by_check = {}
    for report in reports:
        if not scoped(report) or report.get("name") not in required_checks:
            continue
        by_check.setdefault(report["name"], []).append(report)
    if any(len(by_check.get(k, ())) != 1 or by_check[k][0].get("status") != "pass"
           for k in required_checks):
        return "hold", "The exact group head is missing an unambiguous pass for every required check."
    if not scoped(approver) or approver.get("decision") not in ("app", "human"):
        return "hold", "The approver has not passed this exact group head."
    if human_required or approver["decision"] == "human":
        if not scoped(human) or human.get("decision") != "accept":
            return "needs_human", "An authorized maintainer must approve this exact group head."
    return "app_publish", "The Factory App may publish this group branch; merging still requires the PR checks."


# ---- Evidence ledger ------------------------------------------------------------------
#
# Every result about a group is recorded against one exact repository, group and head, in
# factory/groups/<id>/delivery.json. The ledger belongs to the head it was written at: the
# first write after the group branch moved starts it again, so a changed head invalidates
# the goal, every check, the approver and any maintainer approval at once. Nothing here
# publishes anything; publish_decision() turns the ledger into hold / needs_human /
# app_publish.

KINDS = ("goal", "check", "approver", "human")


def ledger_file(root, group):
    ref_for(group)
    if delivery_store.enabled(root):
        return delivery_store.evidence(root, "delivery-ledgers", group)
    return Path(root) / "factory" / "groups" / group / "delivery.json"


def tip(root, group):
    """The group branch's current commit, or None before any member is integrated."""
    res = git(root, "rev-parse", "--verify", "-q", ref_for(group) + "^{commit}", check=False)
    return require_oid(res.stdout.strip()) if res.returncode == 0 else None


def read_ledger(root, group):
    try:
        data = json.loads(ledger_file(root, group).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def record(root, group, kind, *, repo, head=None, name=None, status=None, decision=None, by=None,
           detail=""):
    """Record one result against the group's current head. `head`, when given, is the head the
    caller looked at or checked: a moved branch refuses the write instead of stamping a result
    onto a commit nobody examined."""
    if kind not in KINDS:
        raise DeliveryError(f"Unknown evidence {kind!r}.")
    if delivery_store.enabled(root) and delivery_store.evidence(root, "publications", group).exists():
        raise DeliveryError("Resolve the pending publication before changing evidence")
    current = tip(root, group)
    if current is None:
        raise DeliveryError("No member is integrated into this group yet.")
    if head is not None and require_oid(head) != current:
        raise DeliveryError(f"The group branch is at {current[:7]}, not {head[:7]}: its head moved. "
                            "Look at the current head first.")
    ledger = read_ledger(root, group)
    if ledger.get("head") != current:  # a head change invalidates everything recorded before
        ledger = {"head": current, "goal": None, "reports": [], "approver": None, "human": None}
    entry = {"repo": repo, "group": group, "head": current, "detail": str(detail)[:4000]}
    if kind == "goal":
        entry["status"] = status
        ledger["goal"] = entry
    elif kind == "check":
        if not name:
            raise DeliveryError("A check needs a name.")
        entry.update(name=name, status=status)
        ledger["reports"] = [r for r in ledger.get("reports", []) if r.get("name") != name] + [entry]
    elif kind == "approver":
        entry["decision"] = decision
        ledger["approver"] = entry
    else:
        entry.update(decision="accept", by=by)
        ledger["human"] = entry
    path = ledger_file(root, group)
    write(path, json.dumps(ledger, indent=2), private=delivery_store.enabled(root))
    return entry


def snapshot(root, group, *, repo, required_members, integrated_members, required_checks,
             human_required, head):
    """{head, state, reason, stale}: what publish_decision() makes of the ledger now. A ledger
    written at another head is stale and counts as nothing."""
    if head is None:
        return {"head": None, "state": "hold", "stale": False,
                "reason": "No member is integrated into this group yet."}
    ledger = read_ledger(root, group)
    stale = bool(ledger) and ledger.get("head") != head
    live = {} if stale else ledger
    state, reason = publish_decision(
        repo=repo, group=group, head=head, required_members=list(required_members),
        integrated_members=list(integrated_members), goal=live.get("goal"),
        required_checks=list(required_checks), reports=live.get("reports") or [],
        approver=live.get("approver"), human_required=human_required, human=live.get("human"))
    return {"head": head, "state": state, "reason": reason, "stale": stale,
            "published": live.get("published"), "merged": live.get("merged")}


def contains(root, head, member):
    """Whether this member job's reviewed commit is part of the group commit `head`. A job
    with no recorded integration, or a commit git doesn't have, isn't."""
    commit = ((member or {}).get("integrated") or {}).get("head")
    return bool(commit and OID.fullmatch(str(commit)) and git(
        root, "merge-base", "--is-ancestor", commit, require_oid(head), check=False).returncode == 0)


def awaiting_merge(ledger):
    """Whether a published group still has something to do about its pull request: see it
    merge, or finish the members after it did."""
    return bool(ledger.get("published")) and not (ledger.get("merged") or {}).get("finished")


def mark_merged(root, group, head, *, number, commit, finished=False):
    """The group's published PR merged at exactly this head. Only a head that was published.
    `finished` is set once every member in it is merged too: until then, reconciling again
    picks up where it stopped."""
    ledger = read_ledger(root, group)
    pub = ledger.get("published") or {}
    if not pub or pub.get("head") != require_oid(head) or pub.get("number") != number:
        raise DeliveryError("That merge is not of a head this group published.")
    at = (ledger.get("merged") or {}).get("at") or now()
    ledger["merged"] = {"number": number, "head": head, "commit": commit, "at": at, "finished": finished}
    path = ledger_file(root, group)
    write(path, json.dumps(ledger, indent=2), private=delivery_store.enabled(root))


def mark_published(root, group, head, *, number, url, target, members=None):
    """Remember that this exact head is on GitHub as the group's one PR, so asking again
    changes nothing. A head that moved since is refused: that publication is not this head."""
    current = tip(root, group)
    ledger = read_ledger(root, group)
    if current != require_oid(head) or ledger.get("head") != current:
        raise DeliveryError("The group branch moved since it was published; its evidence starts again.")
    ledger["published"] = {"head": head, "number": number, "url": url,
                           "at": now(), "target": target}
    if members is not None:
        ledger["published"]["members"] = sorted(members)
    path = ledger_file(root, group)
    write(path, json.dumps(ledger, indent=2), private=delivery_store.enabled(root))


def verify_published_target(root, group, published, target):
    """Fill a legacy target after the broker has verified this exact PR."""
    ledger = read_ledger(root, group)
    if ledger.get("published") != published or ledger.get("head") != published.get("head"):
        raise DeliveryError("The publication ledger changed during verification.")
    ledger["published"] = {**published, "target": target}
    write(ledger_file(root, group), json.dumps(ledger, indent=2), private=delivery_store.enabled(root))


def integration_path(conf, repo, job):
    if not JOB_ID.fullmatch(job["id"]):
        raise DeliveryError("Invalid member job ID")
    return isolate.approvals_dir(conf, repo) / "integrations" / (job["id"] + ".json")


def integration_record(conf, repo, job, group):
    member = job.get("delivery") or {}
    done = job.get("integrated") or {}
    return {"repo": repo, "job": job["id"], "issue": job["issue"], "group": group,
            "base": member.get("base"), "target": job.get("target_branch") or setting(conf, "base_branch"),
            "round": job["round"], "head": done.get("head"), "after": done.get("group_head")}


def record_integration(conf, repo, job, group):
    path = integration_path(conf, repo, job)
    for directory in (path.parent.parent, path.parent):
        isolate.ensure_store(directory)
        if isolate.own_private_dir(directory, os.getuid()):
            raise DeliveryError("Integration records must be coordinator-private")
    write(path, json.dumps(integration_record(conf, repo, job, group)), private=True)


def verified_integration(root, conf, repo, group, job, head):
    """Only a coordinator-recorded integration can satisfy App publication."""
    try:
        path = integration_path(conf, repo, job)
        if isolate.own_private_dir(path.parent, os.getuid()):
            return False
        st = path.lstat()
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                or st.st_mode & 0o077 or st.st_nlink != 1):
            return False
        record = read_json(path)
        expected = integration_record(conf, repo, job, group["id"])
        delivery = group["governance"]["delivery"]
        after = expected["after"]
        if delivery_store.enabled(root):
            txn = read_json(delivery_store.evidence(root, "transactions", job["id"])) or {}
            if any(txn.get(k) != v for k, v in expected.items()) or not txn.get("start"):
                return False
            if txn["start"] != job["delivery"].get("start") or (reviewed.record(job) or {}).get("head") != expected["head"]:
                return False
            if reviewed.problem(job, expected["head"], accepted=False):
                return False
            for ancestor in (txn["start"], expected["base"]):
                if not OID.fullmatch(str(ancestor)) or git(root, "merge-base", "--is-ancestor",
                                                          ancestor, expected["head"], check=False).returncode:
                    return False
            if txn.get("before") != after:
                parents = git(root, "show", "-s", "--format=%P", after, check=False)
                if parents.returncode or parents.stdout.split() != [txn.get("before") or expected["base"], expected["head"]]:
                    return False
            decision = txn.get("decision")
            if not isinstance(decision, str) or hashlib.sha256(decision.encode()).hexdigest() != txn.get("decision_sha256"):
                return False
            if txn.get("receipt") is None and (verdicts.first_line(decision) != "APPROVE" or verdicts.problem("approver", decision)):
                return False
            if txn.get("receipt") is not None:
                receipt = read_json(delivery_store.evidence(root, "member-integrations", job["id"])) or {}
                context = receipt.get("context") or {}
                if (receipt.get("consumed") is not True or receipt.get("receipt") != txn["receipt"]
                        or receipt.get("after") != after or receipt.get("repo") != repo
                        or receipt.get("decision") != decision or not receipt.get("by")
                        or type(receipt.get("integrated_at")) not in (int, float)
                        or any(context.get(k) != txn.get(k) for k in ("job", "issue", "group", "base", "target", "head", "round"))
                        or context.get("group_before") != txn.get("before")
                        or context.get("stage_at") != txn.get("stage_at")
                        or context.get("decision_sha256") != txn.get("decision_sha256")):
                    return False
        return bool(record == expected and expected["base"] == delivery["base"]
                    and (job.get("delivery") or {}).get("group") == group["id"]
                    and any(m.get("job") == job["id"] and m.get("issue") == job["issue"]
                            for m in group["members"])
                    and OID.fullmatch(str(after))
                    and contains(root, after, job)
                    and git(root, "merge-base", "--is-ancestor", after, head, check=False).returncode == 0)
    except (OSError, ValueError, KeyError, DeliveryError):
        return False
