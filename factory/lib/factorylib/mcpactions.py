"""What an authorized agent may ask Factory to do through the MCP server (mcp.py).

    start(agent)            the helper process that carries requests out, made before the server's fence goes up
    Helper.ask(tool, given) its answer; Refused when Factory said no, or when nobody can say what happened
    authorized(conf, agent) whether config.json mcp.agents lists it

There is one queue and one orchestrator. A request runs the same `job`, `runner` and `group` commands a person or
a session runs, as that agent, so their rules decide. It only puts work in line or takes it out: the board
starts every worker. Nothing here answers, accepts, approves, rejects, merges or closes.

Each request is written to factory/jobs/.agent-requests.jsonl before it is carried out and after. A request id counts
once: the same one again gives the first answer, and one that was cut short is never tried again.
"""

import json
import os
import select
import subprocess
import sys
import time

from factorylib import held, jobfile
from factorylib.clock import now, ts
from factorylib.files import append_jsonl, locked, read_json, read_jsonl
from factorylib.groupstore import find_member
from factorylib.install import HERE
from factorylib.jobhealth import DRIVES, status
from factorylib.schema import setting
from factorylib.transitions import Refused, require

REQUESTS = HERE.jobs / ".agent-requests.jsonl"
RETRIES = 2          # in one round, for all agents together; after that a person decides
COMMAND_MAX = 120    # seconds for one of Factory's commands
STOP_MAX = 30        # seconds for a worker to end after it was asked to
ANSWER_MAX = 240
UNKNOWN = "it isn't known whether this request was carried out. Look at the job or group, then ask again with a new request_id"


def authorized(conf, agent):
    return bool(agent) and f"agent:{agent}" in setting(conf, "mcp.agents")


def command(agent, tool, *args):
    """One of Factory's own commands, as this agent. FACTORY_AGENT also marks it as an AI session, which no command
    that approves, or that uses the GitHub App, accepts."""
    drop = {"FACTORY_VIA", "FACTORY_ACTOR", "FACTORY_ACTOR_GITHUB", "FACTORY_ACTOR_GITHUB_ID", "FACTORY_APPROVAL_VIA", "FACTORY_HOST", "FACTORY_CURRENT", "FACTORY_RUNNER_KICKED"}
    env = {**{k: v for k, v in os.environ.items() if k not in drop}, "FACTORY_AGENT": agent}
    res = subprocess.run([sys.executable, str(HERE.factory / "bin" / tool), *args], cwd=HERE.repo, env=env, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=COMMAND_MAX)
    said = (res.stdout if res.returncode == 0 else res.stderr or res.stdout).strip().splitlines()
    require(res.returncode == 0, (said[-1] if said else f"factory/bin/{tool} refused").removeprefix(f"{tool}: "))
    return said[-1] if said else ""


def the_job(job_id):
    kept = held.job(HERE.repo, job_id, store=False)
    require(not kept, kept and f"{job_id} is {kept['state']}: {kept['why']}")
    try:
        return jobfile.read(HERE.jobs / job_id / "job.json")
    except (OSError, jobfile.Damaged):
        raise Refused(f"no readable job {job_id} in this project") from None


def own_groups():
    require(not (setting(HERE.read_config(), "github.auth") == "app" and setting(HERE.read_config(), "github.app.delivery_store")),
            "this project keeps its groups in the protected store, which agents can't change over MCP; a person can")


def driver(job_id):
    return read_json(HERE.jobs / job_id / "runner" / "driver.json") or {}


def job_submit(agent, issue):
    kept = {g: x for g, (x, _state) in held.group_states(HERE.repo, store=False).items()}
    group, _member = find_member(kept.values(), issue=issue)
    require(not group, group and f"issue #{issue} belongs to group {group['id']}, which only its owner can change")
    for f in HERE.jobs.glob("*/job.json"):
        if jobfile.JOB_ID.fullmatch(f.parent.name) and (read_json(f) or {}).get("issue") == issue:
            return {"job": f.parent.name, "created": False}
    return {"job": command(agent, "job", "create", str(issue), "--runner"), "created": True}


def job_cancel(agent, job):
    stage = the_job(job)["stage"]
    require(stage in DRIVES, f"{job} is in {stage}, so no worker is on it or in line for it; a person answers it on the board")
    did = "withdrawn"
    if status(HERE.jobs, job)["state"] == "running":
        require((HERE.jobs / job / "runner" / "claim.json").exists(), f"someone's own session is working on {job}, not the Runner")
        command(agent, "runner", "stop", job)
        did, until = "stopped", time.monotonic() + STOP_MAX
        while status(HERE.jobs, job)["state"] == "running" and time.monotonic() < until:
            time.sleep(0.2)
        # The job is still in line, so without this a restarted board would take it up again.
    require(did == "stopped" or driver(job).get("driver") == "runner", f"{job} isn't in the Runner's line")
    command(agent, "runner", "take", job)
    return {"job": job, "did": did, "since": driver(job).get("since")}


