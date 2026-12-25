"""Every setting in factory/config.json, in one place: its type, its default, what it does and who uses it.

    setting(config, "runner.enabled")   the value; the default when the key is missing or null
    setting(config, "adaptive")         a whole section, with its defaults filled in
    written(config, "roles")            what the file itself says, or None
    default("ports.base")               the default alone
    problems(config)                    what is wrong with the values, each naming its key and the fix
    unknown(config)                     keys Factory doesn't know: they are kept, and reported
    SETTINGS                            every Setting, by its key; `*` stands for a name you choose
    described(), table()                the same for the settings window and for docs/SETTINGS.md

Code reads settings through this module only, and tests/test_schema.py holds the code, factory/config.json
and docs/SETTINGS.md to it. To add a setting, add it here first.
"""

import copy
import difflib
import json
from typing import Any, NamedTuple

LEFT_OUT = object()  # what a new project's config.json has for a setting it doesn't mention
SAME = object()


class Setting(NamedTuple):
    kind: Any           # a name in KINDS, or a tuple of the words it may be
    default: Any        # what Factory uses when the key isn't there
    about: str
    owner: str          # the module that acts on it; "" when nothing does
    start: Any = SAME   # what a new project's config.json has, when it isn't the default
    null: Any = SAME    # what null means, when it isn't the default


def number(kinds, low):
    return lambda v: isinstance(v, kinds) and not isinstance(v, bool) and v >= low


def names(v):
    return isinstance(v, list) and all(isinstance(x, str) and x for x in v)


# kind: (whether a value fits, what to say when it doesn't)
KINDS = {
    "true or false": (lambda v: isinstance(v, bool), "is true or false"),
    "text": (lambda v: isinstance(v, str), "is text, in quotes"),
    "text, or empty": (lambda v: isinstance(v, str), "is text, in quotes"),
    "whole number, 0 or more": (number(int, 0), "must be a whole number of 0 or more"),
    "whole number, 1 or more": (number(int, 1), "must be a whole number of 1 or more"),
    "number, 0 or more": (number((int, float), 0), "must be a number of 0 or more"),
    "list": (names, 'is a list of names, like ["one", "two"]'),
    "model or models": (lambda v: isinstance(v, str) or names(v) and bool(v),
                        "must be a model, like claude:sonnet, or a list of them"),
    "anything": (lambda v: isinstance(v, dict), "must be an object"),
}
ON, TEXT, ROOT, WHOLE, COUNT, NUMBER, LIST, MODEL, ANY = KINDS
GUARDED = [".github/*", "deploy/*", "infra/*", "*migrations/*", "factory/checks.sh", "factory/config.json"]
SHARED = ["CHANGELOG*", "*/CHANGELOG*", "package-lock.json", "*/package-lock.json", "yarn.lock", "pnpm-lock.yaml",
          "poetry.lock", "uv.lock", "Cargo.lock", "go.sum", "Gemfile.lock", "composer.lock"]
OLD_NAMES = {"backups.drive": "backups.rclone"}  # read when the new name isn't there

