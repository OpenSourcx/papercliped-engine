"""The job's spec-to-build checklist: what the build is actually doing, step by step.

Usage:
  progress plan <job> [--json]        derive the checklist from the job's spec.md
  progress show <job> [--json]        the checklist, with each step's age and staleness
  progress set <job> <step> <state> [--evidence REF] [--note TEXT]
  progress start <job> <step> [--note TEXT]        same as `set <step> active`
  progress verify <job> <step> --evidence REF      same as `set <step> verified`
  progress block <job> <step> --note WHY           same as `set <step> blocked`

States: pending, active, verified, blocked. `verified` needs `--evidence` (a short
reference a person can check: a file in the job folder, a test name, a commit);
`blocked` needs `--note` (one short line). A claim with no evidence is not
completion, so the command refuses it.

`plan` is idempotent: the same spec gives the same step ids. When the spec changes
or the round advances, the round that just ended is kept under "rounds" and the
differences are recorded under "planned_changes", so nothing silently disappears.

What it writes: factory/jobs/<job>/checklist.json, under a lock, replaced
atomically. The board serves that file read-only; there is no HTTP write path, and
nothing here changes job.json, the gate, the review rounds or the merge.

Who may write: the coordinator, and a person at a terminal on this machine. There
is no token and no shared store, and nothing in a process's environment decides who
it is -- a worker controls its own environment, so it is not an identity. A worker
reports a step to the runner that started it, over a control socket the runner owns;
the kernel says which session the report came from (SO_PEERCRED, getsid) and the
runner attributes it to the job it started that session for, never to the job the
caller names. A report from a session the runner didn't start, from a worker that no
longer holds the job, or for a round that has moved on, is refused. With no
coordinator, writes fail closed and the checklist stays as the spec planned it.

`verified` is not a worker's word: the evidence must be something the coordinator can
see for itself -- a file inside that job's folder, or a name in the round's own checks
output. A claim it can't see is recorded as work in progress, not as completion.

Nothing written here is free text from a log: evidence and notes are one short
line each, control characters are stripped, and anything that looks like a key,
token or password is refused rather than stored.
"""

import argparse
import hashlib
import json
import os
import re
import socket
import struct
import sys
import threading
import time
from functools import partial
from pathlib import Path

from factorylib import claims, cli, jobfile, transitions
from factorylib.clock import now, ts
from factorylib.files import locked, read_json, write_json
from factorylib.install import HERE
from factorylib.machine import home
from factorylib.safetext import KEY_SHAPES
from factorylib.transitions import Refused

die = partial(cli.fail, "progress")
REPO = HERE.repo
FACTORY = REPO / "factory"
JOBS = FACTORY / "jobs"
BIN = FACTORY / "bin"
# SO_PEERCRED: the kernel's own answer for who is on the other end of a unix socket.
SO_PEERCRED = getattr(socket, "SO_PEERCRED", None)

STATES = ("pending", "active", "verified", "blocked")
DONE_STAGES = transitions.FINISHED
REF_MAX = 160
NOTE_MAX = 200
TEXT_MAX = 300
MAX_STEPS = 40
# Evidence and notes are references, not output. Anything shaped like a credential
# is refused outright rather than written to a file the board serves.
SECRET_SHAPES = re.compile(
    rf"({KEY_SHAPES}|\b(api[_-]?key|secret|password|passwd|authorization|bearer)\b\s*[:=])", re.I)


# ---- the job ----------------------------------------------------------------


JOB_ID = re.compile(r"^[0-9]{3}-[a-z0-9][a-z0-9-]*$")


def job_dir(job_id):
    if not JOB_ID.match(job_id or ""):
        raise Refused(f"{job_id!r} isn't a job id")
    d = JOBS / job_id
    if not (d / "job.json").is_file():
        raise Refused(f"no job {job_id}")
    return d


def checklist_path(job_id):
    """The mirror the board serves. The coordinator's own copy is record_path()."""
    return job_dir(job_id) / "checklist.json"


