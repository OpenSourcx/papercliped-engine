"""What this computer has that can run a model: the CLIs, signed in or not, and Ollama.

    detect(config, ollama_url), detect_add(project, names)   adding never overwrites a provider
"""

import json
import re
import shutil
import sys

from factorylib.ollama import configured_ollama, detect_ollama
from factorylib.schema import setting
from factorylib.settingscheck import write_config
from factorylib.settingsfile import CLAUDE_MODELS, models_used, read_config
from factorylib.shell import run_quiet
from factorylib.signin import ANSI, CLI_LOGINS

CODEX_FALLBACK_MODELS = ["gpt-5-codex"]  # used when `codex debug models --bundled` says nothing


def configured_of_type(config, kind):
    for name, conf in setting(config, "providers").items():
        if isinstance(conf, dict) and conf.get("type") == kind:
            return name, conf
    return None, None


def codex_models(binary):
    """The models the installed codex ships with: `codex debug models --bundled`
    reads its own catalogue (no network, no sign-in)."""
    rc, out = run_quiet([binary, "debug", "models", "--bundled"], timeout=10)
    if rc != 0:
        return []
    try:
        data = json.loads(out[out.index("{"):])
    except ValueError:
        return []
    return [m["slug"] for m in data.get("models", [])
            if isinstance(m, dict) and m.get("slug") and m.get("visibility", "list") == "list"]


def opencode_models(binary, cap=400):
    rc, out = run_quiet([binary, "models"], timeout=25)
    if rc != 0:
        return []
    out = ANSI.sub("", out)
    return [ln.strip() for ln in out.splitlines() if re.fullmatch(r"[\w.-]+/\S+", ln.strip())][:cap]


def detect_cli(config, name, kind, default_bin, live=True):
    cname, cconf = configured_of_type(config, kind)
    binary = (cconf or {}).get("bin") or default_bin
    path = shutil.which(binary)
    pname = cname or name
    row = {"name": name, "type": kind, "kind": "cli", "installed": bool(path), "binary": path, "signed_in": None,
           "models": [], "detail": "", "suggested_conf": {"type": kind, "bin": default_bin},
           "already_configured": cname is not None, "configured_as": cname}
    if kind == "claude":
        row.update(suggested_conf=None, already_configured=True, configured_as="claude", models=list(CLAUDE_MODELS))
    if not path:
        row["detail"] = f"`{binary}` isn't on PATH"
        return row
    if not live:
        row["detail"] = "installed"
        return row
    if kind == "claude":
        rc, out = run_quiet(CLI_LOGINS["claude"]["status"])
        try:
            state = json.loads(out[out.index("{"):])
            row["signed_in"] = bool(state.get("loggedIn"))
            row["detail"] = (f"signed in ({state.get('authMethod')})" if row["signed_in"]
                             else "not signed in: Sign in under Providers, or run claude auth login")
        except ValueError:
            row["detail"] = "installed; sign-in state unknown"
    elif kind == "codex-cli":
        rc, out = run_quiet([binary, "login", "status"])
        low = out.lower()
        row["signed_in"] = (False if "not logged in" in low or "not signed in" in low
                            else True if rc == 0 and ("logged in" in low or "signed in" in low) else None)
        row["detail"] = (out.splitlines() or ["sign-in state unknown"])[-1][:200]
        slugs = codex_models(binary) or CODEX_FALLBACK_MODELS
        row["models"] = [f"{pname}:{m}" for m in slugs]
    elif kind == "opencode-cli":
        rc, out = run_quiet([binary, "providers", "list"], timeout=15)
        m = re.search(r"(\d+)\s+credentials?", ANSI.sub("", out)) if rc == 0 else None
        if m and int(m.group(1)) > 0:
            row["signed_in"] = True
            row["detail"] = f"{m.group(1)} saved credential(s)"
        else:
            row["detail"] = ("no saved credentials (opencode auth login); its free opencode/* models still work"
                             if m else "installed; sign-in state unknown")
        row["models"] = [f"{pname}:{m}" for m in opencode_models(binary)]
    elif kind == "aider-cli":
        row["detail"] = "installed; aider keeps its own keys (type a model as aider:<model>)"
    row["models"] = list(dict.fromkeys(row["models"] + models_used(config, pname)))
    return row


