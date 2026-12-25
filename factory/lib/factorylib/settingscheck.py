"""Whether a project's settings can be used, and saving them.

    validate(config)                        (errors, warnings); errors stop a save
    write_config(project, config, version)  (new version, warnings); refused if someone else saved since
    load_styles()                           factory/styles.json
"""

import json
import re
import time
from pathlib import Path

from factorylib import jobtypes, schema
from factorylib.install import HERE
from factorylib.keys import env_name_ok
from factorylib.machine import home
from factorylib.settingsfile import (
    CLI_TYPES, CURRENT, SettingsError, config_path, get_path, refs_in, role_slots, version_of)

BACKUPS = home() / "backups"  # config.json as it was before each save, outside the repo
KEEP_BACKUPS = 20
KEYISH = re.compile(r"^(sk-[A-Za-z0-9_-]{16,}|sk-or-[A-Za-z0-9_-]{16,}|sk-ant-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,})$")


def find_keys(value, where=""):
    """API keys pasted into the config by mistake."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from find_keys(v, f"{where}.{k}" if where else k)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from find_keys(v, f"{where}[{i}]")
    elif isinstance(value, str) and KEYISH.match(value.strip()):
        yield where


def validate(config):
    """(errors, warnings). Errors stop a save; warnings are shown with it. What each setting may
    be is in schema.py; here are the rules between settings, and those that need something else."""
    if not isinstance(config, dict):
        return ["config.json must be a JSON object"], []
    errors = [] if config.get("base_branch") else ["base_branch is missing: the branch jobs start from, like main"]
    errors += [f"{where} looks like an API key: save keys under Providers, not in config.json" for where in find_keys(config)]
    errors += schema.problems(config)
    warnings = schema.unknown(config)
    if errors:
        return errors, warnings  # the rules below count on every value being what it should be
    errors += jobtypes.problems(config)
    check_models(config, errors, warnings)
    check_output(schema.setting(config, "output"), errors, warnings)
    check_github(schema.setting(config, "github"), schema.setting(config, "github_app"), errors)
    check_honcho(schema.setting(config, "memory"), errors)
    return errors, warnings


def check_models(config, errors, warnings):
    providers = schema.setting(config, "providers")
    for _label, _group, path in role_slots(config):
        where = ".".join(path)
        for ref in refs_in(get_path(config, path)):
            if not ref.strip():
                errors.append(f"{where} has an empty model")
                continue
            if ref == CURRENT:
                continue  # the orchestrating CLI's own model
            provider = ref.split(":", 1)[0] if ":" in ref else "claude"
            if provider != "claude" and provider not in providers:
                warnings.append(f"{where}: no provider called {provider!r} under providers")
            elif ref.split(":", 1)[-1] == CURRENT and provider != "claude" and \
                    (providers.get(provider) or {}).get("type") not in CLI_TYPES:
                errors.append(f"{where}: {ref} can't work: `current` means a CLI's own model, and "
                              f"{provider!r} isn't a CLI agent (Claude Code, Codex, OpenCode or aider)")


def load_styles():
    try:
        data = json.loads((HERE.repo / "factory" / "styles.json").read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if not k.startswith("_") and isinstance(v, dict)}


STYLE_ROLES = ["intake", "spec-writer", "builder", "reviewer", "approver"]


def check_output(out, errors, warnings):
    styles = load_styles()
    for where, name in [("output.style", out["style"])] + [(f"output.by_role.{r}", v) for r, v in out["by_role"].items()]:
        if name and styles and name not in styles:
            errors.append(f"{where}: no style called {name!r} (factory/styles.json has {', '.join(styles)})")
    for r in out["by_role"]:
        if r not in STYLE_ROLES:
            warnings.append(f"output.by_role.{r}: roles are {', '.join(STYLE_ROLES)}")


def check_github(gh, app, errors):
    """Who approves a merge, and what goes out as the App."""
    if gh["approve_with"] == "review" and not gh["approvers"]:
        errors.append("github.approve_with review needs github.approvers: the logins whose review counts")
    who = gh["app"]["commit_identity"]
    if bool(who["name"]) != bool(who["email"]):
        errors.append("github.app.commit_identity needs both name and email, or neither")
    elif gh["app"]["act_as_app"] and not who["name"]:
        errors.append("github.app.act_as_app needs github.app.commit_identity, so agents can tell the App's comments")
    if app["token_env"] and not env_name_ok(app["token_env"]):
        errors.append("github_app.token_env is a variable name like FACTORY_APP_TOKEN")
    if app["enabled"] and not (app["token_env"] or app["token_command"]):
        errors.append("github_app needs token_env or token_command to mint the App's token")


def check_honcho(mem, errors):
    h = mem["honcho"]
    if h["workspace"] and not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", h["workspace"]):
        errors.append("memory.honcho.workspace takes letters, digits, - and _ (up to 100)")
    if mem["provider"] == "honcho" and not h["workspace"]:
        errors.append("memory.honcho.workspace is needed when memory.provider is honcho: one workspace per project")
    if not re.match(r"https://|http://(localhost|127\.0\.0\.1)(:\d+)?(/|$)", h["base_url"]):
        errors.append("memory.honcho.base_url must be an https address")
    if not env_name_ok(h["api_key_env"]):
        errors.append("memory.honcho.api_key_env is the name of a variable, like HONCHO_API_KEY, not a key")
    if any(k not in ("note", "job-note", "lesson", "finding", "gate", "feedback") for k in h["share"]):
        errors.append("memory.honcho.share lists note, job-note, lesson, finding, gate or feedback "
                      "(escalations and decisions never go to Honcho)")


def backup(project, text):
    folder = BACKUPS / re.sub(r"[^A-Za-z0-9._-]+", "_", str(Path(project).resolve()).strip("/"))
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    n = 0
    while (folder / f"config-{stamp}{'-' + str(n) if n else ''}.json").exists():
        n += 1
    (folder / f"config-{stamp}{'-' + str(n) if n else ''}.json").write_text(text)
    for old in sorted(folder.glob("config-*.json"))[:-KEEP_BACKUPS]:
        old.unlink()
    return folder


def write_config(project, config, version):
    """Save config.json if nobody changed it since `version`. Keeps the previous
    file in ~/.factory/backups/ (not in the repo, so it never shows up in git).
    Returns (new version, warnings)."""
    errors, warnings = validate(config)
    if errors:
        raise SettingsError("; ".join(errors))
    path = config_path(project)
    current = path.read_text()
    if version and version_of(current) != version:
        raise SettingsError("config.json changed since you opened it; reload to see the new version")
    text = json.dumps(config, indent=2, ensure_ascii=False) + "\n"
    backup(project, current)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(text)
    tmp.replace(path)
    return version_of(text), warnings
