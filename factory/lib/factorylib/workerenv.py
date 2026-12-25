"""What a worker and its agents get in their environment. The board's memory key is taken out of this
process's environment here, so nothing it starts can inherit it by accident.

    broker_env()                        the key, only for a worker the runner starts
    memory_grant(job_id, role)           one step's own capability from the board
    agent_env(conf, role, token)        an agent step's environment: no memory keys
"""

import json
import os

from factorylib.schema import setting

# Memory access (factory/bin/memstore): the board that started this runner put its
# address and a secret for this project in our environment. Take them out at once,
# so no child (an agent, a check) ever inherits the secret; only `kick` passes them
# on to the worker it launches. Agents get a capability for one job step instead.
MEMORY_BROKER = os.environ.pop("FACTORY_MEMORY_BROKER", None)
MEMORY_SECRET = os.environ.pop("FACTORY_MEMORY_RUNNER_SECRET", None)


def broker_env():
    if MEMORY_BROKER and MEMORY_SECRET:
        return {"FACTORY_MEMORY_BROKER": MEMORY_BROKER, "FACTORY_MEMORY_RUNNER_SECRET": MEMORY_SECRET}
    return {}


def memory_grant(job_id, role):
    """A capability for one job step from the board, or (None, why). The board
    decides what it allows from the job and the role we name here."""
    if not (MEMORY_BROKER and MEMORY_SECRET):
        return None, "the board didn't start this runner, so agents get local project memory only"
    import urllib.error
    import urllib.request
    req = urllib.request.Request(MEMORY_BROKER + "/api/memory/grant", method="POST",
                                 data=json.dumps({"job": job_id, "role": role}).encode(),
                                 headers={"Authorization": f"Runner {MEMORY_SECRET}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as res:
            return json.loads(res.read(10_000)).get("token"), None
    except (urllib.error.URLError, OSError, ValueError) as e:
        return None, f"the board didn't give memory access ({getattr(e, 'reason', e)}); local project memory only"


def agent_env(conf, role, token):
    """The environment an agent step gets: no memory keys, no runner secret, and the
    capability (when the board gave one) to reach memory through the board."""
    drop = {k for k in os.environ if k.startswith("HONCHO") or k.startswith("FACTORY_MEMORY")
            or k.startswith("FACTORY_GHAPP")}
    drop |= {setting(conf, "memory.honcho.api_key_env")}
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env["FACTORY_AGENT_ROLE_FOR_MEMORY"] = role  # shown in messages only; the board ignores it
    if token:
        env.update(FACTORY_MEMORY_URL=MEMORY_BROKER, FACTORY_MEMORY_TOKEN=token)
    return env
