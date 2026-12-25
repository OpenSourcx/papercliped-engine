"""Where one memory scope's notes are kept: on this machine, or also on Honcho.

    To add one, subclass Provider, give it a name and register it: the board's Memory tab lists PROVIDERS.
"""

import json
from pathlib import Path

from factorylib.files import append_jsonl, locked, read_jsonl
from factorylib.honcho import Honcho, Rejected, Unavailable
from factorylib.machine import secret
from factorylib.safetext import redact, words

PROVIDERS = {}


def register(cls):
    PROVIDERS[cls.name] = cls
    return cls


class Provider:
    name = ""
    label = ""
    remote = False
    fields = ()  # settings the Memory tab shows for it

    def __init__(self, sc):
        self.sc = sc

    def problem(self):
        """Why it can't be used, or None."""
        return None

    def check(self):
        """{"state": ready|unconfigured|unreachable, "detail"}."""
        p = self.problem()
        return {"state": "unconfigured", "detail": p} if p else {"state": "ready", "detail": "ready"}

    def search(self, query, limit):
        raise NotImplementedError

    def append(self, record):
        raise NotImplementedError


@register
class LocalProvider(Provider):
    name = "local"
    label = "Local (this machine)"
    fields = ()

    def search(self, query, limit):
        q = words(query)
        hits = []
        for r in read_jsonl(self.sc["local_path"]):
            n = len(q & words(r.get("text")))
            if n:
                hits.append((n, r.get("at") or "", r))
        lessons = self.sc.get("lessons")
        if lessons:
            try:
                for e in json.loads(Path(lessons).read_text()).get("entries", []):
                    n = len(q & words(e.get("text")))
                    if n:
                        hits.append((n, e.get("last") or "", {"id": e.get("id"), "text": e.get("text"),
                                                             "kind": e.get("kind"), "at": e.get("last"),
                                                             "by": {"job": (e.get("jobs") or [None])[-1]}}))
            except (OSError, ValueError, AttributeError):
                pass
        hits.sort(key=lambda h: (h[0], h[1]), reverse=True)
        return [h[2] for h in hits[:limit]]

    def append(self, record):
        path = self.sc["local_path"]
        with locked(f"{path}.lock"):
            append_jsonl(path, record, private=self.sc["scope"] != "project")


@register
class HonchoProvider(Provider):
    name = "honcho"
    label = "Honcho (self-hosted)"
    remote = True
    fields = ("base_url", "workspace", "api_key_env")

    def __init__(self, sc):
        super().__init__(sc)
        self.client = Honcho(sc.get("base_url"), sc.get("workspace"), sc["peer"], sc["session"], sc["api_key_env"],
                             sc["state_dir"] / f"honcho-{sc['scope']}-state.json", sc["timeout_s"], sc["cooldown_s"],
                             private=True)

    def key_state(self):
        return {"name": self.sc["api_key_env"], "set": bool(secret(self.sc["api_key_env"]))}

    def problem(self):
        return self.client.problem()

    def cooling(self):
        return self.client.cooling()

    def check(self):
        p = self.problem()
        if p:
            return {"state": "unconfigured", "detail": p}
        self.client.retry_now()
        try:
            self.client.ensure()
            self.search("factory connection check", 1)
        except Rejected as e:
            return {"state": "unconfigured", "detail": f"{e}: the key doesn't reach workspace {self.sc['workspace']}"}
        except Unavailable as e:
            return {"state": "unreachable", "detail": str(e)}
        return {"state": "ready", "detail": f"can read workspace {self.sc['workspace']}"}

    def mine(self, item):
        meta = item.get("metadata") or {}
        if not self.client.ours(item):
            return False
        if meta.get("scope"):
            return meta.get("scope") == self.sc["scope"] and meta.get("workspace") == self.sc["workspace"]
        # notes written before scopes existed: project notes tagged with their workspace
        return self.sc["scope"] == "project" and meta.get("project") == self.sc["workspace"]

    def search(self, query, limit):
        q, skipped = redact(str(query)[:200])
        if skipped or not q.strip():
            return []
        out = []
        for it in self.client.find(q, limit):
            if self.mine(it):
                meta = it.get("metadata") or {}
                out.append({"id": meta.get("id"), "text": it.get("content"), "kind": meta.get("kind"),
                            "at": meta.get("at"), "corrects": meta.get("corrects"),
                            "by": {k: meta.get(k) for k in ("job", "role", "user") if meta.get(k)}})
        return out[:limit]

    def message(self, record):
        meta = {"source": "factory", "v": 2, "scope": self.sc["scope"], "workspace": self.sc["workspace"],
                "id": record["id"], "kind": record["kind"], "at": record["at"], "corrects": record.get("corrects")}
        meta.update({k: v for k, v in (record.get("by") or {}).items() if k in ("project", "job", "role", "user") and v})
        if self.sc["scope"] == "project":
            meta["project"] = self.sc["workspace"]  # older readers match on this
        return {"peer_id": self.sc["peer"], "content": record["text"], "metadata": meta}

    @property
    def outbox(self):
        return self.sc["state_dir"] / f"honcho-{self.sc['scope']}-outbox.jsonl"

    def append(self, record):
        self.client.send([self.message(record)])

    def queue(self, record):
        with locked(f"{self.outbox}.lock"):
            append_jsonl(self.outbox, self.message(record), private=True)

    def flush(self):
        """Send what waited, for this scope and workspace only. Returns how many."""
        with locked(f"{self.outbox}.lock"):
            msgs = [m for m in read_jsonl(self.outbox)
                    if (m.get("metadata") or {}).get("scope") == self.sc["scope"]
                    and (m.get("metadata") or {}).get("workspace") == self.sc["workspace"]]
            self.client.send(msgs)
            try:
                self.outbox.unlink()
            except OSError:
                pass
            return len(msgs)

    def queued(self):
        return len(read_jsonl(self.outbox))
