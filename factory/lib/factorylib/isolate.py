"""Keep Factory's agents apart from what decides a merge, when github.auth is "app".

The Factory GitHub App broker answers only coordinator accounts (its own
allowed_uids) and refuses agent accounts (its worker_uids) and containers. That
is only worth something if the agents really run as another account, can't
reach the broker, and can't change what the coordinator trusts: Factory's own
code and config, the gate script, the agent definitions, the repository's git
config and hooks, and the approval store. This file checks all of that before
the coordinator does anything as the App, and gives the wrapper agents run in.

  factory/bin/isolate check      the checks, as JSON (exit 1 if any fails)

config.json, github.app:
  worker_user   the account agents run as (required in app mode; never the
                coordinator, never root)
  worker_exec   how to run a command as it, "{user}" filled in
                (default: ["sudo", "-n", "-u", "{user}", "--"])
  approvals     the approval store, outside the repo and owned by the
                coordinator alone (default: ~/.factory/approvals)

What it checks, failing closed with the reason:
  - it isn't running inside an agent session (Claude Code, Codex, or a Factory
    agent run): merges as the App are started by the coordinator, from the
    board or a terminal, never by an agent;
  - worker_user exists, isn't root and isn't this account;
  - worker_exec really runs commands as worker_user (it asks `id -u`);
  - the approval store is a real folder this account owns, with no access for
    anyone else, and no folder above it is writable by others;
  - run as worker_user, a probe can't write factory/bin, config.json,
    checks.sh, .claude/agents, .git/config, .git/hooks or any folder above
    them (which would let it swap them), can't read or write the approval
    store, and can't open the broker socket.

Git, run by the coordinator on an agent's worktree, goes through safe_git():
the git directories are pinned (a worktree's .git file and its commondir are
the agent's to rewrite), hooks, fsmonitor, pagers and ext:: transports are
off, so nothing in the worktree runs as the coordinator.
"""

import json
import os
import pwd
import stat
import subprocess
import sys
from pathlib import Path

from factorylib.install import HERE
from factorylib.schema import default, setting

AGENT_MARKERS = ("CLAUDECODE", "AI_AGENT", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX", "CODEX_SANDBOX_NETWORK_DISABLED",
                 "CODEX_THREAD_ID", "FACTORY_AGENT")
SAFE_GIT = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.pager=cat",
            "-c", "protocol.ext.allow=never", "-c", "core.sshCommand=ssh", "-c", "diff.external=",
            "-c", "uploadpack.packObjectsHook="]

# Run as the worker: which of these can it write or read, and can it reach the socket?
PROBE = r"""
import json, os, socket, sys
a = json.loads(sys.argv[1])
out = {"uid": os.getuid(), "writable": [], "readable": [], "socket": "refused"}
for p in a["write"]:
    if os.path.lexists(p) and os.access(p, os.W_OK, follow_symlinks=False):
        out["writable"].append(p)
for p in a["read"]:
    if os.path.lexists(p) and (os.access(p, os.R_OK) or os.access(p, os.X_OK)):
        out["readable"].append(p)
if a.get("socket"):
    try:
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(3)
        s.connect(a["socket"])
        s.close()
        out["socket"] = "open"
    except PermissionError:
        out["socket"] = "refused"
    except OSError as e:
        out["socket"] = "unreachable: " + (e.strerror or str(e))
print(json.dumps(out))
"""


def worker_exec(config):
    """The wrapper that runs a command as the worker account, or None if it isn't set up."""
    app = setting(config, "github.app")
    user = str(app["worker_user"])
    if not user:
        return None
    raw = app["worker_exec"] or default("github.app.worker_exec")
    if not isinstance(raw, list) or not raw or not all(isinstance(x, str) and x for x in raw):
        return None
    return [x.replace("{user}", user) for x in raw]


def approvals_dir(config, repo_name):
    root = Path(os.path.expanduser(str(setting(config, "github.app.approvals"))))
    return root / repo_name.replace("/", "__")