def load_checklist(job_id):
    """The coordinator's record if there is one, else the mirror -- marked, so the
    board can say the states were not kept by a coordinator. A worker can write files
    in the repository it is building; it cannot write the record."""
    data = read_json(record_of(REPO, job_id))  # reading makes no folder
    if data:
        return data
    data = read_json(checklist_path(job_id))
    if data:
        data = {**data, "authority": "mirror"}
    return data


def save_checklist(job_id, data):
    """Write the coordinator's record, then rewrite the mirror from it, so whatever
    the mirror held is replaced by what the coordinator believes."""
    write_json(record_path(job_id), data)
    try:
        write_json(checklist_path(job_id), data)
    except OSError:  # a read-only or missing checkout never stops the record
        pass


# ---- who may write -------------------------------------------------------------
#
# Nothing in this process's environment decides who may write. A worker controls its
# own environment, so FACTORY_JOB_ROLE, FACTORY_RUNNER_JOB and FACTORY_JOB are read
# only as a default for the job *argument* -- never as an identity -- and there is no
# shared token store for a worker to read another job's key out of.
#
# There are exactly two writers:
#
#   the coordinator  the runner process that started the job's worker. It owns a
#                    control socket; a report arriving on it is attributed to the job
#                    whose kernel session it came from (SO_PEERCRED plus getsid,
#                    matched against the sessions the coordinator itself created with
#                    setsid), never to the job the caller names. A caller in job A's
#                    session cannot name job B, cannot join job B's session, and is
#                    refused once that job's claim is no longer live or the round has
#                    moved on.
#
#   a person         at a terminal on this machine, when no coordinator is supervising
#                    the job or the coordinator does not recognise the caller's
#                    session. Recorded as `local`, so a hand correction is visible.
#
# Anything else fails closed: the command writes nothing, says so, and the checklist
# stays as the spec planned it, marked read-only.
#
# What this does NOT claim: a worker building a repository can already write files in
# that repository, so on a single-user installation it can still edit the mirror the
# board serves. The coordinator keeps its own record outside the repository and
# rewrites the mirror from it on every accepted change, and the uid check below makes
# a worker that runs as a different user (a container, a separate account) a boundary
# the kernel enforces. See docs/CHECKLIST.md.


def store_of(root):
    return home() / "progress" / hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:12]


def record_of(root, job_id):
    """Where the coordinator's own copy of a project's checklist is; it makes no folder."""
    return store_of(root) / f"{job_id}.json"


def store_dir(make=True):
    """Where the coordinator keeps its own record: outside the repository, outside
    factory/jobs (which the board serves), and private to this user."""
    d = store_of(REPO)
    if make:
        d.mkdir(parents=True, exist_ok=True)
        for part in (d.parent, d):
            try:
                part.chmod(0o700)
            except OSError:
                pass
    return d


def record_path(job_id):
    return store_dir() / f"{job_id}.json"


def control_path(job_id, make=False):
    """One socket per job, owned by that job's own coordinator. A coordinator knows
    only the job it started, so there is nothing cross-job to reach."""
    return store_dir(make) / f"{job_id}.sock"


def peer_of(conn):
    """(pid, uid) of the process on the other end, from the kernel -- not from
    anything that process told us. Returns None where the host can't say."""
    try:
        raw = conn.getsockopt(socket.SOL_SOCKET, SO_PEERCRED, struct.calcsize("3i"))
        pid, uid, _gid = struct.unpack("3i", raw)
        return pid, uid
    except (AttributeError, OSError, struct.error):
        return None


def session_of(pid):
    """The kernel session a process belongs to. A process cannot join another
    session, so this is the one thing a worker can't lie about."""
    try:
        return os.getsid(pid)
    except (AttributeError, OSError, ProcessLookupError):
        return None


