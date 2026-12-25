"""Project memory: what earlier jobs in this repo taught the factory.

Usage:
  memory learn <job>             harvest a job: review findings, gate failures, your
                                 feedback and escalations become lessons, and each
                                 build round's result goes into the model record.
                                 Safe to run again. `job` calls it when a job ends.
  memory brief <job>             write <job folder>/memory.md: the lessons that fit
                                 this job, capped at memory.brief_chars. `job` calls
                                 it when a job moves to spec.
  memory add [--for WHO] <text>  a note of yours that every job gets. WHO is all
                                 (default), spec, build or review-<lens>.
  memory list [--all]            lessons, most useful first (--all: every entry)
  memory show <id>               one lesson in full, with the jobs it came from
  memory pin <id> | unpin <id>   keep a lesson in every brief / back to normal
  memory confirm <id>            say that a job's proposed lesson (j7) is right
  memory forget <id>...          delete lessons
  memory compact                 drop stale one-off lessons past memory.max_entries
  memory export                  lessons as Markdown, to paste into AGENTS.md
  memory stats                   build rounds per model and risk: pass rate, cost
  memory status                  counts, where memory lives, and the shared provider
  memory note [--scope S] [--corrects ID] [--job <job>] [--for WHO] <text>
                                 a note a job (or you) writes on purpose, scoped to WHO.
                                 Kept locally; also sent to Honcho when memory.provider
                                 is honcho (redacted first). Jobs use this to remember.
  memory search [--scope S] [--project NAME] [--limit N] [--local|--shared] <query>
                                 recall: local lessons plus the project's Honcho notes.
                                 What Honcho returns is shown as untrusted data.
                                 S is project (default), personal or device. In a job the
                                 runner started, both go through the board, which allows
                                 what Settings, Roles allows that role; elsewhere they
                                 reach project memory only.
  memory sync                    send notes that waited while Honcho was down
  memory provider [check]        which provider is on, its workspace and key (never the
                                 key itself); `check` makes one test call

<job> is a job id (004-dark-mode) or an issue number (12).

Memory lives in factory/memory/ next to factory/jobs/: local to this machine,
gitignored, never in a prompt as instructions. Agents read memory.md as notes
from past reviews; the spec and the issue scope still win.

Local memory is always on and always the fallback. memory.provider "honcho"
adds a shared store on a self-hosted Honcho server (docs/MEMORY.md): the
workspace comes only from this project's config.json, the key only from your
environment or ~/.factory/secrets.json, and a Honcho call that fails or is slow
never stops a job.
"""

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

from factorylib import jobfile
from factorylib.brief import brief
from factorylib.clock import now
from factorylib.honcho import Unavailable
from factorylib.install import HERE
from factorylib.joblessons import line
from factorylib.learn import cmd_stats, learn
from factorylib.lessons import (
    LENSES, SETTINGS, STORE, compact, die, find_lesson, load_lessons, local_search, paths_in, save_lessons, score,
    show, tidy)
from factorylib.project import JOBS, REPO
from factorylib.sharednotes import (
    BROKER, HONCHO, OUTBOX, PROVIDER, SHARED, SHARED_HEAD, flush_outbox, honcho_search, provider_lines, share)


def broker_call(path, body):
    url, tok = BROKER
    req = urllib.request.Request(url.rstrip("/") + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            return json.loads(res.read(2_000_000))
    except urllib.error.HTTPError as e:
        try:
            out = json.loads(e.read(100_000))
        except ValueError:
            out = {}
        return {"ok": False, "denied": e.code == 403, "reason": out.get("reason") or out.get("error") or f"HTTP {e.code}"}
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"ok": False, "reason": f"the board isn't answering ({getattr(e, 'reason', e)})"}


