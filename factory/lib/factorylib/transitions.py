"""Where a job goes next. The only place that chooses a stage.

    decide(job, ask, facts, by)   Step(stage, asked, changes, actions), or raises Refused
    allowed(job, ask, by)         the part of that which needs no facts; raises Refused
    after_approval(job, auto)     the `job` command that handles an APPROVE: integrate, merge or hold
    check_slot(running, limit)    raises Refused when no slot is free

`ask` is a stage, or None for "whatever this stage's results lead to" in intake, spec, build, gate,
review and approve. `by` says who asks when that matters: "budget", "integrate" or "group-merge".
Nothing here reads a file, the clock or the network: the same job, ask and facts always give the
same Step. factory/bin/job collects the facts, does the actions in order and saves the job.

Facts (only those the answer needs are looked up):
  intake        decision               intake.md's DECISION
  needs-info    running, slots         other jobs holding a slot, and how many slots there are
  spec          spec                   spec.md exists
  build         build_old, build       build.md is from an earlier round; its first line
                blocked, dirty         its Blocked section; the worktree has uncommitted changes
                commits, start         commits on top of `start`
  gate          checked, gate, head    checks.md's COMMIT and GATE, and the branch's head
  review        recorded, missing      the reviewed commit is recorded; reviewers without a file
                unusable, moved        why a review can't be used; what changed since the review began
  approve       recorded, decision     decision.md's first line
                approval_problem       why it isn't an approval to act on
  waiting       accepted, recheck      accept.md exists; an approved head may be checked again
                rejected, replied      rejection.md exists; feedback newer than the decision
                rounds                 more rounds a reply allows
  any           merged                 GitHub says the pull request is merged
                escalated              decision.md exists (by "budget")
"""

from dataclasses import dataclass, field

FIRST = "intake"
BEFORE_BUILD = ("intake", "spec")
NEXT = {
    "intake": {"needs-info", "rejected", "spec"},
    "needs-info": {"intake", "rejected"},
    "spec": {"build"},
    "build": {"gate", "needs-human"},
    "gate": {"review", "build", "needs-human"},
    "review": {"approve", "build", "needs-human", "gate"},  # gate: only a job with no reviewed commit
    "approve": {"merging", "needs-human", "integrated", "gate"},
    "merging": {"needs-human"},
    "needs-human": {"build", "rejected", "merging", *BEFORE_BUILD},  # these: only where its budget stopped it
}
FINISHED = {"merged", "rejected"}
# A delivery-group member that was integrated onto its group's branch. It is finished with
# its worker and its slot, and it satisfies the --after of later members, but it is not
# merged: only its group's one pull request merges.
INTEGRATED = {"integrated"}
WAITING = {"needs-info", "needs-human"}
DRIVEN = (*BEFORE_BUILD, "build", "gate", "review", "approve")  # the Runner moves a job through these on its own
WORKING = {"merging", *DRIVEN}


class Refused(Exception):
    """This move isn't allowed now; str() says why."""


@dataclass(frozen=True)
class Step:
    stage: str                # where the job is once the actions are done
    asked: str                # the stage that was asked for, or chosen when none was
    changes: dict = field(default_factory=dict)   # job fields to set before the actions
    actions: tuple = ()       # (name, *arguments), in order; factory/bin/job says what each does


def require(cond, why):
    if not cond:
        raise Refused(why)


def delivery_of(job):
    """The delivery record of a job that belongs to a group-delivery group, else None.

    Such a job builds and is reviewed locally, is integrated onto its group's branch, and
    never pushes, opens a PR, or merges anything itself: its group ships one PR."""
    d = job.get("delivery")
    return d if isinstance(d, dict) and d.get("mode") == "group" else None


def allowed(job, ask, by=None):
    old, name, group = job["stage"], job["id"], delivery_of(job)
    require(ask != "integrated" or (group and (by == "integrate" or (by == "human-integrate" and old == "needs-human"))),
            f"{name}: only `job integrate` moves a delivery-group member to integrated, "
            "and only a member of a delivery group")
    require(not (group and ask in {"merging", "merged"} and not (by == "group-merge" and old == "integrated")),
            f"{name} is in delivery group {(group or {}).get('group')}: only its group's "
            "pull request merges, so this job never moves to merging or merged")
    require(by != "budget" or ask == "needs-human", f"{name}: a budget stop only leads to needs-human")
    # Any unfinished job can move to merged once its PR is merged on GitHub,
    # whether the factory merged it or a person did mid-round.
    require(ask in NEXT.get(old, set()) or (ask == "merged" and old not in FINISHED)
            or (by == "human-integrate" and old == "needs-human" and ask == "integrated")
            or (by == "budget" and ask == "needs-human"), f"{name}: {old} → {ask} is not a legal transition")


