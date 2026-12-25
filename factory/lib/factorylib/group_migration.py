"""Owner-attested recovery of completed legacy App delivery integrations.

Migration never treats the old Git ref, job files or ledger as authority. The
owner supplies a separately verified snapshot and the existing private
integration and founder records must agree with it.
"""
import fnmatch
import hashlib
import json
import os
import stat
from pathlib import Path

from factorylib import delivery_store, group_delivery, groupstore, isolate, jobfile, jobstore, reviewed, verdicts
from factorylib.files import read_json, write
from factorylib.github import app_call, app_repo, isolation_problems, isolation_text
from factorylib.schema import setting
from factorylib.transitions import Refused, require


def attestation(root, filename):
    path = Path(filename).expanduser().absolute()
    if path.resolve() != path or delivery_store.private(root) not in path.parents:
        raise Refused("Migration evidence must be inside the private coordinator store")
    st = path.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077
            or st.st_nlink != 1 or isolate.own_private_dir(path.parent, os.getuid())):
        raise Refused("Migration evidence must be a private owner-controlled regular file")
    raw = path.read_bytes()
    data = json.loads(raw)
    require(isinstance(data, dict), "Invalid migration evidence")
    return data, hashlib.sha256(raw).hexdigest()


def private_record(path):
    if not os.path.lexists(path):
        return None
    st = path.lstat()
    require(path.resolve() == path and stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
            and st.st_nlink == 1 and not st.st_mode & 0o077
            and not isolate.own_private_dir(path.parent, os.getuid()), "Unsafe original protected record")
    return read_json(path)


def validate_member(root, conf, repo, gid, base, target, before, item):
    job = item["job"]
    require(not jobfile.problem(job) and job["stage"] in {"integrated", "merged"},
            "An active or invalid legacy job needs explicit revalidation")
    member = job.get("delivery") or {}
    done = job.get("integrated") or {}
    head = group_delivery.require_oid(done.get("head"))
    after = group_delivery.require_oid(done.get("group_head"))
    start = group_delivery.require_oid(member.get("start"))
    require(member.get("group") == gid == done.get("group") and member.get("base") == base
            and job.get("target_branch") == target and (reviewed.record(job) or {}).get("head") == head
            and not reviewed.problem(job, head, accepted=False), "Legacy member context differs")
    gate = item.get("gate")
    require(gate == {"round": job["round"], "COMMIT": head, "GATE": "PASS"}
            and job.get("reviews") and all(v == "PASS" for v in job["reviews"].values()),
            "Independently verified gate and reviews are required")
    record = private_record(group_delivery.integration_path(conf, repo, job))
    require(record == group_delivery.integration_record(conf, repo, job, gid),
            "Existing protected integration record differs or is missing")
    # The old clone is only an object source. Every imported object is verified.
    delivery_store.import_pack(root, root, after)
    for ancestor in (base, start):
        require(group_delivery.git(root, "merge-base", "--is-ancestor", ancestor, head, check=False).returncode == 0,
                "Legacy member ancestry differs")
    if before != after:
        parents = group_delivery.git(root, "show", "-s", "--format=%P", after).stdout.split()
        require(parents == [before or base, head], "Legacy integration parent chain differs")
    else:
        require(group_delivery.git(root, "merge-base", "--is-ancestor", head, after, check=False).returncode == 0,
                "Legacy no-op does not contain the member")
    decision = item["decision"]
    require(isinstance(decision, str), "Missing verified decision")
    digest = hashlib.sha256(decision.encode()).hexdigest()
    receipt_path = delivery_store.private(root) / "member-integrations" / (job["id"] + ".json")
    receipt = private_record(receipt_path)
    txn = {**record, "before": before, "start": start, "decision": decision,
           "decision_sha256": digest, "receipt": None, "stage_at": item.get("stage_at")}
    files = group_delivery.git(root, "diff", "--name-only", "-z", start + "..." + head).stdout.split("\0")
    guarded = any(fnmatch.fnmatch(path, pattern) for path in files if path
                  for pattern in setting(conf, "github.guarded_paths"))
    if guarded or os.path.lexists(receipt_path):
        context = (receipt or {}).get("context") or {}
        require(receipt and receipt.get("consumed") is True and receipt.get("receipt") and receipt.get("by")
                and receipt.get("repo") == repo and receipt.get("after") == after
                and receipt.get("decision") == decision and context.get("decision_sha256") == digest
                and context.get("group_before") == before
                and all(context.get(k) == txn[k] for k in ("job", "issue", "group", "base", "target", "head", "round"))
                and verdicts.first_line(decision) == "ESCALATE" and not verdicts.acceptance_problem(decision),
                "Original consumed founder receipt is missing or differs")
        if job["stage"] == "integrated":
            require(job.get("stage_at") == receipt.get("integrated_at"), "Original receipt consumption differs")
        job["delivery_decision_sha256"] = digest
        txn.update(receipt=receipt["receipt"], stage_at=context["stage_at"])
    else:
        require(verdicts.first_line(decision) == "APPROVE" and not verdicts.problem("approver", decision),
                "Independent approver decision differs")
    return job, gate, txn


