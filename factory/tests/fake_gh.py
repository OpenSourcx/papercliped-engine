#!/usr/bin/env python3
"""A stand-in for the GitHub CLI, for factory tests. Never talks to GitHub.

State is $FAKE_GH_DIR/state.json; every call is logged to calls.jsonl. The PR's
head is read from the fixture's bare origin, so a push changes it like on GitHub.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

DIR = Path(os.environ["FAKE_GH_DIR"])
STATE = DIR / "state.json"


def load():
    return json.loads(STATE.read_text())


def save(state):
    STATE.write_text(json.dumps(state, indent=2))


def out(obj):
    print(obj if isinstance(obj, str) else json.dumps(obj))
    sys.exit(0)


def fail(msg, code=1):
    print(msg, file=sys.stderr)
    sys.exit(code)


def head_of(state, pr):
    branch = state["prs"][pr]["branch"]
    res = subprocess.run(["git", "--git-dir", state["origin"], "rev-parse", f"refs/heads/{branch}"],
                         capture_output=True, text=True)
    return res.stdout.strip()


def main(args):
    with open(DIR / "calls.jsonl", "a") as log:
        log.write(json.dumps(args) + "\n")
    state = load()
    repo = state["repo"]
    if args[:2] == ["api", "user"]:
        out(state["login"])
    if args[:2] == ["repo", "view"]:
        out(repo)
    if args and args[0] == "api":
        path = args[1]
        if path == f"repos/{repo}/collaborators/{state['login']}/permission":
            role = state["role"]
            out({"permission": "admin" if role in {"admin", "maintain"} else role, "role_name": role})
        if path.startswith(f"repos/{repo}/branches/") and path.endswith("/required_status_checks"):
            if not state.get("required"):
                fail("gh: Not Found (HTTP 404)")
            out({"contexts": state["required"]})
        if path.startswith(f"repos/{repo}/commits/"):
            sha = path.split("/")[4]
            entry = state.get("checks", {}).get(sha, state.get("default_checks", {"runs": [], "statuses": []}))
            if "/check-runs" in path:
                out({"total_count": len(entry["runs"]), "check_runs": entry["runs"]})
            if path.endswith("/status"):
                out({"state": "success", "statuses": entry.get("statuses", [])})
        fail(f"fake gh: no such api path {path}")
    if args[:2] == ["issue", "list"]:
        out(state.get("issues", [{"number": 84, "title": "Fix the thing"}]))
    if args[:2] == ["pr", "view"]:
        pr = args[2]
        p = state["prs"][pr]
        out({"state": p["state"], "headRefOid": head_of(state, pr), "isDraft": p.get("isDraft", False),
             "number": int(pr)})
    if args[:2] == ["pr", "ready"]:
        state["prs"][args[2]]["isDraft"] = False
        save(state)
        out("")
    if args[:2] == ["pr", "merge"]:
        pr = args[2]
        p = state["prs"][pr]
        sha = args[args.index("--match-head-commit") + 1] if "--match-head-commit" in args else None
        if "--admin" in args or "--auto" in args:
            fail("fake gh: the factory must not bypass or queue merges")
        if state.get("refuse_merge"):
            fail(state["refuse_merge"])
        if p["state"] != "OPEN":
            fail(f"Pull request #{pr} is not open")
        if sha != head_of(state, pr):
            fail("Head branch was modified. Review and try the merge again.")
        p["state"] = "MERGED"
        state.setdefault("merges", []).append({"pr": pr, "sha": sha, "args": args})
        save(state)
        out(f"Merged pull request #{pr}")
    if args[0] in {"pr", "issue"} and args[1] in {"comment", "edit", "close"}:
        out("")
    fail(f"fake gh: unhandled {args}")


if __name__ == "__main__":
    main(sys.argv[1:])
