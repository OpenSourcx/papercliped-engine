"""OpenRouter's catalogue, kept a day, and the prices this project's models get from it.

    openrouter_catalog(base_url, key_env, refresh), openrouter_providers(config)
    sync_prices_and_save(project)   prices you set by hand stay
"""

import json
import time
import urllib.request

from factorylib.machine import home, secret
from factorylib.ollama import get_json
from factorylib.schema import setting
from factorylib.settingscheck import write_config
from factorylib.settingsfile import models_used, read_config


def openrouter_models(base_url, key_env=None):
    """OpenRouter's model ids, from the on-disk catalogue (see openrouter_catalog)."""
    return [m["id"] for m in openrouter_catalog(base_url, key_env).get("models", [])]


def is_openrouter(name, conf):
    """An OpenAI-compatible provider that is OpenRouter (by its URL or its name)."""
    return conf.get("type") == "openai-chat" and (
        "openrouter.ai" in (conf.get("base_url") or "") or name == "openrouter" or conf.get("openrouter") is True)


OR_CACHE_TTL = 24 * 3600
_or_failed = {}  # base_url → (when, error): a failed fetch waits five minutes before the next


def or_cache_path():
    return home() / "cache" / "openrouter-models.json"


def per_mtok(value):
    """OpenRouter's USD-per-token string → USD per million tokens (None if absent or not a price)."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return None if n < 0 else round(n * 1e6, 6)


def fetch_openrouter(base_url, key_env=None):
    key = secret(key_env)
    data = get_json(base_url.rstrip("/") + "/models", {"Authorization": f"Bearer {key}"} if key else {}, timeout=10)
    models = []
    for m in data.get("data", []):
        if not isinstance(m, dict) or not m.get("id"):
            continue
        p = m.get("pricing") or {}
        prices = {k: per_mtok(p.get(src)) for k, src in
                  (("input", "prompt"), ("output", "completion"), ("cache_read", "input_cache_read"))}
        models.append({"id": m["id"], "name": m.get("name") or m["id"],
                       "context_length": m.get("context_length"),
                       "prices": {k: v for k, v in prices.items() if v is not None}})
    return sorted(models, key=lambda m: m["id"])


def openrouter_catalog(base_url, key_env=None, refresh=False):
    """OpenRouter's models (id, name, context length, prices per million tokens),
    from FACTORY_HOME/cache/openrouter-models.json while it's under a day old;
    refresh=True fetches now. A failed fetch keeps serving the old copy."""
    path = or_cache_path()
    try:
        cached = json.loads(path.read_text())
    except (OSError, ValueError):
        cached = None
    if cached and cached.get("base_url") != base_url.rstrip("/"):
        cached = None
    fresh = cached and time.time() - cached.get("fetched", 0) < OR_CACHE_TTL
    if fresh and not refresh:
        return {**cached, "cached": True, "error": None}
    failed = _or_failed.get(base_url.rstrip("/"))
    if failed and not refresh and time.time() - failed[0] < 300:  # don't retry an unreachable list every call
        error = failed[1]
        return ({**cached, "cached": True, "error": error} if cached else
                {"base_url": base_url.rstrip("/"), "fetched": None, "fetched_at": None, "models": [],
                 "cached": False, "error": error})
    try:
        models = fetch_openrouter(base_url, key_env)
    except urllib.error.HTTPError as e:
        error = f"HTTP {e.code} from {base_url}"
    except Exception as e:  # noqa: BLE001 - the list is a convenience
        error = f"couldn't reach {base_url} ({type(e).__name__})"
    else:
        data = {"base_url": base_url.rstrip("/"), "fetched": time.time(),
                "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "models": models}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(path)
        _or_failed.pop(base_url.rstrip("/"), None)
        return {**data, "cached": False, "error": None}
    _or_failed[base_url.rstrip("/")] = (time.time(), error)
    if cached:
        return {**cached, "cached": True, "error": error}
    return {"base_url": base_url.rstrip("/"), "fetched": None, "fetched_at": None, "models": [],
            "cached": False, "error": error}


def openrouter_providers(config):
    return [(n, c) for n, c in setting(config, "providers").items() if isinstance(c, dict) and is_openrouter(n, c)]


def sync_openrouter_prices(config, refs=None, refresh=False):
    """Write prices_usd_per_mtok for the OpenRouter models this project uses
    (roles, reviewers, adaptive), keyed the way factory/bin/agent's price()
    looks them up: "<provider>:<model id>". An entry you wrote by hand (one
    without "source": "openrouter") is left alone. Changes `config` in place."""
    prices = config.get("prices_usd_per_mtok")
    prices = prices if isinstance(prices, dict) else {}
    written, manual, missing = [], [], []
    stamp = time.strftime("%Y-%m-%d", time.gmtime())
    for name, conf in openrouter_providers(config):
        wanted = [r for r in (refs if refs is not None else models_used(config, name)) if r.startswith(name + ":")]
        if not wanted:
            continue
        catalog = {m["id"]: m for m in openrouter_catalog(conf.get("base_url", ""), conf.get("api_key_env"),
                                                          refresh=refresh).get("models", [])}
        for ref in wanted:
            m = catalog.get(ref.split(":", 1)[1])
            have = prices.get(ref)
            if isinstance(have, dict) and have and have.get("source") != "openrouter":
                manual.append(ref)
                continue
            if not m or "input" not in m["prices"] or "output" not in m["prices"]:
                missing.append(ref)
                continue
            entry = {k: m["prices"][k] for k in ("input", "output", "cache_read") if k in m["prices"]}
            entry["source"] = "openrouter"
            if have and {k: v for k, v in have.items() if k != "synced"} == entry:
                continue
            entry["synced"] = stamp
            prices[ref] = entry
            written.append(ref)
    if written:
        config["prices_usd_per_mtok"] = prices
    return {"written": written, "manual": manual, "missing": missing}


def sync_prices_and_save(project, refresh=False):
    config, version = read_config(project)
    res = sync_openrouter_prices(config, refresh=refresh)
    warnings = []
    if res["written"]:
        version, warnings = write_config(project, config, version)
    return {**res, "version": version, "warnings": warnings,
            "prices": setting(config, "prices_usd_per_mtok")}