def validate_active(root, gid, base, target, current, item):
    """Adopt an independently attested active job without changing its stage."""
    job = item["job"]
    require(not jobfile.problem(job) and job["stage"] not in {"integrated", "merged", "merging", "rejected"}
            and not job.get("pr"), "Active legacy job has an unresolved publication or invalid stage")
    member = job.get("delivery") or {}
    require(member.get("group") == gid and member.get("base") == base
            and job.get("target_branch") == target and job["branch"] == "factory/" + job["id"],
            "Active legacy member context differs")
    source = Path(job["worktree"])
    require(source == Path(root) / ".worktrees" / job["id"], "Unexpected legacy member checkout path")
    start = member.get("start") or item.get("start")
    review = reviewed.record(job)
    gate = item.get("gate")
    move = item.get("move")
    if start:
        start = group_delivery.require_oid(start)
        # A linked legacy worktree must be converted by the owner in the disposable
        # migration copy, retaining its branch, exact commits and any local work.
        for args, expected in ((("rev-parse", "--absolute-git-dir"), str(source / ".git")),
                               (("rev-parse", "--path-format=absolute", "--git-common-dir"), str(source / ".git")),
                               (("symbolic-ref", "--short", "HEAD"), job["branch"])):
            result = delivery_store.worker_git(root, source, *args)
            require(result.returncode == 0 and result.stdout.strip() == expected,
                    "Legacy active member needs an independently prepared standalone checkout")
        result = delivery_store.worker_git(root, source, "rev-parse", "HEAD")
        require(result.returncode == 0, "Cannot read active member head")
        head = group_delivery.require_oid(result.stdout.strip())
        delivery_store.import_pack(root, source, head)
        require(start == base or current and group_delivery.git(root, "merge-base", "--is-ancestor", start,
                                                                 current, check=False).returncode == 0,
                "Active member start is outside the verified group history")
        require(group_delivery.git(root, "merge-base", "--is-ancestor", start, head, check=False).returncode == 0,
                "Active member head does not descend from its start")
        member["start"] = start
        if review:
            require(review["head"] == head and isinstance(gate, dict) and gate.get("COMMIT") == head
                    and gate.get("round") == job["round"] and gate.get("GATE") == "PASS",
                    "Active legacy review requires exact independently verified gate evidence")
    else:
        require(not source.exists() and not review and job["stage"] in {"intake", "needs-info", "needs-human"},
                "Active legacy member needs an independently verified start")
    if job["stage"] == "approve":
        decision = item.get("decision")
        require(review and job.get("reviews") and all(v == "PASS" for v in job["reviews"].values())
                and isinstance(decision, str) and verdicts.first_line(decision) == "APPROVE"
                and not verdicts.problem("approver", decision), "Active approver evidence requires revalidation")
        job["delivery_approval_sha256"] = hashlib.sha256(decision.encode()).hexdigest()
    if job["stage"] == "needs-human" and review:
        decision = item.get("decision")
        require(isinstance(decision, str) and verdicts.first_line(decision) == "ESCALATE"
                and isinstance(move, dict) and move.get("now") == "needs-human"
                and str(move.get("id", "")).endswith(f".{job['round']}.approve-needs-human"),
                "Active guarded escalation requires independently verified decision and move evidence")
        job["delivery_decision_sha256"] = hashlib.sha256(decision.encode()).hexdigest()
    return job, gate, move


