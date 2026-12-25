"""Who an agent is when it asks the board for memory.

    BROKER.runner_env(project)      what a runner the board starts is given
    BROKER.project_of(secret)       which project's runner this is, or None
    BROKER.mint(identity), BROKER.identity(capability)
"""

import secrets as pysecrets
import threading
import time
from pathlib import Path


class MemoryBroker:
    """Who an agent is, decided here and nowhere else. The board gives each
    project's runner a secret when it starts the runner (in its environment, which
    the runner keeps from its own children). The runner trades it, once per agent
    step, for a capability bound to one project, job and role; the agent sends
    only that capability. Its role comes from this table, never from the request."""

    CAP_TTL = 4 * 3600

    def __init__(self):
        self.url = None  # http://127.0.0.1:<port>, set once the board listens
        self.lock = threading.Lock()
        self.secrets = {}  # runner secret -> project path
        self.caps = {}  # capability -> identity

    def secret_for(self, path):
        path = str(Path(path).resolve())
        with self.lock:
            for k, v in self.secrets.items():
                if v == path:
                    return k
            k = pysecrets.token_urlsafe(32)
            self.secrets[k] = path
            return k

    def runner_env(self, path):
        if not self.url:
            return {}
        return {"FACTORY_MEMORY_BROKER": self.url, "FACTORY_MEMORY_RUNNER_SECRET": self.secret_for(path)}

    def project_of(self, secret):
        with self.lock:
            for k, v in self.secrets.items():
                if secret and pysecrets.compare_digest(k, secret):
                    return v
        return None

    def mint(self, ident):
        tok = pysecrets.token_urlsafe(32)
        with self.lock:
            t = time.time()
            self.caps = {k: v for k, v in self.caps.items() if v["exp"] > t}
            self.caps[tok] = {**ident, "exp": t + self.CAP_TTL}
        return tok

    def identity(self, cap):
        with self.lock:
            for k, v in self.caps.items():
                if cap and pysecrets.compare_digest(k, cap) and v["exp"] > time.time():
                    return {kk: vv for kk, vv in v.items() if kk != "exp"}
        return None


BROKER = MemoryBroker()
