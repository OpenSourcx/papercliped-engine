"""Learning from a finished job: findings, gate failures, feedback, and how each model's rounds went.

    learn(job), round_stats(data), cmd_stats()
"""

import json
import re

from factorylib.agentfiles import first_line, header, section_of
from factorylib.clock import now
from factorylib.joblessons import keep
from factorylib.lessons import FEEDBACK_CAP, compact, load_lessons, paths_in, remember, save_lessons, tidy
from factorylib.project import JOBS
from factorylib.sharednotes import HONCHO, send_waiting, share

AUTO_ESCALATIONS = ("The job reached its budget", "Review rounds exhausted", "The gate failed in round",
                    "The builder is blocked", "The branch conflicts with", "The gate failed after syncing",
                    "The merge failed")


def items(body):
    """Numbered or bulleted items of a markdown section, joined across lines."""
    out, cur = [], []
    for line in (body or "").splitlines():
        if re.match(r"^\s*(\d+[.)]|[-*])\s+", line):
            if cur:
                out.append(" ".join(cur))
            cur = [re.sub(r"^\s*(\d+[.)]|[-*])\s+", "", line)]
        elif line.strip() and cur:
            cur.append(line.strip())
        elif not line.strip() and cur:
            out.append(" ".join(cur))
            cur = []
    if cur:
        out.append(" ".join(cur))
    return [i for i in out if i.strip()]


def round_result(d, n):
    """pass | gate-fail | changes | incomplete for round n of a job folder."""
    rd = d / f"round-{n}"
    checks = rd / "checks.md"
    if checks.exists() and header(checks).get("GATE") == "FAIL":
        return "gate-fail"
    reviews = sorted(rd.glob("review-*.md"))
    if not reviews:
        return "incomplete"
    verdicts = [first_line(p) or "" for p in reviews]
    if any("CHANGES" in v for v in verdicts):
        return "changes"
    if all("PASS" in v for v in verdicts):
        return "pass"
    return "incomplete"


def builder_model(d, job, n):
    """The model that built round n: the harness's usage log for external runs,
    else the plan the orchestrator followed, else the routed chain."""
    model = None
    usage = d / "usage.jsonl"
    if usage.exists():
        for line in usage.read_text().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("role") == "builder" and e.get("round") == n and e.get("ok"):
                model = f"{e['provider']}:{e['model']}"
    if model:
        return model
    adapt = d / "adapt.jsonl"
    if adapt.exists():
        for line in adapt.read_text().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("role") == "builder" and e.get("round") == n:
                model = e["chain"][0]
    if model:
        return model
    chain = ((job.get("agents") or {}).get("roles") or {}).get("builder")
    if chain:
        return chain if isinstance(chain, str) else chain[0]
    return None


def norm_ref(ref):
    return ref if ref is None or ":" in ref else f"claude:{ref}"