SETTINGS = {
    "repo.visibility": Setting(("auto", "public", "private"), "auto", "Whether the repository is public; auto asks GitHub.", "repoprivacy"),
    "repo.track_config": Setting(ON, True, "Keep config.json in git, in a private repository.", "repoprivacy"),
    "concurrency": Setting(COUNT, 1, "How many jobs run at once.", "claims", 3),
    "runner.enabled": Setting(ON, True, "Let the Runner work on jobs with no AI session open.", "claims"),
    "runner.watch_issues": Setting(ON, False, "Start labelled issues and answered questions by itself while the board runs.", "boardworkers"),
    "runner.heartbeat_seconds": Setting(COUNT, 15, "How often a worker says it is still there.", "claims"),
    "runner.stale_after_seconds": Setting(COUNT, 90, "How long a silent worker keeps its job.", "claims"),
    "max_rounds": Setting(COUNT, 3, "Build rounds before a job asks you.", "moves"),
    "base_branch": Setting(TEXT, None, "The branch jobs start from and merge into. Required.", "project", "main"),
    "release_branch": Setting(TEXT, "", "A branch no job may target: only a person's separate release updates it.", "worktrees", LEFT_OUT),
    "merge_method": Setting(("merge", "squash", "rebase"), "merge", "How a pull request is merged.", "merging"),
    "merging": Setting(ON, True, "false: Factory never merges here; the project's own release process does.", "project"),
    "job_ids": Setting(("count", "issue"), "count", "issue: a job's number is its issue's number.", "job"),
    "accept.agents": Setting(ON, True, "false: only the board, or you typing the head at a terminal, accepts a merge.", "answers"),
    "accept.roles": Setting(LIST, [], "GitHub roles that may accept, like [\"admin\", \"maintain\"].", "answers"),
    "github.auth": Setting(("gh", "app"), "gh", "gh: your own GitHub login. app: the Factory GitHub App.", "project"),
    "github.repo": Setting(TEXT, "", "owner/name, when it can't be read from the origin remote.", "github"),
    "github.auto_merge": Setting(ON, False, "With the App, merge by itself once every check passes.", "merging"),
    "github.app.broker": Setting(TEXT, "", "The App broker's socket.", "github", "~/.factory/ghapp/broker.sock"),
    "github.app.worker_user": Setting(TEXT, "", "The account agents run as, apart from yours.", "isolate"),
    "github.app.worker_exec": Setting(LIST, ["sudo", "-n", "-u", "{user}", "--"], "The command that runs a program as that account.", "isolate"),
    "github.app.approvals": Setting(TEXT, "~/.factory/approvals", "Where approvals are kept, out of agents' reach.", "isolate"),
    "github.app.act_as_app": Setting(ON, False, "Post comments and labels as the App.", "project"),
    "github.app.delivery_store": Setting(TEXT, "", "Protected bare group delivery repository (absolute path).", "delivery_store"),
    "github.app.publish_mirror": Setting(TEXT, "", "A bare repository the broker pushes from.", "project"),
    "github.app.commit_identity.name": Setting(TEXT, "", "The App's name on commits.", "worktrees"),
    "github.app.commit_identity.email": Setting(TEXT, "", "The App's email on commits.", "worktrees"),
    "github.approve_with": Setting(("factory", "review"), "factory", "review: guarded work needs an approver's GitHub review of the exact head.", "project"),
    "github.approvers": Setting(LIST, [], "Logins whose review counts; never the pull request's own author.", "approvals"),
    "github.wait_for_checks": Setting(ON, False, "With your own login, wait for GitHub's checks before merging.", "merging"),
    "github.required_checks": Setting(LIST, [], "Checks that must have reported; the rest must not have failed.", "github"),
    "github.guarded_paths": Setting(LIST, GUARDED, "Changing one of these makes the work guarded: it needs an extra approval.", "project"),
    "group_delivery.required_checks": Setting(LIST, ["checks", "review-code"], "What must pass on a delivery group's combined branch.", "groupstatus", LEFT_OUT),
    "groups.writers": Setting(LIST, ["local", "agent:orchestrator"], "Who may change a task group.", "groupstore", LEFT_OUT),
    "groups.approvers": Setting(LIST, ["local"], "Who may approve a group's start.", "groupstore", LEFT_OUT),
    "groups.closers": Setting(LIST, ["local", "tailnet:*"], "Who may close a group.", "groupstore", LEFT_OUT),
    "mcp.agents": Setting(LIST, [], "Agents that may file work through the MCP server, like [\"agent:orchestrator\"].", "mcpactions", LEFT_OUT),
    "merge.poll_approved_checks": Setting(ON, False, "The older name of github.wait_for_checks, for the board only.", "boardworkers", LEFT_OUT),
    "labels.queue": Setting(TEXT, "factory", "The issue label that queues work.", "job"),
    "labels.needs_info": Setting(TEXT, "factory:needs-info", "The label for an issue that waits on its author.", "transitions"),
    "labels.needs_human": Setting(TEXT, "factory:needs-human", "The label for an issue that waits on you.", "transitions"),
    "roles.*": Setting(MODEL, {}, "The models each role uses, first choice first.", "models"),
    "routing.*.*": Setting(MODEL, {}, "The reviewers for each risk (low, medium, high), and their models.", "route"),
    "surface_reviewers.*.*": Setting(MODEL, {}, "Reviewers added when a job touches a surface (ui, security).", "route"),
    "job_types.*.about": Setting(TEXT, "", "What this type of job is for.", "jobtypes"),
    "job_types.*.delivery": Setting(("pull-request", "group"), None, "How it must ship: its own pull request, or its delivery group's.", "jobtypes"),
    "job_types.*.target_branch": Setting(TEXT, "", "The branch it targets, when it isn't base_branch.", "jobtypes"),
    "job_types.*.after": Setting(LIST, [], "Job types whose unfinished jobs it waits for.", "jobtypes"),
    "job_types.*.roles.*": Setting(MODEL, {}, "Its models for spec-writer, builder or approver.", "jobtypes"),
    "job_types.*.reviewers.*": Setting(MODEL, {}, "Reviewers it adds to the routed ones; it never replaces one.", "jobtypes"),
    "job_types.*.checks.*": Setting(TEXT, {}, "Commands the gate also runs, after checks.sh; a failure fails the gate.", "jobtypes"),
    "job_types.*.optional_checks.*": Setting(TEXT, {}, "Commands the gate also runs and reports, without failing.", "jobtypes"),
    "merge_queue.enabled": Setting(ON, False, "Merge accepted jobs one at a time, each tested on the latest base.", "merging"),
    "merge_queue.stale_claim_seconds": Setting(COUNT, 900, "When a worker stopped mid-merge gives the turn back.", "queuestore"),
    "merge_queue.max_attempts": Setting(COUNT, 3, "Tries before a queued job asks you.", "mergequeue"),
    "merge_queue.mutations": Setting(("github-app",), "github-app", "Who merges: only the App; the queue never uses a personal sign-in.", "queueapp"),
    "merge_queue.shared_paths": Setting(LIST, SHARED, "Files many jobs touch, so their merges take turns.", "queuestore"),
    "github_app.enabled": Setting(ON, False, "Let the merge queue use the App's token.", "queueapp"),
    "github_app.token_env": Setting(TEXT, "", "The variable that holds the App's token.", "queueapp", "FACTORY_APP_TOKEN"),
    "github_app.token_command": Setting(LIST, [], "A command that prints the App's token.", "queueapp", LEFT_OUT),
    "protected_paths": Setting(LIST, ["factory/checks.sh", "factory/config.json"], "The gate fails a job that changes one of these.", "gate"),
    "skills.*": Setting(LIST, {}, "Skills a role always gets, as name or name:level.", "prompts"),
    "skill_choice.*": Setting(LIST, {}, "Reviewed skills a role may load when one fits, as aihero:tdd@6634aff. `factory/bin/skill list` shows them.", "skillcatalog"),
    "permissions": Setting(("sandboxed", "bypass"), "sandboxed", "sandboxed: agents never ask, and Codex stays sandboxed. bypass: agents never ask.", "provider"),
    "budget.per_job_usd": Setting(NUMBER, None, "Between-attempt spending threshold in dollars; null disables it.", "spending", 10.0),
    "memory.enabled": Setting(ON, True, "Learn from finished jobs and brief agents.", "memaccess"),
    "memory.brief_chars": Setting(COUNT, 4000, "The longest brief an agent gets.", "brief"),
    "memory.max_entries": Setting(COUNT, 300, "Lessons kept.", "lessons"),
    "memory.recurring_after": Setting(COUNT, 2, "Times a finding is seen before everyone hears of it.", "brief"),
    "memory.stale_days": Setting(WHOLE, 120, "Days before an unused lesson is dropped.", "lessons"),
    "memory.provider": Setting(("local", "honcho"), "local", "Where project notes are kept.", "memaccess"),
    "memory.fallback": Setting(("local", "none"), "local", "Keep notes here when Honcho can't be reached, or don't.", "memaccess", LEFT_OUT),
    "memory.honcho.base_url": Setting(TEXT, "https://honcho.kpnsolute.com", "The Honcho server.", "memaccess"),
    "memory.honcho.mcp_url": Setting(TEXT, "https://mcp.kpnsolute.com/mcp", "Its MCP address, for your own Claude Code; jobs don't use it.", ""),
    "memory.honcho.workspace": Setting(TEXT, "", "This project's own workspace.", "memaccess"),
    "memory.honcho.peer": Setting(TEXT, "factory", "The name Factory writes as.", "memaccess"),
    "memory.honcho.session": Setting(TEXT, "factory-memory", "The session it writes in.", "memaccess"),
    "memory.honcho.api_key_env": Setting(TEXT, "HONCHO_API_KEY", "The name of the variable that holds the key, never the key.", "memaccess"),
    "memory.honcho.timeout_s": Setting(NUMBER, 5, "Seconds to wait for the server.", "memaccess"),
    "memory.honcho.cooldown_s": Setting(NUMBER, 300, "Seconds to leave it alone after a failure.", "memaccess"),
    "memory.honcho.recall_limit": Setting(COUNT, 5, "Notes fetched for a job.", "sharednotes"),
    "memory.honcho.share": Setting(LIST, ["note", "job-note", "lesson"], "What is sent: note, job-note, lesson, finding, gate, feedback.", "sharednotes", null=[]),
    "adaptive.enabled": Setting(ON, True, "Fit the models to each job.", "stepup"),
    "adaptive.roles": Setting(LIST, ["builder"], "Roles that may move to a stronger model.", "stepup"),
    "adaptive.by_risk.*.*": Setting(MODEL, {}, "A role's models for one risk.", "route"),
    "adaptive.by_size.*.*": Setting(MODEL, {}, "A role's models for one size (small, medium, large).", "route"),
    "adaptive.step_up.*": Setting(TEXT, {"claude:haiku": "claude:sonnet", "claude:sonnet": "claude:opus"}, "The stronger model after each model.", "stepup", null={}),
    "adaptive.step_up_after_failed_rounds": Setting(WHOLE, 1, "Failed rounds before the builder steps up; 0 for never.", "stepup"),
    "adaptive.max_steps": Setting(WHOLE, 2, "The most steps up in one job.", "stepup"),
    "adaptive.learn_from_history": Setting(ON, True, "Step up a model that often failed here.", "stepup"),
    "adaptive.history_min_rounds": Setting(COUNT, 4, "Rounds needed before history counts.", "stepup"),
    "adaptive.history_fail_rate": Setting(NUMBER, 0.6, "The share of failed rounds that counts as often.", "stepup"),
    "adaptive.history_window": Setting(COUNT, 10, "How many recent rounds are looked at.", "stepup"),
    "adaptive.budget_share_limit": Setting(NUMBER, 0.75, "Stop stepping up once this share of the budget is spent.", "stepup"),
    "providers.*.type": Setting(("claude", "codex-cli", "opencode-cli", "aider-cli", "openai-chat", "custom"), "", "What kind of provider it is.", "providers"),
    "providers.*.bin": Setting(TEXT, "", "Its program, when it isn't the usual one.", "agentcli"),
    "providers.*.command": Setting(LIST, [], "For custom: the command to run.", "agentcli"),
    "providers.*.args": Setting(LIST, [], "Extra arguments for its program.", "provider_codex"),
    "providers.*.env.*": Setting(TEXT, {}, "Variables to set, each named after the key that holds it.", "agentcli"),
    "providers.*.timeout_s": Setting(NUMBER, None, "Seconds one run may take.", "agentcli"),
    "providers.*.permissions": Setting(("sandboxed", "bypass"), None, "This provider's own `permissions`.", "provider"),
    "providers.*.sandbox_read": Setting(TEXT, None, "Codex's sandbox for roles that only read.", "provider_codex"),
    "providers.*.sandbox_write": Setting(TEXT, None, "Codex's sandbox for roles that write.", "provider_codex"),
    "providers.*.approval_policy": Setting(TEXT, None, "Codex's approval policy.", "provider_codex"),
    "providers.*.base_url": Setting(TEXT, "", "An OpenAI-compatible API's address.", "provider_chat"),
    "providers.*.api_key_env": Setting(TEXT, None, "The name of the variable that holds its key.", "provider_chat"),
    "providers.*.headers.*": Setting(TEXT, {}, "Extra headers for its requests.", "provider_chat"),
    "providers.*.extra_body": Setting(ANY, {}, "Extra fields for its requests, sent as they are.", "provider_chat"),
    "providers.*.max_tokens": Setting(COUNT, None, "The longest answer to ask for.", "provider_chat"),
    "providers.*.free": Setting(ON, False, "Its runs cost nothing.", "provider_chat"),
    "providers.*.openrouter": Setting(ON, False, "Treat it as OpenRouter: list its models and prices.", "openrouter"),
    "ports.base": Setting(COUNT, 5100, "The first port a job's own server may use.", "runner"),
    "ports.step": Setting(COUNT, 10, "Ports between two jobs.", "runner"),
    "prices_usd_per_mtok.*.input": Setting(NUMBER, None, "Dollars for a million tokens in.", "models"),
    "prices_usd_per_mtok.*.output": Setting(NUMBER, None, "Dollars for a million tokens out.", "models"),
    "prices_usd_per_mtok.*.cache_read": Setting(NUMBER, None, "Dollars for a million tokens read from the cache.", "models"),
    "prices_usd_per_mtok.*.cache_write_5m": Setting(NUMBER, None, "Dollars for a million tokens cached for 5 minutes.", "jobstore"),
    "prices_usd_per_mtok.*.cache_write_1h": Setting(NUMBER, None, "Dollars for a million tokens cached for an hour.", "jobstore"),
    "prices_usd_per_mtok.*.source": Setting(TEXT, None, "openrouter: Factory keeps this price up to date.", "openrouter"),
    "prices_usd_per_mtok.*.synced": Setting(TEXT, None, "When it did.", "openrouter"),
    "output.style": Setting(TEXT, "full", "How agents write, a name in factory/styles.json.", "jobcontext"),
    "output.by_role.*": Setting(TEXT, {}, "A style for one role.", "jobcontext"),
    "backups.enabled": Setting(ON, False, "Copy jobs somewhere else when they finish or wait on you.", "jobcontext"),
    "backups.to": Setting(("composio", "rclone", "repo", "drive"), "composio", "Where to (drive is the older name of rclone).", "backup"),
    "backups.composio.user_id": Setting(TEXT, "", "Kept from older versions; not used.", ""),
    "backups.composio.auth_config_id": Setting(TEXT, "", "Kept from older versions; not used.", ""),
    "backups.composio.connected_account_id": Setting(TEXT, "", "The Google Drive account to use.", "composio"),
    "backups.composio.project": Setting(TEXT, "", "The project's folder, when it isn't the repository's name.", "drivecomposio", LEFT_OUT),
    "backups.composio.folder": Setting(TEXT, "factory-backups", "The folder in Drive.", "composio"),
    "backups.rclone.remote": Setting(TEXT, "gdrive", "The rclone remote.", "driverclone"),
    "backups.rclone.folder": Setting(ROOT, "factory-backups", "The folder there; empty for the top.", "driverclone"),
    "backups.rclone.project": Setting(TEXT, "", "The project's folder, when it isn't the repository's name.", "driverclone", LEFT_OUT),
    "backups.repo.branch": Setting(TEXT, "factory-jobs", "The branch that holds job backups.", "backupbranch"),
    "backups.repo.push": Setting(ON, True, "Push that branch.", "backupbranch"),
}


