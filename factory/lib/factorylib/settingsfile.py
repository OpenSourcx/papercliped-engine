"""A project's factory/config.json, for the settings window and `settings`.

    read_config(project)            (config, version); the version changes with every save
    role_slots(config)              every place it names a model, as (label, group, path)
    get_path, set_path, refs_in     one value of it
    provider_list(config), models_used(config, provider)
    SettingsError                   what a person is told when a setting can't be used

settingscheck.write_config saves it.
"""

import hashlib
import json
from pathlib import Path

from factorylib.schema import setting, written

CLAUDE_MODELS = ["claude:haiku", "claude:sonnet", "claude:opus"]
CURRENT = "current"  # follow the model of the CLI session running the factory
CLI_TYPES = {"claude", "codex-cli", "opencode-cli", "aider-cli"}
FIXED_ROLES = ["intake", "spec-writer", "builder", "approver"]
LENSES = ["code", "security", "ux", "ui"]


class SettingsError(Exception):
    pass


def config_path(project):
    return Path(project) / "factory" / "config.json"


def version_of(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def read_config(project):
    text = config_path(project).read_text()
    return json.loads(text), version_of(text)


def refs_in(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return []


def role_slots(config):
    """Every place config.json names a model, as (label, group, path) rows: the
    fixed roles, then reviewers by risk, then reviewers a surface adds."""
    rows = [(r, "Roles", ["roles", r]) for r in FIXED_ROLES]
    rows += [(r, "Roles", ["roles", r]) for r in setting(config, "roles") if r not in FIXED_ROLES]
    for risk, lenses in setting(config, "routing").items():
        for lens in lenses or {}:
            rows.append((f"reviewer-{lens}", f"Reviewers, {risk} risk", ["routing", risk, lens]))
    for surface, lenses in setting(config, "surface_reviewers").items():
        for lens in lenses or {}:
            rows.append((f"reviewer-{lens}", f"Added when a job touches {surface}", ["surface_reviewers", surface, lens]))
    for name, kind in setting(config, "job_types").items():
        for part in ("roles", "reviewers"):
            models = kind.get(part) if isinstance(kind, dict) else None
            rows += [(role if part == "roles" else f"reviewer-{role}", f"Job type {name}", ["job_types", name, part, role])
                     for role in (models if isinstance(models, dict) else {})]
    return rows


def get_path(obj, path):
    for k in path:
        if not isinstance(obj, dict) or k not in obj:
            return None
        obj = obj[k]
    return obj


def set_path(obj, path, value):
    for k in path[:-1]:
        obj = obj.setdefault(k, {})
        if not isinstance(obj, dict):
            raise SettingsError(f"{'.'.join(path)}: {k} isn't a section")
    obj[path[-1]] = value


def provider_list(config):
    """The providers this project's config names, plus Claude, which is built in."""
    out = [("claude", {"type": "claude"})]
    for name, conf in setting(config, "providers").items():
        if isinstance(conf, dict):
            out.append((name, conf))
    return out


def models_used(config, provider):
    seen = []
    for _l, _g, path in role_slots(config):
        for ref in refs_in(get_path(config, path)):
            if ref == CURRENT:
                continue  # not one provider's: it follows the session
            p = ref.split(":", 1)[0] if ":" in ref else "claude"
            if p == provider:
                seen.append(ref if ":" in ref else f"claude:{ref}")
    for section in ("by_risk", "by_size"):
        for overrides in setting(config, f"adaptive.{section}").values():
            for v in (overrides or {}).values():
                seen += [r for r in refs_in(v) if r.startswith(provider + ":")]
    for k, v in (written(config, "adaptive.step_up") or {}).items():
        seen += [r for r in (k, v) if isinstance(r, str) and r.startswith(provider + ":")]
    return list(dict.fromkeys(seen))
