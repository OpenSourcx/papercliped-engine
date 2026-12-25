"""Model names and chains: which models config.json and routing give a role.

    parse_ref("claude:sonnet")      ("claude", "sonnet"); `current` is the CLI that runs the factory
    full_ref(ref)                   the same with the provider written out, to compare
    routed_chain(job, role)         the job's models for a role, before any step up
    provider_conf(name)             a provider's settings
    price(ref, in, out, cached)     dollars, or None when the model has no price
"""

import os
from functools import partial

from factorylib import cli
from factorylib.project import CONFIG
from factorylib.schema import setting, written
from factorylib.settingsfile import CLI_TYPES

die = partial(cli.fail, "agent")
CLAUDE_ALIASES = {"haiku", "sonnet", "opus", "fable"}
CURRENT = "current"  # the model the CLI session itself runs: no --model is passed
BUILTIN_PROVIDERS = {"codex": {"type": "codex-cli"}}  # for bare `current` under --host codex
FIXED_ROLES = ("intake", "spec-writer", "builder", "approver")


def current_ref():
    """What bare `current` means: the CLI of the session that runs the job, or that gave it to the Runner."""
    if (os.environ.get("FACTORY_CURRENT") or HOST) in {"claude", "runner"}:
        return f"claude:{CURRENT}"
    for name, conf in setting(CONFIG, "providers").items():
        if isinstance(conf, dict) and conf.get("type") == "codex-cli":
            return f"{name}:{CURRENT}"
    return f"codex:{CURRENT}"


def parse_ref(ref):
    """`claude:sonnet` → ("claude", "sonnet"); a bare Claude alias → ("claude", alias);
    `current` → the orchestrating CLI with no model of its own."""
    if ref == CURRENT:
        ref = current_ref()
    if ":" not in ref:
        if ref in CLAUDE_ALIASES:
            return "claude", ref
        die(f"model {ref!r} has no provider; write it as provider:model")
    provider, model = ref.split(":", 1)
    if provider == "claude":
        return provider, model
    conf = setting(CONFIG, "providers").get(provider)
    if conf is None and model == CURRENT and provider in BUILTIN_PROVIDERS:
        conf = BUILTIN_PROVIDERS[provider]
    if conf is None:
        die(f"model {ref!r} names provider {provider!r}, which isn't in config.json providers")
    if model == CURRENT and conf.get("type") not in CLI_TYPES:
        die(f"model {ref!r}: `current` means a CLI's own model, and {provider!r} isn't a CLI agent "
            f"(Claude Code, Codex, OpenCode or aider)")
    return provider, model


def chain_of(value):
    return [value] if isinstance(value, str) else list(value)


def configured_chain(role):
    """The model chain config.json gives a fixed role."""
    roles = setting(CONFIG, "roles")
    if role not in roles:
        die(f"role {role!r} isn't in config.json roles ({', '.join(roles)})")
    return chain_of(roles[role])


def routed_chain(job, role):
    """A role's chain as routed: reviewers come from routing (job.json), the
    rest from job.json `agents.roles` when route recorded them, else config."""
    agents = job.get("agents") or {}
    if role.startswith("reviewer-"):
        lens = role.removeprefix("reviewer-")
        reviewers = agents.get("reviewers") or {}
        if lens not in reviewers:
            die(f"{job['id']} has no routed reviewer {lens!r} ({', '.join(reviewers) or 'none'})")
        return chain_of(reviewers[lens])
    return chain_of((agents.get("roles") or {}).get(role) or configured_chain(role))


def full_ref(ref):
    """`sonnet` → `claude:sonnet` and `current` → `claude:current` (or the Codex one
    under --host codex), so ladders and chains compare the same way."""
    if ref == CURRENT:
        return current_ref()
    return f"claude:{ref}" if ":" not in ref and ref in CLAUDE_ALIASES else ref


def provider_conf(name):
    conf = setting(CONFIG, "providers").get(name) or BUILTIN_PROVIDERS.get(name)
    return conf if conf is not None or name != "claude" else {}


def price(ref, tokens_in, tokens_out, tokens_cached):
    """Dollars from config.json prices_usd_per_mtok, or None when unpriced."""
    p = setting(CONFIG, "prices_usd_per_mtok").get(ref)
    if not p:
        return None
    fresh = max(tokens_in - tokens_cached, 0)
    return (fresh * p["input"] + tokens_cached * p.get("cache_read", p["input"])
            + tokens_out * p["output"]) / 1e6


HOST = os.environ.get("FACTORY_HOST", "claude")


def used_refs():
    refs = []
    for v in setting(CONFIG, "roles").values():
        refs += chain_of(v)
    for table in ("routing", "surface_reviewers"):
        for reviewers in setting(CONFIG, table).values():
            for v in reviewers.values():
                refs += chain_of(v)
    for kind in ("by_risk", "by_size"):
        for overrides in setting(CONFIG, f"adaptive.{kind}").values():
            for v in overrides.values():
                refs += chain_of(v)
    for k, v in (written(CONFIG, "adaptive.step_up") or {}).items():
        refs += [k, v]
    return list(dict.fromkeys(refs))
