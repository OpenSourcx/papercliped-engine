"""A delivery group's work: a member goes onto the group's branch, the group ships one pull request.

    cmd_integrate(job, expect), cmd_publish_group(gid)
"""

import fnmatch
import hashlib
import json
import os
import pwd
import time

from factorylib import cli, delivery_store, group_delivery, groupstatus, groupstore, isolate, reviewed, verdicts
from factorylib.agentfiles import first_line, header
from factorylib.approvals import (approval_problem, load_member_approval, member_context,
                                  save_member_approval, valid_member_approval, member_receipt_used)
from factorylib.clock import now
from factorylib.github import MARKER, app_call, app_repo, isolation_problems, isolation_text
from factorylib.files import locked, read_json, write
from factorylib.jobstore import job_dir, reviewers, round_dir, save, sync, target_of
from factorylib.moves import advance, last_move, resolve
from factorylib.project import APP_MODE, AUTH, BASE, CONFIG, GUARDED_PATHS, REPO
from factorylib.schema import setting
from factorylib.shell import die, run
from factorylib.transitions import delivery_of, require
from factorylib.worktrees import git


def group_tip(gid):
    """The current head of a delivery group's local branch, or None before any member is in."""
    return group_delivery.tip(REPO, gid)


def human_coordinator():
    require(not isolate.in_agent_session() and groupstore.who() == ("local", "person")
            and os.environ.get("FACTORY_HOST") != "runner" and not cli.started_by_board()
            and not os.environ.get("FACTORY_APPROVAL_VIA") and not os.environ.get("FACTORY_VIA")
            and (REPO / "factory" / "bin" / "job").stat().st_uid == os.geteuid(),
            "human integration requires the coordinator account")
    worker = setting(CONFIG, "github.app.worker_user")
    if worker or APP_MODE:
        try:
            uid = pwd.getpwnam(worker).pw_uid
        except KeyError:
            die("the configured worker account must exist")
        require(uid not in {os.getuid(), os.geteuid()}, "the worker account cannot integrate by human approval")
    groupstore.require_role(REPO, "approvers")
    require(APP_MODE and not isolation_problems(), "verified founder approval requires an isolated GitHub App broker")


def cmd_human_integrate(job_id, head, expect=None, receipt=None):
    human_coordinator()
    require(group_delivery.OID.fullmatch(head), "human integration requires a full exact commit ID")
    job = resolve(job_id)
    runner = job_dir(job["id"]) / "runner"
    with locked(runner / ".lock"), groupstore.changing(REPO):
        require(not any((runner / name).exists() for name in ("claim.json", "launch.json", "queue.json")),
                "the job still has a worker claim, launch or queue entry")
        integrate_locked(job, expect, human_head=head, receipt=receipt)


def human_proof(job, head, group, replay=False):
    require(not any(job.get(k) for k in ("pr", "merge_wait", "stopped_in", "blocked", "approval_wanted")),
            "the job has another unresolved stop or merge problem")
    require(first_line(job_dir(job["id"]) / "build.md") == "STATUS: READY",
            "the builder is blocked or has no ready result")
    move = last_move(job)
    require(move.get("id", "").endswith(f".{job['round']}.approve-needs-human")
            or replay,
            "the job must be waiting on the approver's escalation")
    path = job_dir(job["id"]) / "decision.md"
    require(path.is_file(), "the approver decision is missing")
    decision = path.read_text(errors="replace")
    if delivery_store.enabled(REPO):
        require(job.get("delivery_decision_sha256") == hashlib.sha256(decision.encode()).hexdigest(),
                "Escalation decision differs from protected coordinator evidence")
    require(verdicts.first_line(decision) == "ESCALATE", "decision.md must start with ESCALATE")
    why = verdicts.acceptance_problem(decision)
    require(not why, why)
    required = reviewers(job) if job.get("agents") else []
    require(required and all(job["reviews"].get(r) == "PASS" for r in required),
            "every required independent review must pass")
    require((reviewed.record(job) or {}).get("head") == head, "the reviews must cover this exact head")
    member = delivery_of(job)
    require(groupstore.delivery_mode(group) == "group" and
            any(m.get("job") == job["id"] or (m.get("issue") == job["issue"] and not m.get("job"))
                for m in group["members"]), "the job is no longer a delivery group member")
    gov = group["governance"]
    target = gov.get("target_branch") or gov["delivery"].get("target_branch") or BASE
    require(target_of(job) == BASE == target,
            "the group target branch changed")
    comparison = (member.get("start") or member["base"]) + "..." + head
    result = group_delivery.git(REPO, "diff", "--name-only", "-z", comparison) if APP_MODE else git(job, "diff", "--name-only", "-z", comparison)
    paths = result.stdout.split("\0")
    require(any(fnmatch.fnmatch(path, pattern) for path in paths if path for pattern in GUARDED_PATHS),
            "no configured guarded path changed; resolve the escalation before integrating")
    return decision