def detect(config, ollama_url=None, env=None, proc_version=None, route_output=None, resolv_conf=None, live=True):
    """What this machine has: the Claude, Codex, opencode and aider CLIs (with
    each one's own read-only status) and a local Ollama. Each row says what to
    add under config.json providers, and whether it's there already."""
    rows = [detect_cli(config, "claude", "claude", "claude", live),
            detect_cli(config, "codex", "codex-cli", "codex", live),
            detect_cli(config, "opencode", "opencode-cli", "opencode", live),
            detect_cli(config, "aider", "aider-cli", "aider", live)]
    rows[3:] = [r for r in rows[3:] if r["installed"] or r["already_configured"]]  # aider: only when it's here
    if live:
        rows.append(detect_ollama(config, ollama_url, env, proc_version, route_output, resolv_conf))
    else:
        cname = configured_ollama(config)[0]
        rows.append({"name": "ollama", "type": "openai-chat", "kind": "ollama", "installed": None, "running": None,
                     "binary": shutil.which("ollama"), "signed_in": None, "models": [], "detail": "",
                     "suggested_conf": None, "already_configured": cname is not None, "configured_as": cname})
    for r in rows:
        r.update(state_of(r))
    return rows


LABELS = {"claude": "Claude Code", "codex": "Codex", "opencode": "opencode", "aider": "aider", "ollama": "Ollama"}
INSTALL = {  # how to get each one, shown when it isn't on this machine (Linux, WSL and Mac)
    "claude": "npm install -g @anthropic-ai/claude-code",
    "codex": "npm install -g @openai/codex",
    "opencode": "npm install -g opencode-ai",
    "aider": "python3 -m pip install aider-install && aider-install",
    "ollama": "curl -fsSL https://ollama.com/install.sh | sh",
}
INSTALL_WINDOWS = {  # native Windows (PowerShell or cmd): no curl | sh, and `py -3` is the Python launcher
    "aider": "py -3 -m pip install aider-install, then run: aider-install",
    "ollama": "the Windows installer from https://ollama.com/download   (or: winget install Ollama.Ollama)",
}
INSTALL_MAC = {
    "ollama": "the Mac app from https://ollama.com/download   (or: brew install ollama)",
}


def install_cmd(name, plat=None):
    """How to install `name` on this machine. Native Windows and Mac get their own
    steps; WSL reports sys.platform == "linux", so it keeps the Linux commands."""
    plat = plat or sys.platform
    extra = INSTALL_WINDOWS if plat.startswith("win") else INSTALL_MAC if plat == "darwin" else {}
    return extra.get(name) or INSTALL.get(name, f"install {name}")


LOGIN = {  # each tool's own sign-in; the factory never runs these for you
    "claude": "claude, then type /login   (or: claude auth login)",
    "codex": "codex login",
    "opencode": "opencode auth login",
}


def state_of(r, plat=None):
    """One of: ready, not_logged_in, login_unknown, not_installed, no_models,
    not_running, unchecked; plus `fix`, the exact command to run next."""
    name = r["name"]
    if r["kind"] == "ollama":
        if r.get("running") is None:
            return {"state": "unchecked", "fix": None}
        if not r.get("running"):
            fix = r.get("hint") or ("start the Ollama app, or run: ollama serve" if shutil.which("ollama")
                                    else "install it: " + install_cmd("ollama", plat))
            return {"state": "not_running", "fix": fix}
        if not r.get("models"):
            return {"state": "no_models", "fix": "ollama pull qwen2.5-coder   (any model you like)"}
        return {"state": "ready", "fix": None}
    if not r.get("installed"):
        return {"state": "not_installed", "fix": "install it: " + install_cmd(name, plat)}
    if r.get("signed_in") is False:
        return {"state": "not_logged_in", "fix": "log in: " + LOGIN.get(name, f"{name}'s own login")}
    if r.get("signed_in") is None and name in LOGIN and name != "opencode":
        return {"state": "login_unknown", "fix": "if a run asks you to log in: " + LOGIN[name]}
    return {"state": "ready", "fix": None}


STATE_WORDS = {"ready": "ready", "not_logged_in": "installed, NOT logged in", "login_unknown": "installed",
               "not_installed": "not installed", "no_models": "running, no models pulled",
               "not_running": "not reachable", "unchecked": "not checked"}


def detect_add(project, names, ollama_url=None, **probe):
    """Add the suggested provider entries for `names` under config.json providers.
    A provider that already has that name is never overwritten."""
    config, version = read_config(project)
    rows = {r["name"]: r for r in detect(config, ollama_url, **probe)}
    providers = config.setdefault("providers", {})
    added, skipped = [], []
    for name in names:
        row = rows.get(name)
        if row and row.get("already_configured"):
            skipped.append({"name": name, "why": f"already configured as {row.get('configured_as')}"})
        elif not row or not row.get("suggested_conf"):
            skipped.append({"name": name, "why": "nothing to add for it"})
        elif name in providers:
            skipped.append({"name": name, "why": f"a provider called {name} already exists"})
        elif row["kind"] == "cli" and not row["installed"]:
            skipped.append({"name": name, "why": f"{name} isn't installed on this machine"})
        else:
            providers[name] = dict(row["suggested_conf"])
            added.append(name)
    warnings = []
    if added:
        version, warnings = write_config(project, config, version)
    return {"added": added, "skipped": skipped, "version": version, "warnings": warnings,
            "providers": {n: providers[n] for n in added}}
