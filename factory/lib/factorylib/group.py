"""Task groups: Project → optional task group → jobs.

A task group collects jobs of one project that belong together, with the
group's own spec, context, governance, acceptance, outputs and evidence. A job
that is in no group stays a standalone job, exactly as before. Groups never
cross projects: they live in this project's factory/groups/ and can only name
this project's jobs and issues.

The group adds no workflow of its own. A member job is an ordinary factory job
(factory/bin/job, factory/bin/runner); a group's status is read from its jobs'
job.json and runner files, plus the group's declared acceptance.

Usage:
  group create <group> --title T [--acceptance KEY=TEXT]... [--needs-approval]
               [--max-rounds N] [--target-branch REF] [--delivery group] [--spec FILE]
               [--context FILE] [--governance FILE]
  group set <group> [--title T] [--spec FILE] [--context FILE] [--governance FILE]
               [--needs-approval] [--max-rounds N] [--target-branch REF] [--delivery group]
  group acceptance <group> KEY=TEXT     declare one more acceptance item
  group add <group> <member> (--job JOB | --issue N) [--title T] [--optional]
               [--after MEMBER]... [--not-before ISO-TIME] [--needs-approval]
  group accept <group> <item> [--evidence FILE|-]   an acceptance item is met
  group approve <group> <member>        a person allows a member to start
  group close <group> [--note TEXT]     close a complete group; history stays
  group output <group> <name>           save stdin as one of the group's outputs
  group show <group> [--json]
  group list [--json]
  group graph [--json]                  groups, standalone jobs and running jobs
  group check <issue>                   may a job for this issue start now? (exit 3: no)
  group delivery <group> status [--json]
                                what stands between a delivery group and its one pull request
  group delivery <group> migrate --evidence FILE
                                owner-managed migration of independently verified completed legacy members
  group delivery <group> check [NAME]   run factory/checks.sh on the exact group head; record it
  group delivery <group> record goal|approver|<check-name> --status pass|fail [--head SHA]
               [--decision app|human] [--evidence FILE|-]
                                record the goal proof, the approver's routing, or a reviewer's
                                result against the group's exact head
  group delivery <group> approve --head SHA
                                a maintainer approves that exact head (a person, not an agent)
  group due [--json]                    members that may start now (starts nothing)

A group may name its own target branch (`--target-branch core/professional`).
Every job started for one of its members branches from, is tested against and
opens its pull request against that branch, instead of the project's
config.json `base_branch`. A group without one, and every standalone job, uses
the project default as before. The branch a job resolved is recorded in its
job.json when the job is created and never changes after that, so a group
retargeted later does not move a job that is already running.

A group may be created with `--delivery group`: its jobs integrate locally on one group
branch and ship as a single group pull request instead of one PR each (docs/GROUP-DELIVERY.md).
That is chosen only when the group is created, and it pins the commit origin/<target> is at
right then. An existing group is never migrated, a delivery group can't be retargeted, and a
job that already has its own PR can't join one. Without the flag nothing changes.

Who may do what (config.json "groups"; the defaults are below):
  writers   ["local", "agent:orchestrator"]  create, set, acceptance, add, accept, output
  approvers ["local"]                        approve (people only)
  closers   ["local", "tailnet:*"]           close (people only)
"local" is someone at this machine's terminal or its board page;
"agent:<name>" is a program that sets FACTORY_AGENT=<name>; "tailnet:<login>" is a
board user on the phone view the board already lets act. Agents working inside a
job (FACTORY_RUNNER_JOB or FACTORY_JOB_ROLE set) only read. Approve and close also
need a terminal or the board. These are the factory's rules for its own tools,
not a wall against another program running as you.

Every change is idempotent: repeating it changes nothing, and a repeat that
differs from what is there is refused. Starting fails closed: `job create` for an
issue that is a member refuses while a dependency isn't merged, the start time
hasn't come, a needed approval is missing, the group is closed or a group file
can't be read. Nothing here starts a job on its own.
"""

import json
import subprocess
import sys
from pathlib import Path