def decide(job, ask, facts, by=None):
    asked = ask or _choose(job, facts)
    allowed(job, asked, by)
    old = job["stage"]
    if by == "budget":
        require(facts["escalated"], "budget-stop writes decision.md first")
        stage, changes, actions = asked, {"stopped_in": old} if old in BEFORE_BUILD else {}, []
    elif by == "human-integrate" and asked == "integrated":
        require(facts["decision"] == "ESCALATE" and facts["human_integration"],
                "human integration requires recorded exact-head escalation approval")
        stage, changes, actions = asked, {}, []
    elif asked == "merged":
        require(by == "group-merge" or (job.get("pr") and facts["merged"]), "the PR isn't merged")
        stage, changes, actions = asked, {}, [("label", "remove", "needs_human")] if old == "needs-human" else []
    elif asked == "gate" and old in {"review", "approve"}:
        require(not facts["recorded"], f"round {job['round']}'s reviewed commit is recorded; "
                "only a job without one goes back to the gate")
        # Nothing from before counts again: the gate has to run, and an approval is given anew.
        stage, changes, actions = asked, {"gate": None, "reviews": {}}, [("set_aside_results",)]
    else:
        stage, changes, actions = _FROM[old](job, asked, facts)
    if stage == "needs-human":
        actions = [*actions, ("hand_over",)]
    elif stage in FINISHED:
        changes, actions = {**changes, "approval_wanted": None, "merge_wait": None}, [*actions, ("clean_up",)]
    return Step(stage, asked, changes, tuple(actions))


def _choose(job, facts):
    """The stage this job's results lead to. decide() still checks it like any other."""
    old = job["stage"]
    if old in {"review", "approve"} and not facts["recorded"]:
        return "gate"
    if old == "intake":
        chosen = {"NEEDS-INFO": "needs-info", "REJECT": "rejected", "ACCEPT": "spec"}.get(facts["decision"])
        require(chosen, f"intake.md says DECISION: {facts['decision']}, not ACCEPT, NEEDS-INFO or REJECT")
        return chosen
    if old == "spec":
        return "build"
    if old == "build":
        chosen = {"STATUS: READY": "gate", "STATUS: BLOCKED": "needs-human"}.get(facts["build"])
        require(chosen, f"build.md starts with {facts['build']!r}, not STATUS: READY or STATUS: BLOCKED")
        return chosen
    if old == "gate":
        return "review" if facts["gate"] == "PASS" else _again_or_person(job)
    if old == "review":
        _reviews_done(job, facts)
        require(job.get("reviews"), f"round {job['round']} has no reviews")
        return _again_or_person(job) if _changes(job) else "approve"
    if old == "approve" and facts["decision"] == "ESCALATE":
        return "needs-human"
    raise Refused(f"{job['id']} is in {old}: say which stage to move it to")


def after_approval(job, auto_merge):
    if delivery_of(job):
        return "integrate"  # onto its group's branch, never merged or held for Accept
    return "merge" if auto_merge else "hold"


def check_slot(running, limit):
    require(len(running) < limit, f"concurrency {limit} reached; running: {', '.join(running)}")


# ---- Rounds ----------------------------------------------------------------


def _last_round(job):
    return job["round"] >= job["round_limit"]


def _again_or_person(job):
    return "needs-human" if _last_round(job) else "build"


def _within_limit(job, asked):
    want = _again_or_person(job)
    require(asked == want, f"round {job['round']} of {job['round_limit']}: go to {want}")


def _new_round(job):
    return {"round": job["round"] + 1, "gate": None, "reviews": {}, "reviewed": None, "syncs": [], "accepted": None}


def _changes(job):
    return [r for r, v in (job.get("reviews") or {}).items() if v == "CHANGES"]


# ---- One function per stage: (job, asked, facts) -> stage, changes, actions ----


def _from_intake(job, asked, facts):
    want = {"needs-info": "NEEDS-INFO", "rejected": "REJECT", "spec": "ACCEPT"}[asked]
    require(facts["decision"] == want, f"intake.md says DECISION: {facts['decision']}, not {want}")
    if asked == "needs-info":
        return asked, {}, [("announce_intake",), ("label", "add", "needs_info")]
    if asked == "rejected":
        return asked, {}, [("announce_intake",), ("label", "remove", "queue")]
    require(job.get("agents"), "route the job first: factory/bin/route " + job["id"])
    return asked, {}, [("adopt_target",), ("announce_intake",), ("start_member" if delivery_of(job) else "start_branch",)]


def _from_needs_info(job, asked, facts):
    if asked == "rejected":
        return _rejected(job, facts, "needs_info")
    check_slot(facts["running"], facts["slots"])
    return asked, {"intake": None}, [("keep_old_intake",), ("read_issue",), ("label", "remove", "needs_info")]


def _from_spec(job, asked, facts):
    require(facts["spec"], "spec.md doesn't exist")
    return asked, _new_round(job), [("open_round",)]


