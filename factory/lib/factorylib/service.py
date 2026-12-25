"""The main board as a service of your own account: it starts when you sign in and comes back if it stops.

    factory/bin/board service [status]
    factory/bin/board service enable [--port N] [--no-runner] [--no-scan] [--no-tailnet]
                                 start it now and whenever you sign in, from this project's Factory
    factory/bin/board service disable    stop it, and don't start it again
    factory/bin/board service restart

    state()                      what `status` and the settings window show
    turn_on(args), turn_off()    now=False changes only what happens at the next sign-in

Installing Factory turns it on, once per computer. After `disable` no later install turns it on again:
that choice is `service` in ~/.factory/board.json. It needs no root: a systemd user unit on Linux and WSL,
a launch agent on macOS. Agents the board started keep working when it stops or restarts, but the board
that gave them access to the shared memory server is gone, so an update never restarts it under them.
"""

import json
import os
import plistlib
import pwd
import shutil
import socket
import subprocess
import sys
import time
from functools import partial
from pathlib import Path

from factorylib import cli
from factorylib.claims import pid_alive
from factorylib.files import read_json, write
from factorylib.install import HERE
from factorylib.machine import home, host_kind
from factorylib.projectlist import Registry
from factorylib.settingsfile import SettingsError

UNIT = "software-factory-board.service"
LABEL = "com.software-factory.board"
PORT = 8700
SWITCHES = {"--no-runner", "--no-scan", "--no-tailnet"}
die = partial(cli.fail, "board")


def tell(*cmd):
    """(did it work, what it said)"""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    return res.returncode == 0, (res.stdout or res.stderr).strip()


# ---- the two kinds of service manager --------------------------------------------


class Systemd:
    """A user unit. KillMode=process: agents the board started outlive it."""

    def file(self):
        return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user" / UNIT

    def missing(self):
        if not shutil.which("systemctl") or not tell("systemctl", "--user", "show-environment")[0]:
            return ("systemd isn't running for your account" + (
                ". In WSL, put `[boot]` and `systemd=true` in /etc/wsl.conf, then run `wsl --shutdown` in Windows"
                if host_kind() == "wsl" else ""))
        return ""

    def text(self, argv, env):
        def quoted(s):
            return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'
        lines = "".join(f"Environment={quoted(f'{k}={v}')}\n" for k, v in env.items())
        command = " ".join(quoted(a).replace("$", "$$") for a in argv)
        return (f"[Unit]\nDescription=Software Factory board\n\n[Service]\n{lines}ExecStart={command}\n"
                "Restart=on-failure\nRestartSec=5\nKillMode=process\n\n[Install]\nWantedBy=default.target\n")

    def on(self, now):
        for cmd in (["daemon-reload"], ["enable", UNIT], *([["restart", UNIT]] if now else [])):
            ok, said = tell("systemctl", "--user", *cmd)
            if not ok:
                raise SettingsError(f"systemctl --user {cmd[0]} failed: {said[-300:]}")

    def off(self, now):
        ok, said = tell("systemctl", "--user", "disable", *(["--now"] if now else []), UNIT)
        if not ok:
            raise SettingsError(f"systemctl --user disable failed: {said[-300:]}")

    def running(self):
        return tell("systemctl", "--user", "is-active", UNIT)[0]

    def enabled(self):
        return tell("systemctl", "--user", "is-enabled", UNIT)[0]


