"""The board's addresses for the settings window: one project's config, its providers and backups,
and this computer's own settings."""

import html
import time

from factorylib import composio, keys, schema, service, settingscheck, settingsfile, signin, tailnetconf, tailnetlink
from factorylib.backupstatus import backups_status, rclone_remotes
from factorylib.boardaccess import OWNER
from factorylib.boardrequest import Page, Route
from factorylib.detect import detect, detect_add
from factorylib.install import HERE
from factorylib.ollama import is_wsl
from factorylib.openrouter import openrouter_catalog, openrouter_providers, sync_prices_and_save
from factorylib.providerstatus import current_models, provider_status
from factorylib.repoprivacy import detect_visibility, privacy, privacy_apply, visibility
from factorylib.schema import setting
from factorylib.servemode import machine, set_machine
from factorylib.settingsfile import SettingsError


# ---- A project's config.json -----------------------------------------------------


def read_settings(request):
    config, version = settingsfile.read_config(request.project)
    errors, warnings = settingscheck.validate(config)
    slots = [{"label": label, "group": group, "path": p,
              "chain": settingsfile.refs_in(settingsfile.get_path(config, p))}
             for label, group, p in settingsfile.role_slots(config)]
    return {"project": request.query["project"], "file": str(settingsfile.config_path(request.project)),
            "version": version, "config": config, "schema": schema.described(), "slots": slots, "errors": errors, "warnings": warnings,
            "privacy": privacy_info(request, live=False), "styles": settingscheck.load_styles(),
            "style_roles": settingscheck.STYLE_ROLES, "machine": machine_info(request)}


def save_settings(request):
    project, data = request.project, request.data
    version, warnings = settingscheck.write_config(project, data.get("config"), data.get("version"))
    res = {"version": version, "warnings": warnings}
    try:  # keep OpenRouter's prices in step
        synced = sync_prices_and_save(project)
    except (SettingsError, OSError, ValueError) as e:
        res["warnings"] = warnings + [f"OpenRouter prices weren't synced: {e}"]
    else:
        if synced["written"]:
            res.update(version=synced["version"], config=request.config, synced=synced["written"])
    return res


def check_settings(request):
    errors, warnings = settingscheck.validate(request.data.get("config"))
    return {"errors": errors, "warnings": warnings}


# ---- What stays out of git, and backups ------------------------------------------


def privacy_info(request, live):
    project, config = request.project, request.config
    return {**privacy(project, config, live), "detected": detect_visibility(project, live),
            "chosen": setting(config, "repo.visibility").lower()}


def read_privacy(request):
    return privacy_info(request, request.live)


def apply_privacy(request):
    return {**privacy_apply(request.project, request.config), "privacy": privacy_info(request, live=False)}


def backups(request):
    """The status, plus what every target's form needs whichever one is picked now: the Composio
    CLI's state, rclone's remotes, and whether a repo branch is allowed (private repos only)."""
    config = request.config
    info = backups_status(request.project, config, request.live)
    if info.get("composio") is None:
        info["composio"] = composio.status(config, live=request.live)
    info["rclone_remotes"] = rclone_remotes()
    info["repo_allowed"] = not visibility(request.project, config, request.live)[0]
    return info


# ---- Providers and their models --------------------------------------------------


def providers(request):
    config = request.config
    return {"providers": [provider_status(n, c, config, live=request.live)
                          for n, c in settingsfile.provider_list(config)], "current": current_models()}


def detected(request):
    return {"providers": detect(request.config, request.query.get("ollama_url") or None), "wsl": is_wsl()}


def add_detected(request):
    project, names = request.project, request.data.get("names")
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise SettingsError("names is a list of provider names")
    return detect_add(project, names, request.data.get("ollama_url") or None)


def openrouter_models(request):
    """OpenRouter's catalogue (ids, names, prices per million tokens) for this project's OpenRouter
    provider. No provider: no fetch."""
    found = openrouter_providers(request.config)
    if not found:
        return {"configured": False, "provider": None, "models": [], "fetched_at": None, "error": None}
    name, conf = found[0]
    cat = openrouter_catalog(conf.get("base_url", ""), conf.get("api_key_env"),
                             refresh=request.query.get("refresh") == "1")
    return {"configured": True, "provider": name, "models": cat["models"], "count": len(cat["models"]),
            "fetched_at": cat.get("fetched_at"), "cached": cat.get("cached"), "error": cat.get("error")}


def sync_prices(request):
    res = sync_prices_and_save(request.project, refresh=bool(request.data.get("refresh")))
    return {**res, "config": request.config}


def provider_of(request):
    """(name, settings) of the provider a request names."""
    config, name = request.config, request.data.get("provider", "")
    conf = dict(settingsfile.provider_list(config)).get(name)
    if conf is None:
        raise SettingsError(f"no provider called {name!r} in that project")
    return name, conf


def set_key(request):
    env = provider_of(request)[1].get("api_key_env")
    if not env:
        raise SettingsError("this provider doesn't use a key")
    keys.set_secret(env, str(request.data.get("key", "")))
    return {"key": keys.key_state(env)}


