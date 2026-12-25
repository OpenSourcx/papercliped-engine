"""Factory settings: each project's config.json, and the providers its models run on.

The main board's settings window uses this; you can use it from a terminal too.

Usage:
  factory/bin/settings show [KEY]            print config.json, or one key (roles.builder)
  factory/bin/settings set KEY VALUE         set one key; VALUE is JSON, or a plain string
                                             (set roles.builder '["claude:opus","codex:gpt-5-codex"]')
  factory/bin/settings check                 check config.json without changing it
  factory/bin/settings providers             each provider: what it is and whether it's ready
  factory/bin/settings detect [--ollama URL] [--add NAME...]
                                             what this PC has: the claude, codex, opencode and
                                             aider CLIs (signed in or not, from each one's own
                                             status) and a local Ollama; --add puts the ones you
                                             name under providers (never overwrites one)
  factory/bin/settings openrouter models [--refresh]
                                             OpenRouter's models with prices per million tokens
                                             (cached a day in ~/.factory/cache; --refresh fetches
                                             now and updates this project's synced prices)
  factory/bin/settings openrouter prices     write prices_usd_per_mtok for the OpenRouter models
                                             this project uses (hand-set prices stay)
  factory/bin/settings key set NAME          save an API key (read from stdin, never echoed)
  factory/bin/settings key remove NAME       forget a saved key
  factory/bin/settings key list              saved key names, masked
  factory/bin/settings login claude|codex    sign in with that CLI's own login
  factory/bin/settings privacy               what stays out of git here, and whether it does
  factory/bin/settings privacy apply         add .gitignore lines and `git rm --cached` what
                                             should be ignored (files stay on disk; commits nothing)
  factory/bin/settings serve [self|connected]
                                             this machine's serve mode: self = its own board on
                                             localhost only; connected = the main host, reached
                                             over your tailnet (the tailnet plugin)
  factory/bin/settings drive connect [REMOTE]
                                             sign rclone in to Google Drive for job backups
                                             (default remote: backups.rclone.remote, or gdrive)
  factory/bin/settings backups status        job backups: on or off, where to, connected or not
  factory/bin/settings style [NAME]          the output style agents write in; NAME sets it
                                             (output.style), no NAME lists them

Keys are saved in ~/.factory/secrets.json (FACTORY_HOME moves it), readable only
by you, never in config.json and never in the project. factory/bin/agent reads a
saved key when the environment variable of the same name isn't set; a variable
you export still wins.
"""

import json
import os
import re
import shutil
import sys
from functools import partial

from factorylib.backupstatus import backups_status
from factorylib.cli import fail
from factorylib.detect import LABELS, STATE_WORDS, detect, detect_add
from factorylib.install import HERE
from factorylib.keys import SECRETS, mask, remove_secret, set_secret
from factorylib.machine import saved_keys
from factorylib.openrouter import openrouter_catalog, openrouter_providers, sync_prices_and_save
from factorylib.providerstatus import provider_status
from factorylib.repoprivacy import privacy, privacy_apply, visibility
from factorylib.schema import setting
from factorylib.servemode import MACHINE, machine, set_machine
from factorylib.settingscheck import load_styles, validate, write_config
from factorylib.settingsfile import (
    SettingsError, config_path, get_path, models_used, provider_list, read_config, set_path)
from factorylib.signin import CLI_LOGINS

die = partial(fail, "settings")


def parse_value(text):
    try:
        return json.loads(text)
    except ValueError:
        return text


def print_privacy(info):
    print(f"repo: {'public' if info['public'] else 'private'} ({info['how']})")
    for row in info["rows"]:
        mark = "ok " if row["ok"] else "-- "
        lock = " [locked]" if row["locked"] else ""
        print(f"{mark}  {row['path']:<22} want {row['want']:<8} is {row['state']:<10}{lock}  {row['why']}")
    print(f"config.json in git: {'yes' if info['track_config'] else 'no'}")


def cli_privacy(rest):
    config, _ = read_config(HERE.repo)
    if rest[:1] == ["apply"]:
        res = privacy_apply(HERE.repo, config)
        for line in res["added"]:
            print(f"added to .gitignore: {line}")
        for path in res["untracked"]:
            print(f"no longer tracked (still on disk): {path}")
        if not res["added"] and not res["untracked"]:
            print("nothing to change")
        else:
            print("Nothing was committed: review with git status, then commit .gitignore yourself.")
        print_privacy(res["privacy"])
    elif not rest:
        print_privacy(privacy(HERE.repo, config))
    else:
        die("privacy takes nothing or apply")


def cli_serve(rest):
    if rest:
        m = set_machine(rest[0])
        print(f"serve mode: {m['serve']} (saved in {MACHINE})")
    else:
        m = machine()
    if m["serve"] == "self":
        print("self: this device serves its own board on localhost only; phones are turned away.")
    else:
        print("connected: this device is the main host; your phone and other devices reach it over "
              "your tailnet. " + ("The tailnet plugin is on." if m["tailnet"]
                                  else "The tailnet plugin is off: turn it on with factory/plugins/tailnet on."))


