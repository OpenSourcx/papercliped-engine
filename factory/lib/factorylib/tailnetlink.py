"""The board's own address on your tailnet.

    detect()                    what is there now; it only reads
    enable(...), disable(...)   add or take away Factory's own Serve route, and nothing else
    probe(...)                  whether the address answers with this board
"""

import json
import os
import shutil
import socket
import ssl
import subprocess
import time

from factorylib.machine import HOST_LABEL, host_kind
from factorylib.servemode import machine
from factorylib.tailnetconf import load, save
from factorylib.tailscale import run_ts, tailscale_bin

PROBE_PREFIX = "/.well-known/factory-probe/"


def target(cfg):
    return f"http://127.0.0.1:{cfg['port']}"


def serve_config():
    rc, out, err = run_ts(["serve", "status", "--json"])
    if rc != 0:
        return None, (err or out).strip() or "no answer"
    try:
        return json.loads(out or "{}") or {}, ""
    except ValueError:
        return None, "unreadable answer from `tailscale serve status --json`"


def port_handlers(sc, port):
    """The mounts on HTTPS port `port` ({"/": {"Proxy": ...}, ...}), from any host name."""
    found = {}
    for hostport, web in ((sc or {}).get("Web") or {}).items():
        if str(hostport).rsplit(":", 1)[-1] == str(port):
            found.update((web or {}).get("Handlers") or {})
    return found


def funnel_in(sc, port):
    return any(str(k).rsplit(":", 1)[-1] == str(port) and v for k, v in ((sc or {}).get("AllowFunnel") or {}).items())


def next_install(host):
    return {
        "windows": "Install Tailscale for Windows from tailscale.com/download and sign in, then refresh.",
        "mac": "Install the Tailscale app from tailscale.com/download and sign in, then refresh.",
        "wsl": ("Install Tailscale inside this WSL distro (curl -fsSL https://tailscale.com/install.sh | sh, "
                "then sudo tailscale up), or install the Windows app so WSL can find tailscale.exe. "
                "Enable checks that it really reaches this board."),
        "linux": "Install Tailscale (curl -fsSL https://tailscale.com/install.sh | sh), then sudo tailscale up.",
    }[host]


def next_start(host, via_windows):
    if host in {"windows", "mac"} or via_windows:
        return "Open the Tailscale app" + (" on Windows" if via_windows else "") + " so it's running, then refresh."
    return ("Start the Tailscale service (sudo systemctl start tailscaled), then refresh. "
            "For a custom socket, start Factory with FACTORY_TAILSCALE_SOCKET set.")


def next_sign_in(host, via_windows, state):
    if state == "NeedsMachineAuth":
        return "An admin of your tailnet has to approve this device in the Tailscale admin console."
    if state == "Starting":
        return "Tailscale is starting. Refresh in a moment."
    if host in {"windows", "mac"} or via_windows:
        return "Sign in from the Tailscale app" + (" on Windows" if via_windows else "") + ", then refresh."
    return "Sign in with sudo tailscale up, then refresh."