class Control:
    """The coordinator's control point for checklist writes.

    The runner starts one of these. `session_job(sid)` is the runner's own answer to
    "which job did I start this kernel session for, and is it still live?" -- a dict
    with job, round, claim and live, or None. Everything the socket accepts is
    attributed from that answer."""

    def __init__(self, job_id, session_job, on_event=None):
        self.job_id = job_id
        self.session_job = session_job
        self.on_event = on_event or (lambda *a: None)
        self.sock = None
        self.path = None
        self.thread = None
        self.stopping = threading.Event()

    def start(self):
        if SO_PEERCRED is None or not hasattr(os, "getsid"):
            self.on_event("progress: this host can't identify the process on a socket; "
                          "checklist writes stay read-only")
            return False
        self.path = control_path(self.job_id, make=True)
        try:
            if self.path.exists():
                self.path.unlink()
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.bind(str(self.path))
            os.chmod(self.path, 0o600)
            self.sock.listen(16)
            self.sock.settimeout(0.5)
        except OSError as e:
            self.sock = None
            self.on_event(f"progress: no control socket ({e}); checklist writes stay read-only")
            return False
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
        return True

    def close(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(timeout=2)
        if self.sock:
            try:
                self.sock.close()
            finally:
                self.sock = None
        if self.path:
            try:
                self.path.unlink()
            except OSError:
                pass

    def _serve(self):
        while not self.stopping.is_set():
            try:
                conn, _ = self.sock.accept()
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                return
            try:
                conn.settimeout(5)
                self._handle(conn)
            except Exception as e:  # noqa: BLE001 - one bad caller never stops the runner
                self.on_event(f"progress: control error: {e}")
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _handle(self, conn):
        buf = b""
        while b"\n" not in buf and len(buf) < 8192:
            chunk = conn.recv(4096)
            if not chunk:
                break
            buf += chunk
        try:
            req = json.loads(buf.split(b"\n", 1)[0] or b"{}")
            if not isinstance(req, dict):
                raise ValueError("send a JSON object")
        except ValueError as e:
            return self._reply(conn, {"ok": False, "error": f"bad request: {e}"})
        peer = peer_of(conn)
        if peer is None:
            return self._reply(conn, {"ok": False, "error": "this host can't identify the caller", "no_session": True})
        pid, uid = peer
        if uid != os.getuid():
            return self._reply(conn, {"ok": False, "error": "that process runs as another user"})
        sid = session_of(pid)
        who = self.session_job(sid) if sid is not None else None
        if not who:
            # A person's shell, a stray process, or a worker this runner didn't start.
            return self._reply(conn, {"ok": False, "no_session": True,
                                      "error": "this process isn't in a job session this runner started"})
        return self._reply(conn, self.apply_report(req, who))

    def apply_report(self, req, who):
        """One report from a session this coordinator created. `who` is the
        coordinator's own record of that session, so the job is never the caller's
        to choose."""
        job_id = who["job"]
        named = str(req.get("job") or "")
        if named and named != job_id:
            return {"ok": False, "error": f"this process is working on {job_id}, so it can't write {named}'s checklist"}
        if req.get("op") == "whoami":
            return {"ok": True, "job": job_id, "round": who.get("round"), "live": bool(who.get("live"))}
        if not who.get("live"):
            return {"ok": False, "error": f"the worker on {job_id} no longer holds the job; its report is ignored"}
        rnd = req.get("round")
        if rnd is not None and who.get("round") is not None and int(rnd) != int(who["round"]):
            return {"ok": False, "error": f"that report is for round {rnd}; {job_id} is on round {who['round']}"}
        try:
            out = apply_state(job_id, req.get("step"), req.get("state"),
                              evidence=req.get("evidence"), note=req.get("note"),
                              actor=who.get("actor") or "worker", source="coordinator",
                              run=who.get("claim"), round_guard=who.get("round"))
        except Refused as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, **out}

    @staticmethod
    def _reply(conn, body):
        try:
            conn.sendall(json.dumps(body).encode() + b"\n")
        except OSError:
            pass
        return body


def ask(path, req, timeout=5):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(path))
        s.sendall(json.dumps(req).encode() + b"\n")
        buf = b""
        while b"\n" not in buf and len(buf) < 65536:
            chunk = s.recv(4096)
            if not chunk:
                break
            buf += chunk
    except (OSError, socket.timeout):
        return None
    finally:
        s.close()
    try:
        out = json.loads(buf.split(b"\n", 1)[0] or b"{}")
        return out if isinstance(out, dict) else None
    except ValueError:
        return None


