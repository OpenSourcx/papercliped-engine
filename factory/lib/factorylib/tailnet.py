"""Phone access: the main factory board on your private Tailscale network.

Opt-in. Nothing changes until you run `on`, or click Enable sharing in the
desktop board's Settings, Machine (which also checks the HTTPS link answers
before it says Sharing on). Then Tailscale Serve gives the
board an HTTPS address that only devices on your tailnet can open, and the
board lets in only the Tailscale users you allow (you, to start with), while
this machine is in Connected serve (Settings, Machine). It is never public: this plugin never uses Tailscale Funnel, and `status` warns if
Funnel is on for its port.

Usage:
  factory/plugins/tailnet on [--https-port N] [--port N] [--print]
                        turn it on: allow you, and run `tailscale serve` for the board
  factory/plugins/tailnet off [--print]
                        turn it off and stop the Tailscale Serve address
  factory/plugins/tailnet status
                        is it on, the phone address, who's allowed, any problems
  factory/plugins/tailnet allow LOGIN
                        let another Tailscale user see the board (their login,
                        like someone@example.com); `allow '*'` lets in everyone
                        on your tailnet
  factory/plugins/tailnet deny LOGIN
                        take a user off the list
  factory/plugins/tailnet link LOGIN GITHUB-NAME
                        say which GitHub account is theirs. A project whose config.json
                        accept.roles is set checks that account when they press Accept.
                        Someone who signs in to Tailscale with GitHub needs no link
  factory/plugins/tailnet unlink LOGIN
                        forget it
  factory/plugins/tailnet sign-in required|optional
                        required: a phone shows nothing until its person signs in with GitHub
                        there, once per device. optional (the default): it only offers to
  factory/plugins/tailnet devices
                        which phones and other devices are signed in, and as whom
  factory/plugins/tailnet sign-out LOGIN
                        sign out every device of this Tailscale user, if one is lost
  factory/plugins/tailnet actions on|off
                        let the people you allowed by name answer jobs that wait on
                        you (accept, reject, reply) from the phone (on, the default),
                        or keep the phone read only (off)

Options:
  --https-port N   the port on your tailnet address (default 8443)
  --port N         the local port the board listens on for Tailscale (default 8701;
                   the desktop board stays on 8700)
  --print          show the tailscale command instead of running it

How it works: the main board (`factory/bin/board`) keeps serving your desktop on
http://localhost:8700. With this plugin on, it also listens on 127.0.0.1:8701.
`tailscale serve` passes tailnet traffic to that port and adds the visitor's
Tailscale login to every request. Requests without an allowed login get a 403:
that covers tagged devices, Funnel traffic and anything else that isn't a
person on your tailnet. From the phone you can answer a job that waits on you
(accept and merge, reject, or send the agent a note), if your login is on the
allow list by name (`allow '*'` lets people look, never act). Settings, keys
and sign-ins open only on the desktop board.

Settings live in ~/.factory/tailnet.json (FACTORY_HOME moves it).
"""

import json
import time

from factorylib import githubsignin
from factorylib.servemode import machine
from factorylib.tailnetconf import CONFIG, GITHUB_NAME, github_login, load, save
from factorylib.tailnetlink import remove_route
from factorylib.tailscale import ask_tailscale, die, funnel_on, me, port_open, tailscale_bin


def serve_cmd(cfg, off=False):
    cmd = ["serve", "--bg", f"--https={cfg['https_port']}", f"http://127.0.0.1:{cfg['port']}"]
    return ["serve", f"--https={cfg['https_port']}", "off"] if off else cmd


def cmd_on(opts):
    cfg = load()
    if "--https-port" in opts:
        cfg["https_port"] = int(opts["--https-port"])
    if "--port" in opts:
        cfg["port"] = int(opts["--port"])
    if cfg["port"] == 8700:
        die("--port 8700 is the desktop board's; pick another")
    login, dns = me()
    if login and not cfg["allow"]:
        cfg["allow"] = [login]
    if not cfg["allow"]:
        die("couldn't tell your Tailscale login; add it with: factory/plugins/tailnet allow you@example.com")
    if funnel_on(cfg["https_port"]):
        die(f"Tailscale Funnel (public) is on for port {cfg['https_port']}. The board must stay private:\n"
            f"  tailscale funnel --https={cfg['https_port']} off\nthen run this again, or pick --https-port.")
    cfg["enabled"] = True
    save(cfg)
    cmd = serve_cmd(cfg)
    if "--print" in opts:
        print("Run this to give the board its tailnet address:\n  tailscale " + " ".join(cmd))
    else:
        res = ask_tailscale(*cmd)
        out = (res.stdout + res.stderr).strip()
        if out:
            print(out)
    print(f"\nOn. Allowed: {', '.join(cfg['allow'])}")
    if machine()["serve"] == "self":
        print("This machine is in self-serve mode, so the board still turns phones away. "
              "Switch it: factory/bin/settings serve connected (or Settings, Machine).")
    if dns:
        print(f"Phone address: https://{dns}:{cfg['https_port']}/")
    print("Restart the main board (factory/bin/board) so it starts listening for Tailscale.")
    if not port_open(cfg["port"]):
        print(f"(Nothing is on 127.0.0.1:{cfg['port']} yet: the board starts it.)")


def cmd_off(opts):
    cfg = load()
    cfg["enabled"] = False
    save(cfg)
    cmd = serve_cmd(cfg, off=True)
    if "--print" in opts:
        print("Run this to remove the board's tailnet address:\n  tailscale " + " ".join(cmd))
    elif tailscale_bin():
        ok, why = remove_route(cfg)  # only Factory's own route; other Serve routes stay
        print(why if ok else f"tailnet: {why}")
    print("Off. The board turns phone visits away now, and stops listening for them when you restart it.")


