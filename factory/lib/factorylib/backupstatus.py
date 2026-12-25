"""Whether job backups are on for a project, where they go, and whether that is connected.

    backups_status(project, config), rclone_remotes()
"""

import shutil

from factorylib import composio
from factorylib.schema import setting
from factorylib.shell import run_quiet


def rclone_remotes():
    if not shutil.which("rclone"):
        return None
    rc, out = run_quiet(["rclone", "listremotes"])
    return [r.rstrip(":") for r in out.split()] if rc == 0 else []


def backups_status(project, config, live=True):
    b = setting(config, "backups")
    to = b["to"]
    info = {"enabled": bool(b["enabled"]), "to": to}
    if to == "composio":
        info["composio"] = composio.status(config, live=live)
        info["connected"] = info["composio"]["connected"] if live else None
    elif to in {"rclone", "drive"}:
        remote = b["rclone"]["remote"]
        remotes = rclone_remotes()
        info.update(remote=remote, rclone=remotes is not None,
                    connected=bool(remotes) and remote in remotes,
                    folder=b["rclone"]["folder"])
    else:
        info.update(branch=b["repo"]["branch"], push=b["repo"]["push"])
    return info
