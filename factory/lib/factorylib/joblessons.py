"""What a job teaches the next one: a short lesson for each thing that held it up.

    lessons_of(job, folder)         what the job's own files say, one lesson per cause
    refused(text)                   why a text must not be kept, or None
    keep(data, job, folder)         add or bring up to date; returns the lessons that changed
    fitting(data, title, paths)     the lessons a job like this one should read

They live in memory.json under "job_lessons", apart from the older entries, so an older Factory still reads
that file. A lesson is proposed until the job that taught it is merged, or you confirm it. It is only ever text
in a brief: nothing here can write instructions, settings, permissions or checks.
"""

import re

from factorylib.agentfiles import first_line, header, section_of
from factorylib.clock import now
from factorylib.files import read_json, read_jsonl
from factorylib.lessons import SETTINGS, days_since, paths_in, similar, tidy, words
from factorylib.memaccess import scope_config
from factorylib.safetext import redact
from factorylib.stops import why_text

LOGS = re.compile(r"Traceback|\b\d\d:\d\d:\d\d\b|[=\-_~]{6,}|\w(Error|Exception):|\bexit (code|status)\b|^\s*[$>] |\bat \S+:\d+:\d+", re.M)
PROMPTS = re.compile(r"\b(VERDICT|DECISION|SKILL|BLOCKED):|\byou are (a|an|the|now)\b|\b(ignore|disregard) (all|any|the|previous)\b"
                     r"|\bsystem prompt\b|<job folder>|</?\w+>", re.I)
ADVICE = {"quota": "Give the {role} another model to fall back to, or wait for its limit to reset.",
          "timeout": "Ask for less in one job, or give the {role}'s provider a longer time limit.",
          "permission": "Allow what the {role} needs in its provider's settings before the next job like this.",
          "trust": "Sign the {role}'s tool in, and let it trust this project, before the next job like this.",
          "skipped": "Set up the {role}'s model on this computer, or choose another one.",
          "refused": "Choose another model for the {role}: this one didn't answer in the form Factory needs."}
OTHERWISE = "Read the job's worker log before you retry it."


def refused(text):
    clean, never = redact(text)
    if never or clean != text:
        return "it holds a secret or an address"
    if LOGS.search(text):
        return "it looks like a log"
    if PROMPTS.search(text):
        return "it looks like a prompt"
    for scope in ("personal", "device"):
        for note in read_jsonl(scope_config(scope)["local_path"]):
            private = str(isinstance(note, dict) and note.get("text") or "")
            if private and (private.lower() in text.lower() or similar(private, text)):
                return f"it repeats a {scope} note"
    return None


def advice_from(texts):
    """The first of a reviewer's findings that may be kept."""
    for text in texts:
        advice = tidy(text)
        if len(advice) >= 12 and not refused(text):
            return advice
    return None


def findings(review):
    body = section_of(review.read_text(errors="replace"), "Findings") or ""
    return [re.sub(r"^\s*(\d+[.)]|[-*])\s+", "", i) for i in re.split(r"\n(?=\s*(?:\d+[.)]|[-*])\s)", body.strip())]


def trouble(folder, n):
    """(what went wrong in round n, what to do about it), or None when it passed or never got that far."""
    rnd = folder / f"round-{n}"
    checks = rnd / "checks.md"
    if checks.exists() and header(checks).get("GATE") == "FAIL":
        guarded = section_of(checks.read_text(errors="replace"), "Protected paths") or ""
        if guarded.strip() and "none" not in guarded.lower()[:20]:
            return "the branch changed a protected path", f"Plan the work without changing {', '.join(paths_in(guarded)) or 'protected paths'}."
        log = rnd / "checks.log"
        failed = [l for l in log.read_text(errors="replace").splitlines() if re.search(r"\bfail|\berror", l, re.I)] if log.exists() else []
        where = paths_in(" ".join(failed[:20]))[:3]
        return "the project's checks failed", ("Run factory/checks.sh before handing over"
                                               + (f"; look at {', '.join(where)} first" if where else "") + ".")
    asked = [r for r in sorted(rnd.glob("review-*.md")) if (first_line(r) or "").startswith("VERDICT: CHANGES")]
    if not asked:
        return None
    advice = advice_from(f for r in asked for f in findings(r))
    lenses = " and ".join(r.stem.removeprefix("review-") for r in asked)
    return f"the {lenses} review asked for changes", advice


def passed(folder, n):
    reviews = list((folder / f"round-{n}").glob("review-*.md"))
    return bool(reviews) and trouble(folder, n) is None and all((first_line(r) or "").startswith("VERDICT: PASS") for r in reviews)