def cmd_status():
    cfg = load()
    print(f"plugin:   {'on' if cfg['enabled'] else 'off'}   ({CONFIG})")
    print(f"allowed:  {', '.join(cfg['allow']) or 'nobody yet'}")
    known = [f"{a} is @{github_login(cfg, a)}" for a in cfg["allow"] if github_login(cfg, a)]
    print(f"github:   {', '.join(known) or 'no account known (factory/plugins/tailnet link)'}")
    print(f"sign-in:  {cfg['sign_in']}, {len(githubsignin.devices())} device(s) signed in with GitHub")
    print(f"answers:  {'off, the phone is read only' if cfg['actions'] == 'off' else 'on for the people allowed by name'}")
    print(f"board:    127.0.0.1:{cfg['port']} {'listening' if port_open(cfg['port']) else 'not listening (start factory/bin/board)'}")
    mode = machine()["serve"]
    print(f"serve:    {mode}" + ("   (self serve: phones are turned away; "
                                 "factory/bin/settings serve connected to let them in)" if mode == "self" else ""))
    if not tailscale_bin():
        print("tailscale: not installed here")
        return
    res = ask_tailscale("status", "--json", check=False)
    try:
        st = json.loads(res.stdout or "{}")
    except ValueError:
        st = {}
    dns = ((st.get("Self") or {}).get("DNSName") or "").rstrip(".")
    print(f"tailscale: {st.get('BackendState') or 'unknown'}" + (f", {dns}" if dns else ""))
    if dns and cfg["enabled"]:
        print(f"address:  https://{dns}:{cfg['https_port']}/")
    if funnel_on(cfg["https_port"]):
        print(f"WARNING:  Tailscale Funnel is on for port {cfg['https_port']}, which makes it public. "
              f"Turn it off: tailscale funnel --https={cfg['https_port']} off")


def cmd_allow(login, add=True):
    cfg = load()
    low = login.lower()
    if add:
        if low not in {a.lower() for a in cfg["allow"]}:
            cfg["allow"].append(login)
    else:
        cfg["allow"] = [a for a in cfg["allow"] if a.lower() != low]
        cfg["github"].pop(low, None)
        githubsignin.forget(low)
    save(cfg)
    print(f"allowed: {', '.join(cfg['allow']) or 'nobody'}")
    if add and login == "*":
        print("Everyone signed in to your tailnet can now see the board (tagged devices still can't).")


def cmd_link(login, name):
    cfg = load()
    low = login.strip().lower()
    if name is None:
        cfg["github"].pop(low, None)
    else:
        name = name.removeprefix("@")
        if low not in {a.lower() for a in cfg["allow"] if a != "*"}:
            die(f"{login} isn't allowed by name; first: factory/plugins/tailnet allow {login}")
        if not GITHUB_NAME.fullmatch(name):
            die(f"{name!r} isn't a GitHub account's name")
        cfg["github"][low] = name
    save(cfg)
    known = github_login(cfg, login)
    print(f"{login} is @{known} on GitHub" if known else f"{login} has no GitHub account here")


def cmd_sign_in(mode):
    save({**load(), "sign_in": mode})
    print("phone: asks everyone to sign in with GitHub, once per device" if mode == "required"
          else "phone: offers to sign in with GitHub, and works without")


def cmd_devices():
    for d in githubsignin.devices():
        print(f"@{d['login']}  as {d['person']}  since {time.strftime('%Y-%m-%d', time.localtime(d['at']))}  {d.get('device', '')}")
    if not githubsignin.devices():
        print("no device is signed in")


def main(argv):
    if not argv or argv[0] in {"-h", "--help", "help"}:
        print(__doc__.strip())
        return
    cmd, rest = argv[0], argv[1:]
    opts = {}
    while rest and cmd in {"on", "off"}:
        a = rest.pop(0)
        if a == "--print":
            opts[a] = True
        elif a in {"--https-port", "--port"} and rest:
            opts[a] = rest.pop(0)
        else:
            die(f"bad argument {a}")
    if cmd == "on":
        return cmd_on(opts)
    if cmd == "off":
        return cmd_off(opts)
    if cmd == "status":
        return cmd_status()
    if cmd == "actions":
        if rest not in (["on"], ["off"]):
            die("usage: factory/plugins/tailnet actions on|off")
        cfg = load()
        cfg["actions"] = "allowed" if rest[0] == "on" else "off"
        save(cfg)
        print("phone: people you allowed by name can answer jobs" if rest[0] == "on" else "phone: read only")
        return
    if cmd == "sign-in":
        if rest not in (["required"], ["optional"]):
            die("usage: factory/plugins/tailnet sign-in required|optional")
        return cmd_sign_in(rest[0])
    if cmd == "devices":
        return cmd_devices()
    if cmd == "sign-out":
        if len(rest) != 1:
            die("usage: factory/plugins/tailnet sign-out LOGIN")
        return print(f"signed out {githubsignin.forget(rest[0])} device(s) of {rest[0]}")
    if cmd in {"allow", "deny"}:
        if len(rest) != 1:
            die(f"usage: factory/plugins/tailnet {cmd} LOGIN")
        return cmd_allow(rest[0], add=cmd == "allow")
    if cmd in {"link", "unlink"}:
        if len(rest) != (2 if cmd == "link" else 1):
            die(f"usage: factory/plugins/tailnet {cmd} LOGIN" + (" GITHUB-NAME" if cmd == "link" else ""))
        return cmd_link(rest[0], rest[1] if cmd == "link" else None)
    die(f"unknown command {cmd!r}\n\n{__doc__.strip()}")
