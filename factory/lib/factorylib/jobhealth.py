"""How a job is doing, for its card and its status dot. Reading only.

    status(jobs, id, conf)      running, queued, stalled or idle, and why
    health(jobs, id, conf)      that, plus the one health state every view uses and what a person can do
"""

import json
import os
import re
import time
from pathlib import Path

from factorylib import activity, stops, transitions
from factorylib.claims import (
    busy_slots, claim_id, claim_live, job_json, launch_pending, log_tail, orphans, pid_alive, rdir, settings,
)
from factorylib.clock import ts
from factorylib.files import read_json
from factorylib.install import HERE
from factorylib.safetext import KEY_SHAPES
from factorylib.schema import setting

DRIVES, WAITING_STAGES = transitions.DRIVEN, transitions.WAITING
DONE_STAGES = transitions.FINISHED | transitions.INTEGRATED


def stopped_at(job_id, st):
    """What a served view says about a worker that ended badly.

    A step's last output line is its own: it can hold a prompt, a customer's text, a
    path or a key. status() keeps it for the terminal and marks it `error_private`;
    what a board serves is this sentence, which names the log instead."""
    return (f"{(st.get('detail') or 'the worker stopped').capitalize()} "
            f"(see factory/jobs/{job_id}/runner/worker.log).")


# The status server (mcp.py) sets this: say only what a job's own files show, without looking at other
# jobs, at this machine's processes or at anyone's Claude sessions.
own_files = False
SESSION_QUIET = 600  # seconds without a transcript line before a session's agent isn't "running"


def session_agent(jobs, job_id, at):
    """(role, id) of a Claude Code subagent working on this job from someone's own session, or
    None. It has no claim and no pid file: its transcript is what shows it. Every Factory prompt
    names the job's folder, and a finished agent's last reply ends its turn."""
    needle = f"Job folder: {Path(jobs).resolve() / job_id}"
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    for path in root.glob("*/*/subagents/agent-*.jsonl"):
        try:
            if at - path.stat().st_mtime > SESSION_QUIET:
                continue
            prompt, last = None, {}
            with path.open() as f:
                for line in f:
                    entry = json.loads(line)
                    msg = entry.get("message")
                    if not isinstance(msg, dict):
                        continue
                    if prompt is None and entry.get("type") == "user":
                        c = msg.get("content")
                        prompt = c if isinstance(c, str) else " ".join(
                            b.get("text", "") for b in c or [] if isinstance(b, dict))
                        if not re.search(re.escape(needle) + r"(?![\w-])", prompt):
                            prompt = None
                            break
                    last = msg
            if prompt and last.get("stop_reason") != "end_turn":
                return (read_json(path.with_suffix(".meta.json")) or {}).get("agentType") or "agent", path.stem
        except (OSError, ValueError):
            continue  # a transcript being written, or one this account can't read
    return None


