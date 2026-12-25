"""Claude Code: the role's own agent from .claude/agents, run headless.
"""

import json
import os
import shutil
import subprocess

from factorylib import models
from factorylib.agentanswer import check_answer, output_name
from factorylib.agentcli import run_agent
from factorylib.install import HERE
from factorylib.models import CURRENT
from factorylib.project import REPO
from factorylib.prompts import AGENTS, claude_prompt, correction
from factorylib.provider import BadOutput, Failed, Unavailable, check_stop, interactive_or, permissions, tail_text


class Claude:
    """The agent writes its file in the job folder and, as the builder, pushes and opens the PR,
    exactly as the subagent of a Claude Code session would."""
    builds = True
    writes_file = True
    shows = "tools"

    def check(self, name, conf, wanted):
        ok = shutil.which("claude") is not None
        how = f"claude -p, since the host is {models.HOST}" if models.HOST != "claude" else "or claude -p with --host codex"
        return ok, f"claude: Claude Code subagents ({how})" + ("" if ok else " (`claude` isn't on PATH)")

    def result(self, stdout):
        """(its closing result, what it printed that isn't an event). The events before it quote files and
        commands, so they are never taken for Claude Code's own words."""
        data, plain = {}, []
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                plain.append(line)
                continue
            if isinstance(event, dict) and event.get("type", "result") == "result":
                data = event
        return data, "\n".join(plain)

    def tools(self, event):
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        out = []
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                out.append((block.get("id"), block.get("name")))
            elif isinstance(block, dict) and block.get("type") == "tool_result":
                out.append((block.get("tool_use_id"), None, not block.get("is_error")))
        return out

    def run(self, task, conf, bad=None):
        binary = conf.get("bin", "claude")
        if not shutil.which(binary):
            raise Unavailable(f"`{binary}` (Claude Code) isn't installed or on PATH")
        if not (AGENTS / f"{task.role}.md").exists():
            raise Failed(f"no agent file .claude/agents/{task.role}.md")
        folder = HERE.job_dir(task.job["id"])
        session_file = folder / "runs" / f"claude-session-{task.role}"
        # `current`: no --model, so the agent (model: inherit) runs on Claude Code's own model.
        cmd = [binary, "-p", "--agent", task.role, *([] if task.model == CURRENT else ["--model", task.model]),
               "--output-format", "stream-json", "--verbose"]
        cmd += conf.get("args") or (["--permission-mode", "bypassPermissions"] if permissions(conf) == "bypass" else
                                    ["--permission-mode", "acceptEdits", "--allowedTools", "Read,Grep,Glob,Bash,Edit,Write"])
        note = task.note
        if bad:
            note = correction(task.role, bad, "session" if bad.session else "file")
            cmd += ["--resume", bad.session] if bad.session else []
        elif task.role == "builder" and session_file.exists():
            cmd += ["--resume", session_file.read_text().strip()]  # like SendMessage to builder-<id>
        dest = folder / output_name(task.role, task.round)
        before = dest.stat().st_mtime if dest.exists() else 0
        try:
            res = run_agent(cmd + ["--", claude_prompt(task, note)],
                            conf.get("timeout_s", 3600 if task.role == "builder" else 1200),
                            watch=task.activity and (lambda line: task.activity.line(line, self.tools)),
                            cwd=REPO, env={**os.environ, "FACTORY_AGENT": "1"})
        except subprocess.TimeoutExpired:
            raise Failed("claude timed out")
        data, plain = self.result(res.stdout)
        if res.returncode != 0 or data.get("is_error"):
            tail = tail_text(data.get("result"), res.stderr, plain)
            raise interactive_or("claude", tail, f"claude exited {res.returncode}: {tail}")
        if data.get("session_id"):
            session_file.parent.mkdir(parents=True, exist_ok=True)
            session_file.write_text(data["session_id"])
        u = data.get("usage") or {}
        cost = data.get("total_cost_usd")
        used = [m for m in (data.get("modelUsage") or {}) if isinstance(m, str)]
        usage = {"input": int(u.get("input_tokens") or 0), "output": int(u.get("output_tokens") or 0),
                 "cached": int(u.get("cache_read_input_tokens") or 0),
                 "cost": float(cost or 0), "priced": cost is not None, "model_used": used[0] if used else None}
        if not dest.exists() or (task.fresh and dest.stat().st_mtime <= before):
            check_stop("claude", str(data.get("result") or ""))
            raise BadOutput(f"the {task.role} agent finished without writing {dest.relative_to(folder)}", usage,
                            session=data.get("session_id"))
        out = dest.read_text()
        check_answer(task.role, out, "", "claude", usage, data.get("session_id"))
        return out, usage
