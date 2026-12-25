"""The merge queue's changes on GitHub, as the Factory GitHub App only: never a personal token, never a
bypass. Without the App it raises NoMutator, and the job stops for a person.

    merge_entry(...)        mark the pull request ready if needed, then merge it at the checked head
    app_identity(...)       which installation the token belongs to
"""

import json
import os
import subprocess

from factorylib.install import HERE
from factorylib.mergepreview import gh_api
from factorylib.queuestore import REPO, settings
from factorylib.schema import setting


class NoMutator(Exception):
    """No App credentials, so nothing is mutated and the job stops for a human."""


def app_token(conf=None):
    """The Factory GitHub App's installation token, from config.json `github_app`:
      {"enabled": true, "token_env": "FACTORY_APP_TOKEN"}            an env var, or
      {"enabled": true, "token_command": ["/path/to/mint-token"]}    a command that prints one
    A personal `gh` sign-in is never used: this returns nothing rather than falling back,
    and the caller stops the job instead of merging.
    """
    conf = conf if conf is not None else HERE.read_config()
    if settings(conf)["mutations"] != "github-app":
        raise NoMutator(f"merge_queue.mutations is {settings(conf)['mutations']!r}; the only supported "
                        "channel is github-app")
    app = setting(conf, "github_app")
    if not app["enabled"]:
        raise NoMutator("the Factory GitHub App isn't configured (config.json github_app.enabled); "
                        "the queue never merges with a personal sign-in")
    env_name = app["token_env"]
    if env_name and os.environ.get(env_name):
        return os.environ[env_name]
    command = app["token_command"]
    if command:
        res = subprocess.run(list(command), capture_output=True, text=True, cwd=str(REPO))
        token = res.stdout.strip().splitlines()[0] if res.stdout.strip() else ""
        if res.returncode == 0 and token:
            return token
        raise NoMutator(f"github_app.token_command gave no token (exit {res.returncode})")
    raise NoMutator(f"github_app has no token_env or token_command"
                    + (f"; ${env_name} isn't set" if env_name else ""))


def app_api(method, path, fields=None, conf=None):
    """One mutation through the App. Never `--admin`, never a merge queue bypass, never
    a personal token: the App's token is the only credential passed."""
    token = app_token(conf)
    cmd = ["gh", "api", "--method", method, path]
    for key, value in (fields or {}).items():
        cmd += ["-f", f"{key}={value}"]
    env = {**os.environ, "GH_TOKEN": token, "GITHUB_TOKEN": token}
    res = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True, env=env)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout).strip()[-300:]
    try:
        return True, json.loads(res.stdout) if res.stdout.strip() else {}
    except ValueError:
        return True, {}


def app_identity(conf=None):
    """Which App installation the token belongs to; the queue reports it rather than
    assuming it."""
    try:
        token = app_token(conf)
    except NoMutator as e:
        return {"ok": False, "detail": str(e)}
    ok, data = gh_api("installation/repositories?per_page=1", token=token)
    if ok:
        return {"ok": True, "detail": f"App installation with {data.get('total_count', '?')} repository(ies)"}
    ok, app = gh_api("app", token=token)
    if ok:
        return {"ok": True, "detail": f"App {app.get('slug') or app.get('name')}"}
    return {"ok": False, "detail": f"the App token was refused: {app}"}


def merge_entry(entry, conf=None):
    """The mutation itself, App only. Marks the PR ready if it is a draft, then merges
    with config.json `merge_method`. No bypass flag is ever passed."""
    conf = conf if conf is not None else HERE.read_config()
    nwo, number = entry["repo"], entry.get("pr")
    if not number:
        return {"ok": False, "reason": "the job has no pull request to merge"}
    ok, pr = gh_api(f"repos/{nwo}/pulls/{number}")
    if not ok:
        return {"ok": False, "reason": f"could not read PR #{number}: {pr}"}
    if pr.get("merged"):
        return {"ok": True, "already": True, "reason": f"PR #{number} is already merged"}
    if pr.get("draft"):
        ok, out = app_api("POST", f"repos/{nwo}/pulls/{number}/ready_for_review", conf=conf)
        if not ok:
            return {"ok": False, "reason": f"the App could not take PR #{number} out of draft: {out}"}
    method = setting(conf, "merge_method").lower()
    ok, out = app_api("PUT", f"repos/{nwo}/pulls/{number}/merge",
                       {"sha": entry["head"], "merge_method": method}, conf=conf)
    if not ok:
        return {"ok": False, "reason": f"the App's merge of PR #{number} was refused: {out}"}
    if not isinstance(out, dict) or out.get("merged") is not True or not out.get("sha"):
        return {"ok": False, "reason": f"GitHub did not confirm the App merged PR #{number}"}
    return {"ok": True, "reason": f"merged PR #{number} at {entry['head'][:7]} with {method} "
                                  "through the Factory GitHub App", "sha": out.get("sha")}
