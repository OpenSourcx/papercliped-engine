"""Who may read or add to which memory: the owner's file, ~/.factory/memory.json.

    load_machine()                      (the file, its version); defaults when there is none
    save_machine(data, version, ...)    only the board's settings on this machine call it
    role_policy(machine, role)          a role's level per scope: off, read or add
    effective(machine, ident, scope, sc)    (level, why) for one agent
    scope_config(scope, project, ...)   everything a provider needs for one scope, keys excluded
"""

import hashlib
import json
import re
import urllib.request
from pathlib import Path

from factorylib.clock import now
from factorylib.files import append_jsonl, locked, write
from factorylib.honcho import WORKSPACE_RE
from factorylib.machine import home
from factorylib.memproviders import PROVIDERS
from factorylib.schema import default, setting
from factorylib.settingsfile import FIXED_ROLES, LENSES

SCOPES = ("project", "personal", "device")
LEVELS = ("off", "read", "add")
RANK = {"off": 0, "read": 1, "add": 2}
SCOPE_LABELS = {"project": "Project", "personal": "Personal", "device": "Device"}
PRESET = "owner-full"
PRESET_LABEL = "Full memory for all my agents"
DEFAULT_URL = default("memory.honcho.base_url")
ENV_RE = re.compile(r"[A-Z][A-Z0-9_]{1,63}")
LOGIN_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
ROLE_RE = re.compile(r"[a-z][a-z0-9-]{1,40}")


def known_roles():
    return FIXED_ROLES[:3] + [f"reviewer-{l}" for l in LENSES] + ["approver"]


def machine_file():
    return home() / "memory.json"


class AccessError(Exception):
    """A request the access rules refuse, or a bad owner change."""


def default_scope(scope):
    return {"enabled": False, "provider": "local", "base_url": DEFAULT_URL, "workspace": "",
            "api_key_env": f"HONCHO_{scope.upper()}_KEY", "fallback": "local"}


def default_role(role):
    """Least privilege: what memory.md already gave each role, nothing more."""
    return {"approved": False, "project": "off" if role == "intake" else "read",
            "personal": "off", "device": "off"}


def default_machine():
    return {"version": 1, "owners": [], "preset": None, "roles": {}, "grants": [],
            "scopes": {s: default_scope(s) for s in ("personal", "device")}}


def load_machine():
    """(data, version). version is a hash of the file, "new" when there is none."""
    path = machine_file()
    try:
        raw = path.read_bytes()
    except OSError:
        return default_machine(), "new"
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        return default_machine(), hashlib.sha256(raw).hexdigest()[:16]
    base = default_machine()
    base.update({k: v for k, v in data.items() if k in base})
    base["scopes"] = {s: {**default_scope(s), **((data.get("scopes") or {}).get(s) or {})}
                      for s in ("personal", "device")}
    return base, hashlib.sha256(raw).hexdigest()[:16]


def validate_machine(data):
    errs = []
    if not isinstance(data, dict):
        return ["the memory settings must be an object"]
    owners = data.get("owners")
    if not isinstance(owners, list) or not all(isinstance(o, str) and LOGIN_RE.fullmatch(o) for o in owners):
        errs.append("owners is a list of GitHub logins")
    if data.get("preset") not in (None, PRESET):
        errs.append(f"preset is null or {PRESET!r}")
    roles = data.get("roles")
    if not isinstance(roles, dict):
        errs.append("roles is an object")
    else:
        for r, pol in roles.items():
            if not ROLE_RE.fullmatch(r) or not isinstance(pol, dict):
                errs.append(f"roles.{r}: not a role")
                continue
            for k, v in pol.items():
                if k == "approved":
                    if not isinstance(v, bool):
                        errs.append(f"roles.{r}.approved is true or false")
                elif k in SCOPES:
                    if v not in LEVELS:
                        errs.append(f"roles.{r}.{k} is off, read or add")
                else:
                    errs.append(f"roles.{r}.{k}: unknown setting")
            if r == "intake" and any(pol.get(s, "off") != "off" for s in SCOPES):
                errs.append("intake reads the issue before anyone has checked it: its memory stays off")
    grants = data.get("grants")
    if not isinstance(grants, list):
        errs.append("grants is a list")
    else:
        for g in grants:
            if not (isinstance(g, dict) and isinstance(g.get("from"), str) and isinstance(g.get("to"), str)
                    and g.get("level", "read") == "read" and g["from"] != g["to"]):
                errs.append("each grant is {from: project, to: another project, level: read}")
    for s in ("personal", "device"):
        sc = (data.get("scopes") or {}).get(s)
        if not isinstance(sc, dict):
            errs.append(f"scopes.{s} is an object")
            continue
        errs += [f"scopes.{s}: {e}" for e in scope_errors(sc, required_ws=sc.get("enabled") and sc.get("provider") == "honcho")]
    return errs


def scope_errors(sc, required_ws=False):
    errs = []
    if sc.get("provider", "local") not in PROVIDERS:
        errs.append(f"provider is one of {', '.join(PROVIDERS)}")
    if not isinstance(sc.get("enabled", True), bool):
        errs.append("enabled is true or false")
    if sc.get("fallback", "local") not in ("local", "none"):
        errs.append("fallback is local or none")
    ws = sc.get("workspace") or ""
    if ws and not WORKSPACE_RE.fullmatch(ws):
        errs.append("workspace: letters, digits, - and _ only")
    if required_ws and not ws:
        errs.append("Honcho needs a workspace")
    if sc.get("api_key_env") and not ENV_RE.fullmatch(sc["api_key_env"]):
        errs.append("api_key_env is a variable name like HONCHO_PERSONAL_KEY")
    url = urllib.parse.urlparse(sc.get("base_url") or DEFAULT_URL)
    if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}):
        errs.append("base_url must be an https address")
    return errs


