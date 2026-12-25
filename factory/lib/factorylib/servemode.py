"""Who this machine's board serves: itself, or your other devices too.

    machine()           {"serve": "self" or "connected", "tailnet": whether sharing is on}
    set_machine(serve)
"""

import json

from factorylib.machine import home
from factorylib.settingsfile import SettingsError

MACHINE = home() / "board.json"
SERVE_MODES = ["self", "connected"]


def tailnet_enabled():
    try:
        return bool(json.loads((home() / "tailnet.json").read_text()).get("enabled"))
    except (OSError, ValueError):
        return False


def machine():
    """self: this device serves its own board, on localhost only. connected:
    this device is the main host; other devices and phones reach it over your
    tailnet (the tailnet plugin). Unset: connected when the plugin is on."""
    try:
        data = json.loads(MACHINE.read_text())
    except (OSError, ValueError):
        data = {}
    serve = data.get("serve")
    if serve not in SERVE_MODES:
        serve = "connected" if tailnet_enabled() else "self"
    return {"serve": serve, "tailnet": tailnet_enabled()}


def set_machine(serve):
    if serve not in SERVE_MODES:
        raise SettingsError("serve is self or connected")
    home().mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(MACHINE.read_text())
    except (OSError, ValueError):
        data = {}
    data["serve"] = serve
    tmp = MACHINE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(MACHINE)
    return machine()