from factorylib import delivery_store, group_delivery, group_migration, held
from factorylib.clock import now
from factorylib.files import read_json, write
from factorylib.groupcheck import check_evidence, run_group_check
from factorylib.groupstatus import (
    delivery_facts, delivery_status, graph, group_status, member_statuses, start_check, summary, target_branch,
    unread, view,
)
from factorylib.groupstore import (
    DELIVERY_MODES, ID, NAME, REF, SCHEMA, TEXT_CAP, TEXT_FILES, all_groups, all_jobs, changing, config,
    delivery_mode, find_member, group_dir, iso, load, read_text, require_role, save, validate, who,
)
from factorylib.install import HERE
from factorylib.github import app_call, isolation_problems, isolation_text
from factorylib.jobfile import FULL_SHA, JOB_ID
from factorylib.transitions import Refused


def pin_base(root, target):
    """The exact commit the group is created from: what origin/<target> is right now.
    A group is pinned to verified upstream history, never to a branch an agent names,
    so a delivery group refuses to exist where that history isn't known."""
    if delivery_store.enabled(root):
        if isolation_problems():
            raise Refused(isolation_text())
        proof = app_call("group_base", base=target)
        sha = proof.get("base_commit")
        if not isinstance(sha, str) or not FULL_SHA.fullmatch(sha):
            raise Refused("The broker did not return an exact target base")
        delivery_store.import_pack(root, root, sha)
        return sha
    res = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "--quiet",
                          f"refs/remotes/origin/{target}^{{commit}}"],
                         capture_output=True, text=True, timeout=30)
    sha = res.stdout.strip()
    if res.returncode != 0 or not FULL_SHA.match(sha):
        raise Refused(f"can't pin the group's base: origin/{target} isn't known here. "
                      f"Run `git fetch origin {target}` and try again")
    return sha


def check_delivery(delivery):
    if delivery is not None and delivery not in DELIVERY_MODES:
        raise Refused(f"--delivery {delivery!r} isn't a delivery mode (the only one is "
                      f"{DELIVERY_MODES[0]!r}; leave it off for the per-job flow)")


def bind(root, issue, job_id, by="job create"):
    """Record the job started for a member's issue. Called by `job create`."""
    with changing(root):
        groups, _ = all_groups(root)
        g, m = find_member(groups, issue=issue)
        if g is None:
            return None
        if m.get("job") and m["job"] != job_id:
            raise Refused(f"{g['id']}/{m['key']} is already job {m['job']}")
        if m.get("job") == job_id:
            return g["id"]
        m["job"] = job_id
        save(root, g, "started", {"member": m["key"], "job": job_id, "by": by})
        return g["id"]


def parse_acceptance(text):
    key, sep, body = str(text).partition("=")
    key = key.strip()
    if not sep or not ID.match(key) or not body.strip():
        raise Refused(f"acceptance items are KEY=TEXT with a lowercase key: {text!r}")
    return {"key": key, "text": body.strip()[:2000], "done": False, "by": None, "at": None, "evidence": None}


def governance(root, needs=None, max_rounds=None, old=None, target_branch=None):
    gov = dict(old or {})
    if needs:
        gov["needs_approval"] = True
    elif old is None:
        gov["needs_approval"] = False
    if target_branch is not None:
        ref = str(target_branch).strip()
        if not REF.match(ref) or ref.endswith((".lock", "/", ".")):
            raise Refused(f"--target-branch {target_branch!r} isn't a branch name")
        gov["target_branch"] = ref
    if max_rounds is not None:
        project_max = int(config(root).get("max_rounds") or 0)
        if max_rounds < 1:
            raise Refused("--max-rounds must be at least 1")
        if project_max and max_rounds > project_max:
            raise Refused(f"the project allows {project_max} rounds; a group can only lower that, not raise it")
        gov["max_rounds"] = max_rounds
    return gov