def detect(listening=False, probe_fn=None):
    """Where Tailscale and Factory's sharing stand on the machine hosting this board.
    Read only. probe_fn(dns, ips, https_port) -> (ok, why) checks the link when
    Factory's route is set and the board is listening."""
    cfg = load()
    host = host_kind()
    exe = tailscale_bin()
    via_windows = bool(exe) and host == "wsl" and exe.lower().endswith(".exe")
    info = {"host": host, "host_label": HOST_LABEL[host], "binary": exe, "via_windows": via_windows,
            "enabled": cfg["enabled"], "port": cfg["port"], "https_port": cfg["https_port"],
            "allow": cfg["allow"], "sign_in": cfg["sign_in"], "serve_mode": machine()["serve"], "listening": bool(listening),
            "state": "", "label": "", "detail": "", "next": "", "url": None, "login": None,
            "dns": None, "ips": [], "route": None, "other_mounts": [], "can_enable": False,
            "can_disable": False}

    def done(state, label, detail="", nxt=""):
        info.update(state=state, label=label, detail=detail, next=nxt)
        return info

    if not exe:
        return done("not_installed", "Tailscale isn't installed",
                    f"No tailscale command on this {HOST_LABEL[host]} machine.", next_install(host))
    where = "the Windows Tailscale app, found from WSL" if via_windows else f"Tailscale on {HOST_LABEL[host]}"
    rc, out, err = run_ts(["status", "--json"])
    try:
        st = json.loads(out) if out.strip() else None
    except ValueError:
        st = None
    if not isinstance(st, dict):
        why = (err or out).strip().splitlines()
        return done("not_running", "Tailscale is installed but not running",
                    f"{where}: {why[-1][:200] if why else 'no answer'}", next_start(host, via_windows))
    backend = st.get("BackendState") or "unknown"
    if backend != "Running":
        label = {"NeedsLogin": "Tailscale is signed out", "Stopped": "Tailscale is off on this device",
                 "NeedsMachineAuth": "Tailscale waits for an admin to approve this device",
                 "Starting": "Tailscale is starting"}.get(backend, f"Tailscale isn't connected ({backend})")
        return done("signed_out", label, where, next_sign_in(host, via_windows, backend))
    me_ = st.get("Self") or {}
    info["dns"] = (me_.get("DNSName") or "").rstrip(".") or None
    info["ips"] = [ip for ip in me_.get("TailscaleIPs") or [] if ":" not in ip] + \
                  [ip for ip in me_.get("TailscaleIPs") or [] if ":" in ip]
    info["login"] = ((st.get("User") or {}).get(str(me_.get("UserID"))) or {}).get("LoginName")
    if info["dns"]:
        info["url"] = f"https://{info['dns']}:{cfg['https_port']}/"
    sc, why = serve_config()
    if sc is None:
        return done("failed", "Couldn't read Tailscale Serve's settings", f"{where}: {why[:300]}",
                    "Check that Tailscale is up to date, then refresh.")
    mounts = port_handlers(sc, cfg["https_port"])
    root = (mounts.get("/") or {})
    info["route"] = root.get("Proxy") or root.get("Path") or root.get("Text") or None
    info["other_mounts"] = sorted(m for m in mounts if m != "/")
    ours = info["route"] == target(cfg)
    if funnel_in(sc, cfg["https_port"]):
        info["can_disable"] = ours
        return done("funnel", f"Tailscale Funnel (public) is on for port {cfg['https_port']}",
                    "Factory never shares the board publicly, so it won't use this port while Funnel is on.",
                    f"Turn Funnel off for that port (tailscale funnel --https={cfg['https_port']} off), "
                    "or pick another port below.")
    if info["route"] and not ours:
        return done("conflict", f"Port {cfg['https_port']} already serves something else",
                    f"Tailscale Serve sends that port to {info['route']}. Factory won't replace it.",
                    "Pick another port below, then Enable.")
    if not info["dns"]:
        return done("failed", "Tailscale didn't report this device's tailnet name", where,
                    "Turn on MagicDNS for your tailnet in the Tailscale admin console, then refresh.")
    mode_next = ("Switch this machine to Connected serve above first: in Self serve the board turns every "
                 "phone away." if info["serve_mode"] == "self" else "")
    if not ours:
        info["can_enable"] = info["serve_mode"] != "self"
        return done("off", "Connected to Tailscale, Factory sharing off",
                    f"{where}, signed in as {info['login'] or 'unknown'}.",
                    mode_next or "Enable to share this board privately on your tailnet.")
    info["can_disable"] = True
    if not (cfg["enabled"] and listening):
        info["can_enable"] = info["serve_mode"] != "self"
        why = "this board isn't listening for it" if cfg["enabled"] else "sharing is set off"
        return done("route_only", "Factory's route is in Tailscale, but sharing isn't running",
                    f"Tailscale has the route to {target(cfg)}, but {why}.",
                    mode_next or "Enable to start it and check the link, or Disable to remove the route.")
    ok, why = (probe_fn or probe)(info["dns"], info["ips"], cfg["https_port"])
    if ok:
        return done("reachable", "Sharing on", f"{info['url']} answers through Tailscale Serve.",
                    "" if info["serve_mode"] != "self" else mode_next)
    info["can_enable"] = info["serve_mode"] != "self"
    return done("unreachable", "The route is set, but the link doesn't answer", why,
                "Enable again to recheck, or Disable to remove Factory's route.")


def probe_url_override():
    """Tests only: check the link at this plain http address instead of the tailnet name."""
    return os.environ.get("FACTORY_TAILNET_PROBE_URL") or ""