def job_retry(agent, job):
    j = the_job(job)
    require(j["stage"] in DRIVES, f"{job} is in {j['stage']}; a person answers it on the board")
    st = status(HERE.jobs, job)
    if st["state"] == "queued":
        return {"job": job, "did": "already queued", "round": j["round"]}
    done = [r for r in read_jsonl(REQUESTS) if r.get("state") == "done" and (r.get("result") or {}).get("job") == job]
    cancelled = bool(done) and done[-1]["tool"] == "job_cancel_v1" and done[-1]["result"].get("since") == driver(job).get("since")
    require(st["state"] != "running", f"{job} is being worked on")
    require(cancelled or st["state"] == "stalled" and driver(job).get("driver") == "runner",
            f"{job} didn't stall in the Runner's hands; whoever has it can hand it over with `runner give`")
    again = [r for r in done if r["tool"] == "job_retry_v1" and r["result"].get("did") == "queued" and r["result"].get("round") == j["round"]]
    require(len(again) < RETRIES, f"agents have retried round {j['round']} of {job} {RETRIES} times; a person can use Retry on the board")
    if not cancelled:
        command(agent, "runner", "take", job)
    last = ts((read_json(HERE.jobs / job / "runner" / "last.json") or {}).get("ended_at"))
    while int(time.time()) <= last:  # queued in the second it failed, it would still count as failed
        time.sleep(0.1)
    command(agent, "runner", "queue", job, "--reason", f"retry asked for by agent:{agent}")
    return {"job": job, "did": "queued", "round": j["round"]}


def group_create(agent, group, title, acceptance=(), ship_together=False):
    own_groups()
    items = [x for i in acceptance for x in ("--acceptance", f"{i['key']}={i['text']}")]
    said = command(agent, "group", "create", group, "--title", title, *items, *(["--delivery", "group"] if ship_together else []))
    return {"group": group, "created": said.startswith("created")}


def group_add(agent, group, member, issue, title="", after=(), optional=False, needs_approval=False):
    own_groups()
    more = [x for a in after for x in ("--after", a)] + ["--optional"] * optional + ["--needs-approval"] * needs_approval
    said = command(agent, "group", "add", group, member, "--issue", str(issue), *(["--title", title] if title else []), *more)
    return {"group": group, "member": member, "created": said.endswith(": added")}


DOES = {f"{f.__name__}_v1": f for f in (job_submit, job_cancel, job_retry, group_create, group_add)}


def carry_out(agent, tool, given):
    """{"result": …, "replayed": …} or {"refused": why}"""
    given = dict(given)
    request = given.pop("request_id")
    row = {"agent": f"agent:{agent}", "request": request, "tool": tool, "given": given}

    def note(state, **more):
        append_jsonl(REQUESTS, {"at": now(), "state": state, **row, **more})
    with locked(HERE.jobs / ".agent-requests.lock"):
        if not authorized(HERE.read_config(), agent):  # asked every time: taking an agent off the list counts at once
            note("denied")
            return {"refused": f"agent:{agent} isn't in config.json mcp.agents"}
        past = [r for r in read_jsonl(REQUESTS) if r.get("agent") == row["agent"] and r.get("request") == request and r.get("state") != "denied"]
        if past:
            if (past[-1]["tool"], past[-1]["given"]) != (tool, given):
                return {"refused": "that request_id was used for another request"}
            if past[-1]["state"] == "done":
                return {"result": past[-1]["result"], "replayed": True}
            return {"refused": past[-1].get("why") or UNKNOWN}
        note("started")
        try:
            result = DOES[tool](agent, **given)
        except Refused as e:
            note("refused", why=str(e)[:500])
            return {"refused": str(e)}
        except Exception as e:  # noqa: BLE001 - left as started: nobody can say how far it came
            print(f"mcp: {tool}: {type(e).__name__}", file=sys.stderr, flush=True)
            return {"refused": UNKNOWN}
        note("done", result=result)
        return {"result": result, "replayed": False}


class Helper:
    def __init__(self, source, out):
        self.source, self.out = source, out

    def ask(self, tool, given):
        require(self.source, "the helper that carries requests out has stopped; restart the server")
        try:
            self.out.write(json.dumps([tool, given]).encode() + b"\n")
            self.out.flush()
            line = self.source.readline() if select.select([self.source], [], [], ANSWER_MAX)[0] else b""
        except OSError:
            line = b""
        if not line.endswith(b"\n"):
            self.source = None  # a late answer must never be taken for the next one
            raise Refused(UNKNOWN)
        said = json.loads(line)
        require("result" in said, said.get("refused"))
        return {**said["result"], "replayed": said["replayed"]}


def start(agent):
    """The server reads what a client sends and can do nothing else. This process can run Factory's commands, and
    hears only a tool's name and arguments that fit its contract."""
    asks, tells = os.pipe(), os.pipe()
    if os.fork():
        os.close(asks[0])
        os.close(tells[1])
        return Helper(os.fdopen(tells[0], "rb"), os.fdopen(asks[1], "wb"))
    code = 1
    try:
        os.close(asks[1])
        os.close(tells[0])
        nothing = os.open(os.devnull, os.O_RDWR)
        os.dup2(nothing, 0)  # the client's own pipes are the server's alone
        os.dup2(nothing, 1)
        with os.fdopen(asks[0], "rb") as source, os.fdopen(tells[1], "wb") as out:
            for line in source:
                tool, given = json.loads(line)
                out.write(json.dumps(carry_out(agent, tool, given)).encode() + b"\n")
                out.flush()
        code = 0
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        os._exit(code)