def read_file_arg(path):
    if path is None:
        return None
    text = sys.stdin.read() if path == "-" else Path(path).read_text()
    if len(text) > TEXT_CAP:
        raise Refused(f"{path} is longer than {TEXT_CAP} characters")
    return text


def write_texts(root, gid, texts):
    changed = []
    for name, text in texts.items():
        if text is None:
            continue
        p = group_dir(root, gid) / f"{name}.md"
        if not p.exists() or p.read_text() != text:
            write(p, text)
            changed.append(name)
    return changed


def cmd_create(root, gid, title, acceptance, needs, max_rounds, texts, target=None, delivery=None):
    require_role(root, "writers")
    check_delivery(delivery)
    d = group_dir(root, gid)
    if not title or not title.strip():
        raise Refused("give the group a --title")
    items = [parse_acceptance(a) for a in acceptance]
    if len({i["key"] for i in items}) != len(items):
        raise Refused("two acceptance items share a key")
    gov = governance(root, needs, max_rounds, target_branch=target)
    if delivery:
        tgt = gov.get("target_branch") or config(root).get("base_branch")
        if not tgt:
            raise Refused("this project has no config.json base_branch to pin the group to")
    want = dict(gov, **({"delivery": {"mode": delivery}} if delivery else {}))
    with changing(root):
        existing = load(root, gid) if delivery_store.enabled(root) else read_json(d / "group.json")
        if existing is not None:
            g = validate(existing, gid)
            if g is None:
                raise Refused(f"factory/groups/{gid}/group.json exists but can't be read")
            same = (g.get("title") == title.strip()
                    and [(i["key"], i["text"]) for i in g["acceptance"]] == [(i["key"], i["text"]) for i in items]
                    and _unpinned(g.get("governance")) == want
                    and all(t is None or read_text(root, gid, n) == t for n, t in texts.items()))
            if not same:
                raise Refused(f"group {gid} already exists with other settings; use `group set` to change it")
            return g, False
        if d.exists() and any(d.iterdir()):
            raise Refused(f"factory/groups/{gid}/ exists and isn't a group")
        if delivery:
            gov["delivery"] = {"mode": delivery, "base": pin_base(root, tgt), "target_branch": tgt}
        name, _ = who()
        g = {"schema": SCHEMA, "id": gid, "title": title.strip(), "state": "open",
             "created": now(), "created_by": name, "updated": None, "governance": gov,
             "acceptance": items, "members": [], "closed_at": None, "closed_by": None, "close_note": None}
        d.parent.mkdir(mode=0o755, exist_ok=True)
        d.mkdir(mode=0o755, exist_ok=True)
        for sub in ("outputs", "evidence"):
            (d / sub).mkdir(exist_ok=True)
        write_texts(root, gid, texts)
        save(root, g, "created", {"title": g["title"]})
        return g, True


def _unpinned(gov):
    """A governance dict with the delivery pin reduced to its mode, so repeating a
    create compares what was asked for and not the upstream commit it pinned then."""
    gov = dict(gov or {})
    if isinstance(gov.get("delivery"), dict):
        gov["delivery"] = {"mode": gov["delivery"].get("mode")}
    return gov


def must_load(root, gid):
    g = load(root, gid)
    if g is None:
        if (group_dir(root, gid) / "group.json").exists():
            raise Refused(f"factory/groups/{gid}/group.json can't be read")
        raise Refused(f"no group {gid} in this project")
    return g


def require_open(g):
    if g["state"] != "open":
        raise Refused(f"group {g['id']} is closed")