def probe(dns, ips, https_port, nonce=None, timeout=4.0):
    """(ok, why): GET Factory's link the way a phone does, over HTTPS with the
    tailnet name, and check that this board answered. With a nonce, the board
    must answer that exact nonce (enable); without, any board probe page counts
    (status)."""
    path = PROBE_PREFIX + (nonce or "ping")
    want = f"factory-probe {nonce}" if nonce else "factory-probe "
    override = probe_url_override()
    if override:
        import urllib.request
        import urllib.error
        try:
            with urllib.request.urlopen(override.rstrip("/") + path, timeout=timeout) as r:
                body = r.read(512).decode(errors="replace")
                return (want in body, "" if want in body else "something else answered on that link")
        except urllib.error.HTTPError as e:
            return False, f"the link answered HTTP {e.code}"
        except OSError as e:
            return False, f"the link didn't answer ({getattr(e, 'reason', e)})"
    # A userspace daemon has no kernel route to its tailnet IP. If the local
    # owner configured its loopback SOCKS proxy, ask that daemon to do the
    # connection. curl still verifies the real Serve hostname/certificate.
    if proxy := os.environ.get("FACTORY_TAILSCALE_SOCKS5"):
        host, _, port = proxy.rpartition(":")
        if host != "127.0.0.1" or not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
            return False, "FACTORY_TAILSCALE_SOCKS5 must be 127.0.0.1:<port>"
        curl = shutil.which("curl")
        if not curl:
            return False, "Install curl to check HTTPS through the userspace Tailscale proxy"
        url = f"https://{dns}:{int(https_port)}{path}"
        try:
            res = subprocess.run(
                [curl, "-q", "--silent", "--show-error", "--fail", "--proto", "=https",
                 "--max-time", str(timeout), "--noproxy", "", "--socks5-hostname", proxy, url],
                capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout + 2)
        except (OSError, subprocess.TimeoutExpired):
            return False, "the userspace Tailscale proxy did not answer"
        if res.returncode != 0:
            return False, f"the userspace Tailscale HTTPS check failed (curl exit {res.returncode})"
        return (True, "") if want in res.stdout else (False, "something else answered on that link")
    ctx = ssl.create_default_context()
    last = "no address to try"
    for addr in [dns, *ips]:
        try:
            with socket.create_connection((addr, int(https_port)), timeout=timeout) as raw:
                with ctx.wrap_socket(raw, server_hostname=dns) as s:
                    s.settimeout(timeout)
                    s.sendall(f"GET {path} HTTP/1.1\r\nHost: {dns}:{https_port}\r\n"
                              f"Connection: close\r\nUser-Agent: factory-probe\r\n\r\n".encode())
                    data = b""
                    while len(data) < 8192:
                        chunk = s.recv(4096)
                        if not chunk:
                            break
                        data += chunk
        except ssl.SSLCertVerificationError as e:
            last = f"the HTTPS certificate for {dns} didn't check out ({e.verify_message}); is HTTPS on for your tailnet?"
            continue
        except (OSError, ssl.SSLError) as e:
            last = f"{addr}:{https_port} didn't answer ({e.strerror or e})"
            continue
        text = data.decode(errors="replace")
        status = text.split("\r\n", 1)[0]
        if " 200 " in status + " " and want in text:
            return True, ""
        last = f"{dns}:{https_port} answered, but not with this board ({status[:80] or 'empty'})"
    return False, last


def remove_route(cfg):
    """Remove only Factory's mount ("/" on HTTPS port N to 127.0.0.1:<port>).
    Other mounts, other ports, Funnel, ACLs and the login stay as they are."""
    sc, why = serve_config()
    if sc is None:
        return False, f"couldn't read Tailscale Serve's settings: {why}"
    mounts = port_handlers(sc, cfg["https_port"])
    if (mounts.get("/") or {}).get("Proxy") != target(cfg):
        return True, "no Factory route was set"
    if set(mounts) == {"/"}:
        args = ["serve", f"--https={cfg['https_port']}", "off"]
    else:  # other mounts share the port: remove just "/"
        args = ["serve", f"--https={cfg['https_port']}", "--set-path=/", "off"]
    rc, out, err = run_ts(args)
    sc, _ = serve_config()
    gone = sc is not None and (port_handlers(sc, cfg["https_port"]).get("/") or {}).get("Proxy") != target(cfg)
    if gone:
        return True, "removed Factory's route"
    return False, f"`tailscale {' '.join(args)}` didn't remove it: {(err or out).strip()[-300:] or rc}"