def learn(job, quiet=False):
    d = JOBS / job["id"]
    data = load_lessons()
    done = set(data["learned"].get(job["id"], []))
    before = {e["id"] for e in data["entries"]}
    added = {"new": 0, "hit": 0}

    def note(result):
        if result in added:
            added[result] += 1

    def source(path):
        key = f"{path.relative_to(d)}@{int(path.stat().st_mtime)}"
        if key in done:
            return False
        done.add(key)
        return True

    for n in range(1, (job.get("round") or 0) + 1):
        rd = d / f"round-{n}"
        for review in sorted(rd.glob("review-*.md")):
            text = review.read_text(errors="replace")
            if not text.startswith("VERDICT: CHANGES") or not source(review):
                continue
            lens = review.stem.removeprefix("review-")
            for item in items(section_of(text, "Findings")):
                note(remember(data, "finding", item, job["id"], lens=lens,
                              audience=["build", f"review-{lens}"], paths=paths_in(item)))
        checks = rd / "checks.md"
        if checks.exists() and header(checks).get("GATE") == "FAIL" and source(checks):
            text = checks.read_text(errors="replace")
            prot = section_of(text, "Protected paths") or ""
            if prot and "none" not in prot.lower()[:20]:
                note(remember(data, "gate", "The branch changed a protected path, which the gate always fails: "
                              + tidy(prot, 160), job["id"], audience=["spec", "build"], paths=paths_in(prot)))
            log = rd / "checks.log"
            if log.exists():
                lines = [l.strip() for l in log.read_text(errors="replace").splitlines() if l.strip()]
                errs = [l for l in lines if re.search(r"(error|fail|failed|assert|exception|traceback)", l, re.I)
                        and not re.search(r"\b0 (failed|errors?)\b", l, re.I)]
                if errs:
                    note(remember(data, "gate", "checks.sh failed: " + "; ".join(dict.fromkeys(errs[:3])),
                                  job["id"], audience=["build"], paths=paths_in(" ".join(errs[:3]))))
        result = round_result(d, n)
        if result != "incomplete":
            data["rounds"].setdefault(job["id"], {})[str(n)] = {
                "model": norm_ref(builder_model(d, job, n)),
                "risk": (job.get("intake") or {}).get("risk"),
                "size": (job.get("intake") or {}).get("size"),
                "result": result, "ts": now(),
            }

    for fb in sorted(d.glob("feedback-*.md")):
        if not source(fb):
            continue
        body = fb.read_text(errors="replace").split("\n\n", 2)
        text = body[2] if len(body) > 2 else body[-1]
        note(remember(data, "feedback", text, job["id"], audience=["spec", "build"],
                      paths=paths_in(text), cap=FEEDBACK_CAP))

    dec = d / "decision.md"
    if dec.exists() and first_line(dec) == "ESCALATE" and source(dec):
        why = section_of(dec.read_text(errors="replace"), "Why") or ""
        if why and not why.startswith(AUTO_ESCALATIONS):
            note(remember(data, "escalation", "A human was asked: " + why, job["id"],
                          audience=["spec"], paths=paths_in(why)))

    data["learned"][job["id"]] = sorted(done)
    taught = keep(data, job, d)
    compact(data)
    save_lessons(data)
    fresh = [e for e in data["entries"] if e["id"] not in before] + taught
    status = share(fresh) if fresh and set(HONCHO["share"]) - {"note", "job-note"} else send_waiting()
    if not quiet:
        print(f"{job['id']}: {added['new']} new lessons, {added['hit']} seen again "
              f"({len(data['entries'])} in memory)" + (f"; the job's own: {', '.join(l['id'] for l in taught)}" if taught else "") + (f"; {status}" if status else ""))


def round_stats(data=None):
    """{(model, risk): {"rounds": n, "pass": n, "fail": n}} over build rounds, newest last."""
    data = data or load_lessons()
    rows = []
    for job_id, rounds in data["rounds"].items():
        for n, r in rounds.items():
            rows.append((r.get("ts", ""), job_id, int(n), r))
    rows.sort()
    return rows


def cmd_stats():
    data = load_lessons()
    rows = round_stats(data)
    if not rows:
        print("no finished build rounds yet")
        return
    agg = {}
    for _, _, _, r in rows:
        k = (r["model"] or "?", r["risk"] or "?")
        a = agg.setdefault(k, {"rounds": 0, "pass": 0})
        a["rounds"] += 1
        a["pass"] += r["result"] == "pass"
    out = [("builder model", "risk", "rounds", "passed first time")]
    for (model, risk), a in sorted(agg.items()):
        out.append((model, risk, str(a["rounds"]), f"{100 * a['pass'] // a['rounds']}%"))
    w = [max(len(r[i]) for r in out) for i in range(4)]
    for r in out:
        print("  ".join(c.ljust(w[i]) for i, c in enumerate(r)))
    print("\nA round passes when its gate passes and every reviewer says PASS. "
          "factory/bin/agent uses this record to start a struggling model one step up "
          "(config.json adaptive.learn_from_history).")