def branches():
    """SETTINGS as sections: {"runner": {"enabled": Setting, ...}, "roles": {"*": Setting}, ...}."""
    root = {}
    for key, one in SETTINGS.items():
        *way, last = key.split(".")
        at = root
        for part in way:
            at = at.setdefault(part, {})
        at[last] = one
    return root


TREE = branches()


def under(tree, part):
    """The Setting or section one step down, or None when Factory knows none."""
    return tree.get(part, tree.get("*")) if isinstance(tree, dict) else None


def value_at(config, key):
    for part in key.split("."):
        if not isinstance(config, dict) or part not in config:
            return SAME
        config = config[part]
    return config


def written(config, key):
    """What the file itself says, or None: for telling a choice from a default."""
    value = value_at(config, key)
    return None if value is SAME else value


def default(key):
    return copy.deepcopy(SETTINGS[key].default)


def setting(config, key):
    """The value of a key in SETTINGS, or a section or map of them. KeyError for a key Factory doesn't have."""
    tree = TREE
    for part in key.split("."):
        tree = under(tree, part)
        if tree is None:
            raise KeyError(f"{key} isn't in factorylib/schema.py")
    if isinstance(tree, dict) and "*" not in tree:
        return {name: setting(config, f"{key}.{name}") for name in tree}
    for old, new in OLD_NAMES.items():
        if key.startswith(new + ".") and value_at(config, new) in (SAME, None, {}):
            key = old + key[len(new):]
    value, one = value_at(config, key), tree.get("*") if isinstance(tree, dict) else tree
    if isinstance(tree, dict):  # a map whose names you choose
        if value is SAME and isinstance(one, Setting):
            return copy.deepcopy(one.default)
        return value if isinstance(value, dict) else {}
    if value is None and one.null is not SAME:
        return copy.deepcopy(one.null)
    if value is SAME or value is None or (value == "" and one.kind is TEXT):
        return copy.deepcopy(one.default)
    return value


