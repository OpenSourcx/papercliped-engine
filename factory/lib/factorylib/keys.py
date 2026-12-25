"""Saving a provider's key in ~/.factory/secrets.json. Keys are written, never read back to a page.

    set_secret(name, value), remove_secret(name)
    key_state(name)         whether it is set and where, with all but the last letters hidden
    machine.secret(name)    the key itself, for the code that uses it
"""

import json
import os
import re

from factorylib.machine import home, saved_keys
from factorylib.settingsfile import SettingsError

SECRETS = home() / "secrets.json"


def save_secrets(data):
    home().mkdir(parents=True, exist_ok=True)
    tmp = SECRETS.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.chmod(tmp, 0o600)
    tmp.replace(SECRETS)


def env_name_ok(name):
    return bool(re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", name or ""))


def set_secret(name, value):
    if not env_name_ok(name):
        raise SettingsError(f"{name!r} isn't a variable name like OPENROUTER_API_KEY")
    value = (value or "").strip()
    if not value or len(value) > 4096 or any(c.isspace() for c in value):
        raise SettingsError("that doesn't look like a key")
    data = saved_keys()
    data[name] = value
    save_secrets(data)


def remove_secret(name):
    data = saved_keys()
    if data.pop(name, None) is not None:
        save_secrets(data)
        return True
    return False


def mask(value):
    return f"…{value[-4:]}" if value and len(value) > 8 else "set"


def key_state(name):
    """Where a key comes from: your environment wins over a saved one."""
    if not name:
        return None
    if os.environ.get(name):
        return {"name": name, "set": True, "from": "environment", "masked": mask(os.environ[name])}
    saved = saved_keys().get(name)
    if saved:
        return {"name": name, "set": True, "from": "saved", "masked": mask(saved)}
    return {"name": name, "set": False, "from": None, "masked": None}
