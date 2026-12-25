"""Stepping up to a stronger model when this job, or the model's record, says it needs one.

    adapt(job, role, chain)     (the chain to run, why)
    job_chain(job, role)        a role's chain, stepped up
    log_adapt(...), last_builder_head(job)      what each plan chose, in adapt.jsonl
"""

import json

from factorylib.clock import now
from factorylib.install import HERE
from factorylib.models import full_ref, routed_chain
from factorylib.project import CONFIG, FACTORY
from factorylib.schema import setting
from factorylib.spending import budget_cap


def job_chain(job, role):
    return adapt(job, role, routed_chain(job, role))[0]


def failed_rounds(job):
    """Earlier rounds of this job whose gate failed or whose reviewers asked for changes."""
    d = HERE.job_dir(job["id"])
    failed = []
    for n in range(1, (job.get("round") or 1)):
        rd = d / f"round-{n}"
        checks = rd / "checks.md"
        if checks.exists() and "GATE: FAIL" in (checks.read_text().split("\n", 1)[0]):
            failed.append(f"round {n} gate failed")
            continue
        if any((p.read_text().split("\n", 1)[0].strip() == "VERDICT: CHANGES") for p in rd.glob("review-*.md")):
            failed.append(f"round {n} reviews asked for changes")
    return failed


def history_struggles(conf, model, risk):
    """The model's recent build rounds at this risk, from factory/memory: (fails, rounds)."""
    store = FACTORY / "memory" / "memory.json"
    if not store.exists():
        return 0, 0
    try:
        data = json.loads(store.read_text())
    except ValueError:
        return 0, 0
    rows = sorted((r for rounds in data.get("rounds", {}).values() for r in rounds.values()
                   if r.get("model") == model and (risk is None or r.get("risk") == risk)),
                  key=lambda r: r.get("ts", ""))
    recent = rows[-int(conf["history_window"]):]
    return sum(r["result"] != "pass" for r in recent), len(recent)


def adapt(job, role, base):
    """(chain, reasons): the routed chain, stepped up the config's `step_up`
    ladder when this job or the model's record says it needs a stronger model.
    The original models stay in the chain as fallbacks."""
    adaptive = setting(CONFIG, "adaptive")
    base = [full_ref(r) for r in base]
    if not adaptive["enabled"] or role not in adaptive["roles"]:
        return base, []
    reasons, steps = [], 0
    failed = failed_rounds(job) if role == "builder" else []
    after = int(adaptive["step_up_after_failed_rounds"])
    if after > 0 and len(failed) >= after:
        steps += len(failed) - after + 1
        reasons.append("; ".join(failed))
    if adaptive["learn_from_history"]:
        risk = (job.get("intake") or {}).get("risk")
        fails, n = history_struggles(adaptive, base[0], risk)
        if n >= int(adaptive["history_min_rounds"]) and fails / n >= float(adaptive["history_fail_rate"]):
            steps += 1
            reasons.append(f"{base[0]} failed {fails} of its last {n} {risk or ''} build rounds".replace("  ", " "))
    steps = min(steps, int(adaptive["max_steps"]))
    if steps and budget_cap():
        used = float(job.get("cost_usd") or 0) - float(job.get("budget_base_usd") or 0)
        if used >= float(adaptive["budget_share_limit"]) * float(budget_cap()):
            return base, reasons + [f"no step up: ${used:.2f} spent of the ${budget_cap()} budget"]
    ladder = {full_ref(k): full_ref(v) for k, v in adaptive["step_up"].items()}
    head = base[0]
    for _ in range(steps):
        if head not in ladder:
            break
        head = ladder[head]
    if head == base[0]:
        return base, (reasons + [f"{base[0]} is the top of its step_up ladder"]) if reasons else []
    return [head] + [r for r in base if r != head], reasons + [f"stepped up {base[0]} → {head}"]


def log_adapt(job, role, rnd, chain, reasons):
    entry = {"ts": now(), "role": role, "round": rnd, "chain": chain, "reasons": reasons}
    with (HERE.job_dir(job["id"]) / "adapt.jsonl").open("a") as f:
        f.write(json.dumps(entry) + "\n")


def last_builder_head(job):
    path = HERE.job_dir(job["id"]) / "adapt.jsonl"
    last = None
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("role") == "builder" and e.get("chain"):
                last = e["chain"][0]  # the latest plan, so a re-plan in the same round isn't "fresh" twice
    return last
