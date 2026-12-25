"""The Runner: takes a queued job from intake on to where a person is needed, with no session open.

Usage:
  runner run [<issue>] [--no-retry]
                                 start or resume everything that may, or one issue: labelled issues,
                                 answered questions and its own jobs, within the free slots. Each worker
                                 that finishes looks for the next issue. --no-retry leaves failed jobs;
                                 --host codex makes `current` the model your Codex uses
  runner wait [<job>...] [--timeout SECONDS]
                                 return when a running job is finished, stopped or needs someone, and say
                                 which and why; or after SECONDS (600)
  runner give <job>              a session hands over a job it was running
  runner stop <job>              stop the worker on a job where it is; Retry goes on from there
  runner kick <job> [--retry]    start a worker for a queued job, if a slot is free;
                                 --retry also restarts one that stalled or failed
  runner kick --all [--restart]  start workers for every queued job, oldest first;
                                 --restart also takes over workers that disappeared
  runner start <job>             be the worker (what `kick` launches in the background)
  runner status <job> [--json]   queued, running, stalled or idle, and why
  runner take <job>              a session works on <job> itself from now on: the Runner leaves it alone
                                 until `give`. Refuses while a worker has it
  runner queue <job> [--reason R]  queue the job's current round (job feedback --runner does this)

What it does: after a Reply on the board, `job feedback --runner` saves the
feedback, moves the job to build and writes jobs/<id>/runner/queue.json in the
same lock. The board then runs `runner kick <id>`. The worker claims the job
(runner/claim.json, created with O_EXCL under a lock, so a repeated Reply or a
second kick never starts a second worker), refreshes a heartbeat in that file
while it works, and runs the round with the same harness and steps as the
factory skill: `agent plan` and `agent --host runner run` for each role (Claude
roles run as `claude -p` with config.json providers.claude.args, the same
permissions as before), `route`, `gate`, `job advance`, `job sync`, `job budget-stop`.
A step that was finished before a restart isn't done again (its lease says so).

By default it never merges. When the approver writes APPROVE, `job hold` moves
the job to needs-human with the approver's decision, and your Accept on the board
syncs, gates and merges it as before. Only with config.json github.auth "app" and
github.auto_merge true does it run `job merge`, the checked auto-merge through
the Factory GitHub App broker, which holds the job for you on any failed check. ESCALATE, BLOCKED, the last round and the
budget cap stop at needs-human as they always have.

The queue survives restarts: a queued round stays queued until a worker
finishes it. The board kicks queued jobs when it starts (taking over a worker
that disappeared) and every few seconds while it runs (only jobs still waiting
for a slot). A worker that dies shows as Stalled until you Retry it.
config.json "runner": {"enabled", "watch_issues", "heartbeat_seconds", "stale_after_seconds"}.
"""

import json
import os
import queue
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
from collections import namedtuple
from pathlib import Path

from factorylib import delivery_store, dispatch, jobfile, leases, parcels, progress, reviewed, transitions, verdicts
from factorylib.agentanswer import output_name
from factorylib.agentfiles import first_line, header
from factorylib.claims import BIN, JOBS, REPO, claim_id, claim_live, die, fence, job_json, rdir, retire, settings
from factorylib.clock import now
from factorylib.files import locked, read_json, write_json
from factorylib.gitrepo import worktree_git
from factorylib.install import HERE
from factorylib.jobcontext import remember
from factorylib.jobhealth import DONE_STAGES, DRIVES, WAITING_STAGES, status
from factorylib.jobqueue import kick, kick_all, queue_round, stop, take
from factorylib.localworker import LocalWorker
from factorylib.schema import setting
from factorylib.workerenv import agent_env, memory_grant


def keep_commits(job):
    """What the builder does with its commits: its group, or the App, may be the one that pushes."""
    mirror = setting(HERE.read_config(), "github.app.publish_mirror")
    return "commit it, never push" if isinstance(job.get("delivery"), dict) or mirror else "push"


class LostClaim(Exception):
    pass


