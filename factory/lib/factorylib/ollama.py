"""A local Ollama: where it answers, from WSL too, and which models it has.

    detect_ollama(url), ollama_tags(root), is_ollama_url(url), is_wsl()
"""

import json
import os
import re
import shutil
import urllib.request
from pathlib import Path

from factorylib.machine import host_kind
from factorylib.schema import setting
from factorylib.settingsfile import SettingsError
from factorylib.shell import run_quiet


def get_json(url, headers=None, timeout=4):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def ollama_root(base_url):
    return re.sub(r"/v1/?$", "", base_url.rstrip("/"))


OLLAMA_PORT = 11434
WSL_HINT = ("Ollama isn't answering from WSL. Either start Ollama on Windows with OLLAMA_HOST=0.0.0.0 "
            "and use the Windows host IP (http://<windows-ip>:11434), or turn on WSL mirrored networking: "
            "put [wsl2] networkingMode=mirrored in %UserProfile%\\.wslconfig, then run wsl --shutdown.")
PROC_VERSION = "/proc/version"
RESOLV_CONF = "/etc/resolv.conf"


def is_ollama_url(url):
    from urllib.parse import urlsplit
    try:
        return urlsplit(url or "").port == OLLAMA_PORT
    except ValueError:
        return False


def normalize_ollama_url(text):
    """http://host:port with no /v1, from a URL, OLLAMA_HOST style host:port, or a bare host."""
    from urllib.parse import urlsplit
    text = (text or "").strip()
    if not text:
        return None
    if "://" not in text:
        text = "http://" + text
    parts = urlsplit(text)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise SettingsError("the Ollama URL should look like http://localhost:11434")
    host = parts.hostname
    if host in {"0.0.0.0", "::"}:  # a server's listen address; a client talks to localhost
        host = "localhost"
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parts.port or OLLAMA_PORT
    except ValueError:
        raise SettingsError("the Ollama URL has a bad port")
    path = ollama_root(parts.path or "")
    return f"{parts.scheme}://{host}:{port}{path}".rstrip("/")


def configured_ollama(config):
    """(name, conf) of the provider in config.json that is Ollama, if any."""
    for name, conf in setting(config, "providers").items():
        if isinstance(conf, dict) and conf.get("type") == "openai-chat" and (
                is_ollama_url(conf.get("base_url")) or name == "ollama"):
            return name, conf
    return None, None


def is_wsl(env=None, proc_version=None, plat=None):
    """Whether this is WSL, where Ollama may be running in Windows instead."""
    try:
        said = Path(proc_version or PROC_VERSION).read_text(errors="replace")
    except OSError:
        said = ""
    return host_kind(plat, env, said) == "wsl"


def windows_host_ips(route_output=None, resolv_conf=None):
    """Where Windows is, seen from WSL2 (NAT mode): the default gateway, then
    resolv.conf's nameserver. Loopback and WSL's DNS-tunnel address are skipped."""
    if route_output is None:
        rc, route_output = run_quiet(["ip", "route", "show", "default"], timeout=3)
        route_output = route_output if rc == 0 else ""
    ips = re.findall(r"^default via (\d+\.\d+\.\d+\.\d+)", route_output or "", re.M)
    try:
        resolv = Path(resolv_conf or RESOLV_CONF).read_text()
    except OSError:
        resolv = ""
    ips += re.findall(r"^\s*nameserver\s+(\d+\.\d+\.\d+\.\d+)", resolv, re.M)
    return [ip for ip in dict.fromkeys(ips) if not ip.startswith("127.") and ip != "10.255.255.254"]


def ollama_tags(root, timeout=2):
    """The models Ollama has pulled, or None when it doesn't answer."""
    try:
        data = get_json(root.rstrip("/") + "/api/tags", timeout=timeout)
    except Exception:  # noqa: BLE001 - not running is an answer too
        return None
    return [m.get("name") for m in data.get("models", []) if isinstance(m, dict) and m.get("name")]


def detect_ollama(config, ollama_url=None, env=None, proc_version=None, route_output=None, resolv_conf=None):
    env = os.environ if env is None else env
    cname, cconf = configured_ollama(config)
    if ollama_url:
        root, source = normalize_ollama_url(ollama_url), "you typed it"
    elif cconf and cconf.get("base_url"):
        root, source = normalize_ollama_url(ollama_root(cconf["base_url"])), f"providers.{cname}"
    elif env.get("OLLAMA_HOST"):
        root, source = normalize_ollama_url(env["OLLAMA_HOST"]), "OLLAMA_HOST"
    else:
        root, source = f"http://localhost:{OLLAMA_PORT}", "default"
    wsl = is_wsl(env, proc_version)
    pulled = ollama_tags(root)
    found_at, hint = root if pulled is not None else None, None
    host = re.sub(r"^https?://", "", root).split("/")[0].rsplit(":", 1)[0].strip("[]")
    if pulled is None and wsl and host in {"localhost", "127.0.0.1", "::1"}:
        for ip in windows_host_ips(route_output, resolv_conf):
            alt = f"http://{ip}:{OLLAMA_PORT}"
            pulled = ollama_tags(alt)
            if pulled is not None:
                found_at = alt
                hint = (f"Found Ollama on the Windows host at {alt} (localhost doesn't reach it from WSL). "
                        "Adding it saves that URL.")
                break
        else:
            hint = WSL_HINT
    running = pulled is not None
    url = found_at or root
    if cname is None:  # Ollama on another port, already in config.json under its URL
        for n, c in setting(config, "providers").items():
            if isinstance(c, dict) and c.get("type") == "openai-chat" and c.get("base_url") and \
                    ollama_root(c["base_url"]) == url:
                cname, cconf = n, c
                break
    pname = cname or "ollama"
    if running:
        detail = (f"running at {url}, {len(pulled)} model(s) pulled" if pulled
                  else f"running at {url}, no models pulled yet (ollama pull qwen2.5-coder)")
    else:
        detail = f"not answering at {root} (start the Ollama app or `ollama serve`)"
    return {
        "name": "ollama", "type": "openai-chat", "kind": "ollama", "installed": running or bool(shutil.which("ollama")),
        "running": running, "binary": shutil.which("ollama"), "signed_in": None,
        "models": [f"{pname}:{m}" for m in (pulled or [])], "detail": detail,
        "url": url, "url_source": source, "wsl": wsl, "hint": hint,
        "suggested_conf": {"type": "openai-chat", "base_url": url + "/v1", "free": True, "timeout_s": 1800},
        "already_configured": cname is not None, "configured_as": cname,
        "configured_url": ollama_root(cconf["base_url"]) if cconf and cconf.get("base_url") else None,
    }
