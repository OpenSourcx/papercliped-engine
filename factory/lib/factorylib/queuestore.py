"""The merge queues on disk, one per repository and target branch, and the leases on shared files.

    read_queue, write_queue, all_queues, changing(path)
    find_entry, open_entries, position, head_of, claim_live     an entry and its place
    lease_holder, take_leases, release_leases                   one job at a time on a changelog or lockfile
    settings(conf)                                              config.json merge_queue, with its defaults
"""

import json
import re
import time
from functools import partial

from factorylib import cli
from factorylib.clock import now, ts
from factorylib.files import locked, write_json
from factorylib.install import HERE
from factorylib.schema import setting

die = partial(cli.fail, "mergequeue")
REPO = HERE.repo
FACTORY = REPO / "factory"
JOBS = FACTORY / "jobs"
BIN = FACTORY / "bin"
QUEUES = JOBS / ".merge-queue"
LEASES = QUEUES / "shared-paths.json"
OPEN_STATES = ("queued", "checking", "ready", "merging")
DONE_STATES = ("merged", "stopped", "dropped")


def settings(conf=None):
    conf = conf if conf is not None else HERE.read_config()
    return setting(conf, "merge_queue")


def slug(text):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-") or "unnamed"


def queue_path(nwo, target):
    owner, _, name = nwo.partition("/")
    return QUEUES / f"{slug(owner)}__{slug(name)}__{slug(target)}.json"


def read_queue(nwo, target):
    try:
        data = json.loads(queue_path(nwo, target).read_text())
    except (OSError, ValueError):
        data = {}
    return {"repo": nwo, "target": target, "entries": data.get("entries") or []}


def changing(path):
    """One process at a time changes this queue or lease file."""
    return locked(path.with_suffix(path.suffix + ".lock"))


def write_queue(queue):
    path = queue_path(queue["repo"], queue["target"])
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, {"repo": queue["repo"], "target": queue["target"],
                      "updated_at": now(), "entries": queue["entries"]})


def all_queues():
    out = []
    for path in sorted(QUEUES.glob("*.json")):
        if path.name == LEASES.name:
            continue
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if data.get("repo") and data.get("target"):
            out.append({"repo": data["repo"], "target": data["target"],
                        "entries": data.get("entries") or []})
    return out


def find_entry(entries, job_id):
    return next((e for e in entries if e["job"] == job_id), None)


def open_entries(queue):
    return [e for e in queue["entries"] if e["state"] in OPEN_STATES]


def read_leases():
    try:
        return json.loads(LEASES.read_text())
    except (OSError, ValueError):
        return {}


def lease_holder(entry, conf=None):
    """Who holds a shared path this entry needs, or None. Expired leases are ignored."""
    paths = entry.get("shared_paths") or []
    if not paths:
        return None
    stale = settings(conf)["stale_claim_seconds"]
    held = read_leases()
    for path in paths:
        rec = held.get(path)
        if rec and rec.get("job") != entry["job"] and time.time() - ts(rec.get("at")) < stale:
            return rec
    return None


def take_leases(entry, conf=None):
    with changing(LEASES):
        held = read_leases()
        blocker = lease_holder(entry, conf)
        if blocker:
            return blocker
        for path in entry.get("shared_paths") or []:
            held[path] = {"job": entry["job"], "repo": entry.get("repo"),
                          "target": entry.get("target"), "at": now()}
        write_json(LEASES, held)
    return None


def release_leases(job_id):
    with changing(LEASES):
        held = read_leases()
        kept = {p: r for p, r in held.items() if r.get("job") != job_id}
        if kept != held:
            write_json(LEASES, kept)


def position(queue, job_id):
    """1 for the head of the queue."""
    waiting = open_entries(queue)
    for i, e in enumerate(waiting, 1):
        if e["job"] == job_id:
            return i
    return None


def claim_live(entry, conf=None):
    claim = entry.get("claim")
    return bool(claim) and time.time() - ts(claim.get("at")) < settings(conf)["stale_claim_seconds"]


BUSY_STATES = ("checking", "merging")


def head_of(queue, conf=None):
    """The entry at the head: the first open one. A stale claim is handed back, so a
    worker that died while checking or merging doesn't hold a branch for ever."""
    for entry in open_entries(queue):
        if entry["state"] in BUSY_STATES and not claim_live(entry, conf):
            entry.update(state="queued", claim=None, updated_at=now(),
                         note=f"the worker holding this {entry['state']} step stopped; "
                              "it was handed back")
        return entry
    return None