class Launchd:
    """A launch agent. AbandonProcessGroup: agents the board started outlive it."""

    def file(self):
        return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"

    def missing(self):
        return "" if shutil.which("launchctl") else "launchctl isn't here"

    def text(self, argv, env):
        log = str(home() / "board.log")
        return plistlib.dumps({"Label": LABEL, "ProgramArguments": argv, "EnvironmentVariables": env, "RunAtLoad": True,
                               "KeepAlive": {"SuccessfulExit": False}, "AbandonProcessGroup": True,
                               "StandardOutPath": log, "StandardErrorPath": log}).decode()

    def on(self, now):
        me = f"gui/{os.getuid()}"
        tell("launchctl", "enable", f"{me}/{LABEL}")
        if not now:
            return
        tell("launchctl", "bootout", f"{me}/{LABEL}")
        for _ in range(20):  # the old one may take a moment to leave
            ok, said = tell("launchctl", "bootstrap", me, str(self.file()))
            if ok:
                return
            time.sleep(0.25)
        raise SettingsError(f"launchctl bootstrap failed: {said[-300:]}")

    def off(self, now):
        ok, said = tell("launchctl", "disable", f"gui/{os.getuid()}/{LABEL}")
        if not ok:
            raise SettingsError(f"launchctl disable failed: {said[-300:]}")
        if now:
            tell("launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}")

    def running(self):
        ok, said = tell("launchctl", "print", f"gui/{os.getuid()}/{LABEL}")
        return ok and "state = running" in said

    def enabled(self):
        ok, said = tell("launchctl", "print-disabled", f"gui/{os.getuid()}")
        return self.file().is_file() and not any(
            LABEL in line and line.split("=>")[-1].strip() in {"true", "disabled"} for line in said.splitlines())


def manager():
    return Launchd() if host_kind() == "mac" else Systemd()


# ---- what you chose --------------------------------------------------------------