def in_agent_session(env=None):
    env = os.environ if env is None else env
    return [k for k in AGENT_MARKERS if env.get(k)]


def trusted_paths(repo):
    """What the coordinator trusts in the checkout: Factory's code, config, gate,
    agent definitions and git's own config and hooks."""
    repo = Path(repo)
    factory = repo / "factory"
    paths = [factory / "bin", factory / "config.json", factory / "checks.sh", factory / "MANIFEST",
             repo / ".claude" / "agents", repo / ".git" / "config", repo / ".git" / "hooks"]
    bin_dir = factory / "bin"
    if bin_dir.is_dir():
        paths += sorted(bin_dir.iterdir())
    lib = factory / "lib"
    if lib.is_dir():
        paths += [lib, *sorted(lib.rglob("*"))]
    hooks = repo / ".git" / "hooks"
    if hooks.is_dir():
        paths += sorted(hooks.iterdir())
    agents = repo / ".claude" / "agents"
    if agents.is_dir():
        paths += sorted(agents.iterdir())
    out, seen = [], set()
    for p in paths:
        # a folder above that the worker can write lets it rename the file away and put its own
        for q in [p, *[a for a in p.parents if a == repo or repo in a.parents]]:
            if str(q) not in seen:
                seen.add(str(q))
                out.append(str(q))
    return out


def own_private_dir(path, uid):
    """Problems with the approval store: a real folder `uid` owns, no access for
    others, and no folder above it writable by anyone but its owner (root's
    sticky /tmp is fine)."""
    problems = []
    path = Path(path)
    try:
        st = os.lstat(path)
    except OSError:
        return [f"the approval store {path} doesn't exist (Factory makes it when it saves an approval)"]
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        problems.append(f"the approval store {path} must be a real folder, not a link")
    if st.st_uid != uid:
        problems.append(f"the approval store {path} belongs to uid {st.st_uid}, not this account ({uid})")
    if st.st_mode & 0o077:
        problems.append(f"the approval store {path} is open to others (mode {oct(st.st_mode & 0o777)}); chmod 700 it")
    for d in path.resolve().parents:
        try:
            ds = os.stat(d)
        except OSError:
            continue
        if ds.st_uid not in (0, uid):
            problems.append(f"the folder {d} above the approval store belongs to uid {ds.st_uid}")
        elif ds.st_mode & 0o022 and not (ds.st_mode & stat.S_ISVTX and ds.st_uid == 0):
            problems.append(f"the folder {d} above the approval store is writable by others")
    return problems


def ensure_store(path):
    """Make the approval store (and the folder above it) private when Factory creates
    them. A store that already exists is left as it is, so a loose one is refused by
    own_private_dir instead of quietly tightened: something may have changed it."""
    path = Path(path)
    for d in (path.parent, path):
        if not os.path.lexists(d):
            d.mkdir(parents=True, mode=0o700)
            os.chmod(d, 0o700)
    return path


