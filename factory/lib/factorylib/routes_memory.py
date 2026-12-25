"""The board's addresses for memory: agents through their runner, and the owner's Memory tab."""

import re
from pathlib import Path

from factorylib import honcho, jobfile, keys, memaccess, memstore, settingsfile
from factorylib.boardaccess import AGENT, OWNER, RUNNER
from factorylib.boardrequest import Answer, Route
from factorylib.memorybroker import BROKER
from factorylib.settingsfile import SettingsError

SMALL = 20_000


# ---- Agents: who they are comes from the runner, never from the request ------------


def grant(request):
    """A runner trades its secret for a capability bound to one project, job and role."""
    project, data = request.caller, request.data
    job_id, role = str(data.get("job") or ""), str(data.get("role") or "")
    jobs = Path(project) / "factory" / "jobs"
    if not re.fullmatch(r"[0-9]{3}-[a-z0-9-]{1,80}", job_id) or not memaccess.ROLE_RE.fullmatch(role):
        return Answer(400, {"error": "job and role, please"})
    try:
        job = jobfile.read(jobs / job_id / "job.json")
    except (OSError, jobfile.Damaged):
        return Answer(404, {"error": f"no job {job_id} in that project"})
    if not (jobs / job_id / "runner" / "claim.json").is_file():
        return Answer(403, {"error": f"no runner is working on {job_id}"})
    name = next((p["name"] for p in request.board.projects() if str(Path(p["path"]).resolve()) == project), None)
    if name is None:
        return Answer(403, {"error": "that project isn't on this board"})
    ident = {"project": project, "project_name": name, "job": job_id, "role": role,
             "user": job.get("requested_by") or None}
    return {"token": BROKER.mint(ident), "expires_in": BROKER.CAP_TTL, "role": role, "user": ident["user"]}


def other_project(request):
    """The project an agent names, when it isn't its own; None when it is. The board must know it."""
    name = request.data.get("project")
    if not name or name == request.caller["project_name"]:
        return None
    found = next((p for p in request.board.projects() if p["name"] == name), None)
    if found is None:
        raise LookupError("no such project on this board")
    return {"name": found["name"], "path": found["path"]}


def answered(result):
    return Answer(403 if result.get("denied") else 200, result)


def search(request):
    data = request.data
    scope = str(data.get("scope") or "project")
    try:
        target = other_project(request)
    except LookupError as e:
        return Answer(404, {"error": str(e)})
    return answered(memstore.search(memaccess.load_machine()[0], request.caller, scope, str(data.get("query") or ""),
                                    data.get("limit") or 8, target))


def note(request):
    data = request.data
    scope = str(data.get("scope") or "project")
    try:
        target = other_project(request)
    except LookupError as e:
        return Answer(404, {"error": str(e)})
    machine = memaccess.load_machine()[0]
    if target is not None:
        return answered({"ok": False, "denied": True, "scope": scope, "reason": "notes go only to your own project"})
    return answered(memstore.note(machine, request.caller, scope, str(data.get("text") or ""), data.get("corrects")))


# ---- The owner's Memory tab. Keys are written, never read back -----------------------


def memory_info(request):
    project, config = request.project, request.config
    machine, version = memaccess.load_machine()
    roles = list(dict.fromkeys(memaccess.known_roles() + [label for label, _g, _p in settingsfile.role_slots(config)]))
    names = [p["name"] for p in request.board.projects()]
    here = next((p["name"] for p in request.board.projects() if p["path"] == project), None)
    return {"version": version, "providers": memstore.providers_info(), "device": memstore.device_name(),
            "scopes": [memstore.scope_status(s, project, machine) for s in memaccess.SCOPES],
            "owners": machine["owners"], "preset": machine["preset"], "preset_label": memaccess.PRESET_LABEL,
            "roles": memaccess.access_table(machine, roles), "grants": machine["grants"],
            "projects": [n for n in names if n != here], "project": here,
            "machine": {k: machine[k] for k in ("owners", "preset", "roles", "grants", "scopes")}}


def scope_of(given):
    if given not in memaccess.SCOPES:
        raise SettingsError("no such scope")
    return given


def owned(request):
    """(scope, project folder) of an owner's change."""
    project = request.project
    return scope_of(str(request.data.get("scope") or "project")), project


def records(request):
    project = request.project
    return {"records": memstore.records(scope_of(request.query.get("scope", "project")), project)}


def check(request):
    return memstore.scope_status(*owned(request), live=True)


def access(request):
    data, _ = request.data, request.project
    machine = data.get("machine")
    if not isinstance(machine, dict):
        raise SettingsError("send the memory settings")
    old, _ = memaccess.load_machine()
    what = []
    if machine.get("preset") != old.get("preset"):
        if machine.get("preset") and data.get("confirm") is not True:
            raise SettingsError("turning on the full-memory preset needs your confirmation")
        what.append("preset " + ("on" if machine.get("preset") else "off"))
    if machine.get("grants") != old.get("grants"):
        what.append("grants changed")
    if machine.get("roles") != old.get("roles"):
        what.append("roles changed")
    version = memaccess.save_machine({**machine, "version": 1}, data.get("version"), "access",
                                     ", ".join(what) or "settings")
    return {**memory_info(request), "version": version}


def set_key(request):
    scope, project = owned(request)
    keys.set_secret(memaccess.scope_config(scope, project)["api_key_env"], str(request.data.get("key", "")))
    return memstore.scope_status(scope, project)


def remove_key(request):
    scope, project = owned(request)
    keys.remove_secret(memaccess.scope_config(scope, project)["api_key_env"])
    return memstore.scope_status(scope, project)


def delete(request):
    scope, project = owned(request)
    return memstore.delete(scope, str(request.data.get("id") or ""), project)


def sync(request):
    provider = memstore.provider_for(memaccess.scope_config(*owned(request)))
    if not provider.remote:
        return {"sent": 0, "message": "local memory has nothing to send"}
    try:
        n = provider.flush()
    except honcho.Unavailable as e:
        return {"sent": 0, "message": f"still unavailable ({e}); {provider.queued()} notes wait"}
    return {"sent": n, "message": f"sent {n} queued notes"}


ROUTES = [
    Route("POST", "/api/memory/grant", RUNNER, grant, SMALL),
    Route("POST", "/api/memory/search", AGENT, search, SMALL),
    Route("POST", "/api/memory/note", AGENT, note, SMALL),
    Route("GET", "/api/memory", OWNER, memory_info),
    Route("GET", "/api/memory/records", OWNER, records),
    Route("POST", "/api/memory/check", OWNER, check),
    Route("POST", "/api/memory/access", OWNER, access),
    Route("POST", "/api/memory/key", OWNER, set_key),
    Route("POST", "/api/memory/key/remove", OWNER, remove_key),
    Route("POST", "/api/memory/delete", OWNER, delete),
    Route("POST", "/api/memory/sync", OWNER, sync),
]