class Stop(Exception):
    """End the run: outcome is where the job stands, error what went wrong.

    `served` is the part of that a board may show. error can quote a step's own last
    output line; served is only ever the factory's own words (see agent_said())."""

    def __init__(self, outcome=None, error=None, served=None):
        super().__init__(error or outcome)
        self.outcome, self.error, self.served = outcome, error, served


OFFERS = 3  # how often a step goes out again when its worker isn't heard from
Given = namedtuple("Given", "role worker work commit offers")


def workers(spawn):
    """Who may get a step, in order of preference."""
    return [LocalWorker(spawn)]


class Worker:
    def __init__(self, job_id):
        self.job_id = job_id
        self.d = rdir(JOBS, job_id)
        self.current = (read_json(self.d / "driver.json") or {}).get("current") or "claude"
        self.s = settings()
        self.token = secrets.token_hex(8)       # stays in the runner
        self.worker = secrets.token_hex(6)      # published: which worker, not which lease
        self.retry = False                      # a person asked for this round again
        self.step = "starting"
        self.round = None
        self.child_info = {}  # step process -> what claim.json says about it
        self.stuck = []                         # steps that outlived being told to stop
        self.lost = threading.Event()
        self.done = threading.Event()
        self.claim = None
        # Each role's work is offered to a worker under a numbered lease (leases.py).
        self.leases = leases.Leases(self.d)
        self.workers = workers(lambda args, role: self.spawn(args, self.role_env(role)))
        self.given = {}                         # lease number -> Given, while we wait for its result
        self.results = queue.Queue()            # (lease number, (code, output) or None, why it was refused)
        self.needs = {}                         # role -> what its worker must have
        # Kernel sessions this worker started, and nothing else. A checklist report
        # is attributed from the session it arrives on, so a process in another
        # job's session -- or a person's shell -- is simply not this job's worker.
        self.sessions = set()
        self.control = None

    # -- claim and heartbeat --

    def acquire(self):
        job = job_json(JOBS, self.job_id)
        if not job:
            die(f"no job {self.job_id}")
        with locked(self.d / ".lock"):
            claim = read_json(self.d / "claim.json")
            if claim_live(claim, self.s["stale_after"])[0]:
                print(f"runner: {self.job_id}: a worker is already on it (pid {claim.get('pid')})")
                return False
            queued = read_json(self.d / "queue.json")
            if not queued:
                print(f"runner: {self.job_id}: nothing queued")
                return False
            if claim:
                ok, why = retire(self.d, claim, self.job_id)
                if not ok:
                    print(f"runner: {self.job_id}: {why}")
                    return False
            self.round = job.get("round")
            # Only the first model attempt of this round is the person's retry.
            self.retry = bool(queued.get("retry"))
            self.claim = {"pid": os.getpid(), "host": socket.gethostname(), "token": self.token,
                          # Who this worker is, for as long as this process lives. Not
                          # a secret and not the lease: a renewed lease keeps it.
                          "worker": self.worker,
                          "round": self.round, "queued_round": queued.get("round"),
                          "started_at": now(), "heartbeat_at": now(), "step": self.step}
            try:
                fd = os.open(self.d / "claim.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                print(f"runner: {self.job_id}: a worker is already on it")
                return False
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps(self.claim, indent=2) + "\n")
            (self.d / "launch.json").unlink(missing_ok=True)
        return True

    def beat(self):
        with locked(self.d / ".lock"):
            claim = read_json(self.d / "claim.json")
            if not claim or claim.get("token") != self.token:
                self.lost.set()
                return False
            claim.update(heartbeat_at=now(), step=self.step, round=self.round,
                         children=list(self.child_info.values()))
            write_json(self.d / "claim.json", claim)
            ours = {n for n, g in list(self.given.items()) if g.worker.here}
            if ours:  # their processes are ours, and the job still is
                self.leases.extend(ours, self.s["stale_after"])
        return True

    def heartbeat(self):
        while not self.done.wait(self.s["heartbeat"]):
            if not self.beat():
                self.stop_children()
                return

    def stop_children(self):
        """Stop every step still running, the way a takeover would. (ok, message)."""
        return fence({"host": socket.gethostname(), "children": list(self.child_info.values())}, self.job_id)

    def release(self, outcome=None, error=None, served=None):
        self.done.set()
        for number, given in list(self.given.items()):
            try:
                self.leases.cancel(number, "the Runner stopped waiting for it")
            except OSError as e:  # a full disk: what stopped this attempt must still be written down below
                print(f"{now()} {self.job_id}: lease {number} couldn't be cancelled: {e}", flush=True)
            given.worker.stop(number)
        with locked(self.d / ".lock"):
            claim = read_json(self.d / "claim.json")
            if not claim or claim.get("token") != self.token:
                return  # someone took over; their run owns the files now
            if self.stuck:  # an agent won't stop: keep the claim, so a Retry has to stop it first
                claim.update(children=self.stuck, step=self.step)
                write_json(self.d / "claim.json", claim)
                return
            last = {"ok": error is None, "outcome": outcome, "error": error,
                    # What a board may show of that error, if the step gave one.
                    "served": served, "step": self.step,
                    "round": self.round, "ended_at": now(), "pid": os.getpid()}
            write_json(self.d / "last.json", last)
            if error is None:
                (self.d / "queue.json").unlink(missing_ok=True)
            (self.d / "claim.json").unlink(missing_ok=True)

    # -- steps --

    def set_step(self, step):
        if self.lost.is_set():
            raise LostClaim()
        self.step = step
        self.beat()
        print(f"{now()} {self.job_id}: {step}", flush=True)

    def run(self, args, timeout=None, check_plan=False, env=None):
        """Run a factory script as a child we can stop. (exit code, output)."""
        if self.lost.is_set():
            raise LostClaim()
        child = self.spawn(args, env)
        try:
            out, _ = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGTERM)
            out, _ = child.communicate()
            out = (out or "") + "\n(timed out)"
        finally:
            self.child_info.pop(child, None)
            self.beat()
        code = child.returncode
        if self.lost.is_set():
            raise LostClaim()
        out = out or ""
        print(out.rstrip(), flush=True) if out.strip() else None
        return code, out

    def spawn(self, args, base=None):
        env = {**(base if base is not None else os.environ), "FACTORY_HOST": "runner", "FACTORY_RUNNER_JOB": self.job_id,
               "FACTORY_CURRENT": self.current}
        child = subprocess.Popen([sys.executable, *map(str, args)], cwd=REPO, env=env,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, start_new_session=True)
        # start_new_session gives this child its own kernel session; everything it
        # starts inherits it, and nothing outside can join it.
        try:
            self.sessions.add(os.getsid(child.pid))
        except (AttributeError, OSError, ProcessLookupError):
            pass
        words, skip = [Path(str(args[0])).name], False
        for a in map(str, args[1:]):
            if skip or a.startswith("-"):
                skip = a == "--host"
                continue
            words.append(a)
        what = " ".join(words[:3])
        self.child_info[child] = {"pid": child.pid, "pgid": child.pid, "what": what, "started_at": now()}
        if self.lost.is_set() or not self.beat():  # recorded at once, so a takeover knows what to stop
            os.killpg(child.pid, signal.SIGTERM)
            raise LostClaim()
        return child

    def session_job(self, sid):
        """The coordinator's answer to 'whose session is this?'. None for anything
        this worker didn't start, including its own replacement."""
        if sid is None or sid not in self.sessions:
            return None
        if self.lost.is_set() or self.done.is_set():
            return None
        claim = read_json(self.d / "claim.json")
        mine = bool(claim and claim.get("pid") == os.getpid()
                    and claim.get("token") == self.token
                    and claim_live(claim, self.s["stale_after"])[0])
        return {"job": self.job_id, "round": self.round, "live": mine,
                "claim": claim_id(claim) if claim else None, "actor": self.step or "worker"}

    def start_control(self):
        """The one point a worker's checklist report can reach. Without it, writes
        fail closed and the checklist stays the spec's plan."""
        self.control = progress.Control(self.job_id, self.session_job,
                                        on_event=lambda m: print(f"{now()} {self.job_id}: {m}", flush=True))
        try:
            if not self.control.start():
                self.control = None
        except Exception as e:  # noqa: BLE001 - the checklist never stops a job
            print(f"{now()} {self.job_id}: progress: no control point ({e})", flush=True)
            self.control = None

    def stop_control(self):
        if self.control is not None:
            try:
                self.control.close()
            finally:
                self.control = None

    def job(self):
        return job_json(JOBS, self.job_id)

    def job_cmd(self, *args):
        return self.run([BIN / "job", *args])

    def advance(self):
        """Move the job where its results lead; `job` decides where that is."""
        return self.job_cmd("advance", self.job_id)

    def must(self, res, what):
        code, out = res
        if code != 0:
            raise Stop(error=f"{what} failed: {last_line(out)}")
        return out

    def plan(self, role):
        code, out = self.run([BIN / "agent", "--host", "runner", "plan", role, self.job_id])
        if code == 2:
            self.set_step("budget stop")
            self.must(self.job_cmd("budget-stop", self.job_id), "job budget-stop")
            raise Stop(outcome="needs-human")
        if code != 0:
            raise Stop(error=f"agent plan {role} failed: {last_line(out)}",
                       served=agent_said(out))
        said = re.search(r"^external ([^:\s]+):", out, re.M)
        self.needs[role] = {"repo", *([f"model:{said[1]}"] if said else [])}
        return out

    # -- steps in a worker's hands --

    def role_env(self, role):
        token, why = memory_grant(self.job_id, role)
        if why:
            print(f"{now()} {self.job_id}: memory: {why}", flush=True)
        return agent_env(HERE.read_config(), role, token)

    def head(self, job):
        """The commit the job's worktree is at; None before it has one."""
        if not Path(job["worktree"]).exists():
            return None
        res = worktree_git(job["worktree"], "rev-parse", "HEAD")
        return res.stdout.strip() if res.returncode == 0 else None

    def finished(self, job, role):
        """Whether a worker already did this step in this stage, and only what follows was cut short."""
        lease = self.leases.finished(leases.step_name(job, role), float(job.get("stage_at") or 0))
        if not lease or not (JOBS / self.job_id / output_name(role, job["round"])).exists():
            return False
        if role == "approver" and lease["request"]["commit"] != self.head(job):
            return False  # it approved another commit
        print(f"{now()} {self.job_id}: the {role} already finished (lease {lease['number']}); going on", flush=True)
        return True

    def offer(self, role, offers=1, **work):
        """Hand this role's step to a worker that has what it needs, under a new lease."""
        job, needs = self.job(), self.needs.get(role, {"repo"})
        lacking = [w.lacks(needs) for w in self.workers]
        if all(lacking):
            raise Stop(error=f"no worker here has what the {role} needs: {', '.join(min(lacking, key=len))}")
        worker = self.workers[lacking.index([])]
        commit = self.head(job)
        lease = self.leases.grant(leases.request(job, role, commit, needs, **work), self.s["stale_after"])
        self.given[lease["number"]] = Given(role, worker, work, commit, offers)
        print(f"{now()} {self.job_id}: lease {lease['number']}: {role}, attempt {lease['attempt']}, "
              f"on {(commit or 'no commit')[:9]}", flush=True)
        parcel = {} if worker.here else {"parcel": parcels.pack({**job, "stage_at": None}, role)}
        worker.start({**leases.offer(lease), **parcel}, self.told)

    def told(self, message):
        """A worker's message, on its own thread. Only a result that counts reaches the job."""
        result = isinstance(message, dict) and message.get("type") == "result"
        if result:
            for child in [c for c in list(self.child_info) if c.poll() is not None]:
                self.child_info.pop(child, None)
        try:
            if result:
                self.beat()  # the lease holds as long as the job is ours, even after this computer slept
            answer = self.leases.receive(message)
        except (leases.Refused, OSError) as e:  # a full disk must not leave the Runner waiting
            print(f"{now()} {self.job_id}: refused what a worker sent: {e}", flush=True)
            # From another machine this may be an old attempt's; its step goes out again when the lease ends.
            if result and any(n == message.get("lease") and g.worker.here for n, g in list(self.given.items())):
                self.results.put((message["lease"], None, str(e)))
            return {"counted": False, "refused": str(e)}
        if result and answer["counted"]:
            self.results.put((message["lease"], message, None))
        return answer

    def next_result(self):
        """(role, exit code, output) of the next offered step to finish."""
        while True:
            try:
                number, said, why = self.results.get(timeout=1)
            except queue.Empty:
                self.offer_again()
                continue
            given = self.given.pop(number, None)
            if self.lost.is_set():
                raise LostClaim()
            if given and not said:
                raise Stop(error=f"the {given.role}'s result was refused: {why}")
            if given:
                code, out = said["code"], str(said.get("output") or "")
                return given.role, *((code, out) if given.worker.here else self.unpack(given, said, code, out))

    def offer_again(self):
        """A worker on another machine that let its lease run out: its step goes to one that answers."""
        for number, given in list(self.given.items()):
            if self.lost.is_set():
                raise LostClaim()
            if given.worker.here or not self.leases.expired(number):
                continue
            self.given.pop(number)
            given.worker.stop(number)
            print(f"{now()} {self.job_id}: lease {number}: nothing heard from the {given.role}'s worker in time", flush=True)
            if given.offers == OFFERS:
                raise Stop(error=f"the {given.role} was offered {OFFERS} times and no worker finished it")
            self.offer(given.role, given.offers + 1, **given.work)

    def unpack(self, given, said, code, out):
        """(exit code, output) once what another machine sent is in place."""
        if not self.beat():
            raise LostClaim()
        job = self.job()
        parcels.count(job, given.role, said)
        try:
            if code == 0:
                parcels.take(job, given.role, given.commit, said)
        except parcels.Rejected as e:
            return 1, f"what came back can't be used: {e}"
        return code, out

    def agent(self, role, note=None, port=None):
        retry, self.retry = self.retry, False
        if retry:  # Once: the retry is this attempt, not every attempt the round goes on to make.
            print(f"{now()} {self.job_id}: retrying {role}: the whole chain is reconsidered", flush=True)
        self.offer(role, note=note, port=port, retry=retry)
        _, code, out = self.next_result()
        if out.strip():
            print(out.rstrip(), flush=True)
        if code == 2:
            # The job hit its cap -- here, after a model handed over mid-round. Same
            # answer as `agent plan`: stop it for a person, don't fail the worker.
            self.set_step("budget stop")
            self.must(self.job_cmd("budget-stop", self.job_id), "job budget-stop")
            raise Stop(outcome="needs-human")
        if code != 0:
            raise Stop(error=f"the {role} failed: {last_line(out)}", served=agent_said(out))
        return out

    def port(self, offset=0):
        ports = setting(HERE.read_config(), "ports")
        n = int(re.match(r"\d+", self.job_id).group(0)) if re.match(r"\d+", self.job_id) else 0
        return int(ports["base"]) + offset + int(ports["step"]) * n

    def build_note(self, job):
        n = job["round"]
        keep = keep_commits(job)
        jd = JOBS / self.job_id
        prev = jd / f"round-{n - 1}"
        feedback = sorted(jd.glob("feedback-*.md"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
        decision = jd / "decision.md"
        if feedback and (not (prev / "checks.md").exists()
                         or feedback[-1].stat().st_mtime > (prev / "checks.md").stat().st_mtime) \
                and (not decision.exists() or feedback[-1].stat().st_mtime > decision.stat().st_mtime):
            return (f"The user gave feedback: read {feedback[-1].name} and address it, {keep}, "
                    f"and update build.md for round {n}.")
        if (prev / "checks.md").exists() and (prev / "checks.md").read_text().startswith("GATE: FAIL"):
            return (f"The gate failed: read round-{n - 1}/checks.md and checks.log, fix it, {keep}, "
                    f"and update build.md.")
        if prev.exists() and list(prev.glob("review-*.md")):
            return (f"Round {n - 1} reviews are in round-{n - 1}/. Address every VERDICT: CHANGES, {keep}, "
                    f"and update build.md for round {n}.")
        return None

    def do_early(self, job, role):
        """Intake or the spec: before the first round, with what you said if its budget stopped it."""
        self.set_step(role)
        if not self.finished(job, role):
            self.plan(role)
            said = sorted((JOBS / self.job_id).glob("feedback-*.md"))
            self.agent(role, note=f"The user gave feedback: read {said[-1].name} too." if said else None)

    def do_intake(self, job):
        self.do_early(job, "intake")
        if header(JOBS / self.job_id / "intake.md").get("DECISION") == "ACCEPT":
            self.must(self.run([BIN / "route", self.job_id]), "route")
        self.must(self.advance(), "job advance")

    def do_spec(self, job):
        self.do_early(job, "spec-writer")
        self.must(self.advance(), "job advance")

    def do_build(self, job):
        self.set_step(f"builder, round {job['round']}")
        if not self.finished(job, "builder"):
            self.plan("builder")
            note = self.build_note(job)
            self.agent("builder", note=note, port=self.port())
        first = first_line(JOBS / self.job_id / "build.md")
        if first in {"STATUS: READY", "STATUS: BLOCKED"}:
            code, out = self.advance()
            if code != 0 and first == "STATUS: BLOCKED":
                self.must((code, out), "job advance")
            if code != 0:  # nothing pushed, no PR, a dirty tree: resume the builder once
                self.set_step(f"builder again, round {job['round']}")
                self.plan("builder")
                self.agent("builder", port=self.port(),
                           note=f"`factory/bin/job advance {self.job_id} gate` refused: {last_line(out)} "
                                f"Fix that, {keep_commits(job)}, and keep build.md at STATUS: READY.")
                self.must(self.advance(), "job advance")
        else:
            raise Stop(error=f"build.md starts with {first!r}, not STATUS: READY or STATUS: BLOCKED")

    def do_gate(self, job):
        self.set_step(f"gate, round {job['round']}")
        checks = JOBS / self.job_id / f"round-{job['round']}" / "checks.md"
        if delivery_store.enabled(REPO) and transitions.delivery_of(job):
            proof = read_json(delivery_store.evidence(REPO, "gates", self.job_id)) or {}
            reusable = (proof.get("round") == job["round"] and proof.get("stage_at") == job.get("stage_at")
                        and proof.get("COMMIT") == self.head(job) and proof.get("GATE") in ("PASS", "FAIL"))
        else:
            reusable = (checks.exists() and checks.stat().st_mtime >= float(job.get("stage_at") or 0)
                        and header(checks).get("COMMIT") == self.head(job))
        if reusable:
            print(f"{now()} {self.job_id}: the gate already ran on this commit; going on", flush=True)
            return self.must(self.advance(), "job advance")
        code, out = self.run([BIN / "gate", self.job_id])
        if "GATE: PASS" in out or "GATE: FAIL" in out:
            self.must(self.advance(), "job advance")
        else:
            raise Stop(error=f"the gate didn't give a verdict: {last_line(out)}")

    def review_again(self, job):
        """A job from before Factory recorded the reviewed commit is gated and reviewed again."""
        if reviewed.record(job):
            return False
        print(f"{now()} {self.job_id}: no record of which commit was reviewed; running the gate and the "
              "reviews again", flush=True)
        self.must(self.advance(), "job advance")
        return True

    def set_aside(self, rd, r):
        """Keep a review Factory can't use under another name, so this reviewer runs again."""
        path = rd / f"review-{r}.md"
        why = verdicts.problem(f"reviewer-{r}", path.read_text(errors="replace")) if path.exists() else None
        if why:
            n = len(list(rd.glob(f"rejected-review-{r}-*.md"))) + 1
            path.replace(rd / f"rejected-review-{r}-{n}.md")
            print(f"{now()} {self.job_id}: review-{r}.md can't be used ({why}); running that reviewer again, "
                  f"and keeping it as rejected-review-{r}-{n}.md", flush=True)

    def do_review(self, job):
        reviewers = list((job.get("agents") or {}).get("reviewers") or [])
        rd = JOBS / self.job_id / f"round-{job['round']}"
        if self.review_again(job):
            return
        for r in reviewers:
            self.set_aside(rd, r)
        todo = [r for r in reviewers if not (rd / f"review-{r}.md").exists()]
        self.set_step(f"reviewers ({', '.join(todo) or 'done'}), round {job['round']}")
        for r in todo:
            self.plan(f"reviewer-{r}")
        # A person's Retry covers every reviewer still to run: each reconsiders its whole chain.
        retry = self.retry and bool(todo)
        if retry:
            self.retry = False
            print(f"{now()} {self.job_id}: retrying {', '.join(todo)}: each whole chain is reconsidered", flush=True)
        for r in todo:
            self.offer(f"reviewer-{r}", retry=retry,
                       port=self.port(1) if r == "ux" else self.port(2) if r == "ui" else None)
        errors, over = [], []
        for _ in todo:  # WAIT FOR ALL
            role, code, out = self.next_result()
            self.job_cmd("sync", self.job_id)
            if code == 2:
                over.append(role)
            elif code != 0:
                errors.append(f"{role}: {last_line(out)}")
        if over:  # the job hit its cap during the review: a person decides, as for any other role
            self.set_step("budget stop")
            self.must(self.job_cmd("budget-stop", self.job_id), "job budget-stop")
            raise Stop(outcome="needs-human")
        if errors:
            raise Stop(error="; ".join(errors))
        self.must(self.advance(), "job advance")

    def do_approve(self, job):
        if self.review_again(job):
            return
        self.set_step(f"approver, round {job['round']}")
        if not self.finished(job, "approver"):
            self.plan("approver")
            self.agent("approver")
        first = first_line(JOBS / self.job_id / "decision.md")
        if first == "APPROVE":
            # Merged by the runner only as the checked auto-merge: `job merge` merges through the Factory
            # GitHub App when every local and GitHub-side check passes, and holds for you otherwise.
            gh = setting(HERE.read_config(), "github")
            cmd = transitions.after_approval(job, gh["auth"] == "app" and gh["auto_merge"] is True)
            self.must(self.job_cmd(cmd, self.job_id), f"job {cmd}")
        elif first == "ESCALATE":
            self.must(self.advance(), "job advance")
        else:
            raise Stop(error=f"decision.md starts with {first!r}, not APPROVE or ESCALATE")

    def drive(self):
        job = self.job()
        queued = read_json(self.d / "queue.json") or {}
        if job.get("stage") not in DRIVES:
            raise Stop(outcome=job.get("stage"),
                       error=None if job.get("stage") in WAITING_STAGES | DONE_STAGES | {"merging"} else
                       f"the runner drives {', '.join(DRIVES)}; {self.job_id} is in {job.get('stage')}. "
                       f"Run /factory run for it.")
        if queued.get("round") is not None and job.get("round") != queued.get("round") and queued.get("reason") == "reply":
            # Someone else already moved this round on; only resume where it is now.
            print(f"runner: queued for round {queued.get('round')}, the job is in round {job.get('round')}; resuming there")
        for _ in range(200):  # far more steps than max_rounds allows; a guard against a loop
            job = self.job()
            self.round = job.get("round")
            stage = job.get("stage")
            if stage == "intake":
                self.do_intake(job)
            elif stage == "spec":
                self.do_spec(job)
            elif stage == "build":
                self.do_build(job)
            elif stage == "gate":
                self.do_gate(job)
            elif stage == "review":
                self.do_review(job)
            elif stage == "approve":
                self.do_approve(job)
            else:
                raise Stop(outcome=stage)
        raise Stop(error="the runner took 200 steps without the job settling; stopped")

    def main(self):
        if not self.s["enabled"]:
            die("the runner is off (config.json runner.enabled is false)")
        if not self.acquire():
            return 0
        beat = threading.Thread(target=self.heartbeat, daemon=True)
        beat.start()
        self.start_control()

        def on_term(signum, frame):
            self.lost.set()  # no thread starts another step from here on
            running = list(self.child_info.values())
            ok, why = self.stop_children()
            self.stuck = [] if ok else running
            raise Stop(error=f"stopped by signal {signum}" + ("" if ok else f"; {why}"))

        signal.signal(signal.SIGTERM, on_term)
        try:
            self.drive()
        except Stop as s:
            self.release(outcome=s.outcome, error=s.error, served=s.served)
            print(f"{now()} {self.job_id}: " + (f"stopped: {s.error}" if s.error else f"done: {s.outcome}"), flush=True)
            code = 1 if s.error else 0
        except LostClaim:
            self.done.set()
            self.stop_control()
            print(f"{now()} {self.job_id}: another worker took this job over; stopping", flush=True)
            return 1
        except Exception as e:  # anything unexpected still ends as a visible error
            self.release(error=f"the worker crashed: {type(e).__name__}: {e}")
            raise
        finally:
            self.stop_control()
        # The slot is free: start the next queued job, and the next issue if this came from the queue.
        try:
            kick_all()
            if (read_json(self.d / "driver.json") or {}).get("drain"):
                os.environ["FACTORY_CURRENT"] = self.current
                dispatch.start_work(retry=False)
        except Exception as e:
            print(f"runner: couldn't start the next queued job: {e}", flush=True)
        if code and not self.lost.is_set():  # the job made no move that would have it learned from
            remember(self.job_id, "learn")
        return code


def agent_said(out):
    """factory/bin/agent's own last word on a failed attempt (`agent-stopped: ...`).

    It is built from the kinds the models ended with and from this install's own
    configuration, never from what a provider printed, so a board can show it."""
    for line in reversed((out or "").splitlines()):
        if line.startswith("agent-stopped: "):
            return line[len("agent-stopped: "):].strip() or None
    return None


def last_line(text):
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    return lines[-1] if lines else "(no output)"


def resolve(arg):
    job_id = jobfile.find(JOBS, arg)
    if job_id is None:
        die(f"no job for issue #{arg}" if arg.isdigit() else f"no job {arg}")
    return job_id


def main(argv):
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__.strip())
        return 0
    cmd, args = argv[0], argv[1:]
    if "--host" in args[:-1]:
        i = args.index("--host")
        os.environ["FACTORY_CURRENT"], args = args[i + 1], args[:i] + args[i + 2:]
    if cmd == "start" and len(args) == 1:
        return Worker(resolve(args[0])).main()
    if cmd == "kick" and args and args[0] == "--all":
        res = kick_all(restart="--restart" in args)
        for job_id, r in res.items():
            print(f"{job_id}: {r['result']}: {r['message']}")
        return 0
    if cmd == "kick" and args and args[0] != "--all" and set(args[1:]) <= {"--retry"}:
        r = kick(resolve(args[0]), restart="--retry" in args)
        print(json.dumps(r))
        return 1 if r["result"] == "error" else 0
    if cmd == "status" and args:
        st = status(JOBS, resolve(args[0]))
        if "--json" in args:
            print(json.dumps(st))
        else:
            print(f"{args[0]}: {st['label'] or st['state']}" + (f": {st['detail']}" if st["detail"] else "")
                  + (f"\n  error: {st['error']}" if st["error"] else ""))
        return 0
    if cmd == "take" and len(args) == 1:
        take(resolve(args[0]))
        return 0
    if cmd == "stop" and len(args) == 1:
        stop(resolve(args[0]))
        return 0
    if cmd == "wait":
        i = args.index("--timeout") if "--timeout" in args[:-1] else len(args)
        limit = args[i + 1] if i < len(args) else "600"
        if limit.isdigit():
            dispatch.wait([resolve(a) for a in args[:i] + args[i + 2:]], int(limit))
            return 0
    if cmd == "give" and len(args) == 1:
        dispatch.give(resolve(args[0]))
        return 0
    if cmd == "run" and (args in ([], ["--no-retry"]) or len(args) == 1 and args[0].isdigit()):
        dispatch.start_work(args[0] if args and args[0].isdigit() else None, retry="--no-retry" not in args)
        return 0
    if cmd == "queue" and args:
        reason = args[args.index("--reason") + 1] if "--reason" in args else "manual"
        print(json.dumps(queue_round(resolve(args[0]), reason=reason)))
        return 0
    die(f"bad arguments: {' '.join(argv)}\n\n{__doc__.strip()}")
