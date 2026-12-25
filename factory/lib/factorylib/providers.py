"""Which adapter runs a provider. To add one: a module like provider_codex.py, and a line in ADAPTERS.

    adapter_for(name)               (its adapter, its settings)
    ask(task, bad=None)             the answer and its usage; provider.py says how it can end otherwise
    check(name, models)             (works, one line) for `agent doctor`
"""

from dataclasses import replace

from factorylib.activity import Activity
from factorylib.install import HERE
from factorylib.models import provider_conf
from factorylib.provider_aider import Aider
from factorylib.provider_chat import Chat
from factorylib.provider_claude import Claude
from factorylib.provider_codex import Codex
from factorylib.provider_custom import Custom
from factorylib.provider_opencode import OpenCode

ADAPTERS = {"openai-chat": Chat(), "codex-cli": Codex(), "opencode-cli": OpenCode(), "aider-cli": Aider()}
CLAUDE, CUSTOM = Claude(), Custom()


def adapter_for(name):
    conf = provider_conf(name)
    return (CLAUDE if name == "claude" else ADAPTERS.get(conf.get("type"), CUSTOM)), conf


def ask(task, bad=None):
    adapter, conf = adapter_for(task.provider)
    if "id" not in task.job:  # no job folder to say it in
        return adapter.run(task, conf, bad)
    seen = Activity(HERE.job_dir(task.job["id"]), task.role, "output" if conf.get("command") else adapter.shows)
    try:
        return adapter.run(replace(task, activity=seen), conf, bad)
    finally:
        seen.close()


def check(name, models):
    adapter, conf = adapter_for(name)
    return adapter.check(name, conf, models)
