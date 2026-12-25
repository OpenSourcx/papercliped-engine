"""One attempt, several models: why one ended, and what the next one and the board are told.

    handoff_kind(error)             quota, timeout, permission, trust, skipped or failed
    spent_refs(job, role, round)    the models already used up this round
    log_failure(...), served_stop(...)
"""

import json
import sys

from factorylib.install import HERE
from factorylib.provider import NeedsPermission, Unavailable
from factorylib.spending import log_usage
from factorylib.stops import QUOTA_WORDS, TRUST_WORDS, why_text


def handoff_kind(exc):
    """One word for why an entry ended, so a person reading the card can tell a
    usage limit from a missing CLI from an approval nobody answered."""
    text = str(exc)
    if isinstance(exc, NeedsPermission):
        return "trust" if TRUST_WORDS.search(text) else "permission"
    if isinstance(exc, Unavailable):
        return "skipped"
    if QUOTA_WORDS.search(text):
        return "quota"
    if "timed out" in text.lower():
        return "timeout"
    return "failed"


def spent_refs(job, role, rnd):
    """{ref: why} for models this role already used up in this round. A model that
    failed here is not tried again inside the same attempt -- including one a
    `/factory run` session ran as a subagent and reported with `--after`."""
    out = {}
    try:
        lines = (HERE.job_dir(job["id"]) / "usage.jsonl").read_text(errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("role") != role or row.get("round") != rnd:
            continue
        if row.get("kind") == "refused":  # spend on an answer sent back once; not how the model ended
            continue
        ref = f"{row.get('provider')}:{row.get('model')}"
        if row.get("ok"):
            out.pop(ref, None)
        else:
            out[ref] = row.get("error") or f"it {row.get('kind') or 'failed'} earlier this round"
    return out


def log_failure(job, role, rnd, ref, kind, reason, seconds=0, handoff_to=None):
    """One usage line for a model that didn't finish the step: what it was, how it
    ended, and which model took over. The board reads these, so the line carries the
    kind and the factory's own words for it -- never the provider's message."""
    provider, model = ref.split(":", 1)
    log_usage(job, {"role": role, "round": rnd, "provider": provider, "model": model,
                    "input": 0, "output": 0, "cached": 0, "cost_usd": 0, "priced": False,
                    "seconds": seconds, "ok": False, "kind": kind,
                    **({"handoff_to": handoff_to} if handoff_to else {}),
                    "error": why_text(kind)})


def served_stop(role, stops, asked):
    """One last line the runner may show on the job's card, in the factory's words.

    Everything a board serves about a failed attempt comes from here. A model that
    ran and failed contributes its kind only -- never what it said. A model the
    factory could not start contributes the factory's own sentence about this
    install's configuration, which is what a person needs to fix it."""
    if asked:
        said = f"the {role} stopped for a permission nobody could answer"
    elif not stops:
        said = f"the {role} attempt stopped"
    else:
        parts = [f"{ref}: {msg}" if msg else f"{ref} {why_text(kind)}" for ref, kind, msg in stops]
        head = (f"no model left for the {role}" if len(stops) > 1 else f"the {role} stopped")
        said = f"{head} — " + "; ".join(parts)
    print(f"agent-stopped: {said}", file=sys.stderr)