def check(repo, config, repo_name, socket_path=None, env=None, run=subprocess.run):
    """Everything app mode needs before the coordinator acts as the App. Returns
    (problems, facts). No problems means the agents are kept apart."""
    problems, facts = [], {"coordinator_uid": os.getuid()}
    markers = in_agent_session(env)
    if markers:
        problems.append("this is running inside an agent session (" + ", ".join(markers) + "); the Factory GitHub "
                        "App is used only by the coordinator account, from the board or a terminal outside any "
                        "agent")
    user = str(setting(config, "github.app.worker_user"))
    wrapper = worker_exec(config)
    if not user:
        problems.append("config.json github.app.worker_user isn't set: agents must run as their own account in app "
                        "mode, so they can't reach the broker or change approvals")
        return problems, facts
    if wrapper is None:
        problems.append("config.json github.app.worker_exec must be a list of words, like "
                        "[\"sudo\", \"-n\", \"-u\", \"{user}\", \"--\"]")
        return problems, facts
    try:
        wuid = pwd.getpwnam(user).pw_uid
    except KeyError:
        problems.append(f"the worker account {user!r} doesn't exist on this machine")
        return problems, facts
    facts.update(worker_user=user, worker_uid=wuid, worker_exec=wrapper)
    if wuid == 0:
        problems.append(f"the worker account {user!r} is root; agents must run as an unprivileged account")
    if wuid == os.getuid():
        problems.append(f"the worker account {user!r} is this coordinator account (uid {wuid}); a shared account "
                        "can't be told apart from its agents")
    if problems:
        return problems, facts
    store = approvals_dir(config, repo_name)
    facts["approvals"] = str(store)
    try:
        ensure_store(store)
    except OSError as e:
        problems.append(f"can't make the approval store {store}: {e.strerror}")
    problems += own_private_dir(store, os.getuid())
    try:
        res = run(wrapper + ["id", "-u"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        got = res.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        res, got = None, ""
        problems.append(f"worker_exec {' '.join(wrapper)} couldn't run: {e}")
    if res is not None and (res.returncode != 0 or got != str(wuid)):
        problems.append(f"worker_exec {' '.join(wrapper)} didn't run as {user} (uid {wuid}): "
                        + ((res.stderr or res.stdout).strip()[-200:] or f"it answered {got!r}")
                        + ". For sudo, the coordinator needs a NOPASSWD rule for this account only")
        return problems, facts
    if res is None:
        return problems, facts
    probe = {"write": trusted_paths(repo) + [str(store)], "read": [str(store)],
             "socket": str(socket_path) if socket_path else None}
    try:
        res = run(wrapper + [sys.executable, "-I", "-c", PROBE, json.dumps(probe)], capture_output=True, text=True,
                  timeout=60, stdin=subprocess.DEVNULL, cwd="/")
        seen = json.loads(res.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as e:
        problems.append(f"the isolation probe couldn't run as {user}: {e}")
        return problems, facts
    if seen.get("uid") != wuid:
        problems.append(f"the isolation probe ran as uid {seen.get('uid')}, not {user} ({wuid})")
    if seen.get("writable"):
        problems.append(f"the worker account {user} can change what the coordinator trusts: "
                        + ", ".join(seen["writable"][:8]) + ("…" if len(seen["writable"]) > 8 else "")
                        + ". Make them belong to the coordinator with no write access for the worker")
    if seen.get("readable"):
        problems.append(f"the worker account {user} can open the approval store {store}")
    if socket_path and seen.get("socket") == "open":
        problems.append(f"the worker account {user} can open the broker socket {socket_path}; keep it out of the "
                        "broker's socket_group")
    facts["probe"] = seen
    return problems, facts


def safe_git(worktree, common_dir, args):
    """`git args…` for the coordinator on an agent's worktree, as (argv, env): the
    git directories pinned and every way for the worktree to run code switched off."""
    worktree = Path(worktree)
    common = Path(common_dir)
    gitdir = common / "worktrees" / worktree.name
    if not gitdir.is_dir():  # the main checkout itself
        gitdir = common
    keep = ("GIT_AUTHOR_", "GIT_COMMITTER_", "GIT_SSH_COMMAND")  # who commits, and how you push
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k.startswith(keep)}
    env.update(GIT_DIR=str(gitdir), GIT_COMMON_DIR=str(common), GIT_WORK_TREE=str(worktree),
               GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
    return ["git", *SAFE_GIT, *args], env


def main(argv):
    if argv[:1] != ["check"]:
        print(__doc__.strip())
        return 0 if argv[:1] in ([], ["-h"], ["--help"]) else 2
    repo = HERE.repo
    config = json.loads((repo / "factory" / "config.json").read_text())
    sock = os.path.expanduser(str(setting(config, "github.app.broker"))) or None
    problems, facts = check(repo, config, str(setting(config, "github.repo") or "unknown/unknown"), sock)
    print(json.dumps({"ok": not problems, "problems": problems, **facts}, indent=2, default=str))
    return 0 if not problems else 1