def status(jobs, job_id, conf=None, at=None, job=None):
    """What the job's status dot says. state: running, queued, stalled or idle;
    label: the word the tooltip shows; detail: one line; error: a startup or
    worker error, if any."""
    s = settings(conf)
    at = at or time.time()
    d = rdir(jobs, job_id)
    job = job or job_json(jobs, job_id) or {}
    stage = job.get("stage")
    queue, claim = read_json(d / "queue.json"), read_json(d / "claim.json")
    launch, last = read_json(d / "launch.json"), read_json(d / "last.json")
    out = {"state": "idle", "label": "", "detail": "", "error": None, "stage": stage,
           "round": job.get("round"), "active": False}

    live, why = claim_live(claim, s["stale_after"], at)
    if live:
        started = ts(claim.get("started_at"))
        mins = max(0, int((at - started) // 60))
        out.update(state="running", label="Running", active=True,
                   step=claim.get("step"), pid=claim.get("pid"), claim_id=claim_id(claim),
                   heartbeat_age=int(at - ts(claim.get("heartbeat_at"))),
                   detail=f"{claim.get('step') or 'starting'}, round {claim.get('round')}, {mins}m")
        return out
    # A /factory run session's detached agent counts as a live worker too.
    runs = Path(jobs) / job_id / "runs"
    detached = [p.stem for p in runs.glob("*.pid")
                if not (runs / f"{p.stem}.rc").exists() and not (runs / f"{p.stem}.seen").exists()
                and pid_alive((p.read_text() or "0").strip(), b"agent")] if runs.exists() else []
    if detached and stage not in DONE_STAGES | WAITING_STAGES:
        out.update(state="running", label="Running", active=True,
                   detail=f"agent {', '.join(detached)} (started by /factory run)")
        return out
    working = session_agent(jobs, job_id, at) if not own_files and stage and stage not in DONE_STAGES | WAITING_STAGES else None
    if working:
        # claim_id is who is on the job: a new one is what the board's handoff chime rings on.
        out.update(state="running", label="Running", active=True, claim_id=working[1],
                   detail=f"{working[0]} in a Claude session, {stage}")
        return out

    if claim:  # a claim that isn't live: the worker disappeared mid-round
        left = [] if own_files else orphans(claim, job_id)
        still = (f"; its {', '.join(str(c.get('what') or 'step') for c in left)} is still running "
                 "and Retry stops it first") if left else ""
        out.update(state="stalled", label="Stalled", step=claim.get("step"), orphans=len(left),
                   claim_id=claim_id(claim),
                   detail=f"the worker stopped during {claim.get('step') or 'its round'}: {why}{still}",
                   error=f"The worker disappeared ({why}{still}). Retry starts it again from where the job is.")
        return out

    if queue:
        queued_at = ts(queue.get("queued_at"))
        if launch and launch_pending(launch, at):
            out.update(state="queued", label="Queued", detail="starting a worker")
            return out
        if launch and ts(launch.get("at")) >= queued_at and not (last and ts(last.get("ended_at")) >= ts(launch.get("at"))):
            # Launched, never claimed, and the process is gone: it died starting.
            tail = log_tail(d / "worker.log")
            out.update(state="stalled", label="Stalled", detail="the worker didn't start",
                       error=f"The worker exited before it started: {tail or 'no output'} "
                             f"(see factory/jobs/{job_id}/runner/worker.log)",
                       error_private=True)   # the tail is the child's own output
            return out
        if last and not last.get("ok") and ts(last.get("ended_at")) >= queued_at:
            out.update(state="stalled", label="Stalled", step=last.get("step"),
                       detail=f"the worker stopped at {last.get('step') or 'start'}",
                       error=last.get("error") or "the worker failed", error_private=True)
            return out
        if not s["enabled"]:
            out.update(state="queued", label="Queued",
                       detail="the runner is off (config.json runner.enabled); it stays in line until you turn it on")
            return out
        busy, cap = ([], 1) if own_files else busy_slots(jobs, s, at, exclude=job_id)
        if len(busy) >= cap:
            out.update(state="queued", label="Queued",
                       detail=f"waiting for a worker slot ({len(busy)} of {cap} busy: {', '.join(busy)})")
        else:
            out.update(state="queued", label="Queued", detail="waiting for the board to start a worker")
        return out

    if last and not last.get("ok") and stage in DRIVES:
        out.update(state="stalled", label="Stalled", detail=f"the worker stopped at {last.get('step') or 'start'}",
                   error=last.get("error") or "the worker failed", error_private=True)
        return out
    if stage in transitions.WORKING:
        out.update(label="No agent",
                   detail=f"in {stage}; no agent is assigned and nothing has failed "
                          f"(/factory run picks it up)")
    return out


SECRET_SHAPES = re.compile(f"({KEY_SHAPES})")
REASON_MAX = 220


def clean_reason(text, limit=REASON_MAX):
    """One short line a person can act on: no log tail, no prompt, no credential.

    Used for the factory's own sentences. Provider output never reaches a served
    field at all -- see why_text."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    text = "".join(c for c in text if c.isprintable())
    text = SECRET_SHAPES.sub("[redacted]", text)
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def role_chain(job, role, conf=None):
    """The models this role was routed to try, in order: what route recorded on the
    job, else config.json. Read-only; it picks nothing."""
    conf = conf if conf is not None else HERE.read_config()
    agents = job.get("agents") or {}
    value = None
    if role and role.startswith("reviewer-"):
        value = (agents.get("reviewers") or {}).get(role.removeprefix("reviewer-"))
    elif role:
        value = (agents.get("roles") or {}).get(role) or setting(conf, "roles").get(role)
    if value is None:
        return []
    return [value] if isinstance(value, str) else [v for v in value if isinstance(v, str)]


def usage_rows(jobs, job_id, limit=60):
    """The job's own model runs (factory/bin/agent writes usage.jsonl)."""
    path = Path(jobs) / job_id / "usage.jsonl"
    try:
        lines = path.read_text(errors="replace").splitlines()[-limit:]
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def latest_attempt(jobs, job_id, job=None, conf=None):
    """The newest attempt at one role in one round: which models it tried, how each
    ended, and whether the chain ran out. None when the job has never run a model."""
    rows = [r for r in usage_rows(jobs, job_id) if r.get("role") and r.get("kind") != "refused"]
    if not rows:
        return None
    job = job if job is not None else (job_json(jobs, job_id) or {})
    last = rows[-1]
    role, rnd = last.get("role"), last.get("round")
    group = [r for r in rows if r.get("role") == role and r.get("round") == rnd]
    def kind_of(r):
        # factory/bin/agent writes `kind` (quota, timeout, permission, trust,
        # skipped, failed) when a model hands over. A line from an older install has
        # none, and its `error` may be the provider's own text -- it is read here to
        # classify, and never passed on.
        if r.get("kind"):
            return r["kind"]
        if r.get("ok"):
            return None
        return "quota" if stops.QUOTA_WORDS.search(str(r.get("error") or "")) else "error"

    models = []
    for r in group:
        kind = kind_of(r)
        models.append({"ref": f"{r.get('provider')}:{r.get('model')}", "ok": bool(r.get("ok")),
                       # The factory's sentence for this kind, not the provider's message.
                       "reason": "" if r.get("ok") else stops.why_text(kind),
                       "at": r.get("ts"), "kind": kind, "quota": kind == "quota"})
    chain = role_chain(job, role, conf)
    tried = {m["ref"] for m in models}
    ok = any(m["ok"] for m in models)
    # The chain ran out when every model it was given failed (and nothing is left
    # untried). With no recorded chain, "every model it tried failed" is all we know.
    exhausted = bool(models) and not ok and all(ref in tried for ref in chain or tried)
    return {"role": role, "round": rnd, "models": models, "ok": ok, "exhausted": exhausted,
            "at": group[-1].get("ts") if group else None,
            "chain": chain, "untried": [ref for ref in chain if ref not in tried],
            "quota": any(m["quota"] or m["kind"] == "quota" for m in models),
            # An action a provider wanted permission for is not a model running out:
            # the job keeps its own approval, and one action needs granting.
            "permission": [m["ref"] for m in models if m["kind"] in {"permission", "trust"}]}


def health(jobs, job_id, conf=None, at=None, job=None):
    """status(), plus the one health state every view uses and what can be done next. A caller
    that has already read the job passes it, and it isn't read again."""
    conf = conf if conf is not None else HERE.read_config()
    at = at or time.time()
    s = settings(conf)
    job = job or job_json(jobs, job_id) or {}
    st = status(jobs, job_id, conf, at, job)
    stage, d = job.get("stage"), rdir(jobs, job_id)
    queue, last = read_json(d / "queue.json"), read_json(d / "last.json")
    # A finished job needs no attempt history to say it is finished, and a board
    # polls every job every couple of seconds: don't read usage.jsonl for nothing.
    attempt = (None if stage in DONE_STAGES and st["state"] != "running"
               else latest_attempt(jobs, job_id, job, conf))
    out = dict(st)
    out["attempt"] = attempt
    if st["state"] == "running":  # since this worker began: an earlier one may have been cut off
        began = ts((read_json(d / "claim.json") or {}).get("started_at"))
        doing = activity.doing(Path(jobs) / job_id, began or at - 6 * 3600, at)
        if doing:
            out["doing"] = doing
    # Every view polls health(), the phone view included, so nothing here may carry a
    # step's own output. `runner status` still prints the full text in the terminal,
    # where the person already has the machine and the job's worker.log.
    if out.pop("error_private", False):
        out["error"] = (last or {}).get("served") or stopped_at(job_id, st)

    def says(state, label, reason=""):
        out.update(health=state, health_label=label, reason=clean_reason(reason))
        return out

    # The light, by what is true of the job now -- never by its stage or its colour
    # alone, and each one carries the words that say why:
    #   green, pulsing  a worker is really on it: a fresh heartbeat, or a running
    #                   `/factory run` agent whose own process is still there
    #   green, static   finished (merged or rejected)
    #   amber           really queued, or waiting on a person or a dependency
    #   red             a real error: a stall, a failed attempt, no model left
    #   grey            nobody is on it and nothing failed -- an unclaimed intake or
    #                   spec, or a stage no worker has picked up yet
    if st["state"] == "running":
        says("running", "Running", st.get("detail") or "")
    elif stage == "merged":
        says("done", "Merged", "the pull request is merged")
    elif stage == "rejected":
        says("done", "Rejected", "intake or a person rejected it; nothing is running")
    elif st["state"] == "stalled":
        # out["error"], not st["error"]: the sanitized one, above.
        says("stopped", "Stopped", out.get("error") or st.get("detail") or "the attempt stopped")
    else:
        # A failed attempt only counts while it is still the newest thing that
        # happened: a retry that is queued or running again is not red.
        requeued = bool(queue) and attempt and ts(queue.get("queued_at")) > ts(attempt.get("at"))
        failed_now = bool(attempt) and not attempt["ok"] and attempt["exhausted"] and not requeued
        if failed_now and stage not in WAITING_STAGES | DONE_STAGES:
            role = attempt["role"]
            why = next((m["reason"] for m in reversed(attempt["models"]) if m["reason"]), "")  # why_text
            head = (f"no model left for the {role}: every model in its chain failed"
                    if attempt["exhausted"] and len(attempt["chain"]) > 1 else
                    f"the {role} attempt failed")
            if attempt["quota"]:
                head = f"no model left for the {role}: the chain hit a usage or rate limit"
            if attempt.get("permission"):
                head = (f"the {role} stopped for a permission nobody could answer "
                        f"({', '.join(attempt['permission'])}); the job keeps its own approval")
            says("stopped", "Stopped", f"{head} — {why}" if why else head)
        elif stage == "needs-human":
            says("waiting", "Waiting on you", "it is waiting for your Accept, Reject or Reply")
        elif stage == "needs-info":
            says("waiting", "Waiting for an answer", "intake asked the issue's author a question")
        elif st["state"] == "queued" or queue:
            # A queue entry is a job really waiting for a worker, whichever way
            # status() worded it.
            says("waiting", "Queued", st.get("detail") or "queued for a worker")
        elif attempt and not attempt["ok"] and attempt["untried"] and stage in DRIVES:
            # An attempt stopped, but the role still has a model nobody has tried.
            # Not red -- nothing is exhausted; not grey -- something did fail and it
            # is waiting for a person to press Retry.
            says("waiting", "Waiting on you",
                 f"the {attempt['role']} attempt stopped with "
                 f"{', '.join(attempt['untried'])} untried; Retry uses it")
        else:
            # Nobody is on it and nothing failed. That is not a warning: it is a job
            # nothing has picked up yet -- an unclaimed intake or spec, or a stage
            # waiting for `/factory run` or the board to start a worker.
            says("idle", "No agent", st.get("detail")
                 or f"in {stage}; no agent is assigned and nothing has failed")

    out["recovery"] = recovery(jobs, job_id, out, job, queue, last, s, at)
    return out


def recovery(jobs, job_id, out, job, queue, last, s, at):
    """What a person can do from the job's card, using the controls that already
    exist: Retry (the board's guarded action, which kicks this same runner), or the
    reason it isn't available and what to do instead. It starts nothing itself."""
    attempt = out.get("attempt")
    stage = job.get("stage")
    models = []
    if attempt:
        tried = {m["ref"]: m for m in attempt["models"]}
        for ref in attempt["chain"] or list(tried):
            m = tried.get(ref)
            models.append({"ref": ref,
                           "state": "ran" if (m and m["ok"]) else "failed" if m else "not tried",
                           "kind": (m or {}).get("kind") or "",
                           "reason": (m or {}).get("reason", "")})
    rec = {"retry": st_retryable(out), "step": out.get("step") or (last or {}).get("step"),
           "role": (attempt or {}).get("role"), "round": (attempt or {}).get("round"),
           "models": models, "wait": "", "why": "", "next": ""}
    if rec["retry"]:
        rec["why"] = ("Retry starts a worker for this job again, from where it is, on the "
                      "models it is already configured with. It never skips the gate, a "
                      "review, an approval or the budget.")
        busy, cap = ([], 1) if own_files else busy_slots(jobs, s, at, exclude=job_id)
        if len(busy) >= cap:
            rec["wait"] = f"a worker slot is busy ({len(busy)} of {cap}: {', '.join(busy)}); Retry queues it"
        if not s["enabled"]:
            rec["retry"] = False
            rec["why"] = "the runner is off (config.json runner.enabled)"
            rec["next"] = "turn the runner on in Settings"
    elif out.get("health") == "running":
        rec["why"] = "a worker is on it now"
        rec["next"] = "wait for this attempt to finish"
    elif stage in DONE_STAGES:
        rec["why"] = "the job is finished"
    elif stage in WAITING_STAGES:
        rec["why"] = "it is waiting for you"
        rec["next"] = "Accept, Reject or Reply on this card"
    else:
        rec["why"] = "nothing is queued for this job, so there is no attempt to retry"
        rec["next"] = "/factory run picks it up, or Reply to send it back to the builder"
    if (attempt or {}).get("permission"):
        rec["next"] = (rec["next"] + "; " if rec["next"] else "") + (
            "one action needs permission: grant it in the provider's own settings, then Retry "
            "— the job stays in this round, on its branch, with the approval it already has")
    if (attempt or {}).get("untried"):
        rec["next"] = (rec["next"] + "; " if rec["next"] else "") + (
            "models still untried in its chain: " + ", ".join(attempt["untried"]))
    return rec


def st_retryable(out):
    """Exactly what the board's Retry already allows: a stalled job, or a queued one
    that no worker is starting on right now (so a Retry can't double-dispatch)."""
    if out.get("state") == "stalled":
        return True
    return out.get("state") == "queued" and out.get("detail") != "starting a worker"
