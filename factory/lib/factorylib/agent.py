"""The model harness: runs any factory role on Claude, Codex, OpenRouter, a
local model or anything with an OpenAI-compatible API.

Usage:
  agent plan <role> <job>        how to run <role> now: `claude <alias>` (spawn the
                                 Claude subagent with that model) or `external <ref>`
                                 (run `agent run`). Exit 2 when the job is over budget.
  agent run <role> <job> [--round N] [--port P] [--note TEXT]
                         [--after REF --why TEXT] [--retry]
                                 run <role> on its external model chain. Prints one line,
                                 like a subagent's reply. Exit 3 with `fallback claude
                                 <alias>` when the chain reaches a Claude entry.
                                 --after: this model already had this round and stopped
                                 (--why says how), so continue the same round on the next
                                 model in the chain. Use it when a subagent you spawned
                                 for `fallback claude <alias>` runs out: the job keeps its
                                 round, worktree, branch and approval.
                                 --retry: a person asked for this attempt again, so start
                                 at the top of the chain -- a model that was out of quota
                                 earlier in this round is reconsidered. The job's budget
                                 cap is measured first, as on every other entry.
  agent check <role> <job> --model REF [--round N]
                                 may the file a subagent of yours wrote be used? Exit 0:
                                 yes. Exit 4 with `correct: <message>`: send it that once.
                                 Exit 1 with `hand over`: it was already corrected, so
                                 carry on with `agent run ... --after REF`. A file that
                                 can't be used is kept as rejected-<name>-<n>.md.
                                 `agent run` does all this by itself.
  agent wait <job> [--timeout S] report runs started with --detach as they finish
  agent explain <role> <job>     the role's routed chain, what adaptive changed, and why
  agent models                   each role and its model chain, from config.json
  agent doctor                   check every provider the config uses

Options for plan and run:
  --host codex   the orchestrator isn't Claude Code (e.g. Codex). A `claude:` model
                 then runs through the Claude Code CLI (`claude -p --agent <role>`)
                 instead of a subagent, so plan never answers `claude`.
                 FACTORY_HOST=codex in the environment does the same.
  --detach       (run only) start in the background and return at once; the run's
                 output goes to <job folder>/runs/. Collect it with `agent wait`.

<role> is intake, spec-writer, builder, approver or reviewer-<lens>.
<job> is a job id (004-dark-mode) or an issue number (12).

Model refs are `provider:model`, e.g. `claude:sonnet`, `codex:gpt-5-codex`,
`openrouter:deepseek/deepseek-chat`, `ollama:qwen2.5-coder:32b`. A bare name
(`sonnet`) means Claude. `current` means the model of the CLI session running
the factory: Claude Code's subagents inherit it (`claude current`), and under
`--host codex` it is Codex's own configured model. `claude:current`,
`codex:current`, `opencode:current` and `aider:current` pin it to that CLI:
the factory passes no model and the CLI uses the one it is set to. A role may name a list: the harness tries each in
order and falls back on errors. Providers live in config.json `providers`.

Every external run appends a line to <job folder>/usage.jsonl (provider, model,
tokens, dollars, seconds); `job sync` adds it to the job's cost. A model that
stopped adds one too, with `kind` (quota, timeout, permission, trust,
unavailable, error) and the model it handed over to, which is what the board's
job light and recovery panel read.

A job is approved once. Changing model inside a round is not a new decision
about the job and asks for nothing again; a provider that stops to ask
permission for one action is a different thing, is never granted here, and is
reported on its own (exit 1, "a tool action needs permission").
"""

import os
import re
import sys
import time

