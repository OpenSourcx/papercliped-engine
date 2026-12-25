"""Task groups on disk (factory/groups/<id>/), and who may change them. factory/bin/group has the rules.

    load(root, id), save(root, group), all_groups(root)     group.json; an unreadable group is a problem, not a crash
    find_member(groups, issue=..., job=...)
    changing(root)                      a `with` block for every change, one at a time
    who(), require_role(root, role)     who is asking, and whether they may
    read_text, list_names, config, all_jobs, iso, delivery_mode, needs_approval
"""

import json
import os
import re
import sys
import stat
from datetime import datetime, timezone
from pathlib import Path

from factorylib import cli, delivery_store, jobfile
from factorylib.clock import now, ts
from factorylib.files import locked, read_json, write
from factorylib.jobfile import FULL_SHA
from factorylib.schema import default, setting
from factorylib.transitions import Refused

SCHEMA = 1
ID = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
TEXT_CAP = 20_000
TEXT_FILES = ("spec", "context", "governance")
DELIVERY_MODES = ("group",)
# A branch name git will accept and that can't be mistaken for an option or a path
# trick. The branch must also exist on origin; `job create` checks that.
REF = re.compile(r"^(?!-)(?!.*\.\.)(?!.*//)(?!.*@\{)[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")


def iso(text):
    """A start time as UTC ISO, or refuse."""
    t = ts(text, None)
    if t is None:
        raise Refused(f"not a time: {text!r} (use ISO 8601, like 2026-12-21T14:00:00Z)")
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def groups_dir(root):
    return Path(root) / "factory" / "groups"


def jobs_dir(root):
    return Path(root) / "factory" / "jobs"


def group_dir(root, gid):
    if not ID.fullmatch(str(gid)):
        raise Refused(f"not a group id: {gid!r} (lowercase letters, digits and dashes)")
    return groups_dir(root) / gid


def changing(root):
    """Every change to any group of this project, one at a time: a job can
    only ever be in one group, and that is checked under this lock."""
    if delivery_store.enabled(root) and setting(config(root), "github.app.delivery_store"):
        return locked(delivery_store.private(root) / "groups.lock")
    return locked(groups_dir(root) / ".lock")


def config(root):
    return read_json(Path(root) / "factory" / "config.json") or {}


def rules(root):
    return {k: [str(x) for x in (v if isinstance(v, list) else default(f"groups.{k}"))]
            for k, v in setting(config(root), "groups").items()}


def who():
    """(name, kind): kind is job-agent, agent or person."""
    if os.environ.get("FACTORY_RUNNER_JOB") or os.environ.get("FACTORY_JOB_ROLE"):
        return "job-agent", "job-agent"
    agent = os.environ.get("FACTORY_AGENT", "").strip()
    if agent:
        return f"agent:{agent}", "agent"
    if os.environ.get("FACTORY_VIA") == "board" and cli.started_by_board():
        login = os.environ.get("FACTORY_ACTOR", "").strip()
        return (f"tailnet:{login}" if login else "local"), "person"
    return "local", "person"


def listed(name, allowed):
    return name in allowed or (name.startswith("tailnet:") and "tailnet:*" in allowed)


VERBS = {"approvers": "approve a start", "closers": "close a group", "writers": "change groups"}


def require_role(root, role, people_only=False):
    name, kind = who()
    if kind == "job-agent":
        raise Refused("agents working inside a job can read groups but not change them")
    if people_only:
        if kind != "person":
            raise Refused(f"{name} is an agent; only a person can {VERBS[role]}")
        board = os.environ.get("FACTORY_VIA") == "board" and cli.started_by_board()
        if not board and not sys.stdin.isatty():
            raise Refused(f"{VERBS[role]} from a terminal or the board page")
    if not listed(name, rules(root)[role]):
        raise Refused(f"{name} isn't allowed to do that (config.json groups.{role})")
    return name


def all_jobs(root):
    d = jobs_dir(root)
    paths = {p.name: p / "job.json" for p in d.iterdir()
             if jobfile.JOB_ID.fullmatch(p.name) and (p / "job.json").is_file()} if d.is_dir() else {}
    app = delivery_store.enabled(root)
    protected_ids = set()
    if app and setting(config(root), "github.app.delivery_store"):
        folder = delivery_store.evidence(root, "delivery-jobs", "index").parent
        for p in folder.iterdir():
            if jobfile.JOB_ID.fullmatch(p.name) and (p / "job.json").is_file():
                paths[p.name] = delivery_store.job_path(root, p.name)
                protected_ids.add(p.name)
    out = {}
    for name, path in sorted(paths.items()):
        try:
            job = jobfile.read(path)
            if not (app and job.get("delivery") and name not in protected_ids):
                out[name] = job
        except (OSError, jobfile.Damaged):
            continue
    return out