def submit(req, timeout=5):
    """Ask the coordinators on this machine. The caller never says which one it
    belongs to: each one answers only for the sessions it started itself, so at most
    one can recognise this process. None means no coordinator answered at all."""
    d = store_dir(make=False)
    if not d.is_dir():
        return None
    seen = None
    for path in sorted(d.glob("*.sock")):
        out = ask(path, req, timeout)
        if out is None:
            continue
        seen = out
        if not out.get("no_session"):
            return out
    return seen


def person_at_terminal():
    """A person typing on this machine, as opposed to a program the worker started."""
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


READ_ONLY = ("no coordinator is supervising this job, and this isn't a terminal on this "
             "machine, so the checklist is read-only here. The runner records a worker's "
             "steps for the job it started; a person can set one from a terminal.")


def default_job():
    """The job argument's default only. Never an identity: the coordinator decides
    which job a report belongs to, from the session it arrived on."""
    return os.environ.get("FACTORY_RUNNER_JOB") or os.environ.get("FACTORY_JOB") or ""


# ---- text that goes in the file ------------------------------------------------


def one_line(text, limit, what):
    text = re.sub(r"\s+", " ", str(text or "").replace("\x00", " ")).strip()
    text = "".join(c for c in text if c.isprintable())
    if not text:
        raise Refused(f"{what} is empty")
    if len(text) > limit:
        raise Refused(f"{what} is longer than {limit} characters; write a short reference, not output")
    if SECRET_SHAPES.search(text):
        raise Refused(f"{what} looks like a key, token or password; reference the file instead")
    return text


def clean_evidence(text):
    return one_line(text, REF_MAX, "evidence")


def clean_note(text):
    return one_line(text, NOTE_MAX, "the note")


# ---- the spec ------------------------------------------------------------------


HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")


def section(markdown, *names):
    """The lines under the first heading whose text starts with one of `names`."""
    want = tuple(n.lower() for n in names)
    out, inside = [], False
    for line in markdown.splitlines():
        m = HEADING.match(line)
        if m:
            if inside:
                break
            inside = m.group(1).strip().lower().startswith(want)
            continue
        if inside:
            out.append(line)
    return out


def items(lines):
    """Numbered or bulleted items, with wrapped continuation lines joined."""
    out = []
    for line in lines:
        m = ITEM.match(line)
        if m:
            out.append(m.group(1).strip())
        elif out and line.strip() and line.startswith((" ", "\t")):
            out[-1] += " " + line.strip()
        elif not line.strip():
            continue
        elif out and line.strip():
            break  # prose after the list: the list is over
    return [re.sub(r"\s+", " ", i).strip() for i in out if i.strip()]


def step_id(text, taken):
    """Stable across rounds: the same criterion keeps its id while its words do."""
    base = "s-" + hashlib.sha256(text.lower().encode()).hexdigest()[:8]
    sid, n = base, 1
    while sid in taken:
        n += 1
        sid = f"{base}-{n}"
    return sid


def spec_steps(spec_text):
    """(steps, source). The acceptance criteria, else the requirements."""
    for names, source in ((("acceptance",), "acceptance criteria"),
                          (("requirement",), "requirements")):
        found = items(section(spec_text, *names))
        if found:
            taken = {}
            steps = []
            for i, text in enumerate(found[:MAX_STEPS], 1):
                short = text if len(text) <= TEXT_MAX else text[:TEXT_MAX - 1].rstrip() + "…"
                sid = step_id(short, taken)
                taken[sid] = True
                steps.append({"id": sid, "n": i, "text": short})
            return steps, source
    return [], "none"