def cmd_set(root, gid, title, needs, max_rounds, texts, target=None, delivery=None):
    require_role(root, "writers")
    check_delivery(delivery)
    with changing(root):
        g = must_load(root, gid)
        require_open(g)
        mode = delivery_mode(g)
        if delivery is not None and delivery != mode:
            raise Refused(f"group delivery is chosen when a group is created, so group {gid} stays "
                          "on the per-job flow: existing groups are never migrated. Create a new "
                          f"group with --delivery {delivery} for the jobs that should ship as one PR")
        if mode and target is not None and target != (g.get("governance") or {}).get("target_branch"):
            raise Refused(f"group {gid}'s target branch is pinned with its base commit; "
                          "create a new group to deliver to a different branch")
        changes = []
        if title is not None and title.strip() and title.strip() != g["title"]:
            g["title"] = title.strip()
            changes.append("title")
        gov = governance(root, needs, max_rounds, old=g.get("governance") or {},
                         target_branch=target)  # keeps delivery: it is copied from `old`
        if gov != (g.get("governance") or {}):
            g["governance"] = gov
            changes.append("governance")
        changes += write_texts(root, gid, texts)
        if changes:
            save(root, g, "updated", {"changed": changes})
        return changes


def cmd_acceptance(root, gid, text):
    require_role(root, "writers")
    item = parse_acceptance(text)
    with changing(root):
        g = must_load(root, gid)
        require_open(g)
        old = next((i for i in g["acceptance"] if i["key"] == item["key"]), None)
        if old:
            if old["text"] != item["text"]:
                raise Refused(f"acceptance item {item['key']} already says something else")
            return False
        g["acceptance"].append(item)
        save(root, g, "acceptance-declared", {"item": item["key"]})
        return True


def cmd_add(root, gid, key, job=None, issue=None, title=None, optional=False, after=(), not_before=None, needs=False):
    require_role(root, "writers")
    if not ID.match(str(key)):
        raise Refused(f"not a member name: {key!r} (lowercase letters, digits and dashes)")
    if (job is None) == (issue is None):
        raise Refused("give exactly one of --job or --issue")
    if job is not None and not JOB_ID.match(job):
        raise Refused(f"not a job id: {job!r}")
    nb = iso(not_before) if not_before else None
    with changing(root):
        g = must_load(root, gid)
        require_open(g)
        jobs = all_jobs(root)
        if job is not None:
            if job not in jobs:
                raise Refused(f"no job {job} in this project")
            issue = jobs[job].get("issue")
        elif issue is not None:
            started = [j for j in jobs.values() if j.get("issue") == issue]
            if started:
                raise Refused(f"issue #{issue} already has job {started[0]['id']}; add it with --job")
        keys = [m["key"] for m in g["members"]]
        for a in after:
            if a not in keys:
                raise Refused(f"--after {a}: no member {a} in group {gid} (add it first)")
        want = {"key": key, "title": (title or "").strip() or None, "job": job, "issue": issue,
                "required": not optional, "after": list(dict.fromkeys(after)), "not_before": nb,
                "needs_approval": bool(needs)}
        old = next((m for m in g["members"] if m["key"] == key), None)
        if old:
            if all(old.get(k) == v for k, v in want.items() if not (k == "job" and v is None and old.get("job"))):
                return False
            raise Refused(f"{gid}/{key} already exists with other settings")
        if delivery_mode(g) and job is not None and jobs[job].get("pr"):
            raise Refused(f"{job} already has PR #{jobs[job]['pr']}; a delivery group ships one PR "
                          "for all its jobs and never absorbs a job that opened its own")
        g_held, _ = held.member(root, issue=issue, job=job)
        j_held = [j["id"] for j in held.jobs(root).values() if j["issue"] == issue]
        if g_held or j_held:
            raise Refused(f"issue #{issue} belongs to {g_held['id'] if g_held else j_held[0]}, which is kept for its owner")
        groups, _ = all_groups(root)
        for other in groups:
            for m in other["members"]:
                if (job and m.get("job") == job) or (issue is not None and m.get("issue") == issue):
                    raise Refused(f"{'job ' + job if job else f'issue #{issue}'} is already in "
                                  f"{other['id']}/{m['key']}; a job belongs to one group at most")
        name, _ = who()
        g["members"].append({**want, "approval": None, "added_by": name, "added_at": now()})
        save(root, g, "member-added", {"member": key, "job": job, "issue": issue})
        return True