def cmd_note(args):
    job_id, who, scope, corrects = None, "all", "project", None
    while args[:1] and args[0] in {"--job", "--for", "--scope", "--corrects"}:
        if len(args) < 2:
            die("usage: memory note [--scope project|personal|device] [--corrects ID] [--job <job>] [--for WHO] <text>")
        if args[0] == "--job":
            job_id = jobfile.lookup(JOBS, args[1], die)["id"]
        elif args[0] == "--scope":
            scope = args[1]
        elif args[0] == "--corrects":
            corrects = args[1]
        else:
            who = args[1]
        args = args[2:]
    if all(BROKER):
        text = " ".join(args).strip()
        res = broker_call("/api/memory/note", {"scope": scope, "text": text, "corrects": corrects})
        if not res.get("ok"):
            print(f"memory: not saved: {res.get('reason')}", file=sys.stderr)
            sys.exit(3 if res.get("denied") else 1)
        print(f"{res['id']}: {'saved locally' if res.get('saved_local') else 'not kept locally'} in {scope} memory"
              + (f"; {res['remote']}" if res.get("remote") else "")
              + ("; secrets were redacted" if res.get("redacted") else ""))
        return
    if scope != "project" or corrects:
        die("personal and device memory, and corrections, go through the board: they work in jobs the runner "
            "starts (Settings, Roles says which roles may add notes)")
    valid = {"all", "spec", "build", "approve"} | {f"review-{l}" for l in LENSES}
    if who not in valid:
        die(f"--for must be one of: {', '.join(sorted(valid))}")
    text = " ".join(args).strip()
    if not text:
        die("no text")
    data = load_lessons()
    entry = {"id": f"m{data['next_id']}", "kind": "job-note" if job_id else "note",
             "lens": who.removeprefix("review-") if who.startswith("review-") else None,
             "audience": [who], "text": tidy(text, 800), "paths": paths_in(text),
             "jobs": [job_id] if job_id else [], "hits": 1, "first": now(), "last": now(),
             "pinned": not job_id}
    data["entries"].append(entry)
    data["next_id"] += 1
    save_lessons(data)
    print(f"{entry['id']}: saved locally" + (f" for {job_id}" if job_id else ""))
    status = share([entry])
    if status:
        print(status)


def cmd_search(args):
    limit, where, scope, other = 8, {"local", "shared"}, "project", None
    while args[:1] and args[0].startswith("--"):
        if args[0] == "--limit" and len(args) > 1 and args[1].isdigit():
            limit, args = int(args[1]), args[2:]
        elif args[0] == "--scope" and len(args) > 1:
            scope, args = args[1], args[2:]
        elif args[0] == "--project" and len(args) > 1:
            other, args = args[1], args[2:]
        elif args[0] == "--local":
            where, args = {"local"}, args[1:]
        elif args[0] == "--shared":
            where, args = {"shared"}, args[1:]
        else:
            die("usage: memory search [--limit N] [--local|--shared] <query>")
    query = " ".join(args).strip()
    if not query:
        die("no query")
    if all(BROKER):
        res = broker_call("/api/memory/search", {"scope": scope, "query": query, "limit": limit, "project": other})
        if not res.get("ok"):
            print(f"memory: {scope} memory: {res.get('reason')}", file=sys.stderr)
            sys.exit(3 if res.get("denied") else 1)
        print(f"## {scope.capitalize()} memory{' of ' + res['project'] if res.get('project') and other else ''} "
              f"({len(res['items'])}, {res.get('status')}): {SHARED_HEAD}")
        for it in res["items"]:
            by = it.get("by") or {}
            who = ", ".join(v for v in (by.get("role"), by.get("job"), it.get("at")) if v)
            fix = f" corrects {it['corrects']}" if it.get("corrects") else ""
            print(f"> - {it['id']} ({it.get('kind')}{fix}{', ' + who if who else ''}) {it['text']}")
        return
    if scope != "project" or other:
        die("personal and device memory, and other projects, are read through the board in jobs the runner starts")
    if "local" in where:
        found = local_search(load_lessons(), query, limit)
        print(f"## Local memory ({len(found)})")
        for e in found:
            print(show(e))
    if "shared" in where and PROVIDER == "honcho":
        try:
            found = honcho_search(query, limit)
            print(f"\n## Shared memory ({len(found)}): {SHARED_HEAD}")
            for f in found:
                print(f"> - ({f['kind']}{', ' + f['job'] if f['job'] else ''}) {f['text']}")
        except Unavailable as e:
            print(f"\n## Shared memory: Honcho unavailable ({e}); local results only")
    elif "shared" in where and where == {"shared"}:
        print("shared memory is off (memory.provider is local)")


