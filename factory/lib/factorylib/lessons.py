"""The lessons this project learned: factory/memory/memory.json.

    load_lessons()          the store, locked until this process exits
    save_lessons(data), find_lesson(data, id), remember(data, kind, text, job, ...)
    score(lesson, paths), compact(data), local_search(data, query, limit)
    show(lesson)            one line about it
"""

import fcntl
import json
import re
import time
from functools import partial

from factorylib import cli
from factorylib.clock import now, ts
from factorylib.files import write
from factorylib.project import CONFIG, FACTORY
from factorylib.schema import setting

MEMORY = FACTORY / "memory"
STORE = MEMORY / "memory.json"
SETTINGS = setting(CONFIG, "memory")
die = partial(cli.fail, "memory")
LENSES = ("code", "security", "ux", "ui")
STOPWORDS = set("""a an the and or but if then else of to in on at by for with from into onto is are was
were be been being it its this that these those there here as not no do does did done has have had
should must can could would will may might so than too very just also only any all each every some
such which who whom whose what when where why how i we you they he she them our your their
""".split())
TEXT_CAP = 320          # characters kept per lesson
FEEDBACK_CAP = 600      # your feedback is worth keeping longer
_lock = None


def load_lessons():
    """The store, locked until this process exits (one writer at a time)."""
    global _lock
    MEMORY.mkdir(parents=True, exist_ok=True)
    ignore = MEMORY / ".gitignore"
    if not ignore.exists():  # local state, like factory/jobs/: never committed
        ignore.write_text("# factory/bin/memory's store: local to this machine\n*\n")
    if _lock is None:
        _lock = open(MEMORY / ".lock", "w")
        fcntl.flock(_lock, fcntl.LOCK_EX)
    if STORE.exists():
        try:
            data = json.loads(STORE.read_text())
        except ValueError:
            die(f"{STORE} isn't valid JSON; fix or delete it")
    else:
        data = {}
    data.setdefault("version", 1)
    data.setdefault("next_id", 1)
    data.setdefault("entries", [])
    data.setdefault("learned", {})
    data.setdefault("rounds", {})
    return data


def save_lessons(data):
    write(STORE, json.dumps(data, indent=1) + "\n")


def find_lesson(data, ident):
    ident = ident if ident.startswith(("m", "j")) else f"m{ident}"
    for e in [*data["entries"], *(data.get("job_lessons") or [])]:
        if e["id"] == ident:
            return e
    die(f"no lesson {ident} (see `memory list --all`)")


PATH_RE = re.compile(r"`?((?:[\w.-]+/)*[\w-]+\.[A-Za-z0-9]{1,8})(?::\d+(?:-\d+)?)?`?")


def paths_in(text):
    out = []
    for m in PATH_RE.finditer(text):
        p = m.group(1)
        if "/" in p or "." in p.split("/")[-1][1:]:
            if not re.fullmatch(r"[\d.]+", p) and not p.lower().endswith((".e", ".g", ".i")):
                out.append(p)
    return list(dict.fromkeys(out))[:6]


def tidy(text, cap=TEXT_CAP):
    """One line, without markdown emphasis, cut at a sentence end near `cap`."""
    t = re.sub(r"\s+", " ", text.replace("**", "")).strip()
    if len(t) <= cap:
        return t
    cut = t[:cap]
    end = max(cut.rfind(". "), cut.rfind("; "))
    return (cut[:end + 1] if end > cap // 2 else cut.rstrip() + "…").strip()


def words(text):
    toks = re.findall(r"[a-z][a-z0-9_]+", text.lower())
    return {t for t in toks if t not in STOPWORDS and len(t) > 2}


def similar(a, b):
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return False
    return len(wa & wb) / len(wa | wb) >= 0.5


def remember(data, kind, text, job_id, lens=None, audience=None, paths=None, cap=TEXT_CAP):
    """Add a lesson, or count it again when a similar one exists. Returns 'new', 'hit' or 'seen'."""
    text = tidy(text, cap)
    if len(text) < 12:
        return None
    for e in data["entries"]:
        if e["kind"] == kind and e.get("lens") == lens and similar(e["text"], text):
            if job_id in e["jobs"]:
                return "seen"
            e["jobs"].append(job_id)
            e["hits"] += 1
            e["last"] = now()
            e["paths"] = list(dict.fromkeys(e["paths"] + (paths or [])))[:8]
            return "hit"
    data["entries"].append({
        "id": f"m{data['next_id']}", "kind": kind, "lens": lens,
        "audience": audience or ["build"], "text": text, "paths": (paths or [])[:8],
        "jobs": [job_id], "hits": 1, "first": now(), "last": now(), "pinned": False,
    })
    data["next_id"] += 1
    return "new"


def days_since(when):
    return (time.time() - ts(when, unknown=time.time() - 999 * 86400)) / 86400


def score(e, job_paths=()):
    s = e["hits"] * 3.0 - min(days_since(e["last"]), 365) / 30.0
    if job_paths and set(e["paths"]) & set(job_paths):
        s += 4
    if any(jp.split("/")[0] == p.split("/")[0] for p in e["paths"] for jp in job_paths if "/" in p and "/" in jp):
        s += 1
    if e["kind"] in {"note", "feedback"}:
        s += 2
    if e.get("pinned"):
        s += 100
    return s


def compact(data):
    """Drop one-off lessons past stale_days, then the least useful past max_entries."""
    keep = []
    for e in data["entries"]:
        stale = e["hits"] == 1 and not e.get("pinned") and e["kind"] not in {"note"} \
            and days_since(e["last"]) > SETTINGS["stale_days"]
        if not stale:
            keep.append(e)
    cap = SETTINGS["max_entries"]
    if len(keep) > cap:
        protected = [e for e in keep if e.get("pinned") or e["kind"] == "note"]
        rest = sorted((e for e in keep if e not in protected), key=score, reverse=True)
        keep = protected + rest[:max(cap - len(protected), 0)]
    dropped = len(data["entries"]) - len(keep)
    data["entries"] = [e for e in data["entries"] if e in keep]
    return dropped


def show(e):
    tag = f"{e['lens']} · " if e.get("lens") else ""
    seen = f"{e['hits']} jobs · " if e["hits"] > 1 else ""
    where = f" ({', '.join('`' + p + '`' for p in e['paths'][:3])})" if e["paths"] else ""
    pin = "pinned · " if e.get("pinned") else ""
    return f"- [{e['id']}] {pin}{tag}{seen}{e['text']}{where}"


def local_search(data, query, limit):
    q = words(query)
    hits = []
    for e in data["entries"]:
        overlap = len(q & words(e["text"]))
        if overlap:
            hits.append((overlap, score(e), e))
    hits.sort(key=lambda h: (h[0], h[1]), reverse=True)
    return [h[2] for h in hits[:limit]]