def cmd_accept(root, gid, item_key, evidence=None):
    who = require_role(root, "writers")
    with changing(root):
        g = must_load(root, gid)
        require_open(g)
        item = next((i for i in g["acceptance"] if i["key"] == item_key), None)
        if item is None:
            raise Refused(f"group {gid} has no acceptance item {item_key}")
        if item.get("done"):
            return False
        if evidence is not None:
            name = f"{item_key}.md"
            write(group_dir(root, gid) / "evidence" / name, evidence)
            item["evidence"] = f"evidence/{name}"
        item.update(done=True, by=who, at=now())
        save(root, g, "acceptance-met", {"item": item_key, "evidence": item.get("evidence")})
        return True


def cmd_approve(root, gid, key):
    who = require_role(root, "approvers", people_only=True)
    with changing(root):
        g = must_load(root, gid)
        require_open(g)
        m = next((x for x in g["members"] if x["key"] == key), None)
        if m is None:
            raise Refused(f"group {gid} has no member {key}")
        if m.get("approval"):
            return False
        m["approval"] = {"by": who, "at": now()}
        save(root, g, "start-approved", {"member": key})
        return True


def cmd_close(root, gid, note=None):
    who = require_role(root, "closers", people_only=True)
    with changing(root):
        g = must_load(root, gid)
        if g["state"] == "closed":
            return False
        st = group_status(g, member_statuses(root, g, all_jobs(root), config(root)))
        if st["status"] != "complete":
            raise Refused(f"only a complete group can be closed; {gid} is {st['label'].lower()}")
        g.update(state="closed", closed_at=now(), closed_by=who, close_note=(note or "").strip()[:2000] or None)
        save(root, g, "closed", {"note": g["close_note"]})
        return True


def cmd_output(root, gid, name, text):
    require_role(root, "writers")
    if not NAME.match(name) or ".." in name:
        raise Refused(f"not a file name: {name!r}")
    if len(text) > 1_000_000:
        raise Refused("an output is at most 1 MB")
    with changing(root):
        g = must_load(root, gid)
        require_open(g)
        p = group_dir(root, gid) / "outputs" / name
        if p.exists() and p.read_text(errors="replace") == text:
            return False
        write(p, text)
        save(root, g, "output-saved", {"name": name})
        return True


ROOT = HERE.repo


def take(args, flag, many=False, cast=str):
    vals = []
    while flag in args:
        i = args.index(flag)
        if i + 1 >= len(args):
            raise Refused(f"{flag} needs a value")
        vals.append(cast(args[i + 1]))
        del args[i:i + 2]
    return vals if many else (vals[-1] if vals else None)


def take_flag(args, flag):
    if flag in args:
        args.remove(flag)
        return True
    return False


def as_int(text):
    try:
        return int(text)
    except ValueError:
        raise Refused(f"not a number: {text!r}")


def show_text(s):
    lines = [f"{s['id']}: {s['title']} [{s['label']}]{' (green)' if s['green'] else ''}",
             f"  target branch: {s.get('target_branch') or '?'}"
             + (" (this group's own)" if str(s.get("target_source", "")).startswith("group:")
                else " (the project default)")]
    for m in s["members"]:
        req = "" if m["required"] else " (optional)"
        after = f" after {', '.join(m['after'])}" if m["after"] else ""
        what = m["job"] or (f"issue #{m['issue']}" if m["issue"] is not None else "no issue")
        target = f" → {m['target_branch']}" + ("" if m.get("target_recorded") else " (on start)")
        lines.append(f"  - {m['key']}{req}: {what}{after}{target} -> {m['label']}")
    for i in s["acceptance"]:
        lines.append(f"  [{'x' if i['done'] else ' '}] {i['key']}: {i['text']}")
    return "\n".join(lines)


def cmd_delivery(root, args, as_json):
    if len(args) >= 2 and args[1] != "status":
        with changing(root):
            return delivery_locked(root, args, as_json)
    return delivery_locked(root, args, as_json)