def revision(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def fresh(step):
    return {**step, "state": "pending", "attempt": 0, "evidence": None, "note": None,
            "actor": None, "run": None, "started_at": None, "updated_at": None}


def differences(before, after):
    """What this plan changes, said out loud rather than applied silently."""
    old = {s["id"]: s for s in before}
    new = {s["id"]: s for s in after}
    changes = [{"kind": "added", "id": s["id"], "text": s["text"]}
               for s in after if s["id"] not in old]
    changes += [{"kind": "removed", "id": s["id"], "text": s["text"], "state": s.get("state")}
                for s in before if s["id"] not in new]
    return changes


# ---- plan ------------------------------------------------------------------------


def plan(job_id, at=None):
    """Derive (or re-derive) the checklist from the job's spec. Idempotent."""
    d = job_dir(job_id)
    job = jobfile.read(job_dir(job_id) / "job.json")
    spec = d / "spec.md"
    if not spec.is_file():
        raise Refused(f"{job_id} has no spec.md yet; the checklist comes from the spec")
    text = spec.read_text(errors="replace")
    rev = revision(text)
    steps, source = spec_steps(text)
    rnd = int(job.get("round") or 0) or 1
    # Who is keeping this job's states: the runner that started this session, or
    # nobody -- in which case the checklist is the spec's plan and stays read-only.
    told = submit({"op": "whoami", "job": job_id})
    live = bool(told and told.get("ok") and told.get("job") == job_id)
    if told is not None and told.get("ok") and told.get("job") not in (None, job_id):
        raise Refused(f"this process is working on {told['job']}, so it can't plan {job_id}'s checklist")
    with locked(d / ".checklist.lock"):
        old = load_checklist(job_id)
        if old and old.get("spec_revision") == rev and int(old.get("round") or 0) == rnd:
            return {**old, "changed": False}
        data = {
            "version": 1, "job": job_id, "issue": job.get("issue"),
            "round": rnd, "spec_revision": rev, "source": source,
            "created": (old or {}).get("created") or now(), "updated": now(),
            # Where the states come from, so the board never shows a plan as if a
            # coordinator had been keeping it.
            "authority": "coordinator" if live else "plan-only",
            "read_only": not live,
            "steps": [fresh(s) for s in steps],
            "planned_changes": [], "rounds": list((old or {}).get("rounds") or []),
        }
        if old:
            previous = list(old.get("steps") or [])
            data["planned_changes"] = differences(previous, data["steps"])
            data["rounds"] = (data["rounds"] + [{
                "round": old.get("round"), "spec_revision": old.get("spec_revision"),
                "ended": now(), "steps": previous,
                "verified": sum(1 for s in previous if s.get("state") == "verified"),
                "blocked": sum(1 for s in previous if s.get("state") == "blocked"),
            }])[-10:]
        save_checklist(job_id, data)
        return {**data, "changed": True}


# ---- set -------------------------------------------------------------------------


def find_step(data, step):
    for s in data.get("steps") or []:
        if s["id"] == step or str(s.get("n")) == str(step):
            return s
    return None


def resolve_evidence(job_id, evidence, rnd=None):
    """What the coordinator can see for itself. A reference it can't resolve is not
    completion, however the worker worded it.

    Accepted: a path inside this job's own folder that exists, or a name that appears
    in that round's checks output -- both written by the factory, not by the model's
    prose."""
    if not evidence:
        return None
    d = job_dir(job_id).resolve()
    try:
        cand = (d / evidence).resolve()
        if str(cand) == str(d) or str(cand).startswith(str(d) + os.sep):
            if cand.is_file():
                return f"file {cand.relative_to(d)}"
    except (OSError, ValueError):
        pass
    rnd = rnd or int(jobfile.read(job_dir(job_id) / "job.json").get("round") or 0) or 1
    for name in (f"round-{rnd}/checks.md", f"round-{rnd}/checks.log"):
        f = d / name
        if f.is_file():
            try:
                if evidence in f.read_text(errors="replace"):
                    return f"named in {name}"
            except OSError:
                pass
    return None


def apply_state(job_id, step, state, evidence=None, note=None, actor="local",
                source="person", run=None, round_guard=None):
    """The one place a checklist state is written. The coordinator calls it for a
    report it has attributed to a job; the person-at-a-terminal path calls it
    directly. Nothing else writes."""
    if state not in STATES:
        raise Refused(f"{state!r} isn't a state ({', '.join(STATES)})")
    job = jobfile.read(job_dir(job_id) / "job.json")
    if job.get("stage") in DONE_STAGES:
        raise Refused(f"{job_id} is {job['stage']}; its checklist is history now")
    if state == "verified" and not evidence:
        raise Refused("verified needs --evidence: a reference a person can check "
                      "(a file in the job folder, a test name, a commit). "
                      "An unchecked claim is not completion.")
    if state == "blocked" and not note:
        raise Refused("blocked needs --note: one short line saying what is in the way")
    evidence = clean_evidence(evidence) if evidence else None
    note = clean_note(note) if note else None
    seen = resolve_evidence(job_id, evidence, round_guard) if evidence else None
    accepted, downgraded = True, None
    # A worker's claim of completion stands only on evidence the coordinator can see.
    if state == "verified" and source == "coordinator" and not seen:
        state, accepted = "active", False
        downgraded = f"claimed verified: {evidence}"
        note = clean_note(f"{downgraded} — the coordinator could not see it") if not note else note
    d = job_dir(job_id)
    with locked(d / ".checklist.lock"):
        data = load_checklist(job_id)
        if not data:
            raise Refused(f"{job_id} has no checklist; run `factory/bin/progress plan {job_id}` first")
        s = find_step(data, step)
        if s is None:
            ids = ", ".join(x["id"] for x in data.get("steps") or []) or "none"
            raise Refused(f"{job_id} has no step {step!r} (steps: {ids})")
        # Idempotent: the same report twice changes nothing and says so. A replayed
        # or repeated poll is not a second event.
        same = (s.get("state") == state and s.get("evidence") == evidence
                and s.get("note") == note and s.get("source") == source)
        if same:
            return {"step": s, "changed": False, "accepted": accepted, "evidence_seen": s.get("evidence_seen")}
        if s.get("state") != "active" and state == "active":
            s["attempt"] = int(s.get("attempt") or 0) + 1
            s["started_at"] = now()
        if run is None:  # a person's correction still belongs to the run that is on the job
            claim = read_json(claims.rdir(JOBS, job_id) / "claim.json")
            run = claims.claim_id(claim) if claim else None
        s.update(state=state, evidence=evidence, note=note, actor=actor, source=source,
                 evidence_seen=seen, run=run,
                 round=data.get("round"), updated_at=now())
        data["updated"] = now()
        save_checklist(job_id, data)
        return {"step": s, "changed": True, "accepted": accepted, "evidence_seen": seen,
                "downgraded": downgraded}


def request_set(job_id, step, state, evidence=None, note=None):
    """What the CLI does. Ask the coordinator first; it decides which job this
    process may write. With no coordinator -- or one that doesn't know this session --
    only a person at a terminal on this machine may write, and nothing else can."""
    req = {"op": "set", "job": job_id, "step": step, "state": state,
           "evidence": evidence, "note": note,
           "round": int(jobfile.read(job_dir(job_id) / "job.json").get("round") or 0) or None}
    reply = submit(req)
    if reply is not None and not reply.get("no_session"):
        if not reply.get("ok"):
            raise Refused(reply.get("error") or "the coordinator refused that report")
        return {k: reply.get(k) for k in ("step", "changed", "accepted", "evidence_seen", "downgraded")}
    if person_at_terminal():
        return apply_state(job_id, step, state, evidence, note, actor="local", source="person")
    raise Refused(READ_ONLY)


# Kept as the name the rest of the factory and the tests use.


# ---- show --------------------------------------------------------------------------


def view(job_id, at=None, conf=None):
    """The checklist as the board shows it: each step's age, and whether an active
    step is really being worked on or was left behind by a worker that is gone."""
    at = at or time.time()
    data = load_checklist(job_id)
    if not data:
        return None
    claim = read_json(claims.rdir(JOBS, job_id) / "claim.json")
    stale_after = claims.settings(conf if conf is not None else HERE.read_config())["stale_after"]
    live = claims.claim_live(claim, stale_after, at)[0] if claim else False
    state = {"claim_id": claims.claim_id(claim) if claim else None, "live": live}
    out = dict(data)
    steps = []
    for s in data.get("steps") or []:
        row = dict(s)
        row["age_seconds"] = int(at - ts(s.get("updated_at"))) if s.get("updated_at") else None
        row["stale"] = None
        if s.get("state") == "active":
            if state is None:
                row["stale"] = None
            elif not state["live"]:
                row["stale"] = "no worker is on this job"
            elif s.get("run") and state["claim_id"] and s["run"] != state["claim_id"]:
                row["stale"] = "another worker took the job over; this step is from the earlier run"
            elif row["age_seconds"] is not None and row["age_seconds"] > stale_after:
                row["stale"] = f"no update for {row['age_seconds']}s"
        steps.append(row)
    out["steps"] = steps
    out["authority"] = data.get("authority") or "plan-only"
    out["read_only"] = bool(data.get("read_only", out["authority"] != "coordinator"))
    out["worker"] = state
    out["counts"] = {k: sum(1 for s in steps if s["state"] == k) for k in STATES}
    out["counts"]["total"] = len(steps)
    out["counts"]["stale"] = sum(1 for s in steps if s.get("stale"))
    active = [s for s in steps if s["state"] == "active"]
    out["current"] = sorted(active, key=lambda s: str(s.get("updated_at") or ""))[-1] if active else None
    return out


MARK = {"pending": "·", "active": "▶", "verified": "✓", "blocked": "✗"}


def render(v):
    if v is None:
        return "no checklist yet"
    c = v["counts"]
    head = (f"{v['job']} round {v['round']} · spec {v['spec_revision']} · "
            + ("" if v.get("authority") == "coordinator" else "no coordinator · ")
            + f"{c['verified']} of {c['total']} verified"
            + (f", {c['blocked']} blocked" if c["blocked"] else "")
            + (f", {c['stale']} stale" if c["stale"] else ""))
    lines = [head]
    for s in v["steps"]:
        age = f" · {s['age_seconds']}s ago" if s.get("age_seconds") is not None else ""
        extra = f" · {s['evidence']}" if s.get("evidence") else (f" · {s['note']}" if s.get("note") else "")
        stale = f" · STALE: {s['stale']}" if s.get("stale") else ""
        lines.append(f"  {MARK[s['state']]} {s['id']} {s['text']}{extra}{age}{stale}")
    for change in v.get("planned_changes") or []:
        lines.append(f"  planned change: {change['kind']} {change['id']} {change['text']}")
    for r in v.get("rounds") or []:
        lines.append(f"  round {r['round']} ended {r['ended']}: {r['verified']} verified, {r['blocked']} blocked")
    return "\n".join(lines)


# ---- CLI ------------------------------------------------------------------------------


def main(argv):
    p = argparse.ArgumentParser(prog="progress", add_help=True)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "show"):
        q = sub.add_parser(name)
        q.add_argument("job")
        q.add_argument("--json", action="store_true")
    q = sub.add_parser("set")
    q.add_argument("job", nargs="?", default=default_job())
    q.add_argument("step")
    q.add_argument("state")
    q.add_argument("--evidence")
    q.add_argument("--note")
    q.add_argument("--json", action="store_true")
    for name, state in (("start", "active"), ("verify", "verified"), ("block", "blocked")):
        q = sub.add_parser(name)
        q.add_argument("job", nargs="?", default=default_job())
        q.add_argument("step")
        q.add_argument("--evidence")
        q.add_argument("--note")
        q.add_argument("--json", action="store_true")
        q.set_defaults(state=state)
    args = p.parse_args(argv)

    try:
        if args.cmd == "plan":
            out = plan(args.job)
            if args.json:
                print(json.dumps(out, indent=2))
            else:
                print(f"{'planned' if out['changed'] else 'unchanged:'} {args.job} round {out['round']}: "
                      f"{len(out['steps'])} step(s) from the spec's {out['source']}")
            return 0
        if args.cmd == "show":
            v = view(args.job)
            if v is None:
                print(f"{args.job} has no checklist yet", file=sys.stderr)
                return 3
            print(json.dumps(v, indent=2) if args.json else render(v))
            return 0
        out = request_set(args.job, args.step, args.state, args.evidence, args.note)
        if args.json:
            print(json.dumps(out, indent=2))
        else:
            s = out["step"]
            print(f"{'set' if out['changed'] else 'unchanged:'} {s['id']} {s['state']}")
            if out.get("downgraded"):
                print(f"not recorded as done: {out['downgraded']} — the coordinator could not see it, "
                      "so the step stays in progress", file=sys.stderr)
        return 0
    except Refused as e:
        die(str(e), 2)
