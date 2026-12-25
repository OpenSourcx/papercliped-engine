"""Whether each provider in a project's settings is ready, and which models it offers.

    provider_status(name, conf, config, live), current_models()
"""

import json
import os
import re
import shutil
import urllib.request
from pathlib import Path

from factorylib.keys import key_state
from factorylib.machine import saved_keys
from factorylib.ollama import get_json, is_ollama_url, ollama_root
from factorylib.openrouter import is_openrouter, openrouter_models
from factorylib.settingsfile import CLAUDE_MODELS, models_used
from factorylib.shell import run_quiet
from factorylib.signin import CLI_LOGINS


def current_models():
    """Read only: the model each CLI is set to right now, where its own settings say.
    None means the CLI's built-in default. Never changes anything."""
    out = {"claude": os.environ.get("ANTHROPIC_MODEL") or None, "codex": None}
    if not out["claude"]:
        cdir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        try:
            m = json.loads((cdir / "settings.json").read_text()).get("model")
            out["claude"] = m if isinstance(m, str) and m else None
        except (OSError, ValueError, AttributeError):
            pass
    cfg = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    try:
        top = cfg.read_text().split("\n[", 1)[0]  # top-level keys come before the first [table]
        m = re.search(r'(?m)^\s*model\s*=\s*"([^"\n]+)"', top)
        out["codex"] = m.group(1) if m else None
    except OSError:
        pass
    return out


def provider_status(name, conf, config, live=True):
    """What the settings window shows for one provider: how you connect it,
    whether it's ready, and models you can pick for a role."""
    kind = conf.get("type", "")
    info = {"name": name, "type": kind, "ready": False, "detail": "", "connect": "none",
            "key": None, "models": models_used(config, name), "binary": None}
    if kind == "claude":
        info.update(connect="cli-login", binary="claude",
                    models=list(dict.fromkeys(["claude:current"] + CLAUDE_MODELS + info["models"])))
        if not shutil.which("claude"):
            info["detail"] = "Claude Code isn't installed on this machine"
            return info
        rc, out = run_quiet(CLI_LOGINS["claude"]["status"]) if live else (None, "")
        try:
            state = json.loads(out)
            info["ready"] = bool(state.get("loggedIn"))
            info["detail"] = (f"signed in ({state.get('authMethod')})" if info["ready"] else "not signed in")
        except ValueError:
            info["detail"] = "installed; sign-in state unknown" if live else "installed"
        return info
    if kind == "codex-cli":
        binary = conf.get("bin") or "codex"
        info.update(connect="cli-login", binary=binary, models=list(dict.fromkeys([f"{name}:current"] + info["models"])))
        if not shutil.which(binary):
            info["detail"] = f"`{binary}` isn't installed on this machine"
            return info
        rc, out = run_quiet([binary, "login", "status"]) if live else (None, "")
        first = (out.splitlines() or [""])[-1]
        info["ready"] = rc == 0 and "not logged in" not in out.lower()
        info["detail"] = first or ("installed" if not live else "sign-in state unknown")
        return info
    if kind in {"opencode-cli", "aider-cli"}:
        binary = conf.get("bin") or {"opencode-cli": "opencode", "aider-cli": "aider"}[kind]
        info.update(connect="own-config", binary=binary, models=list(dict.fromkeys([f"{name}:current"] + info["models"])))
        found = shutil.which(binary) or conf.get("command")
        info["ready"] = bool(found)
        info["detail"] = ("installed; it uses its own sign-in and keys" if found
                          else f"`{binary}` isn't installed on this machine")
        if kind == "opencode-cli":
            info["hint"] = "opencode auth login"
        return info
    if kind == "openai-chat":
        base = conf.get("base_url", "")
        key_env = conf.get("api_key_env")
        is_local = bool(re.match(r"https?://(localhost|127\.0\.0\.1|\[::1\]|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)", base))
        is_or = is_openrouter(name, conf)
        info["key"] = key_state(key_env)
        info["connect"] = ("oauth-openrouter" if is_or
                           else "key" if key_env else "local" if is_local else "none")
        if key_env and not info["key"]["set"]:
            info["detail"] = f"needs a key ({key_env})"
            if is_or and live:
                info["models"] = list(dict.fromkeys(info["models"] + [f"{name}:{m}" for m in openrouter_models(base, key_env)]))
            return info
        if not live:
            info["detail"] = base
            return info
        if is_ollama_url(base):  # Ollama: its own API lists what's pulled
            try:
                tags = get_json(ollama_root(base) + "/api/tags")
                pulled = [m.get("name") for m in tags.get("models", []) if m.get("name")]
                info["models"] = list(dict.fromkeys(info["models"] + [f"{name}:{m}" for m in pulled]))
                info["ready"] = True
                info["detail"] = (f"running, {len(pulled)} model(s) pulled" if pulled
                                  else "running, no models pulled yet (ollama pull qwen2.5-coder)")
            except Exception:  # noqa: BLE001
                info["detail"] = "not running (start the Ollama app or `ollama serve`)"
            return info
        if is_or:
            info["models"] = list(dict.fromkeys(info["models"] + [f"{name}:{m}" for m in openrouter_models(base, key_env)]))
            info["ready"] = True
            info["detail"] = f"key {info['key']['masked']} ({info['key']['from']})"
            return info
        try:
            key = os.environ.get(key_env) or saved_keys().get(key_env) if key_env else None
            data = get_json(base.rstrip("/") + "/models",
                            {"Authorization": f"Bearer {key}"} if key else {})
            n = len(data.get("data", []))
            info["ready"] = True
            info["detail"] = f"answers, {n} model(s)"
        except urllib.error.HTTPError as e:
            info["detail"] = f"HTTP {e.code} from {base}"
        except Exception:  # noqa: BLE001
            info["detail"] = f"can't reach {base}"
        return info
    info["detail"] = f"type {kind!r}"
    return info