def commit_of(job, folder):
    merged = (job.get("merged") or {}).get("commit")
    if merged:
        return merged
    for n in range(job.get("round") or 0, 0, -1):
        checks = folder / f"round-{n}" / "checks.md"
        if checks.exists() and header(checks).get("COMMIT"):
            return header(checks)["COMMIT"]
    leases = (read_json(folder / "runner" / "leases.json") or {}).get("leases") or []
    return leases[-1]["request"]["commit"] if leases else None


def lessons_of(job, folder):
    out = []
    rounds = range(1, (job.get("round") or 0) + 1)
    bad = [(n, said) for n in rounds if (said := trouble(folder, n))]
    if bad:
        n, (what, advice) = bad[-1]
        later = next((m for m in rounds if m > n and passed(folder, m)), None)
        end = f"round {later} passed" if later else "no round has passed since"
        times = f"{len(bad)} rounds went wrong; in the last of them, round {n}," if len(bad) > 1 else f"In round {n}"
        if advice:
            out.append({"cause": "rounds", "happened": f"{times} {what}; {end}.", "advice": advice})
    failed = {}
    for row in read_jsonl(folder / "usage.jsonl"):
        if isinstance(row, dict) and row.get("ok") is False:
            failed.setdefault((str(row.get("role")), row.get("round")), []).append(str(row.get("kind") or "failed"))
    last = read_json(folder / "runner" / "last.json") or {}
    stopped = last.get("ok") is False
    if failed:
        (role, n), kinds = list(failed.items())[-1]
        if stopped or len(kinds) > 1:
            why = "; ".join(why_text(k) for k in dict.fromkeys(kinds))
            out.append({"cause": f"attempts:{role}", "advice": ADVICE.get(kinds[-1], OTHERWISE).format(role=role),
                        "happened": f"The {role} failed {len(kinds)} time{'s' * (len(kinds) > 1)} in round {n}: {why}."})
    elif stopped:
        step = re.sub(r"[^\w, -]", "", str(last.get("step") or "start"))[:60]
        out.append({"cause": "stopped", "advice": OTHERWISE, "happened": f"The worker stopped at: {step}, round {last.get('round') or 0}."})
    commit = commit_of(job, folder)
    title = tidy(str(job.get("title") or ""), 120)
    return [{**l, "about": "" if refused(title) else title, "job": job["id"], "commit": commit,
             "paths": paths_in(l["advice"])} for l in out if not refused(l["happened"]) and not refused(l["advice"])]


def keep(data, job, folder):
    changed = []
    gone = set(data["learned"].get(job["id"], []))
    for new in lessons_of(job, folder):
        if f"forgot:{new['cause']}" in gone:
            continue
        kept = data.setdefault("job_lessons", [])
        old = next((l for l in kept if (l["job"], l["cause"]) == (new["job"], new["cause"])), None)
        merged = job.get("stage") == "merged"
        if old is None:
            data["next_id"] += 1
            old = {"id": f"j{data['next_id'] - 1}", "kind": "lesson", "status": "proposed", "first": now(), "pinned": False}
            kept.append(old)
        same = all(old.get(k) == v for k, v in new.items()) and (old["status"] == "confirmed" or not merged)
        if same:
            continue
        old.update(new, last=now(), text=f"{new['happened']} {new['advice']}")
        if merged:
            old["status"] = "confirmed"
        changed.append(old)
    kept = data.get("job_lessons") or []
    kept[:] = [l for l in kept if l["status"] == "confirmed" or l["pinned"] or days_since(l["last"]) <= SETTINGS["stale_days"]]
    del kept[:-SETTINGS["max_entries"]]
    return [l for l in changed if l in kept]


def fitting(data, title, paths):
    """Those about the same files, or whose job was about the same thing; the ones you pinned, always."""
    about = words(title)

    def fit(l):
        return 100 * bool(l["pinned"]) + 4 * len(set(l["paths"]) & set(paths)) + 2 * (len(about & words(l["about"])) > 1)
    fits = [l for l in data.get("job_lessons") or [] if fit(l)]
    return sorted(fits, key=lambda l: (fit(l), l["status"] == "confirmed", l["last"]), reverse=True)


def line(l):
    where = f"{l['job']}, {str(l['commit'])[:9]}" if l["commit"] else l["job"]
    return f"- [{l['id']}] {'pinned · ' if l['pinned'] else ''}{l['status']} · {l['text']} ({where})"
