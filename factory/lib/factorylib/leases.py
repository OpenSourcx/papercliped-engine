"""One job's steps in the hands of workers: what each was offered, until when, and what came back.

The Runner's side:
    Leases(folder, clock)               kept in <folder>/leases.json, so a restart changes nothing
    .grant(request, seconds)            a lease with the next number; an earlier one for the same step ends
    .extend(numbers, seconds)           the Runner itself still sees these workers
    .cancel(number, why), .end_all(why)
    .expired(number)                    whether its time is up; it is ended then, so a result can't count any more
    .finished(step, since)              its last lease, if that was given since then and ended well; or None
    request(job, role, commit, needs, **work)   the step, as every worker is offered it
    offer(lease)                        what the worker is told: the request, its number and the seconds it has

A worker's side is `.receive(message)` and nothing else. A message is plain data, so it can travel:
    {"type": "renew", "lease": 7, "step": "..."}
    {"type": "progress", ..., "note": "running the tests"}
    {"type": "result", ..., "commit": "<the offered one>", "code": 0, "output": "...", "evidence": {}}
A worker that doesn't share the job's folder adds "files" and "commits" to its result (parcels.py).
The answer is {"counted": True, "seconds": left}. A result that arrives again is answered the same with
"counted": False. Anything else raises Refused and changes nothing: a lease that ran out, was cancelled or
replaced, another step or commit, a second and different result, or any other kind of message. There is no
message that moves a job, approves or merges.

Only the Runner's clock counts. A worker is told how many seconds it has, never a time, and a time it sends
("at") is ignored.
"""

import hashlib
import json
import time
from pathlib import Path

from factorylib.files import locked, read_json, write_json

EVERY = {"type", "lease", "step", "at"}
MESSAGES = {"renew": set(), "progress": {"note"}, "result": {"commit", "code", "output", "evidence", "files", "commits"}}


class Refused(Exception):
    pass


def step_name(job, role):
    return f"{job['id']}/r{job.get('round') or 0}/{role}"


def request(job, role, commit, needs, **work):
    """`step` stays the same however often the step is offered; the lease adds which attempt it is."""
    return {"step": step_name(job, role), "job": job["id"], "round": job.get("round") or 0,
            "role": role, "commit": commit, "needs": sorted(needs), "work": work}


def offer(lease):
    return {**lease["request"], "lease": lease["number"], "attempt": lease["attempt"], "seconds": lease["seconds"]}


def digest(message):
    said = {k: v for k, v in message.items() if k != "at"}
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()


class Leases:
    def __init__(self, folder, clock=time.time):
        self.path, self.clock = Path(folder) / "leases.json", clock

    def all(self):
        return self._read()["leases"]

    def _read(self):
        book = read_json(self.path)
        if isinstance(book, dict) and isinstance(book.get("last"), int) and isinstance(book.get("leases"), list):
            return book
        # Damaged: numbers must still only go up, and no job reaches one this high by counting.
        return {"last": int(self.clock()) if self.path.exists() else 0, "leases": []}

    def _change(self, act):
        with locked(self.path.with_name(".leases.lock")):
            book = self._read()
            answer = act(book)
            write_json(self.path, book)
            return answer

    # -- the Runner --

    def grant(self, request, seconds):
        def act(book):
            same = [l for l in book["leases"] if l["request"]["step"] == request["step"]]
            book["last"] += 1
            for l in same:
                if l["state"] == "open":
                    l.update(state="ended", why=f"lease {book['last']} replaced it")
            lease = {"number": book["last"], "attempt": len(same) + 1, "state": "open", "request": request,
                     "seconds": seconds, "granted_at": self.clock(), "expires_at": self.clock() + seconds}
            book["leases"].append(lease)
            return lease
        return self._change(act)

    def extend(self, numbers, seconds):
        def act(book):
            for l in book["leases"]:
                if l["number"] in numbers and l["state"] == "open":
                    l["expires_at"] = self.clock() + seconds
        self._change(act)

    def cancel(self, number, why):
        self._end(why, lambda l: l["number"] == number)

    def expired(self, number):
        def act(book):
            for l in book["leases"]:
                if l["number"] == number and l["state"] == "open" and l["expires_at"] <= self.clock():
                    l.update(state="ended", why="it ran out")
                    return True
            return False
        return self._change(act)

    def end_all(self, why):
        if self.path.exists():
            self._end(why, lambda l: True)

    def finished(self, step, since):
        last = next((l for l in reversed(self.all()) if l["request"]["step"] == step), None)
        ok = last and last["granted_at"] >= since and last["state"] == "done" and last["result"]["code"] == 0
        return last if ok else None

    def _end(self, why, chosen):
        def act(book):
            for l in book["leases"]:
                if l["state"] == "open" and chosen(l):
                    l.update(state="ended", why=why)
        self._change(act)

    # -- a worker --

    def receive(self, message):
        kind = message.get("type") if isinstance(message, dict) else None
        if kind not in MESSAGES:
            raise Refused(f"a worker can't send {kind!r}: only {', '.join(MESSAGES)}")
        extra = set(message) - EVERY - MESSAGES[kind]
        if extra:
            raise Refused(f"a {kind} can't say {', '.join(sorted(map(str, extra)))}")

        def act(book):
            number = message.get("lease")
            l = next((l for l in book["leases"] if l["number"] == number), None)
            if l is None:
                raise Refused(f"there is no lease {number!r}")
            if message.get("step") != l["request"]["step"]:
                raise Refused(f"lease {number} is for {l['request']['step']}, not {message.get('step')}")
            if l["state"] == "done":
                if kind == "result" and l["result"]["digest"] == digest(message):
                    return {"counted": False, "seconds": 0}
                raise Refused(f"lease {number} already has its result")
            left = l["expires_at"] - self.clock()
            if l["state"] != "open":
                raise Refused(f"lease {number} ended: {l['why']}")
            if left <= 0:
                raise Refused(f"lease {number} ran out {int(-left)}s ago")
            if kind == "renew":
                left = l["seconds"]
                l["expires_at"] = self.clock() + left
            elif kind == "progress":
                l["progress"] = {"note": str(message.get("note") or "")[:200], "at": self.clock()}
            else:
                if message.get("commit") != l["request"]["commit"]:
                    raise Refused(f"lease {number} is for commit {l['request']['commit']}, not {message.get('commit')}")
                if type(message.get("code")) is not int:
                    raise Refused(f"the result for lease {number} has no exit code")
                l.update(state="done", result={"code": message["code"], "evidence": message.get("evidence") or {},
                                               "digest": digest(message), "at": self.clock()})
            return {"counted": True, "seconds": left}
        return self._change(act)