def remove_key(request):
    env = provider_of(request)[1].get("api_key_env")
    return {"removed": bool(env and keys.remove_secret(env)), "key": keys.key_state(env)}


# ---- Signing in ------------------------------------------------------------------


def started(login):
    time.sleep(0.4)  # long enough for its first words
    return login.state()


def provider_login(request):
    return started(signin.start_login(*provider_of(request)))


def drive_login(request):
    return started(signin.start_drive_login(str(request.data.get("remote", ""))))


def login_named(given):
    login = signin.LOGINS.get(given.get("id", ""))
    if not login:
        raise SettingsError("no such sign-in")
    return login


def login_state(request):
    request.project  # noqa: B018 - the page names one, and it must be on the board
    return login_named(request.query).state()


def login_input(request):
    login = login_named(request.data)
    login.send(str(request.data.get("text", "")))
    return login.state()


def login_cancel(request):
    login = signin.LOGINS.get(request.data.get("id", ""))
    if login:
        login.cancel()
    return {"ok": True}


def openrouter_login(request):
    callback = f"http://{request.headers.get('Host')}/oauth/openrouter"
    return {"url": signin.openrouter_start(*provider_of(request), callback)}


def openrouter_back(request):
    """Where OpenRouter sends you back to, with a code to trade for a key."""
    try:
        provider, env = signin.openrouter_finish(request.path.rsplit("/", 1)[-1], request.query.get("code", ""))
        msg, ok = f"{provider} is connected. The key is saved on this machine as {env}.", True
    except SettingsError as e:
        msg, ok = str(e), False
    return Page(200 if ok else 400, (
        f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
        f"<title>Factory</title><body style='background:#14151b;color:#e4e5ea;font:14px -apple-system,"
        f"sans-serif;padding:40px'><p style='color:{'#50fa7b' if ok else '#ff5555'}'>{html.escape(msg)}</p>"
        f"<p><a style='color:#8be9fd' href='/#settings=providers'>Back to the board</a></p>").encode())


# ---- This computer ---------------------------------------------------------------


def machine_info(request):
    return {**machine(), "service": service.state(), "listening": request.board.tailnet_listening,
            "plugin": (HERE.factory / "plugins" / "tailnet").is_file()}


def save_machine(request):
    if isinstance(on := request.data.get("service"), bool):  # this board goes on as it is; the next sign-in differs
        service.turn_on(now=False) if on else service.turn_off(now=False)
    else:
        set_machine(str(request.data.get("serve", "")))
    return machine_info(request)


def tailnet_state(request):
    return tailnetlink.detect(listening=request.board.tailnet_listening)


def share(request):
    board, action = request.board, request.data.get("action")
    if action == "enable":
        res = tailnetlink.enable(board.start_tailnet, board.probes, https_port=request.data.get("https_port"))
        if not res.get("ok") and not machine()["tailnet"]:
            board.stop_tailnet()
    elif action == "disable":
        res = tailnetlink.disable(board.stop_tailnet)
    elif action in {"sign-in-required", "sign-in-optional"}:
        tailnetconf.save({**tailnetconf.load(), "sign_in": action.removeprefix("sign-in-")})
        res = {**tailnet_state(request), "ok": True, "message": "Phones must sign in with GitHub now."
               if action == "sign-in-required" else "Signing in with GitHub is optional now."}
    else:
        raise SettingsError("action is enable, disable, sign-in-required or sign-in-optional")
    return {**res, "listening": board.tailnet_listening}


ROUTES = [
    Route("GET", "/api/settings", OWNER, read_settings),
    Route("POST", "/api/settings", OWNER, save_settings),
    Route("POST", "/api/check", OWNER, check_settings),
    Route("GET", "/api/privacy", OWNER, read_privacy),
    Route("POST", "/api/privacy/apply", OWNER, apply_privacy),
    Route("GET", "/api/backups/status", OWNER, backups),
    Route("GET", "/api/providers", OWNER, providers),
    Route("POST", "/api/providers/key", OWNER, set_key),
    Route("POST", "/api/providers/key/remove", OWNER, remove_key),
    Route("POST", "/api/providers/login", OWNER, provider_login),
    Route("POST", "/api/providers/oauth", OWNER, openrouter_login),
    Route("GET", "/oauth/openrouter/", OWNER, openrouter_back),
    Route("GET", "/api/detect", OWNER, detected),
    Route("POST", "/api/detect/add", OWNER, add_detected),
    Route("GET", "/api/openrouter/models", OWNER, openrouter_models),
    Route("POST", "/api/openrouter/sync-prices", OWNER, sync_prices),
    Route("GET", "/api/login", OWNER, login_state),
    Route("POST", "/api/login/input", OWNER, login_input),
    Route("POST", "/api/login/cancel", OWNER, login_cancel),
    Route("POST", "/api/drive/login", OWNER, drive_login),
    Route("GET", "/api/machine", OWNER, machine_info),
    Route("POST", "/api/machine", OWNER, save_machine),
    Route("GET", "/api/tailnet", OWNER, tailnet_state),
    Route("POST", "/api/tailnet", OWNER, share),
]