def _from_build(job, asked, facts):
    require(not facts["build_old"], "build.md is from an earlier round; the builder hasn't written this round's")
    want = "STATUS: READY" if asked == "gate" else "STATUS: BLOCKED"
    require(facts["build"] == want, f"build.md starts with {facts['build']!r}, not {want}")
    if asked == "needs-human":
        return asked, {}, [("escalate", "The builder is blocked:\n\n" + (facts["blocked"] or "(no Blocked section)"))]
    require(not facts["dirty"], "the worktree has uncommitted changes")
    require(facts["commits"] > 0, f"{job['branch']} has no commits on top of {facts['start']}")
    # A delivery member is gated locally: nothing is pushed and it has no PR. Its group's App
    # publishes one PR for every member.
    return asked, {}, [] if delivery_of(job) else [("publish",)]


def _from_gate(job, asked, facts):
    require(facts["checked"] is not None, f"run the gate first: factory/bin/gate {job['id']}")
    require(facts["checked"] == facts["head"], "checks.md was written for another commit; run the gate again")
    if asked == "review":
        require(facts["gate"] == "PASS", "the gate didn't pass")
        return asked, {}, [("start_review",)]
    require(facts["gate"] == "FAIL", "the gate passed")
    _within_limit(job, asked)
    if asked == "build":
        return asked, _new_round(job), [("open_round",)]
    return asked, {}, [("escalate", f"The gate failed in round {job['round']}, the last allowed round. "
                                    f"See round-{job['round']}/checks.md.")]


def _reviews_done(job, facts):
    require(not facts["missing"], f"round {job['round']} is missing reviews from: {', '.join(facts['missing'])}")
    require(not facts["unusable"], facts["unusable"])


def _from_review(job, asked, facts):
    _reviews_done(job, facts)
    changes = _changes(job)
    if asked == "approve":
        require(not changes, f"reviews want CHANGES: {', '.join(changes)}")
        need_record(job, facts["recorded"])
        if facts["moved"]:
            return "needs-human", {}, [("escalate", "Something changed while the reviews ran, so they don't cover it: "
                                        f"{facts['moved']}. Factory left it as it is. Reply to build, gate and review "
                                        "this branch again, or reject the job.")]
        return asked, {}, []
    require(changes, "every review passed")
    _within_limit(job, asked)
    if asked == "build":
        return asked, _new_round(job), [("open_round",)]
    return asked, {}, [("escalate", f"Review rounds exhausted. Outstanding CHANGES in round-{job['round']}/ "
                                    f"from: {', '.join(changes)}.")]


def need_record(job, recorded):
    require(recorded, f"{job['id']} has no record of which commit was reviewed (it is from an older "
            f"Factory). Run `job advance {job['id']} gate`, then the gate and the reviews again")


def _from_approve(job, asked, facts):
    want = "ESCALATE" if asked == "needs-human" else "APPROVE"
    require(facts["decision"] == want, f"decision.md starts with {facts['decision']!r}, not {want}")
    if want == "APPROVE":
        require(not facts["approval_problem"], facts["approval_problem"])
        require(asked != "merging" or facts["approved"], "the approver's yes never merges by itself: "
                "`job hold` sends the job to a person, who accepts it")
    return asked, {}, []


def _from_merging(job, asked, facts):
    return asked, {}, []


def _from_needs_human(job, asked, facts):
    if asked == "rejected":
        return _rejected(job, facts, "needs_human")
    if asked == "merging":
        require(facts["accepted"] or (job.get("merge_wait") and facts["recheck"]),
                "use `job accept` to merge a job that waits on you")
        require(job.get("pr"), "the job has no PR to merge")
        # a recheck of an approved head posts nothing new
        said = [] if job.get("merge_wait") else [("announce_accept",)]
        return asked, {}, [*said, ("label", "remove", "needs_human")]
    require(facts["replied"], "use `job feedback` to send a job back to the builder")
    back = job.get("stopped_in") or "build"
    require(asked == back, f"it stopped in {back}, so that is where it goes on")
    if back != "build":
        return asked, {"stopped_in": None}, [("label", "remove", "needs_human")]
    return asked, {**_new_round(job), "round_limit": job["round"] + facts["rounds"], "approval_wanted": None,
                   "merge_wait": None}, [
        ("open_round",), ("retire_approval", "feedback sent the job back to the builder"),
        ("label", "remove", "needs_human")]


def _rejected(job, facts, waiting):
    require(facts["rejected"], "use `job reject` to reject a waiting job")
    return "rejected", {}, [("announce_rejection",), ("label", "remove", "queue", waiting),
                            *([("close_pr",)] if job.get("pr") else [])]


_FROM = {"intake": _from_intake, "needs-info": _from_needs_info, "spec": _from_spec, "build": _from_build,
         "gate": _from_gate, "review": _from_review, "approve": _from_approve, "merging": _from_merging,
         "needs-human": _from_needs_human}