def save_machine(data, version, action="settings", detail=""):
    """Write the owner's file if nobody changed it since `version`. Returns the new
    version. Only the board's settings (this machine, the board page) call this."""
    errs = validate_machine(data)
    if errs:
        raise AccessError("; ".join(errs))
    path = machine_file()
    with locked(f"{path}.lock"):
        _, current = load_machine()
        if version != current:
            raise AccessError("the memory settings changed since you opened them: reload and try again")
        clean = {k: data[k] for k in ("version", "owners", "preset", "roles", "grants", "scopes")}
        clean["owners"] = sorted({o.lower() for o in clean["owners"]})
        text = json.dumps(clean, indent=2) + "\n"
        write(path, text, private=True)
        audit(action, detail)
        return hashlib.sha256(text.encode()).hexdigest()[:16]


def audit(action, detail=""):
    append_jsonl(home() / "memory" / "audit.jsonl", {"at": now(), "action": action, "detail": detail,
                                                      "by": "owner (board settings on this machine)"},
                 private=True)


def role_policy(machine, role):
    pol = default_role(role)
    pol.update({k: v for k, v in ((machine.get("roles") or {}).get(role) or {}).items() if k in pol})
    if role == "intake":
        pol.update(project="off", personal="off", device="off", approved=False)
    return pol


def project_conf(project_path):
    try:
        return json.loads((Path(project_path) / "factory" / "config.json").read_text())
    except (OSError, ValueError):
        return {}


def scope_config(scope, project_path=None, machine=None, conf=None):
    """Everything a provider needs for one scope, keys excluded."""
    if scope == "project":
        conf = conf if conf is not None else project_conf(project_path)
        mem = setting(conf, "memory")
        hon = mem["honcho"]
        base = Path(project_path) / "factory" / "memory"
        return {"scope": "project", "enabled": mem["enabled"] is not False,
                "provider": mem["provider"], "fallback": mem["fallback"],
                "base_url": hon["base_url"], "workspace": hon["workspace"],
                "api_key_env": hon["api_key_env"],
                "peer": hon["peer"], "session": hon["session"],
                "timeout_s": float(hon["timeout_s"] or default("memory.honcho.timeout_s")), "cooldown_s": float(hon["cooldown_s"] or default("memory.honcho.cooldown_s")),
                "local_path": base / "notes.jsonl", "state_dir": base, "lessons": base / "memory.json"}
    machine = machine if machine is not None else load_machine()[0]
    sc = machine["scopes"][scope]
    base = home() / "memory"
    return {"scope": scope, "enabled": sc.get("enabled") is True, "provider": sc.get("provider") or "local",
            "fallback": sc.get("fallback") or "local", "base_url": sc.get("base_url") or DEFAULT_URL,
            "workspace": sc.get("workspace") or "", "api_key_env": sc.get("api_key_env") or f"HONCHO_{scope.upper()}_KEY",
            "peer": "factory", "session": f"factory-{scope}", "timeout_s": 5.0, "cooldown_s": 300.0,
            "local_path": base / f"{scope}.jsonl", "state_dir": base, "lessons": None}


def effective(machine, ident, scope, sc=None):
    """(level, reason) for one identity on one scope. ident: {project, project_name,
    job, role, user}. The board builds it; nothing a caller sends changes it."""
    if scope not in SCOPES:
        return "off", f"no memory scope called {scope!r}"
    role = ident.get("role") or ""
    pol = role_policy(machine, role)
    owners = {o.lower() for o in machine.get("owners") or []}
    user = (ident.get("user") or "").lower()
    owner_job = bool(user) and user in owners
    level = pol[scope]
    if machine.get("preset") == PRESET and owner_job and pol["approved"]:
        level = "add"
    if sc is not None and not sc.get("enabled"):
        return "off", f"{SCOPE_LABELS[scope]} memory is off"
    if scope in ("personal", "device"):
        if not user:
            return "off", "this job doesn't record who asked for it, so it gets no personal or device memory"
        if not owner_job:
            return "off", f"@{user} isn't an owner: jobs they ask for never get personal or device memory"
        if not pol["approved"]:
            return "off", f"{role} isn't an approved owner role"
    if level == "off":
        return "off", f"{role} has {SCOPE_LABELS[scope]} memory off (Settings, Roles)"
    return level, f"{role}: {'read + add notes' if level == 'add' else 'read'}"


def granted(machine, from_name, to_name):
    return any(g.get("from") == from_name and g.get("to") == to_name for g in machine.get("grants") or [])


def access_table(machine, roles=None):
    """Every role's configured and preset-adjusted levels, for the Roles tab."""
    out = []
    for r in roles or known_roles():
        pol = role_policy(machine, r)
        eff = {s: ("add" if machine.get("preset") == PRESET and pol["approved"] and r != "intake" else pol[s]) for s in SCOPES}
        out.append({"role": r, "approved": pol["approved"], "levels": {s: pol[s] for s in SCOPES},
                    "with_preset": eff, "locked": r == "intake"})
    return out