from factorylib import jobfile, models, providers, skillcatalog
from factorylib.agentanswer import output_name, output_problem, set_aside
from factorylib.agentruns import cmd_wait, detach
from factorylib.buildfinish import checks_fail_tail, finish_build
from factorylib.clock import now
from factorylib.handoff import handoff_kind, log_failure, served_stop, spent_refs
from factorylib.install import HERE
from factorylib.models import chain_of, configured_chain, die, full_ref, parse_ref, routed_chain, used_refs
from factorylib.project import CONFIG, JOBS
from factorylib.prompts import correction
from factorylib.provider import BadOutput, Failed, NeedsPermission, Task, Unavailable, permissions, tail_text
from factorylib.schema import setting
from factorylib.spending import budget_cap, log_usage, over_budget, spent
from factorylib.stepup import adapt, job_chain, last_builder_head, log_adapt
from factorylib.stops import why_text


def cmd_plan(role, job_arg):
    job = jobfile.lookup(JOBS, job_arg, die)
    cap = budget_cap()
    if cap is not None:
        used, job = spent(job)
        if used >= cap:
            print(f"budget: {job['id']} has spent ${used:.2f} of its ${cap:.2f} cap "
                  f"(config.json budget.per_job_usd)")
            sys.exit(2)
    chain, reasons = adapt(job, role, routed_chain(job, role))
    rnd = job.get("round") or 0
    previous = last_builder_head(job) if role == "builder" else None
    log_adapt(job, role, rnd, chain, reasons)
    for r in reasons:
        print(f"agent: adaptive: {r}", file=sys.stderr)
    provider, model = parse_ref(chain[0])
    fresh = " fresh" if previous and previous != chain[0] else ""
    if fresh:  # a resumed Claude session keeps its model, so the new one starts clean
        (HERE.job_dir(job["id"]) / "runs" / "claude-session-builder").unlink(missing_ok=True)
    if provider == "claude" and models.HOST == "claude":
        print(f"claude {model}{fresh}")
    else:
        print(f"external {provider}:{model}{fresh}")


def cmd_check(role, job_arg, rnd, ref):
    """The same rule for a subagent a session runs: may its file be used, and if not, what
    to tell it once. The rejected file is set aside either way."""
    job = jobfile.lookup(JOBS, job_arg, die)
    rnd = rnd or job["round"] or 1
    dest = HERE.job_dir(job["id"]) / output_name(role, rnd)
    # Older than the stage: some earlier attempt's file, not this agent's answer.
    stale = dest.exists() and dest.stat().st_mtime < float(job.get("stage_at") or 0) - 0.05
    why = (f"{dest.relative_to(HERE.job_dir(job["id"]))} was not written" if stale or not dest.exists() else
           output_problem(role, dest.read_text(errors="replace")))
    if not why:
        return print(f"ok: {dest.read_text(errors='replace').splitlines()[0]}")
    if not stale:
        set_aside(job, role, rnd)
    told = HERE.job_dir(job["id"]) / "runs" / f"corrected-{role}-r{rnd}-{re.sub(r'[^A-Za-z0-9._-]', '_', full_ref(ref))}"
    if told.exists():
        print(f"hand over: {why}. It was already asked once.")
        sys.exit(1)
    over_budget(job, role, "get a correction")
    told.parent.mkdir(parents=True, exist_ok=True)
    told.write_text(now() + "\n")
    print("correct: " + correction(role, BadOutput(why, {}, session=True), "session"))
    sys.exit(4)


def cmd_explain(role, job_arg):
    job = jobfile.lookup(JOBS, job_arg, die)
    if budget_cap() is not None:  # plan syncs the cost first; so must explain, or they disagree
        _, job = spent(job)
    base = [full_ref(r) for r in routed_chain(job, role)]
    chain, reasons = adapt(job, role, base)
    print(f"{job['id']} {role} round {job.get('round') or 0}")
    print(f"  routed:  {' → '.join(base)}")
    print(f"  runs:    {' → '.join(chain)}")
    for r in reasons or ["no change: nothing in this job or the model record calls for one"]:
        print(f"  why:     {r}")
    notes = (job.get("agents") or {}).get("notes") or []
    for n in notes:
        print(f"  route:   {n}")


