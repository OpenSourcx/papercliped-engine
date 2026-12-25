"""What every model provider's adapter does, and the four ways it can end without an answer.

    adapter.run(task, bad=None)     (the answer, its usage); `bad` is a refused answer to correct, once
    adapter.check(name, conf, wanted)   (works, one line about it) for `agent doctor`
    adapter.builds                  whether it can be the builder
    adapter.shows                   what a person watching can see: its tools, that it prints something, or nothing
    adapter.writes_file             whether the agent writes its file and opens the PR itself (Claude Code)

    Unavailable        it can't run here (no CLI, no key): the chain moves on
    Failed             it ran and failed: the chain moves on
    NeedsPermission    it stopped to ask for one action. Nothing here ever grants that
    BadOutput          it finished, but the answer can't be used; telling it once what was wrong may help

The adapters are provider_<name>.py, chosen in providers.py. tests/test_provider_contract.py holds each to this.
"""

import re
from dataclasses import dataclass

from factorylib.project import CONFIG
from factorylib.schema import setting
from factorylib.stops import APPROVAL_WORDS, QUOTA_WORDS, TRUST_WORDS


def permissions(conf=None):
    """"bypass" (explicit opt-in): agents never stop at a permission prompt and run without
    their own sandbox, as Claude Code's bypassPermissions does. "sandboxed": still no
    prompts, but Codex keeps its sandbox and Claude only gets edit and shell tools.
    A provider's own `permissions` wins over the top-level one."""
    mode = (conf or {}).get("permissions") or setting(CONFIG, "permissions")
    return mode if mode in {"bypass", "sandboxed"} else "sandboxed"


class Unavailable(Exception):
    """This entry can't run here (no CLI, no key, wrong capability): try the next."""


class Failed(Exception):
    """This entry ran and failed: try the next."""


class NeedsPermission(Failed):
    """The provider stopped to ask permission for one action, and an unattended run
    has nobody to answer. This is not the job's own approval -- that was given once,
    for the job -- so the chain moves on, and the ask is written down instead of
    being granted here."""


@dataclass
class Task:
    """One step for a model: this role, on this job, in this round."""
    role: str
    job: dict
    round: int
    provider: str
    model: str
    port: str | None = None
    note: str | None = None
    fresh: bool = True      # the answer must be written after this run starts
    activity: object = None  # where to say what the agent is doing (activity.py)

    @property
    def ref(self):
        return f"{self.provider}:{self.model}"


def tail_text(*parts, limit=400):
    """The last of whatever a CLI printed, on one line, short enough to carry."""
    text = "\n".join(str(p) for p in parts if p)
    text = re.sub(r"\s+", " ", text).strip()
    return text[-limit:]


class BadOutput(Failed):
    """The agent finished, but its answer can't be used. Unlike a limit, a timeout or a
    permission stop, telling it once what was wrong can fix this (see cmd_run)."""

    def __init__(self, why, usage, answer="", session=None):
        super().__init__(why)
        self.why, self.usage, self.answer, self.session = why, usage, answer, session


def check_stop(provider, text):
    """Raise when an agent that gave no answer said it hit a limit or needed permission.
    Such a notice is short; a long text that mentions one is an answer about it."""
    if len(text) < 500 and any(w.search(text) for w in (QUOTA_WORDS, TRUST_WORDS, APPROVAL_WORDS)):
        raise interactive_or(provider, tail_text(text), f"{provider} stopped: {tail_text(text)}")


def interactive_or(provider, tail, otherwise):
    """A CLI that stopped at a prompt, told apart from one that simply failed. A
    prompt about one action is NeedsPermission; one about trusting the directory or
    signing in is a setup problem this job's approval doesn't answer either."""
    if TRUST_WORDS.search(tail or ""):
        return NeedsPermission(
            f"{provider} asked to be trusted or signed in before it would start. That is not this "
            f"job's approval: give {provider} its credentials and mark the worktree trusted in its "
            f"own settings, or run it with permissions \"bypass\". Its last words: {tail}")
    if APPROVAL_WORDS.search(tail or ""):
        return NeedsPermission(
            f"{provider} stopped to ask permission for one action, and this run has nobody to "
            f"answer. Nothing here granted it. Its last words: {tail}")
    return Failed(otherwise)