def validate(raw, gid):
    """A group.json as written by this tool, or None. Anything else is ignored
    (and makes starts fail closed): only explicit, well-formed membership counts."""
    if not isinstance(raw, dict) or raw.get("id") != gid or raw.get("schema") != SCHEMA:
        return None
    members, keys = [], set()
    for m in raw.get("members") or []:
        if not isinstance(m, dict) or not ID.match(str(m.get("key", ""))) or m["key"] in keys:
            return None
        if m.get("job") is not None and not jobfile.JOB_ID.match(str(m["job"])):
            return None
        if m.get("issue") is not None and not isinstance(m["issue"], int):
            return None
        if any(a not in keys for a in m.get("after") or []):
            return None  # dependencies are on earlier members only: no cycles
        keys.add(m["key"])
        members.append(m)
    items = raw.get("acceptance") or []
    if not all(isinstance(i, dict) and ID.match(str(i.get("key", ""))) for i in items):
        return None
    if raw.get("state") not in {"open", "closed"}:
        return None
    gov = raw.get("governance")
    if gov is not None and not isinstance(gov, dict):
        return None
    if isinstance(gov, dict) and "delivery" in gov:
        d = gov["delivery"]
        if not (isinstance(d, dict) and {"mode", "base"} <= set(d) <= {"mode", "base", "target_branch"}
                and d["mode"] in DELIVERY_MODES
                and isinstance(d["base"], str) and FULL_SHA.match(d["base"])):
            return None
        if "target_branch" in d and (not isinstance(d["target_branch"], str)
                or not REF.fullmatch(d["target_branch"])
                or (gov.get("target_branch") and gov["target_branch"] != d["target_branch"])):
            return None
    return raw


def delivery_mode(g):
    """The group's delivery mode ("group"), or None for the per-job flow every group
    and every standalone job has used so far."""
    return (((g.get("governance") or {}).get("delivery")) or {}).get("mode")


def load(root, gid):
    if delivery_store.enabled(root) and setting(config(root), "github.app.delivery_store"):
        if delivery_store.evidence(root, "migrations", gid).exists():
            raise Refused("Complete the interrupted owner-managed migration")
        path = delivery_store.evidence(root, "groups", gid)
        if path.exists():
            raw = validate(read_json(path), gid)
            if not raw or raw.get("delivery_repo") != setting(config(root), "github.repo"):
                raise Refused("Protected group metadata is damaged or belongs to another repository")
            return raw
    raw = read_json(group_dir(root, gid) / "group.json")
    if delivery_store.enabled(root) and raw and delivery_mode(raw):
        raise Refused("Legacy delivery group requires owner-managed revalidation")
    return validate(raw, gid)


def legacy(root, gid):
    """A delivery group from before the protected store, as its file has it, or None."""
    raw = read_json(group_dir(root, gid) / "group.json")
    return validate(raw, gid) if isinstance(raw, dict) and delivery_mode(raw) else None


def group_ids(root):
    d = groups_dir(root)
    ids = {p.name for p in d.iterdir() if p.is_dir() and ID.fullmatch(p.name) and (p / "group.json").exists()} if d.is_dir() else set()
    if delivery_store.enabled(root) and setting(config(root), "github.app.delivery_store"):
        folder = delivery_store.evidence(root, "groups", "index").parent
        ids.update(p.stem for p in folder.glob("*.json") if ID.fullmatch(p.stem))
    return sorted(ids)


def all_groups(root):
    """(groups, problems): problems name group folders whose group.json
    couldn't be read or isn't one this tool wrote."""
    groups, problems = [], []
    for gid in group_ids(root):
        try:
            g = load(root, gid)
        except Refused:
            g = None
        if g is None:
            problems.append(gid)
        else:
            groups.append(g)
    return groups, problems


def find_member(groups, issue=None, job=None):
    for g in groups:
        for m in g["members"]:
            if (issue is not None and m.get("issue") == issue) or (job is not None and m.get("job") == job):
                return g, m
    return None, None


def read_text(root, gid, name, cap=TEXT_CAP):
    try:
        text = (group_dir(root, gid) / f"{name}.md").read_text(errors="replace")
    except OSError:
        return ""
    return text[:cap]


def needs_approval(g, m):
    return bool(m.get("needs_approval") or (g.get("governance") or {}).get("needs_approval"))


def list_names(d):
    try:
        return sorted(p.name for p in Path(d).iterdir() if p.is_file() and NAME.match(p.name))
    except OSError:
        return []


def save(root, g, event, detail=None):
    g["updated"] = now()
    if delivery_store.enabled(root) and delivery_mode(g):
        if delivery_store.evidence(root, "publications", g["id"]).exists():
            raise Refused("Resolve the pending publication before changing group governance")
        path = delivery_store.evidence(root, "groups", g["id"])
        previous = read_json(path)
        repo = setting(config(root), "github.repo")
        if path.exists() and (not previous or previous.get("delivery_repo") != repo):
            raise Refused("Cannot replace damaged or foreign protected metadata")
        for folder in (Path(root), Path(root) / "factory", groups_dir(root), group_dir(root, g["id"])):
            folder.mkdir(exist_ok=True)
            st = folder.lstat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o022:
                raise Refused("Unsafe group metadata projection parent")
        g["delivery_repo"] = repo
        if previous and previous["governance"]["delivery"] != g["governance"]["delivery"]:
            raise Refused("Delivery pin cannot change")
        if not previous and event != "created":
            raise Refused("Legacy delivery group requires owner-managed revalidation")
        write(path, json.dumps(g), private=True)
    write(group_dir(root, g["id"]) / "group.json", json.dumps(g, indent=2) + "\n")
    name, _ = who()
    line = json.dumps({"at": now(), "actor": name, "event": event, **(detail or {})})
    with os.fdopen(os.open(group_dir(root, g["id"]) / "events.jsonl",
                          os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644), "a") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise Refused("Unsafe group event log")
        f.write(line + "\n")