def enable(start_listener, nonces, https_port=None, wait=25.0, probe_fn=None):
    """The local owner clicked Enable. Start the board's tailnet listener, add
    Factory's private Serve route if it isn't there, and check the HTTPS link
    answers with this board before saving sharing as on. On any failure, take
    back what this call added and report the real state.
    start_listener(cfg) -> (ok, why). nonces: a set the listener answers probes from."""
    cfg = load()
    if https_port not in (None, ""):
        try:
            port = int(https_port)
        except (TypeError, ValueError):
            return {**detect(), "ok": False, "error": "The port is a number from 1 to 65535."}
        if not 1 <= port <= 65535 or port in {cfg["port"], 8700}:
            return {**detect(), "ok": False, "error": f"Port {port} can't be used for sharing."}
        if port != cfg["https_port"] and cfg["enabled"]:
            return {**detect(), "ok": False, "error": "Disable sharing first, then change the port."}
        cfg["https_port"] = port
        save(cfg)
    st = detect(listening=False)
    if st["state"] not in {"off", "route_only", "unreachable", "reachable"}:
        return {**st, "ok": False, "error": st["label"] + (". " + st["next"] if st["next"] else "")}
    if st["serve_mode"] == "self":
        return {**st, "ok": False, "error": st["next"]}
    if not cfg["allow"]:
        if not st["login"]:
            return {**st, "ok": False, "error": "Couldn't tell your Tailscale login, so nobody would be allowed in."}
        cfg["allow"] = [st["login"]]
    ok, why = start_listener(cfg)
    if not ok:
        return {**detect(), "ok": False, "state": "restart", "label": "Restart required", "error": why,
                "next": "Restart the board (factory/bin/board), then Enable again."}
    added = st["route"] != target(cfg)
    if added:
        rc, out, err = run_ts(["serve", "--bg", f"--https={cfg['https_port']}", target(cfg)], timeout=30)
        if rc != 0:
            msg = (err or out).strip()
            if rc == "timeout":
                msg = ("Tailscale didn't finish. It may want Serve or HTTPS turned on for your tailnet in the "
                       "admin console first." + (f" It said: {msg[-300:]}" if msg else ""))
            remove_route(cfg)
            return {**detect(listening=True, probe_fn=lambda *a: (False, "")), "ok": False,
                    "error": f"Tailscale Serve didn't start: {msg[-400:] or rc}"}
    sc, why = serve_config()
    if sc is None or (port_handlers(sc, cfg["https_port"]).get("/") or {}).get("Proxy") != target(cfg) \
            or funnel_in(sc, cfg["https_port"]):
        if added:
            remove_route(cfg)
        return {**detect(listening=True, probe_fn=lambda *a: (False, "")), "ok": False,
                "error": "Tailscale didn't keep Factory's private route" + (f": {why}" if why else ".")}
    wait = float(os.environ.get("FACTORY_TAILNET_PROBE_WAIT") or wait)  # tests shorten it
    nonce = os.urandom(12).hex()
    nonces.add(nonce)
    try:
        deadline = time.monotonic() + wait
        while True:  # a new HTTPS name can take a few seconds to get its certificate
            ok, why = (probe_fn or probe)(st["dns"], st["ips"], cfg["https_port"], nonce)
            if ok or time.monotonic() >= deadline:
                break
            time.sleep(1.5)
    finally:
        nonces.discard(nonce)
    if not ok:
        note = ""
        if added:
            gone, _ = remove_route(cfg)
            note = " I removed Factory's route again." if gone else " Factory's route couldn't be removed; Disable will try again."
        if st["via_windows"]:
            note += (" The route is on the Windows Tailscale app; it may not reach this WSL board. "
                     "Installing Tailscale inside WSL avoids that.")
        cfg["enabled"] = False
        save(cfg)
        return {**detect(listening=True, probe_fn=lambda *a: (False, why)), "ok": False,
                "error": f"The link didn't answer with this board: {why}.{note}"}
    cfg["enabled"] = True
    save(cfg)
    return {**detect(listening=True, probe_fn=lambda *a: (True, "")), "ok": True,
            "message": f"Sharing on: {st['url'] or ''}"}


def disable(stop_listener=None):
    """The local owner clicked Disable: remove only Factory's route and stop sharing."""
    cfg = load()
    cfg["enabled"] = False
    save(cfg)
    removed, why = (True, "Tailscale isn't installed") if not tailscale_bin() else remove_route(cfg)
    if stop_listener:
        stop_listener()
    info = detect(listening=False)
    return {**info, "ok": removed, **({"message": f"Sharing off: {why}."} if removed else {"error": why})}