def fits(one, value):
    return value in one.kind if isinstance(one.kind, tuple) else KINDS[one.kind][0](value)


def fix(one):
    """What to say about a value that doesn't fit."""
    if not isinstance(one.kind, tuple):
        return KINDS[one.kind][1]
    *others, last = one.kind
    return f"is {', '.join(others)} or {last}" if others else f"must be {last}"


def walk(config, tree=TREE, way=()):
    """(its path, Setting or section or None when unknown, value) of everything the file has."""
    for part, value in config.items():
        path = (*way, part)
        old = OLD_NAMES.get(".".join(path))
        known = under(under(TREE, old.split(".")[0]), old.split(".")[1]) if old else under(tree, part)
        if known is None and part.startswith("_"):
            continue  # a comment
        yield ".".join(path), known, value
        if isinstance(known, dict) and isinstance(value, dict):
            yield from walk(value, known, path)


def problems(config):
    """Null always means the default, so it always fits."""
    out = []
    for key, known, value in walk(config):
        if value is None or known is None:
            continue
        if isinstance(known, dict):
            if not isinstance(value, dict):
                out.append(f"{key} must be an object")
        elif not fits(known, value):
            out.append(f"{key} {fix(known)}")
    return out


def unknown(config):
    out = []
    every = [k for k in SETTINGS if "*" not in k]
    for key, known, _ in walk(config):
        if known is None:
            near = difflib.get_close_matches(key, every, 1, 0.8)
            out.append(f"{key} isn't a setting Factory knows: it is kept, and does nothing"
                       + (f" (did you mean {near[0]}?)" if near else ""))
    return out


def told(one):
    """A kind in words."""
    return " or ".join(one.kind) if isinstance(one.kind, tuple) else one.kind


def described():
    return {k: {"kind": told(s), "default": s.default, "about": s.about} for k, s in SETTINGS.items()}


def table():
    rows = ["| Setting | What it may be | Default | What it does | Used by |", "|---|---|---|---|---|"]
    for key, s in SETTINGS.items():
        shown = "none" if s.default in (None, "", {}) else f"`{json.dumps(s.default)}`"
        if s.start not in (SAME, LEFT_OUT):
            shown += f"; a new project starts with `{json.dumps(s.start)}`"
        owner = f"`{s.owner}`" if s.owner else "nothing"
        rows.append(f"| `{key}` | {told(s)} | {shown} | {s.about} | {owner} |")
    return "\n".join(rows) + "\n"