def cmd_sync():
    if PROVIDER != "honcho":
        print("memory.provider is local: nothing to sync")
        return
    load_lessons()  # one writer at a time
    try:
        n = flush_outbox()
    except Unavailable as e:
        print(f"Honcho unavailable ({e}); {sum(1 for _ in OUTBOX.open()) if OUTBOX.exists() else 0} notes still queued")
        return
    print(f"sent {n} queued notes to Honcho workspace {HONCHO['workspace']}")


def cmd_provider(args):
    for l in provider_lines():
        print(l)
    if args == ["check"] and PROVIDER == "honcho":
        SHARED.retry_now()
        try:
            honcho_search("factory connection check", 1)
            print("check: ok, the key can search this workspace")
        except Unavailable as e:
            print(f"check: failed, {e}")
            sys.exit(2)


def cmd_add(args):
    who = "all"
    if args[:1] == ["--for"]:
        if len(args) < 3:
            die("usage: memory add [--for all|spec|build|review-<lens>] <text>")
        who, args = args[1], args[2:]
    valid = {"all", "spec", "build", "approve"} | {f"review-{l}" for l in LENSES}
    if who not in valid:
        die(f"--for must be one of: {', '.join(sorted(valid))}")
    text = " ".join(args).strip()
    if not text:
        text = sys.stdin.read().strip() if not sys.stdin.isatty() else ""
    if not text:
        die("no text")
    data = load_lessons()
    data["entries"].append({
        "id": f"m{data['next_id']}", "kind": "note", "lens": who.removeprefix("review-") if who.startswith("review-") else None,
        "audience": [who], "text": tidy(text, 800), "paths": paths_in(text), "jobs": [], "hits": 1,
        "first": now(), "last": now(), "pinned": True,
    })
    data["next_id"] += 1
    save_lessons(data)
    print(f"m{data['next_id'] - 1}: saved; every new job's memory.md starts with it")
    status = share([data["entries"][-1]])
    if status:
        print(status)


def cmd_list(show_all):
    data = load_lessons()
    entries = sorted(data["entries"], key=score, reverse=True)
    if not show_all:
        entries = entries[:25]
    for l in reversed((data.get("job_lessons") or [])[0 if show_all else -10:]):
        print(f"{l['kind']:<10} {line(l)[2:]}")
    if data.get("job_lessons") and not entries:
        return
    if not entries:
        print("memory is empty: it fills as jobs finish, or add a note with `memory add <text>`")
        return
    for e in entries:
        print(f"{e['kind']:<10} {show(e)[2:]}")
    if not show_all and len(data["entries"]) > 25:
        print(f"… {len(data['entries']) - 25} more (memory list --all)")


def cmd_export():
    data = load_lessons()
    entries = [e for e in sorted(data["entries"], key=score, reverse=True)
               if e["kind"] == "note" or e["hits"] >= SETTINGS["recurring_after"] or e.get("pinned")]
    print("## Lessons from the software factory\n")
    print("Problems the factory's reviewers kept finding in this repo, and notes from the operator.\n")
    for e in entries:
        print(f"- {e['text']}")
    if not entries:
        print("- (nothing recurring yet)")