def cmd_integrate(job, expect=None):
    with groupstore.changing(REPO):
        integrate_locked(job, expect)


def finish_integration(job, gid, head, after, approval):
    job["integrated"] = {"group": gid, "head": head, "group_head": after, "at": now()}
    if approval:
        require(after == approval.get("after"), "integration differs from protected approval")
        approval["consumed"] = True
        approval.setdefault("integrated_at", time.time())
        save_member_approval(job, approval)
        require(valid_member_approval(job, approval), "protected integration evidence did not validate")
    if APP_MODE:
        group_delivery.record_integration(CONFIG, app_repo(), job, gid)
    save(advance(job, "integrated", by="human-integrate" if approval else "integrate"))
    print(f"{job['id']}: integrated into {gid} at {after[:7]}")


def resume_transaction(job, transaction, human_head, receipt, expect):
    """A prepared transaction has already captured the coordinator's decision.
    Recovery only opens protected data, even if the worker has deleted its checkout."""
    member = delivery_of(job)
    gid = member["group"]
    group = groupstore.load(REPO, gid)
    require(group and group["state"] == "open", "Prepared integration group is unavailable")
    pin = group["governance"]["delivery"]
    head = (reviewed.record(job) or {}).get("head")
    expected = {"repo": app_repo(), "group": gid, "job": job["id"], "issue": job["issue"],
                "round": job["round"], "head": head, "base": member["base"],
                "target": target_of(job), "start": member.get("start"), "receipt": receipt,
                "stage_at": job.get("stage_at")}
    require(all(transaction.get(k) == v for k, v in expected.items())
            and pin["base"] == expected["base"] and pin.get("target_branch") == expected["target"]
            and any(m.get("job") == job["id"] and m.get("issue") == job["issue"] for m in group["members"]),
            "Prepared integration context differs")
    require(job["stage"] == ("needs-human" if receipt else "approve") and
            (human_head == head if receipt else human_head is None), "Prepared integration stage or head differs")
    decision = transaction["decision"]
    require(hashlib.sha256(decision.encode()).hexdigest() == transaction["decision_sha256"],
            "Prepared integration decision differs")
    approval = load_member_approval(job) if receipt else None
    if receipt:
        require(approval and approval.get("receipt") == receipt and approval.get("decision") == decision
                and approval.get("after") == transaction["after"]
                and approval.get("context") == member_context(job, head, transaction["before"], decision),
                "Prepared founder approval differs")
    else:
        require(not verdicts.problem("approver", decision) and verdicts.first_line(decision) == "APPROVE",
                "Prepared approver decision differs")
    current, after = group_tip(gid), group_delivery.require_oid(transaction["after"])
    pinned_result = group_delivery.git(REPO, "rev-parse", "--verify",
                                        f"refs/factory/transactions/{job['id']}").stdout.strip()
    require(pinned_result == after, "Prepared integration snapshot differs")
    if transaction["before"] != after:
        parents = group_delivery.git(REPO, "show", "-s", "--format=%P", after).stdout.split()
        require(parents == [transaction["before"] or member["base"], head], "Prepared integration parents differ")
    for ancestor in (member["base"], member["start"]):
        require(group_delivery.git(REPO, "merge-base", "--is-ancestor", ancestor, head,
                                   check=False).returncode == 0, "Prepared integration ancestry differs")
    if expect is not None:
        want = None if set(expect) == {"0"} else expect
        require(want in (current, transaction["before"]), "Prepared integration expectation differs")
    require(group_delivery.git(REPO, "merge-base", "--is-ancestor", head, after, check=False).returncode == 0,
            "Prepared integration lacks its reviewed member")
    if not current or group_delivery.git(REPO, "merge-base", "--is-ancestor", after, current, check=False).returncode:
        require(current == transaction["before"], "Prepared integration prior tip differs")
        group_delivery.git(REPO, "update-ref", group_delivery.ref_for(gid), after, current or "0" * len(head))
    finish_integration(job, gid, head, after, approval)