def kept():
    """board.json, whole: it holds the serve mode too."""
    try:
        data = json.loads((home() / "board.json").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def chosen():
    """{"on", "project", "args"}, or {} while nobody chose."""
    found = kept().get("service")
    return found if isinstance(found, dict) else {}


def choose(**new):
    write(home() / "board.json", json.dumps({**kept(), "service": {**chosen(), **new}}, indent=2) + "\n")


def port_of(args):
    return int(args[args.index("--port") + 1]) if "--port" in args else PORT


def answering(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def state():
    m, mine = manager(), chosen()
    there = m.file().is_file()  # nothing is asked of the system when no service was ever made
    why = m.missing()
    return {"on": there and not why and m.enabled(), "running": there and not why and m.running(),
            "project": mine.get("project"), "args": mine.get("args") or [], "unavailable": why}


def turn_on(args=None, now=True):
    """Start it now and at every sign-in; with now=False, only at the next one. Whether it started now."""
    m = manager()
    if why := m.missing():
        raise SettingsError(f"the board can't be a service here: {why}")
    mine = chosen()
    args = list(mine.get("args") or []) if args is None else args
    project = HERE.repo if now or not mine.get("project") else Path(mine["project"])
    if not (project / "factory" / "bin" / "board").is_file():
        project = HERE.repo  # the one it ran from is gone
    # Another board has the port: leave it, and take over at the next sign-in.
    now = now and (m.file().is_file() and m.running() or not answering(port_of(args)))
    env = {"PATH": os.environ.get("PATH", os.defpath)}  # so it finds git, gh, claude and codex as you do
    if os.environ.get("FACTORY_HOME"):
        env["FACTORY_HOME"] = str(home())
    if any("\n" in s for s in (*env.values(), *args, str(project), sys.executable)):
        raise SettingsError("a path here has a line break in it, which a service can't use")
    write(m.file(), m.text([sys.executable, str(project / "factory" / "bin" / "board"), *args], env))
    m.on(now)
    choose(on=True, project=str(project), args=args)
    return now


def turn_off(now=True):
    m = manager()
    if m.file().is_file() and not m.missing():
        m.off(now)
    choose(on=False)


# ---- installing and updating -----------------------------------------------------


def yours():
    """Whether this is a person's own account, not a test, a rehearsal, CI or a container's root."""
    account = pwd.getpwuid(os.getuid()).pw_dir
    return os.getuid() != 0 and not os.environ.get("FACTORY_HOME") and not os.environ.get("CI") \
        and Path.home().resolve() == Path(account).resolve()


def after_install():
    """Turn it on for someone who hasn't chosen yet. Never a reason for an install to fail."""
    if not yours() or chosen():
        return
    try:
        started = turn_on([])
    except (SettingsError, OSError) as e:
        print(f"The board doesn't start by itself: {e}. Start it with: factory/bin/board")
        return
    print((f"The board is running at http://localhost:{PORT}/ and starts when you sign in." if started else
           "The board starts by itself from the next time you sign in. One is already running now.")
          + " Turn that off with: factory/bin/board service disable")


def working():
    """Jobs with a worker on this computer, in any project on the board: [(project, job)]."""
    out = []
    for project in Registry().read():
        for f in sorted(Path(project["path"]).glob("factory/jobs/*/runner/*.json")):
            if f.name in {"claim.json", "launch.json"}:
                who = read_json(f) or {}
                if who.get("host") == socket.gethostname() and pid_alive(who.get("pid"), b"runner"):
                    out.append((Path(project["path"]).name, f.parent.parent.name))
    return list(dict.fromkeys(out))


def after_update():
    """The service runs this project's files, which just changed: start it again on the new ones,
    unless a job is being worked on, in this project or another."""
    m, mine = manager(), chosen()
    if mine.get("on") and mine.get("project") == str(HERE.repo) and m.file().is_file() and not m.missing() and m.running():
        if busy := working():
            print("the board still runs the old version, because these jobs are being worked on: "
                  + ", ".join(f"{project} {job}" for project, job in busy)
                  + ". When they are done, run: factory/bin/board service restart")
            return
        try:
            m.on(True)
            print("restarted the board, which runs from this project")
        except (SettingsError, OSError) as e:
            print(f"couldn't restart the board: {e}")


# ---- the command -----------------------------------------------------------------


def options(rest):
    out = []
    while rest:
        a = rest.pop(0)
        if a in SWITCHES:
            out.append(a)
        elif a == "--port" and rest and rest[0].isdigit() and 0 < int(rest[0]) < 65536:
            out += [a, rest.pop(0)]
        else:
            die(f"bad option {a}: it takes --port N, --no-runner, --no-scan and --no-tailnet")
    return out


def status():
    s = state()
    if s["unavailable"]:
        return print(f"service: not possible here: {s['unavailable']}")
    print(f"service: {'on, it starts when you sign in' if s['on'] else 'off'}")
    print(f"running: {'yes' if s['running'] else 'no'}")
    if s["on"]:
        print(f"from:    {s['project']}" + (f"   ({' '.join(s['args'])})" if s["args"] else ""))
        if shutil.which("loginctl") and tell("loginctl", "show-user", str(os.getuid()), "-p", "Linger")[1] == "Linger=no":
            print("To start it with the computer, before you sign in: loginctl enable-linger")


def main(argv):
    cmd, rest = (argv[0], argv[1:]) if argv else ("status", [])
    if cmd != "enable" and rest or cmd not in {"status", "enable", "disable", "restart", "after-install", "after-update"}:
        die("usage: factory/bin/board service [status | enable [options] | disable | restart]")
    try:
        if cmd == "status":
            status()
        elif cmd == "enable":
            args = options(rest)
            started = turn_on(args)
            print(f"on: http://localhost:{port_of(args)}/ now, and whenever you sign in" if started else
                  f"on from the next time you sign in: another board has port {port_of(args)} now. "
                  "To switch at once, stop that one and run this again")
        elif cmd == "disable":
            turn_off()
            print("off: the board is stopped and doesn't start by itself. Start it by hand with: factory/bin/board")
        elif cmd == "restart":
            if not state()["on"]:
                die("the service is off; turn it on with: factory/bin/board service enable")
            manager().on(True)
            print("restarted")
        elif cmd == "after-install":
            after_install()
        else:
            after_update()
    except (SettingsError, OSError) as e:
        die(str(e))
