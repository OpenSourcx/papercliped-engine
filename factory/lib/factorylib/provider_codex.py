"""Codex, run with `codex exec`. It can continue its own conversation, so a correction is one short message."""

import json

from factorylib.agentcli import CliAgent
from factorylib.models import CURRENT
from factorylib.provider import NeedsPermission, Unavailable, interactive_or, permissions, tail_text

INTERACTIVE_POLICIES = {"on-request", "on-failure", "untrusted", "unless-trusted", "always"}


class Codex(CliAgent):
    program = "codex"
    shows = "tools"

    def command(self, task, conf, files, session=None):
        writer = task.role == "builder"
        sandbox = conf.get("sandbox_write" if writer else "sandbox_read",
                           "workspace-write" if writer else "read-only")
        # Headless: nobody can answer an approval prompt, and `codex exec` otherwise takes the
        # policy from the user's config.toml and project trust (a new worktree is untrusted, so it
        # asks before every command).
        if permissions(conf) == "bypass":
            perms = ["--dangerously-bypass-approvals-and-sandbox"]
        else:  # no prompts, but commands stay inside the sandbox; Codex refuses dangerous ones
            # The policy is always passed. Left out, Codex reads config.toml and this
            # job's worktree is a directory it has never been told to trust, so it
            # asks -- which is how a fallback to Codex ends up waiting for someone.
            policy = conf.get("approval_policy") or "never"
            if str(policy) in INTERACTIVE_POLICIES:
                raise Unavailable(
                    f"this provider's approval_policy is {policy!r}, which asks a person before "
                    f"actions; an unattended run has nobody to answer. Set it to \"never\" (the "
                    f"default) and keep the sandbox, or set permissions to \"bypass\" on purpose")
            perms = ["-s", sandbox, "-c", f'approval_policy="{policy}"']
        return ([conf.get("bin", self.program), "exec", "--json", "--skip-git-repo-check",
                 *([] if task.model == CURRENT else ["-m", task.model]),
                 *perms, "-C", str(files.cwd), "-o", str(files.last), *conf.get("args", []),
                 *(["resume", session] if session else []), "-"], True)

    def read(self, stdout, last_file):
        usage = {"input": 0, "output": 0, "cached": 0, "cost": None}
        for line in stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "turn.completed":
                u = ev.get("usage") or {}
                usage["input"] += u.get("input_tokens", 0)
                usage["cached"] += u.get("cached_input_tokens", 0)
                usage["output"] += u.get("output_tokens", 0)  # reasoning_output_tokens is part of it
            elif ev.get("type") == "turn.failed" or ev.get("type") == "error":
                raise interactive_or("codex", tail_text(json.dumps(ev)), f"codex: {json.dumps(ev)[:300]}")
            else:
                # Request types are protocol events. Ordinary messages and tool output are data.
                item = ev.get("item")
                types = (ev.get("type"), item.get("type") if isinstance(item, dict) else None)
                for kind in types:
                    kind = str(kind or "").lower().replace(".", "_")
                    if "approval" in kind or "permission_request" in kind or kind == "request_permission":
                        raise NeedsPermission(f"codex stopped to ask permission for one action: {tail_text(line)}")
                    if kind == "request":
                        raise interactive_or("codex", tail_text(line), f"codex: {json.dumps(ev)[:300]}")
        return last_file.read_text() if last_file.exists() else "", usage

    def tools(self, event):
        item = event.get("item")
        if event.get("type") not in ("item.started", "item.completed") or not isinstance(item, dict) \
                or item.get("type") in ("agent_message", "reasoning", "error"):
            return ()
        ok = None if event["type"] == "item.started" else item.get("status", "completed") == "completed"
        return [(item.get("id"), item.get("type"), ok)]

    def session(self, stdout):
        """The id `codex exec resume` takes, from the thread.started event."""
        for line in stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict) and ev.get("type") == "thread.started" and isinstance(ev.get("thread_id"), str):
                return ev["thread_id"]
        return None