def integrate_locked(job, expect=None, *, human_head=None, receipt=None):
    """An approved delivery member → integrated: its exact reviewed head is merged onto its
    group's branch, locally and compare-and-set (group_delivery.py). Nothing is
    pushed, no PR is opened and the project's branch is never touched. Run again, it changes
    nothing; run again after a crash between the ref update and the stage change, it finishes."""
    member = delivery_of(job)
    require(member, f"{job['id']} is not in a delivery group: only a member of a delivery group is integrated")
    gid = member["group"]
    if APP_MODE and isolation_problems():
        die(isolation_text())
    if job["stage"] == "integrated":
        done = (job.get("integrated") or {}).get("head") or ""
        if human_head is not None:
            record = load_member_approval(job)
            require(done == human_head and record and record.get("receipt") == receipt
                    and valid_member_approval(job, record, completed=True),
                    "this exact head has no recorded human integration")
        tip = group_tip(gid)
        require(tip and done and group_delivery.git(REPO, "merge-base", "--is-ancestor", done, tip, check=False).returncode == 0,
                f"{job['id']} is integrated but its head is no longer on {gid}'s branch")
        if delivery_store.enabled(REPO):
            group = groupstore.load(REPO, gid)
            require(group and group_delivery.verified_integration(REPO, CONFIG, app_repo(), group, job, tip),
                    "Missing protected integration evidence")
        print(f"{job['id']}: already integrated into {gid} at {tip[:7]}")
        return
    if delivery_store.enabled(REPO):
        journal = delivery_store.evidence(REPO, "transactions", job["id"])
        if journal.exists():
            transaction = read_json(journal)
            require(isinstance(transaction, dict), "Unreadable prepared integration")
            resume_transaction(job, transaction, human_head, receipt, expect)
            return
        gate_record = read_json(delivery_store.evidence(REPO, "gates", job["id"])) or {}
        require(gate_record.get("round") == job["round"] and gate_record.get("GATE") == "PASS"
                and gate_record.get("COMMIT") == (reviewed.record(job) or {}).get("head"),
                "Protected gate evidence is missing or differs from review")
        require(job.get("reviews") and all(v == "PASS" for v in job["reviews"].values()),
                "Protected review evidence is missing")
    job = sync(job)
    if human_head is None:
        require(job["stage"] == "approve", f"{job['id']} is in {job['stage']}: only a member at approve is integrated")
        require(not approval_problem(job), approval_problem(job))
    else:
        require(job["stage"] == "needs-human", "human integration requires needs-human")
    require(not git(job, "status", "--porcelain").stdout.strip(), "the worktree has uncommitted changes")
    head = git(job, "rev-parse", "HEAD").stdout.strip()
    checks = header(round_dir(job) / "checks.md") if (round_dir(job) / "checks.md").exists() else {}
    require(not reviewed.problem(job, head, accepted=False), reviewed.problem(job, head, accepted=False) or "")
    require(checks.get("GATE") == "PASS" and checks.get("COMMIT") == head,
            f"the head {head[:7]} is not the head that was gated and reviewed ({(checks.get('COMMIT') or 'none')[:7]}); "
            "run the gate and the reviews again before integrating")
    group = groupstore.load(REPO, gid)
    require(group and group["state"] == "open" and groupstore.delivery_mode(group) == "group",
            f"delivery group {gid} isn't open")
    gov = group["governance"]
    pinned = gov["delivery"]["base"]
    target = gov.get("target_branch") or gov["delivery"].get("target_branch") or BASE
    require(target_of(job) == target, "member and group target branches differ")
    require(not delivery_store.enabled(REPO) or any(m.get("job") == job["id"] and m.get("issue") == job["issue"] for m in group["members"]),
            "Group does not bind this member")
    require(pinned == member["base"], f"{job['id']} was pinned to a different base than group {gid}")
    current = group_tip(gid)
    journal = None
    if delivery_store.enabled(REPO):
        pending = delivery_store.evidence(REPO, "publications", gid)
        require(not pending.exists(), "Resolve the pending group publication before integrating")
        for path in delivery_store.evidence(REPO, "transactions", job["id"]).parent.glob("*.json"):
            other = read_json(path)
            require(other is not None, "Unreadable integration journal")
            if other.get("group") == gid and other.get("job") != job["id"]:
                require(current and group_delivery.git(REPO, "merge-base", "--is-ancestor",
                        other["after"], current, check=False).returncode == 0,
                        "Resume the prepared member integration before advancing the group")
        require((reviewed.record(job) or {}).get("head") == head, "Exact reviewed commit required")
        delivery_store.import_pack(REPO, job["worktree"], head)
        start = member.get("start")
        start_record = read_json(delivery_store.evidence(REPO, "member-starts", job["id"]))
        require(start_record == {"group": gid, "base": pinned, "target": target, "start": start},
                "Protected member start context differs")
        require(start and group_delivery.git(REPO, "merge-base", "--is-ancestor", start, head,
                                             check=False).returncode == 0, "Invalid member start ancestry")
        require(job["branch"] == f"factory/{job['id']}", "Unexpected member branch")
        group_delivery.git(REPO, "update-ref", f"refs/heads/{job['branch']}", head)
        if human_head is None:
            changed = group_delivery.git(REPO, "diff", "--name-only", "-z", start + "..." + head).stdout.split("\0")
            require(not any(fnmatch.fnmatch(path, pattern) for path in changed if path for pattern in GUARDED_PATHS),
                    "Guarded member requires verified founder approval")
        journal = delivery_store.evidence(REPO, "transactions", job["id"])
    prior = load_member_approval(job) if human_head is not None else None
    replay = bool(prior and prior.get("receipt") == receipt)
    recovered = bool(replay and current and group_delivery.OID.fullmatch(str(prior.get("after")))
                     and group_delivery.git(REPO, "merge-base", "--is-ancestor",
                                            prior["after"], current, check=False).returncode == 0)
    require(not (journal and recovered), "Legacy receipt lacks a protected integration transaction")
    if expect is not None:
        want = None if set(expect) == {"0"} else expect
        require(want == current or (recovered
                                    and want == prior.get("context", {}).get("group_before")),
                f"the group branch moved: it is at {(current or 'nothing')[:7]}, not {(want or 'nothing')[:7]}. "
                "Look at its current head and try again")
    approval = None
    if human_head is not None:
        require(head == human_head, "the worktree head differs from the human-approved head")
        before = prior["context"]["group_before"] if replay else current
        decision = human_proof(job, head, group, replay)
        context = member_context(job, head, before, decision)
        if replay:
            require(prior.get("repo") == app_repo() and prior.get("context") == context
                    and prior.get("by") and type(prior.get("consumed")) is bool
                    and (recovered or
                         (not prior["consumed"] and current == before)),
                    "protected approval no longer matches this integration")
        if receipt is None:
            print("".join(c if c.isprintable() or c in "\n\t" else " " for c in decision))
            print("Founder: post this exact comment on the member issue after reviewing the decision:")
            print("Factory approve guarded member " + json.dumps(context, sort_keys=True, separators=(",", ":")))
            die("a verified founder comment id is required (--receipt ID)")
        if replay:
            approval = prior
        else:
            require(not member_receipt_used(job, receipt), "receipt already recorded; obtain a fresh approval")
            require(not prior or prior.get("context", {}).get("stage_at") != job.get("stage_at")
                    or (not prior.get("consumed") and current != prior.get("after")
                        and current != prior.get("context", {}).get("group_before")),
                    "resume the existing protected approval for this escalation")
            proof = app_call("member_approval", issue=job["issue"], receipt=receipt, context=context)
            require(proof.get("receipt") == receipt and proof.get("by"), "broker returned no matching approval")
            approval = {**proof, "repo": app_repo(), "context": context, "decision": decision,
                        "at": now(), "consumed": False}
        require(not git(job, "status", "--porcelain").stdout.strip()
                and git(job, "rev-parse", "HEAD").stdout.strip() == head,
                "the worktree changed during verification")
        require(human_proof(sync(job), head, group, replay) == decision
                and member_context(job, head, before, decision) == context,
                "the approval evidence changed during verification")
        checks = header(round_dir(job) / "checks.md")
        require(checks.get("GATE") == "PASS" and checks.get("COMMIT") == head,
                "the gate evidence changed during verification")

    scope = {}
    if journal:
        decision = approval["decision"] if approval else (job_dir(job["id"]) / "decision.md").read_text(errors="replace")
        if not approval:
            require(verdicts.first_line(decision) == "APPROVE" and not verdicts.problem("approver", decision),
                    "Approver decision changed")
            if job.get("delivery_approval_sha256"):
                require(hashlib.sha256(decision.encode()).hexdigest() == job["delivery_approval_sha256"],
                        "Migrated approver decision differs from independently verified evidence")
        scope = {"repo": app_repo(), "group": gid, "job": job["id"], "issue": job["issue"],
                 "round": job["round"], "head": head, "base": pinned, "target": target,
                 "start": member.get("start"), "receipt": receipt, "stage_at": job.get("stage_at"), "decision": decision,
                 "decision_sha256": hashlib.sha256(decision.encode()).hexdigest()}

    def prepare(after):
        if approval:
            if approval.get("after") and approval["after"] == current:
                require(after == current, "protected integration no longer matches")
            approval["after"] = after
            save_member_approval(job, approval)
        if journal:
            group_delivery.git(REPO, "update-ref", f"refs/factory/transactions/{job['id']}", after)
            write(journal, json.dumps({**scope, "before": current, "after": after}), private=True)

    # Two members can finish together. The compare-and-set refuses the one that lost, and
    # when nobody pinned a group head with --expect it just looks again, a few times.
    for attempt in range(3):
        if recovered:
            after = prior["after"]
            break
        try:
            after = group_delivery.integrate(REPO, gid, base=member["base"], expected=current,
                                 member_ref=f"refs/heads/{job['branch']}", head=head, prepare=prepare if approval or journal else None)
            break
        except group_delivery.DeliveryError as exc:
            retry = human_head is None and expect is None and attempt < 2 and "moved during integration" in str(exc)
            if not retry:
                die(f"{job['id']} was not integrated: {exc}")
            current = group_tip(gid)
    finish_integration(job, gid, head, after, approval)


