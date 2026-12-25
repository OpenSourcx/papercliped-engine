"""The kinds of job a project runs, all made from one fixed set of phases.

    PHASES                         what every job goes through, in order, in every repository
    phases(kind, grouped)          the phases a job of this type goes through
    resolve(config, name)          a JobType, checked; Refused when it isn't one of this project's
    named(labels, prefix)          the type an issue's labels ask for, or None
    problems(config)               what is wrong with `job_types` and `release_branch`
    target_for(kind, target, source), check_start(kind, jobs, grouped)     Refused when it can't start

A job without a type is a `change`: exactly what Factory did before types. A project adds types under
config.json `job_types`. A type can only add to the phases (reviewers, checks, a job to wait for) or
choose within them (models, target branch, how it ships). It has no setting that skips, reorders or
replaces a phase, a check, a review or an approval, and an unknown one is an error, not a warning.
transitions.py alone decides where a job goes next; nothing here moves one.
"""

import re
from typing import NamedTuple

from factorylib import schema
from factorylib.groupstore import REF
from factorylib.schema import setting
from factorylib.settingsfile import LENSES
from factorylib.transitions import FINISHED, INTEGRATED, Refused, require

DEFAULT = "change"
NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")
ROLES = ("spec-writer", "builder", "approver")  # intake runs before routing, with the project's own model


class Phase(NamedTuple):
    id: str
    does: str
    stages: tuple     # the stages of a job that belong to it (transitions.py)
    by: str
    evidence: str


PHASES = (
    Phase("intake", "Decide whether the issue is worth building, and its risk", ("intake", "needs-info"), "intake role", "intake.md"),
    Phase("spec", "Write what the job must achieve, as criteria", ("spec",), "spec writer", "spec.md"),
    Phase("build", "Make the change in the job's own worktree and branch", ("build",), "builder", "commits, build.md"),
    Phase("checks", "Run the project's checks on the exact commit", ("gate",), "script", "round-N/checks.md"),
    Phase("review", "Independent reviews of that commit", ("review",), "reviewers", "round-N/review-*.md"),
    Phase("decision", "Approve that commit, or hand it to a person", ("approve", "needs-human", "rejected"), "approver, or a person", "decision.md"),
    Phase("group-integration", "Merge the reviewed commit onto its group's local branch", ("integrated",), "script", "job.json integrated"),
    Phase("publication", "One pull request, for the job or its whole group, merged into the target branch", ("merging", "merged"), "script or App", "the pull request"),
    Phase("release", "Take the target branch to the release branch. Factory never does this", (), "a person", "the project's own release process"),
)


class JobType(NamedTuple):
    name: str
    about: str = ""
    delivery: str | None = None   # pull-request or group; None: whichever its issue's group says
    target: str = ""
    after: tuple = ()
    roles: dict = {}
    reviewers: dict = {}
    checks: tuple = ()            # (name, command, whether a failure fails the gate)


def phases(kind, grouped=False):
    grouped = grouped or kind.delivery == "group"
    return [p for p in PHASES if grouped or p.id != "group-integration"]


def named(labels, prefix):
    found = sorted({x.removeprefix(prefix) for x in labels if x.startswith(prefix)})
    require(len(found) < 2, f"the issue has more than one job type: {', '.join(found)}")
    return found[0] if found else None


def resolve(config, name):
    if name is None or name == DEFAULT:
        return JobType(DEFAULT, "One issue, one reviewed change")
    known = setting(config, "job_types")
    require(name in known, f"{name!r} isn't a job type of this project (it has {', '.join([DEFAULT, *known])})")
    bad = type_problems(config, name)
    require(not bad, "; ".join(bad))
    s = setting(config, f"job_types.{name}")
    checks = [(n, command, required) for part, required in (("checks", True), ("optional_checks", False))
              for n, command in s[part].items()]
    return JobType(name, s["about"], s["delivery"], s["target_branch"], tuple(s["after"]), s["roles"], s["reviewers"],
                   tuple(checks))


def target_for(kind, target, source):
    """The type's own target branch, when it has one. A group's always wins, so they must agree."""
    if not kind.target or kind.target == target:
        return target, source
    require(source == "project", f"job type {kind.name} targets {kind.target!r}, but {source} targets {target!r}")
    return kind.target, f"type:{kind.name}"


def check_start(kind, jobs, grouped):
    require(kind.delivery != "group" or grouped, f"job type {kind.name} ships with a delivery group, and the issue isn't in one")
    require(kind.delivery != "pull-request" or not grouped,
            f"job type {kind.name} ships its own pull request, and the issue is in a delivery group")
    waits = [j["id"] for j in jobs if (j.get("type") or DEFAULT) in kind.after and j["stage"] not in FINISHED | INTEGRATED]
    require(not waits, f"job type {kind.name} waits for: {', '.join(waits)}")


def problems(config):
    release = setting(config, "release_branch")
    bad = [f"base_branch is {release}, the release branch: jobs merge into a core branch, and a person releases it"] \
        if release and setting(config, "base_branch") == release else []
    return bad + [x for name in setting(config, "job_types") for x in type_problems(config, name)]


def type_problems(config, name):
    where, value = f"job_types.{name}", setting(config, "job_types")[name]
    if not NAME.fullmatch(name):
        return [f"{where}: a job type's name is lowercase letters, digits and -"]
    if name == DEFAULT or name in {p.id for p in PHASES}:
        return [f"{where}: {name} is part of Factory itself; choose another name"]
    if not isinstance(value, dict):
        return [f"{where} must be an object"]
    fields = schema.TREE["job_types"]["*"]
    bad = [f"{where}.{k} isn't something a job type can set ({', '.join(fields)}): a type adds to Factory's phases "
           "and can't skip or change them" for k in value if k not in fields and not k.startswith("_")]
    bad += schema.problems({"job_types": {name: value}})
    if bad:
        return bad
    s = setting(config, where)
    for part, allowed in (("roles", ROLES), ("reviewers", LENSES)):
        bad += [f"{where}.{part}.{k}: choose from {', '.join(allowed)}" for k in s[part] if k not in allowed]
        bad += [f"{where}.{part}.{k} needs a model" for k, model in s[part].items() if not model]
    for part in ("checks", "optional_checks"):
        bad += [f"{where}.{part}.{k}: a check's name is lowercase letters, digits and -" for k in s[part] if not NAME.fullmatch(k)]
        bad += [f"{where}.{part}.{k} needs a command" for k, command in s[part].items() if not (command or "").strip()]
    bad += [f"{where}: check {k} is both required and optional" for k in s["checks"] if k in s["optional_checks"]]
    known = setting(config, "job_types")
    bad += [f"{where}.after: {k!r} isn't a job type of this project" for k in s["after"] if k != DEFAULT and k not in known]
    if waits_for(known, name, name):
        bad.append(f"{where}.after: it would wait for itself")
    if s["target_branch"] and not REF.match(s["target_branch"]):
        bad.append(f"{where}.target_branch: {s['target_branch']!r} isn't a branch name")
    if s["target_branch"] and s["target_branch"] == setting(config, "release_branch"):
        bad.append(f"{where}.target_branch is the release branch, which only a person's release updates")
    return bad


def waits_for(known, name, wanted):
    """Whether `name` waits for `wanted`, through any number of other types."""
    seen, todo = set(), [name]
    while todo:
        value = known.get(todo.pop())
        after = value.get("after") if isinstance(value, dict) else None
        for k in after if isinstance(after, list) else []:
            if k == wanted:
                return True
            if isinstance(k, str) and k not in seen:
                seen.add(k)
                todo.append(k)
    return False
