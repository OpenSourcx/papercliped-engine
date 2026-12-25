"""What belongs to you on this machine, outside every project: ~/.factory, or $FACTORY_HOME.

    home()          the folder
    saved_keys()    provider keys saved from the board's Providers tab or `settings key set`
    secret(name)    one key: your environment wins over a saved one. Never printed, never served
    host_kind()     windows, mac, wsl or linux; HOST_LABEL has the words for a person
"""

import os
import sys
from pathlib import Path

from factorylib.files import read_json


def home():
    return Path(os.environ.get("FACTORY_HOME", Path.home() / ".factory")).expanduser()


def saved_keys():
    data = read_json(home() / "secrets.json")
    return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}


def secret(name):
    return (os.environ.get(name) or saved_keys().get(name) or None) if name else None


def host_kind(plat=None, env=None, proc_version=None):
    """windows, mac, wsl or linux: where Factory runs. A program it uses
    has to work from here: one installed in Windows doesn't count for a board in WSL."""
    plat = plat or sys.platform
    env = os.environ if env is None else env
    if plat.startswith("win"):
        return "windows"
    if plat == "darwin":
        return "mac"
    if proc_version is None:
        try:
            proc_version = Path("/proc/version").read_text(errors="replace")
        except OSError:
            proc_version = ""
    if plat == "linux" and (env.get("WSL_DISTRO_NAME") or env.get("WSL_INTEROP")
                            or "microsoft" in proc_version.lower()):
        return "wsl"
    return "linux"


HOST_LABEL = {"windows": "native Windows", "mac": "macOS", "wsl": "WSL", "linux": "Linux"}
