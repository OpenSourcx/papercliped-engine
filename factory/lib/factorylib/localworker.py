"""The worker on this computer: runs a step as `agent run`, in a process of its own.

A worker, wherever it runs, has these four:
    .lacks(needs)               what a step needs that it hasn't got
    .start(offer, tell)         begin, and return at once; what it has to say goes to tell(message)
    .stop(number)               the Runner cancelled that lease
    .here                       whether it shares this computer's disk. If not, the offer has a "parcel" with
                                everything the step reads, its result brings the files and commits back
                                (parcels.py), and it has to renew its lease

This one shares the job's folder and worktree with the Runner, so an agent writes its file where it
belongs, and the Runner sees the process itself: it doesn't have to ask for more time.
"""

import os
import signal
import threading

from factorylib.claims import BIN


class LocalWorker:
    here = True

    def __init__(self, spawn):
        self.spawn = spawn      # spawn(args, role) -> the process, on record so that a takeover can stop it
        self.running = {}

    def lacks(self, needs):
        return []               # the harness finds out by itself which providers work here

    def start(self, offer, tell):
        work, role = offer["work"], offer["role"]
        args = [BIN / "agent", "--host", "runner", "run", role, offer["job"], "--round", str(offer["round"])]
        args += ["--retry"] if work.get("retry") else []
        for name in ("port", "note"):
            if work.get(name):
                args += [f"--{name}", str(work[name])]
        child = self.running[offer["lease"]] = self.spawn(args, role)
        about = {"lease": offer["lease"], "step": offer["step"]}
        tell({"type": "progress", **about, "note": "started"})

        def wait():
            out, _ = child.communicate()
            self.running.pop(offer["lease"], None)
            tell({"type": "result", **about, "commit": offer["commit"], "code": child.returncode, "output": out or ""})
        threading.Thread(target=wait, daemon=True).start()

    def stop(self, number):
        child = self.running.get(number)
        if child:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except OSError:
                pass