def delivery_locked(root, args, as_json):
    if len(args) < 2:
        raise Refused(f"bad arguments: delivery {' '.join(args)}")
    gid, sub = args[0], args[1]
    rest = list(args[2:])
    if sub == "migrate":
        require_role(root, "writers", people_only=True)
        filename = take(rest, "--evidence")
        if rest or not filename:
            raise Refused("Migration requires --evidence FILE in the coordinator store")
        try:
            group_migration.migrate(root, gid, filename)
        except (OSError, ValueError, KeyError, group_delivery.DeliveryError) as exc:
            raise Refused(f"Migration evidence or history could not be verified: {exc}") from exc
        print(f"{gid}: verified legacy migration recorded")
        return 0
    g = must_load(root, gid)
    try:
        if sub == "status" and not rest:
            st = delivery_status(root, g)
            print(json.dumps(st, indent=2) if as_json else
                  f"{gid}: {st['state']}"
                  + (f" at {st['head'][:7]}" if st["head"] else "")
                  + f"\n  {st['reason']}"
                  + ("\n  The ledger was written at another head and counts as nothing." if st["stale"] else "")
                  + (f"\n  Published as PR #{st['published']['number']}: {st['published']['url']}"
                     if st.get("published") else ""))
        elif sub == "check" and len(rest) <= 1:
            require_role(root, "writers")
            ok, head = run_group_check(root, g, rest[0] if rest else "checks")
            print(f"{gid}: {rest[0] if rest else 'checks'} {'passed' if ok else 'failed'} at {head[:7]}")
            return 0 if ok else 1
        elif sub == "record" and rest:
            require_role(root, "writers")
            status = take(rest, "--status")
            decision = take(rest, "--decision")
            head = take(rest, "--head")
            evidence = read_file_arg(take(rest, "--evidence")) or ""
            if len(rest) != 1:
                raise Refused(f"bad arguments: delivery {' '.join(args)}")
            what = rest[0]
            f = delivery_facts(root, g)
            head = head or f["head"]
            if not head:
                raise Refused("no member is integrated into this group yet")
            check_evidence(what, status, decision, evidence)
            if what == "goal":
                group_delivery.record(root, gid, "goal", repo=f["repo"], head=head, status=status, detail=evidence)
            elif what == "approver":
                group_delivery.record(root, gid, "approver", repo=f["repo"], head=head,
                          decision=decision if status == "pass" else "reject", detail=evidence)
            else:
                group_delivery.record(root, gid, "check", repo=f["repo"], head=head, name=what, status=status, detail=evidence)
            print(f"{gid}: recorded {what} ({status})")
        elif sub == "approve":
            who = require_role(root, "approvers", people_only=True)
            head = take(rest, "--head")
            if rest or not head:
                raise Refused("a maintainer approves one exact head: group delivery <group> approve --head SHA")
            group_delivery.record(root, gid, "human", repo=delivery_facts(root, g)["repo"], head=head, by=who)
            print(f"{gid}: head {head[:7]} approved by {who}")
        else:
            raise Refused(f"bad arguments: delivery {' '.join(args)}\n\n{__doc__.strip()}")
    except group_delivery.DeliveryError as exc:
        raise Refused(str(exc)) from exc
    return 0