def progress_env(job):
    """The job id the checklist commands default to -- a convenience, not a capability.

    There is no token to pass: whether a report is recorded at all is decided by the
    runner that started this process's kernel session, not by anything in this
    environment, which the model's own tool calls can change. Any token left behind by
    an older install is removed here rather than carried into the model's environment."""
    os.environ["FACTORY_JOB"] = job["id"]
    os.environ.pop("FACTORY_PROGRESS_TOKEN", None)


def cmd_run(role, job_arg, rnd, port, note, after=None, why=None, retry=False):
    job = jobfile.lookup(JOBS, job_arg, die)
    rnd = rnd or job["round"] or 1
    progress_env(job)
    # Every way into a round -- a first attempt, a retry a person asked for, a
    # handoff, the builder's repair pass -- measures what this job has already spent
    # against its own cap before it starts. The cap belongs to the job, so no entry
    # gets a fresh allowance.
    over_budget(job, role, "start this attempt")
    chain = [full_ref(r) for r in job_chain(job, role)]
    if after:  # a model this job already used up elsewhere (a `/factory run` subagent)
        after = full_ref(after)
        if after not in spent_refs(job, role, rnd):
            log_failure(job, role, rnd, after, handoff_kind(Failed(why or "")),
                        why or "it stopped without finishing the step",
                        handoff_to=next((r for r in chain[chain.index(after) + 1:]), None)
                        if after in chain else None)
        print(f"agent: {after} handed this round back: {tail_text(why, limit=160) or 'it stopped'}",
              file=sys.stderr)
    # One attempt, one model at a time: a model that already failed this round is not
    # tried again inside it, so a fallback continues the chain instead of looping.
    #
    # A retry a person asked for is a new attempt, not a continuation of the old one:
    # it starts at the top of the chain again, so a model that was out of quota an
    # hour ago is reconsidered now. What it failed with is still printed, so nobody
    # has to guess why it is being tried again.
    used = spent_refs(job, role, rnd)
    todo = list(chain) if retry else [r for r in chain if r not in used]
    if retry and used:
        print(f"agent: retrying the whole chain for the {role}; "
              f"{len(used)} model(s) failed earlier this round and are being reconsidered",
              file=sys.stderr)
    if not todo:
        die("every model in the chain has already failed this round:\n  "
            + "\n  ".join(f"{r}: {tail_text(w, limit=200)}" for r, w in used.items())
            + "\n  Nothing is left to try. Fix one of these, or add a model to the role's chain; "
              "the job stays where it is and can be retried.")
    errors = [f"{r} (earlier this round): {tail_text(w, limit=200)}" for r, w in used.items()]
    for e in errors:
        print(f"agent: {e}", file=sys.stderr)
    asked = []  # approvals a provider wanted but nothing here granted
    stops = []  # (ref, kind, setup message) per model, for the one served line
    for n, ref in enumerate(todo):
        provider, model = parse_ref(ref)
        nxt = todo[n + 1] if n + 1 < len(todo) else None
        if n:
            over_budget(job, role, f"hand over to {ref}")  # exits 2: a handoff never escapes the cap
        if provider == "claude" and models.HOST == "claude":
            print(f"fallback claude {model}")
            sys.exit(3)
        if n:
            print(f"agent: handing this round to {ref} — same round, same worktree, "
                  f"no new approval", file=sys.stderr)
        writes_file = providers.adapter_for(provider)[0].writes_file
        start = time.monotonic()
        attempt_note = note
        asked_before = len(skillcatalog.used(job))
        corrected = False  # one correction per model attempt, repair pass included

        def spend(usage, **ended):
            log_usage(job, {"role": role, "round": rnd, "provider": provider, "model": model,
                            **({"model_used": usage["model_used"]} if usage.get("model_used") else {}),
                            "input": usage["input"], "output": usage["output"], "cached": usage["cached"],
                            "cost_usd": round(float(usage["cost"] or 0), 6), "priced": usage["priced"],
                            "seconds": int(time.monotonic() - start), **ended})

        def go(fresh, bad=None):
            return providers.ask(Task(role, job, rnd, provider, model, port, attempt_note, fresh), bad)

        try:
            for attempt in range(2 if role == "builder" else 1):
                bad = None
                while True:
                    try:
                        out, usage = go(attempt == 0 or bad is not None, bad)
                        break
                    except BadOutput as e:
                        spend(e.usage, ok=False, kind="refused", error=why_text("refused"))
                        if writes_file and e.answer:  # not an older file it left alone
                            set_aside(job, role, rnd)
                        if corrected:
                            raise
                        corrected, bad = True, e
                        over_budget(job, role, f"ask {ref} to correct its answer")
                        print(f"agent: {ref}: {e.why}; asking it once to correct that", file=sys.stderr)
                spend(usage, ok=True)
                for said in skillcatalog.used(job)[asked_before:]:
                    print(f"agent: {ref} {said}", file=sys.stderr)
                asked_before = len(skillcatalog.used(job))
                if role != "builder" or not out.startswith("STATUS: READY"):
                    break
                tail = checks_fail_tail(job)
                if tail is None:
                    break
                # The repair pass is another run of the model: it is spend like any
                # other, so it asks the cap again before it starts.
                over_budget(job, role, f"send {ref} back for a repair pass")
                if attempt == 0:  # the Claude builder's Stop hook does the same nudge
                    attempt_note = ((note + "\n\n") if note else "") + (
                        "factory/checks.sh fails in your worktree. The gate will reject this build. "
                        f"Fix it, or reply with STATUS: BLOCKED if you can't.\n\n```\n{tail}\n```")
            if not writes_file:  # a Claude agent writes its file and opens the PR itself
                dest = HERE.job_dir(job["id"]) / output_name(role, rnd)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(out)
                if role == "builder" and out.startswith("STATUS: READY"):
                    finish_build(job, out)
            print(f"{out.splitlines()[0]} ({provider}:{model})")
            return
        except (Unavailable, Failed) as e:
            kind = handoff_kind(e)
            errors.append(f"{ref} {kind}: {e}")
            # Unavailable is the factory's own reading of this install's config (no
            # such binary, no key, a type it doesn't drive); Failed is the provider
            # talking, and that text is never served. See served_stop().
            stops.append((ref, kind, str(e) if isinstance(e, Unavailable) else None))
            if isinstance(e, NeedsPermission):
                asked.append(f"{ref}: {e}")
            if isinstance(e, Failed):
                log_failure(job, role, rnd, ref, kind, str(e),
                            seconds=int(time.monotonic() - start), handoff_to=nxt)
            # One line, while it happens, so the worker log and the job's card say who
            # took over and why. Nothing about the job itself is decided here.
            print(f"agent: {ref} {kind}: {tail_text(e, limit=200)}", file=sys.stderr)
    served_stop(role, stops, bool(asked))
    if asked:
        die("a tool action needs permission, and this run had nobody to ask:\n  "
            + "\n  ".join(asked)
            + "\n  This is not the job's approval, which it already has. Grant that one action in "
              "the provider's own settings (or run the factory with permissions \"bypass\" on "
              "purpose) and retry: the job stays in this round, on its branch, and resumes from "
              "where it is.")
    die("every model in the chain failed:\n  " + "\n  ".join(errors))