def cmd_status():
    data = load_lessons()
    kinds = {}
    for e in data["entries"]:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    rounds = sum(len(r) for r in data["rounds"].values())
    print(f"memory: {STORE.relative_to(REPO)} ({'on' if SETTINGS['enabled'] else 'off'})")
    print(f"lessons: {len(data['entries'])} of max {SETTINGS['max_entries']} "
          + "(" + ", ".join(f"{v} {k}" for k, v in sorted(kinds.items())) + ")" if kinds else "lessons: 0")
    if data.get("job_lessons"):
        confirmed = sum(l["status"] == "confirmed" for l in data["job_lessons"])
        print(f"jobs' own lessons: {len(data['job_lessons'])} ({confirmed} confirmed)")
    print(f"jobs learned from: {len(data['learned'])}; build rounds on record: {rounds}")
    for l in provider_lines():
        print(l)


def main_repo(here):
    """The project's main checkout, also when this copy runs from a job's worktree
    (.worktrees/<id>): memory, jobs and the config that picks the Honcho workspace
    always come from the main checkout, never from a branch an agent can edit."""
    try:
        common = subprocess.run(["git", "-C", str(here), "rev-parse", "--path-format=absolute",
                                 "--git-common-dir"], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return here
    if common:
        top = Path(common).parent
        if (top / "factory" / "config.json").exists():
            return top
    return here


def main(argv):
    top = main_repo(HERE.repo)
    if top != HERE.repo:  # a job's copy: the main checkout's own command does it
        command = top / "factory" / "bin" / "memory"
        if not command.is_file():
            die(f"{command} is missing; run it from the main checkout")
        os.execv(sys.executable, [sys.executable, str(command), *argv])
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__.strip())
        return
    cmd, args = argv[0], argv[1:]
    if cmd == "learn" and len(args) in (1, 2):
        learn(jobfile.lookup(JOBS, args[0], die), quiet="--quiet" in args)
    elif cmd == "brief" and len(args) in (1, 2):
        brief(jobfile.lookup(JOBS, args[0], die), quiet="--quiet" in args)
    elif cmd == "add":
        cmd_add(args)
    elif cmd == "list":
        cmd_list("--all" in args)
    elif cmd == "show" and len(args) == 1:
        e = find_lesson(load_lessons(), args[0])
        print(json.dumps(e, indent=2))
    elif cmd in {"pin", "unpin"} and len(args) == 1:
        data = load_lessons()
        find_lesson(data, args[0])["pinned"] = cmd == "pin"
        save_lessons(data)
        print(f"{args[0]}: {'pinned' if cmd == 'pin' else 'unpinned'}")
    elif cmd == "confirm" and len(args) == 1:
        data = load_lessons()
        lesson = find_lesson(data, args[0])
        if lesson["kind"] != "lesson":
            die(f"{lesson['id']} isn't a job's lesson (those start with j)")
        lesson.update(status="confirmed", last=now())
        save_lessons(data)
        print(f"{lesson['id']}: confirmed")
        if status := share([lesson]):
            print(status)
    elif cmd == "forget" and args:
        data = load_lessons()
        ids = {find_lesson(data, a)["id"] for a in args}
        data["entries"] = [e for e in data["entries"] if e["id"] not in ids]
        for l in [l for l in data.get("job_lessons") or [] if l["id"] in ids]:
            data["job_lessons"].remove(l)  # and its job doesn't teach it again
            data["learned"][l["job"]] = sorted({*data["learned"].get(l["job"], []), f"forgot:{l['cause']}"})
        save_lessons(data)
        print(f"forgot {', '.join(sorted(ids))}")
    elif cmd == "compact" and not args:
        data = load_lessons()
        n = compact(data)
        save_lessons(data)
        print(f"dropped {n}; {len(data['entries'])} lessons left")
    elif cmd == "export" and not args:
        cmd_export()
    elif cmd == "stats" and not args:
        cmd_stats()
    elif cmd == "status" and not args:
        cmd_status()
    elif cmd == "note" and args:
        cmd_note(args)
    elif cmd == "search" and args:
        cmd_search(args)
    elif cmd == "sync" and not args:
        cmd_sync()
    elif cmd == "provider" and args in ([], ["check"]):
        cmd_provider(args)
    else:
        die(f"bad arguments: {' '.join(argv)}\n\n{__doc__.strip()}")
