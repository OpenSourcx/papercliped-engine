"""GitHub, as the project's own login or as the Factory GitHub App through its broker.

    gh(*args), gh_json(*args)                 the operator's gh
    comment(...), label(...)                  on an issue or a pull request
    fetch_issue(n), pr_state(job), pr_info(job), github_checks(job, head)
    app_call(op, **payload)                   one operation as the App; never a fallback to a login
    isolation_problems(), isolation_text()    why the App may not be used right now
"""

import json
import os
import re

from factorylib import isolate
from factorylib.install import HERE
from factorylib.project import APP_MODE, AS_APP, BIN, CONFIG, REPO
from factorylib.schema import setting
from factorylib.shell import names, run
from factorylib.transitions import Refused, require

MARKER = "<!-- factory -->"


def gh(*args):
    return run(["gh", *args]).stdout


def gh_json(*args):
    return json.loads(gh(*args))


_operator = None


def operator():
    """The GitHub user running the factory. Its comments carry MARKER."""
    global _operator
    if _operator is None:
        _operator = gh("api", "user", "--jq", ".login").strip()
    return _operator


def pr_base(job):
    """The branch the pull request is actually configured with, from GitHub."""
    if not job.get("pr"):
        return None
    return gh_json("pr", "view", str(job["pr"]), "--json", "baseRefName").get("baseRefName")


def quote(text):
    return "\n".join("> " + line for line in (text.strip() or "(empty)").splitlines())


def fetch_issue(number):
    return gh_json("issue", "view", str(number), "--json",
                   "number,title,body,author,labels,state,url,comments")


def replied_since_question(issue):
    """True when the author or operator commented after the factory's last comment."""
    last_factory = None
    replied = False
    for c in issue["comments"]:
        if c["body"].startswith(MARKER):
            last_factory, replied = c["createdAt"], False
        elif last_factory and c["author"]["login"] in {issue["author"]["login"], operator()}:
            replied = True
    return replied


def comment(kind, number, body, signed=True):
    """`signed` marks it as Factory's own words; without that they're yours, passed on."""
    body = f"{MARKER}\n{body}" if signed else body
    if AS_APP:
        app_call("comment", pr=int(number), body=body)
    else:
        gh(kind, "comment", str(number), "--body", body)


def label(kind, number, add=None, remove=None):
    if AS_APP:
        app_call("label", pr=int(number), add=add.split(",") if add else [], remove=remove.split(",") if remove else [])
        return
    args = [kind, "edit", str(number)]
    if add:
        args += ["--add-label", add]
    if remove:
        args += ["--remove-label", remove]
    gh(*args)


def pr_state(job):
    return gh_json("pr", "view", str(job["pr"]), "--json", "state")["state"]


def pr_info(job):
    """The PR as GitHub shows it to the operator's gh (a read)."""
    return gh_json("pr", "view", str(job["pr"]), "--json", "state,headRefOid,isDraft")


_ISOLATION = []


def isolation_problems():
    """Why the agents aren't kept apart from the App right now ([] when they are).
    Checked once per run, before Factory does anything as the App."""
    if not _ISOLATION:
        sock = os.path.expanduser(str(setting(CONFIG, "github.app.broker"))) or None
        problems, _ = isolate.check(REPO, CONFIG, app_repo(), sock)
        _ISOLATION.append(problems)
    return _ISOLATION[0]


def isolation_text():
    problems = isolation_problems()
    if not problems:
        return ""
    return ("Factory won't act as the Factory GitHub App until its agents are kept apart from it:\n\n"
            + "\n".join(f"- {p}" for p in problems)
            + "\n\nSee docs/GITHUB-APP.md, \"Who may call the broker\". `factory/bin/isolate check` shows the same.")


def repo_name():
    return str(setting(CONFIG, "github.repo")) or \
        gh("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner").strip()


def app_repo():
    repo = str(setting(CONFIG, "github.repo"))
    require(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo),
            "config.json github.repo must name the repository (owner/name) the Factory GitHub App acts on")
    return repo


def app_call(op, **payload):
    """One operation through the Factory GitHub App broker. Any refusal, or a broker
    that doesn't answer, is a Refused with the reason (redacted): never a fallback."""
    require((BIN / "ghapp").exists(), "factory/bin/ghapp is missing, so the Factory GitHub App can't be used")
    client = HERE.broker_client()
    sock = os.path.expanduser(str(setting(CONFIG, "github.app.broker")))
    try:
        res = client.request(sock, op, repo=app_repo(), **payload)
    except client.BrokerError as e:
        raise Refused(f"The Factory GitHub App couldn't {op.replace('_', ' ')}: {e}")
    if not isinstance(res, dict) or not res.get("ok"):
        why = client.redact(str((res or {}).get("error") if isinstance(res, dict) else res))
        raise Refused(f"The Factory GitHub App refused to {op.replace('_', ' ')}: {why}")
    return res


def mark_ready(job):
    """Take the PR out of draft. Returns a note for the escalation if that failed."""
    try:
        if APP_MODE:
            app_call("ready", pr=job["pr"])
        else:
            gh("pr", "ready", str(job["pr"]))
    except Refused as e:
        return f"\n\nThe PR is still a draft: {e}"
    return ""


FAILED_CHECK = {"failure", "cancelled", "timed_out", "action_required", "startup_failure", "stale", "error"}


def github_checks(job, head):
    """(green, pending or failed, why, checks) for GitHub's checks on one commit. No check at all
    counts as pending, and so does one named in github.required_checks that hasn't reported."""
    repo = repo_name()
    runs = gh_json("api", f"repos/{repo}/commits/{head}/check-runs?per_page=100").get("check_runs") or []
    statuses = gh_json("api", f"repos/{repo}/commits/{head}/status").get("statuses") or []
    checks = [{"name": r.get("name"), "url": r.get("html_url"),
               "state": "pending" if r.get("status") != "completed" else
               "failed" if r.get("conclusion") in FAILED_CHECK else "passed"} for r in runs]
    checks += [{"name": s.get("context"), "url": s.get("target_url"),
                "state": {"success": "passed", "pending": "pending"}.get(s.get("state"), "failed")} for s in statuses]
    there = {c["name"] for c in checks}
    checks += [{"name": n, "url": None, "state": "pending"} for n in setting(CONFIG, "github.required_checks") if n not in there]
    for state, text in (("failed", "GitHub's checks didn't pass on"), ("pending", "Waiting for GitHub's checks on")):
        names = [c["name"] for c in checks if c["state"] == state]
        if names or (state == "pending" and not checks):
            return state, f"{text} {head[:7]}: {', '.join(names) or 'none has started yet'}", checks
    return "green", "", checks