def cmd_models():
    rows = [("role", "models (first runs; the rest are fallbacks)")]
    for role in setting(CONFIG, "roles"):
        rows.append((role, " → ".join(configured_chain(role))))
    for risk, reviewers in setting(CONFIG, "routing").items():
        for lens, value in reviewers.items():
            rows.append((f"reviewer-{lens} ({risk} risk)", " → ".join(chain_of(value))))
    for surface, reviewers in setting(CONFIG, "surface_reviewers").items():
        for lens, value in reviewers.items():
            rows.append((f"reviewer-{lens} ({surface} surface)", " → ".join(chain_of(value))))
    adaptive = setting(CONFIG, "adaptive")
    for kind in ("by_risk", "by_size"):
        for key, overrides in adaptive[kind].items():
            for role, value in overrides.items():
                rows.append((f"{role} ({kind.removeprefix('by_')} {key})", " → ".join(chain_of(value))))
    w = max(len(r[0]) for r in rows)
    for r in rows:
        print(f"{r[0].ljust(w)}  {r[1]}")
    if adaptive["enabled"]:
        ladder = ", ".join(f"{k} → {v}" for k, v in adaptive["step_up"].items())
        print(f"\nadaptive: on for {', '.join(adaptive['roles']) or 'no roles'}; "
              f"steps up after {adaptive['step_up_after_failed_rounds']} failed round(s), at most "
              f"{adaptive['max_steps']} steps; ladder: {ladder or 'empty'}"
              + ("; learns from factory/memory" if adaptive["learn_from_history"] else ""))
    else:
        print("\nadaptive: off (config.json adaptive.enabled)")