def main(argv, root=ROOT):
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__.strip())
        return 0
    cmd, args = argv[0], list(argv[1:])
    as_json = take_flag(args, "--json")
    try:
        if cmd in {"create", "set"} and args:
            title = take(args, "--title")
            acc = take(args, "--acceptance", many=True) if cmd == "create" else []
            needs = take_flag(args, "--needs-approval")
            mr = take(args, "--max-rounds", cast=as_int)
            target = take(args, "--target-branch")
            delivery = take(args, "--delivery")
            texts = {n: read_file_arg(take(args, f"--{n}")) for n in TEXT_FILES}
            if len(args) != 1:
                raise Refused(f"bad arguments: {' '.join(argv)}")
            if cmd == "create":
                g, made = cmd_create(root, args[0], title, acc, needs, mr, texts, target, delivery)
                print(json.dumps({"id": g["id"], "created": made}) if as_json else
                      f"{'created' if made else 'exists, unchanged:'} {g['id']}")
            else:
                changed = cmd_set(root, args[0], title, needs, mr, texts, target, delivery)
                print(f"{args[0]}: " + (", ".join(changed) + " changed" if changed else "unchanged"))
        elif cmd == "acceptance" and len(args) == 2:
            print("declared" if cmd_acceptance(root, args[0], args[1]) else "already declared")
        elif cmd == "add" and len(args) >= 2:
            job = take(args, "--job")
            issue = take(args, "--issue", cast=as_int)
            title = take(args, "--title")
            after = take(args, "--after", many=True)
            nb = take(args, "--not-before")
            optional = take_flag(args, "--optional")
            needs = take_flag(args, "--needs-approval")
            if len(args) != 2:
                raise Refused(f"bad arguments: {' '.join(argv)}")
            made = cmd_add(root, args[0], args[1], job, issue, title, optional, after, nb, needs)
            print(f"{args[0]}/{args[1]}: {'added' if made else 'already there, unchanged'}")
        elif cmd == "accept" and len(args) >= 2:
            ev = read_file_arg(take(args, "--evidence"))
            if len(args) != 2:
                raise Refused(f"bad arguments: {' '.join(argv)}")
            print("met" if cmd_accept(root, args[0], args[1], ev) else "already met")
        elif cmd == "approve" and len(args) == 2:
            print("approved" if cmd_approve(root, *args) else "already approved")
        elif cmd == "close" and len(args) >= 1:
            note = take(args, "--note")
            if len(args) != 1:
                raise Refused(f"bad arguments: {' '.join(argv)}")
            print("closed" if cmd_close(root, args[0], note) else "already closed")
        elif cmd == "output" and len(args) == 2:
            print("saved" if cmd_output(root, args[0], args[1], sys.stdin.read()) else "unchanged")
        elif cmd == "show" and len(args) == 1:
            v = view(root, args[0])
            if v is None:
                must_load(root, args[0])
            print(json.dumps(v, indent=2) if as_json else show_text(v))
        elif cmd == "list" and not args:
            groups, problems = unread(root)
            kept = held.groups(root)
            jobs, conf = all_jobs(root), config(root)
            rows = [summary(root, g, jobs, conf) for g in groups]
            if as_json:
                print(json.dumps({"groups": rows, "problems": problems, "held": sorted(kept)}, indent=2))
            else:
                for s in rows:
                    print(f"{s['id']}\t{s['state']}\t{s['status']}\t{s['title']}")
                for gid, g in kept.items():
                    print(f"{gid}\t{g['state']}\t{held.LEGACY}\t{g['title']}")
                for p in problems:
                    print(f"{p}\tunreadable", file=sys.stderr)
        elif cmd == "graph" and not args:
            data = graph(root)
            if as_json:
                print(json.dumps(data, indent=2))
            else:
                for s in data["groups"]:
                    print(show_text(s))
                for j in data["standalone"]:
                    print(f"standalone {j['id']}: {j['label']}")
        elif cmd == "delivery":
            return cmd_delivery(root, args, as_json)
        elif cmd == "check" and len(args) == 1:
            ok, why, _g, _m = start_check(root, issue=as_int(args[0].lstrip("#")))
            print(why)
            return 0 if ok else 3
        elif cmd == "due" and not args:
            groups, _ = all_groups(root)
            jobs, conf = all_jobs(root), config(root)
            due = [{"group": g["id"], "member": m["key"], "issue": m["issue"]}
                   for g in groups if g["state"] == "open"
                   for m in g["members"]
                   if member_statuses(root, g, jobs, conf)[m["key"]]["status"] == "ready"]
            print(json.dumps(due, indent=2) if as_json else
                  "\n".join(f"{d['group']}/{d['member']}\tissue #{d['issue']}" for d in due) or "nothing is due")
        else:
            raise Refused(f"bad arguments: {' '.join(argv)}\n\n{__doc__.strip()}")
    except Refused as e:
        print(f"group: {e}", file=sys.stderr)
        return 1
    return 0