def cmd_publish_group(gid):
    with groupstore.changing(REPO):
        publish_locked(gid)


def publish_locked(gid):
    """A delivery group → its one pull request, published by the Factory GitHub App and by
    nothing else. Only when every member is integrated and the goal, every required check and
    the right approval are recorded against the group's exact current head. There is no
    personal-credential fallback: with no App, it stops. Run again, it changes nothing."""
    require(APP_MODE, f'only the Factory GitHub App publishes a delivery group, and github.auth in config.json '
                      f'is "{AUTH}". Factory never publishes a group with a personal login: set up the App '
                      '(docs/GITHUB-APP.md), or leave the group for a person to publish by hand')
    group = groupstore.load(REPO, gid)
    require(group and group["state"] == "open", f"no open delivery group {gid}")
    facts = groupstatus.delivery_facts(REPO, group)
    st = groupstatus.delivery_status(REPO, group, facts=facts)
    require(st["state"] != "needs_human", f"a maintainer must approve this exact head first: {st['reason']} "
            f"(group delivery {gid} approve --head {(st['head'] or '')[:12]}...)")
    require(st["state"] == "app_publish", f"not publishing {gid}: {st['reason']}")
    require(not isolation_problems(), isolation_text())
    target = st["target"]
    head = st["head"]
    done = st.get("published") or {}
    issues = sorted({m["issue"] for m in group["members"]
                     if isinstance(m.get("issue"), int) and m["key"] in facts["integrated"]})
    live = groupstatus.delivery_facts(REPO, group)
    require(live == facts and groupstatus.delivery_status(REPO, group, facts=live) == st
            and group_delivery.tip(REPO, gid) == head, "group publication evidence changed")
    if done.get("head") == head:
        require(done.get("target") in (None, target), "published target differs")
        pr = app_call("group_pr", group=gid, pr=done["number"], head=head, base=target)
        require(pr.get("state") == "open" or pr.get("merged"), "the group PR is closed without merging")
        if not done.get("target"):
            group_delivery.verify_published_target(REPO, gid, done, target)
        if delivery_store.enabled(REPO):
            delivery_store.evidence(REPO, "publications", gid).unlink(missing_ok=True)
        print(f"{gid}: already published at {head[:7]} as PR #{done['number']}: {done['url']}")
        return
    body = "\n".join(f"Closes #{n}" for n in issues) + f"\n\nOne pull request for delivery group `{gid}`.\n\n{MARKER}"
    pending = None
    if delivery_store.enabled(REPO):
        pending = delivery_store.evidence(REPO, "publications", gid)
        request = {"group": gid, "head": head, "base": target,
                   "base_commit": group["governance"]["delivery"]["base"],
                   "title": group.get("title") or gid, "body": body.strip()}
        if pending.exists():
            require(read_json(pending) == request, "Pending publication differs from accepted evidence")
        else:
            snapshot = f"refs/factory/publications/{gid}/{head}"
            existing = group_delivery.git(REPO, "show-ref", "--verify", "--hash", snapshot, check=False)
            if existing.returncode:
                group_delivery.git(REPO, "update-ref", snapshot, head, "0" * len(head))
            else:
                require(existing.stdout.strip() == head, "Publication snapshot differs")
            write(pending, json.dumps(request), private=True)
    res = app_call("publish_group", timeout=300, group=gid, head=head, base=target,
                   base_commit=group["governance"]["delivery"]["base"],
                   title=group.get("title") or gid, body=body.strip())
    require(res.get("factory_owned") and res.get("head") == head and res.get("base") == target,
            f"PR #{res.get('number')} isn't the Factory App's PR for {head[:7]}; Factory won't treat it as the group's")
    if pending:
        pr = app_call("group_pr", group=gid, pr=res["number"], head=head, base=target)
        require(pr.get("state") == "open" or pr.get("merged"), "Group PR is closed without merging")
    try:
        group_delivery.mark_published(REPO, gid, head, number=res["number"], url=res["url"], target=target,
                                      members=[m["job"] for m in group["members"] if m["key"] in facts["integrated"]])
    except group_delivery.DeliveryError as exc:
        die(f"{gid}: published, but {exc}")
    if pending:
        pending.unlink(missing_ok=True)
    print(f"{gid}: published at {head[:7]} as PR #{res['number']}: {res['url']}"
          f"{'' if res.get('pushed') else ' (the branch was already there)'}")