def cli_drive(rest):
    if rest[:1] != ["connect"] or len(rest) > 2:
        die("usage: factory/bin/settings drive connect [REMOTE]")
    config, version = read_config(HERE.repo)
    current = setting(config, "backups.rclone.remote")
    remote = rest[1] if len(rest) == 2 else current
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", remote):
        die("a remote name is letters, digits, - and _")
    if not shutil.which("rclone"):
        die("rclone isn't installed on this machine (sudo apt install rclone, or rclone.org/install)")
    if remote != current:
        config.setdefault("backups", {}).setdefault("rclone", {})["remote"] = remote
        write_config(HERE.repo, config, version)
        print(f"backups.rclone.remote is now {remote}")
    cmd = ["rclone", "config", "create", remote, "drive", "scope=drive.file"]
    print("Running: " + " ".join(cmd) + "\n(drive.file: rclone sees only the files it makes)", flush=True)
    os.execvp(cmd[0], cmd)


def cli_backups(rest):
    if rest[:1] != ["status"]:
        die("usage: factory/bin/settings backups status")
    config, _ = read_config(HERE.repo)
    info = backups_status(HERE.repo, config)
    print(f"job backups: {'on' if info['enabled'] else 'off'}, to {info['to']}")
    if info.get("composio") is not None:
        c = info["composio"]
        print(f"composio: {c['message']} (board host: {c['host_label']})"
              + (f"; {c['error']}" if c.get("error") else ""))
        if c.get("using"):
            print(f"google drive account: {c['using']}")
        if c.get("next"):
            print(f"next: {c['next']['say']}" + (f": {c['next']['command']}" if c["next"].get("command") else ""))
        print(f"folder: {c['folder']}")
    elif "remote" in info:
        print(f"rclone: {'installed' if info['rclone'] else 'not installed'}; remote {info['remote']} "
              f"{'connected' if info['connected'] else 'not set up (factory/bin/settings drive connect)'}")
        print(f"folder: {info['folder']}")
    else:
        public = visibility(HERE.repo, config)[0]
        print(f"branch: {info['branch']}, push: {'yes' if info['push'] else 'no'}"
              + ("  (blocked: this repo is public)" if public else ""))


def cli_style(rest):
    styles = load_styles()
    config, version = read_config(HERE.repo)
    if rest:
        if rest[0] not in styles:
            die(f"no style called {rest[0]!r}; styles: {', '.join(styles)}")
        config.setdefault("output", {})["style"] = rest[0]
        write_config(HERE.repo, config, version)
        print(f"output.style is now {rest[0]}")
    current = setting(config, "output.style")
    for name, st in styles.items():
        print(f"{'*' if name == current else ' '} {name:<11} {st.get('label', '')}: {st.get('blurb', '')}")
    for r, name in setting(config, "output.by_role").items():
        print(f"  {r} writes in {name}")
    print("Headings and machine-read lines never change; a style changes only the prose under them.")


def cli_detect(rest):
    url, add = None, []
    i = 0
    while i < len(rest):
        if rest[i] == "--ollama" and i + 1 < len(rest):
            url, i = rest[i + 1], i + 2
        elif rest[i] == "--add":
            add, i = [a for a in rest[i + 1:] if not a.startswith("--")], len(rest)
        else:
            die("usage: factory/bin/settings detect [--ollama URL] [--add NAME...]")
    try:
        config, _ = read_config(HERE.repo)
    except (OSError, ValueError):
        config = {}  # works in a bare clone too
    rows = detect(config, url)
    print("Software factory: what this machine has\n")
    for r in rows:
        mark = {"ready": "OK ", "login_unknown": "OK ", "not_logged_in": "!! ", "no_models": "!! "}.get(r["state"], "-- ")
        n = len(r["models"])
        models = f", {n} model{'s' if n != 1 else ''}" if r["state"] in {"ready", "login_unknown", "not_logged_in"} else ""
        print(f"{mark} {LABELS.get(r['name'], r['name']):<12} {STATE_WORDS[r['state']]}{models}")
        if r["kind"] == "ollama" and r.get("url"):
            print(f"     {'':<12} at {r['url']}" + (": " + ", ".join(m.split(':', 1)[1] for m in r["models"][:6])
                                                 if r["models"] else ""))
        if r.get("fix"):
            print(f"     {'':<12} next: {r['fix']}")
        elif r.get("suggested_conf") and not r["already_configured"]:
            print(f"     {'':<12} add it to this project: factory/bin/settings detect --add {r['name']}"
                  + (f" --ollama {r['url']}" if r["kind"] == "ollama" and r.get("url") else ""))
    ready = [LABELS.get(r["name"], r["name"]) for r in rows if r["state"] in {"ready", "login_unknown"}]
    print("\nReady to use for roles: " + (", ".join(ready) if ready else "nothing yet; install one of the tools above"))
    todo = [r for r in rows if r["state"] in {"not_logged_in", "no_models", "not_running"}]
    if todo:
        print("Fix these and run detect again: " + ", ".join(LABELS.get(r["name"], r["name"]) for r in todo))
    print("No API keys are needed for any of these: each tool uses its own login.")
    if add:
        res = detect_add(HERE.repo, add, url)
        for n in res["added"]:
            print(f"added providers.{n}: {json.dumps(res['providers'][n])}")
        for sk in res["skipped"]:
            print(f"skipped {sk['name']}: {sk['why']}")
        for w in res["warnings"]:
            print(f"warning: {w}")