def cmd_doctor():
    bad = 0
    print(f"     permissions: {permissions()} "
          + ("(agents never stop at a prompt and run without their own sandbox)" if permissions() == "bypass"
             else "(agents never stop at a prompt; Codex stays in its sandbox)"))
    refs = [parse_ref(r) for r in used_refs()]
    for name in sorted({provider for provider, _ in refs}):
        ok, line = providers.check(name, [model for provider, model in refs if provider == name])
        print(f"{'ok ' if ok else 'BAD'}  {line}")
        bad += not ok
    sys.exit(1 if bad else 0)


def main(argv):
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__.strip())
        return
    argv = list(argv)
    if "--host" in argv:
        i = argv.index("--host")
        if i + 1 >= len(argv):
            die("--host needs a value")
        models.HOST = argv[i + 1]
        del argv[i:i + 2]
    detached = "--detach" in argv
    if detached:
        argv.remove("--detach")
    cmd, args = argv[0], argv[1:]
    if cmd == "plan" and len(args) == 2:
        cmd_plan(*args)
    elif cmd == "run" and len(args) >= 2:
        role, job_arg, rest = args[0], args[1], args[2:]
        opts = {"--round": None, "--port": None, "--note": None, "--after": None, "--why": None}
        retry = "--retry" in rest
        if retry:
            rest.remove("--retry")
        while rest:
            flag = rest.pop(0)
            if flag not in opts or not rest:
                die(f"bad option {flag}")
            opts[flag] = rest.pop(0)
        if detached:
            job = jobfile.lookup(JOBS, job_arg, die)
            detach(job, role, int(opts["--round"]) if opts["--round"] else None, argv)
            return
        cmd_run(role, job_arg, int(opts["--round"]) if opts["--round"] else None,
                opts["--port"], opts["--note"], opts["--after"], opts["--why"], retry=retry)
    elif cmd == "check" and len(args) in {4, 6} and set(args[2::2]) <= {"--model", "--round"} and "--model" in args:
        opts = dict(zip(args[2::2], args[3::2]))
        cmd_check(args[0], args[1], int(opts["--round"]) if "--round" in opts else None, opts["--model"])
    elif cmd == "wait" and args:
        timeout = 600
        if len(args) == 3 and args[1] == "--timeout":
            timeout = int(args[2])
        elif len(args) != 1:
            die("usage: agent wait <job> [--timeout S]")
        cmd_wait(args[0], timeout)
    elif cmd == "models" and not args:
        cmd_models()
    elif cmd == "explain" and len(args) == 2:
        cmd_explain(*args)
    elif cmd == "doctor" and not args:
        cmd_doctor()
    else:
        die(f"bad arguments: {' '.join(argv)}\n\n{__doc__.strip()}")