def migrate(root, gid, filename):
    """Run under the protected group lock, on the owner's disposable copy."""
    require(delivery_store.enabled(root) and groupstore.who() == ("local", "person")
            and not isolate.in_agent_session() and not isolation_problems(), isolation_text() or
            "Migration requires the isolated coordinator")
    conf = groupstore.config(root)
    repo = app_repo()
    data, digest = attestation(root, filename)
    group = groupstore.validate(data.get("group"), gid)
    require(data.get("repo") == repo and group and groupstore.delivery_mode(group) == "group",
            "Migration repository or group differs")
    pin = group["governance"]["delivery"]
    base, target = group_delivery.require_oid(pin["base"]), pin.get("target_branch")
    require(target == setting(conf, "base_branch"), "Migration target differs from project")
    marker = delivery_store.evidence(root, "migrations", gid)
    old = read_json(marker)
    scope = {"repo": repo, "group": gid, "sha256": digest}
    require(not marker.exists() or old == scope, "An interrupted migration needs its original attestation")
    protected = delivery_store.evidence(root, "groups", gid)
    require(not protected.exists() or old == scope, "Group already has protected metadata")
    if not old:
        legacy = groupstore.validate(read_json(groupstore.group_dir(root, gid) / "group.json"), gid)
        require(legacy == group, "Legacy group differs from the independently attested metadata")
        for item in (data.get("integrations") or []) + (data.get("active_jobs") or []):
            snapshot = item["job"]
            require(jobfile.JOB_ID.fullmatch(snapshot.get("id", "")) and
                    jobfile.read(groupstore.jobs_dir(root) / snapshot["id"] / "job.json") == snapshot,
                    "Legacy job differs from independently attested metadata")
    proof = app_call("group_base", base=target, base_commit=base)
    require(proof.get("base_commit") == base, "Broker did not confirm original base")
    delivery_store.import_pack(root, root, base)

    items, current, seen = [], None, set()
    for item in data.get("integrations") or []:
        job, gate, txn = validate_member(root, conf, repo, gid, base, target, current, item)
        require(job["id"] not in seen and any(m.get("job") == job["id"] and m.get("issue") == job["issue"]
                                               for m in group["members"]), "Legacy member identity differs")
        seen.add(job["id"])
        current = txn["after"]
        items.append((job, gate, txn))
    active = []
    for item in data.get("active_jobs") or []:
        job, gate, move = validate_active(root, gid, base, target, current, item)
        require(job["id"] not in seen and any(m.get("job") == job["id"] and m.get("issue") == job["issue"]
                                               for m in group["members"]), "Active legacy member identity differs")
        # A prepared/consumed legacy integration cannot be inferred from the stage.
        require(private_record(group_delivery.integration_path(conf, repo, job)) is None,
                "Active member has an unresolved legacy integration record")
        receipt = private_record(delivery_store.private(root) / "member-integrations" / (job["id"] + ".json"))
        require(not receipt or receipt.get("consumed") is False, "Active member has an unresolved consumed receipt")
        seen.add(job["id"])
        active.append((job, gate, move))
    require(seen == {m["job"] for m in group["members"] if m.get("job")},
            "Every bound legacy member needs independently verified evidence")
    require(data.get("head") == current, "Attested group tip differs from the verified parent chain")
    ledger = data.get("ledger") or {}
    published = ledger.get("published")
    if published:
        published_head = group_delivery.require_oid(published.get("head"))
        require(published.get("target") in (None, target)
                and current and group_delivery.git(root, "merge-base", "--is-ancestor", published_head, current,
                                                   check=False).returncode == 0, "Legacy PR scope differs")
        pr = app_call("group_pr", group=gid, pr=published["number"], head=published_head, base=target)
        require(pr.get("state") == "open" or pr.get("merged"), "Legacy PR is closed without merging")
        for job, _, _ in items:
            if job["stage"] == "merged":
                require(pr.get("merged") and (job.get("merged") or {}).get("commit") == pr.get("commit"),
                        "Legacy merged job differs from the live PR")
        published["target"] = target
        goal = ledger.get("goal") or {}
        require(all(goal.get(k) == v for k, v in
                    {"repo": repo, "group": gid, "head": published["head"], "status": "pass"}.items()),
                "Original independently verified published goal is required")
    else:
        require(all(job["stage"] != "merged" for job, _, _ in items), "Missing legacy published PR")
    # Never infer acceptance from migrated worker data. An existing verified PR is
    # retained; new publication needs fresh group evidence.
    write(marker, json.dumps(scope), private=True)
    actual = group_delivery.tip(root, gid)
    require(actual is None or old == scope and actual == current, "Protected group ref already exists")
    if current and actual is None:
        group_delivery.git(root, "update-ref", group_delivery.ref_for(gid), current, "0" * len(current))
    for job, gate, txn in items:
        name = job["id"]
        group_delivery.git(root, "update-ref", f"refs/factory/transactions/{name}", txn["after"])
        write(delivery_store.evidence(root, "transactions", name), json.dumps(txn), private=True)
        write(delivery_store.evidence(root, "gates", name), json.dumps(gate), private=True)
        write(delivery_store.evidence(root, "member-starts", name), json.dumps(
            {"group": gid, "base": base, "target": target, "start": txn["start"]}), private=True)
        jobstore.save(job)
    for job, gate, move in active:
        name = job["id"]
        start = job["delivery"].get("start")
        if start:
            write(delivery_store.evidence(root, "member-starts", name), json.dumps(
                {"group": gid, "base": base, "target": target, "start": start}), private=True)
        if gate:
            write(delivery_store.evidence(root, "gates", name), json.dumps(gate), private=True)
        if move:
            write(delivery_store.evidence(root, "delivery-moves", name), json.dumps(move), private=True)
        jobstore.save(job)
    if published:
        # Preserve verified identity; retain the separately attested goal only for
        # reconciliation at exactly the already published head.
        write(group_delivery.ledger_file(root, gid), json.dumps(
            {"head": published["head"], "published": published, "goal": goal}), private=True)
    groupstore.save(root, group, "created", {"migration": digest})
    marker.unlink()