def cli_openrouter(rest):
    config, _ = read_config(HERE.repo)
    found = openrouter_providers(config)
    if not found:
        die("no OpenRouter provider in config.json providers (see factory/config.multi-model.example.json)")
    if rest[:1] == ["models"] and rest[1:] in ([], ["--refresh"]):
        name, conf = found[0]
        cat = openrouter_catalog(conf.get("base_url", ""), conf.get("api_key_env"), refresh=bool(rest[1:]))
        for m in cat["models"]:
            p = m["prices"]
            cost = (f"${p['input']:g} in / ${p['output']:g} out per M" if "input" in p and "output" in p else "no price")
            print(f"{name}:{m['id']:<50} {cost}" + (f", ctx {m['context_length']}" if m.get("context_length") else ""))
        print(f"{len(cat['models'])} model(s), fetched {cat.get('fetched_at') or 'never'}"
              + (" (cached)" if cat.get("cached") else "") + (f"; {cat['error']}" if cat.get("error") else ""))
        if rest[1:]:
            rest = ["prices"]
        else:
            return
    if rest == ["prices"]:
        res = sync_prices_and_save(HERE.repo)
        for r in res["written"]:
            print(f"priced {r}: {json.dumps(res['prices'][r])}")
        for r in res["manual"]:
            print(f"kept   {r}: set by hand")
        for r in res["missing"]:
            print(f"--     {r}: not in OpenRouter's list (or no price)")
        if not (res["written"] or res["manual"] or res["missing"]):
            print("prices up to date" if any(models_used(config, n) for n, _ in found)
                  else "no OpenRouter models in this project's roles")
        return
    die("usage: factory/bin/settings openrouter models [--refresh] | openrouter prices")


def main(argv):
    if not argv or argv[0] in {"-h", "--help", "help"}:
        print(__doc__.strip())
        return
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "show":
            config, _ = read_config(HERE.repo)
            value = get_path(config, rest[0].split(".")) if rest else config
            print(json.dumps(value, indent=2))
        elif cmd == "set" and len(rest) == 2:
            config, version = read_config(HERE.repo)
            set_path(config, rest[0].split("."), parse_value(rest[1]))
            _, warnings = write_config(HERE.repo, config, version)
            print(f"set {rest[0]} in {config_path(HERE.repo)}")
            for w in warnings:
                print(f"warning: {w}")
        elif cmd == "check":
            errors, warnings = validate(read_config(HERE.repo)[0])
            for e in errors:
                print(f"error: {e}")
            for w in warnings:
                print(f"warning: {w}")
            print("config.json looks right" if not errors else "")
            sys.exit(1 if errors else 0)
        elif cmd == "providers":
            config, _ = read_config(HERE.repo)
            for name, conf in provider_list(config):
                s = provider_status(name, conf, config)
                print(f"{'ok ' if s['ready'] else '-- '}  {name:<12} {s['type']:<13} {s['detail']}")
        elif cmd == "key" and rest[:1] == ["set"] and len(rest) == 2:
            value = sys.stdin.readline() if not sys.stdin.isatty() else __import__("getpass").getpass(f"{rest[1]}: ")
            set_secret(rest[1], value)
            print(f"saved {rest[1]} in {SECRETS} ({mask(value.strip())})")
        elif cmd == "key" and rest[:1] == ["remove"] and len(rest) == 2:
            print(f"removed {rest[1]}" if remove_secret(rest[1]) else f"no saved {rest[1]}")
        elif cmd == "key" and rest[:1] == ["list"]:
            for k, v in sorted(saved_keys().items()):
                print(f"{k:<28} {mask(v)}")
        elif cmd == "login" and len(rest) == 1:
            spec = {"claude": CLI_LOGINS["claude"]["login"], "codex": CLI_LOGINS["codex-cli"]["login"]}.get(rest[0])
            if not spec:
                die("login takes claude or codex")
            os.execvp(spec[0], spec)
        elif cmd == "detect":
            cli_detect(rest)
        elif cmd == "openrouter":
            cli_openrouter(rest)
        elif cmd == "privacy":
            cli_privacy(rest)
        elif cmd == "serve" and len(rest) <= 1:
            cli_serve(rest)
        elif cmd == "drive":
            cli_drive(rest)
        elif cmd == "backups":
            cli_backups(rest)
        elif cmd == "style" and len(rest) <= 1:
            cli_style(rest)
        else:
            die(f"unknown command {' '.join(argv)!r}\n\n{__doc__.strip()}")
    except (SettingsError, OSError, ValueError) as e:
        die(str(e))
