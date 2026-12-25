"""Agents that are a command line: running one as the worker account in App mode, for at most so long.

    CliAgent        what the Codex, OpenCode, Aider and custom-command adapters share. Each one gives:
                      program                           the program's usual name
                      command(task, conf, files, session)   (its command line, whether the prompt goes on stdin)
                      read(stdout, last_file)           (its last message, what it used)
                      tools(event)                      the tools one event is about, when shows is "tools"
                      session(stdout)                   the id to continue the conversation with, if it can
    run_agent(cmd, limit, ...)      run any agent's command
    as_worker(cmd)                  the same command, as the worker account when App mode is on
"""

import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from factorylib import isolate
from factorylib.agentanswer import check_answer, extract_file
from factorylib.machine import saved_keys, secret
from factorylib.models import CURRENT, price
from factorylib.project import APP_MODE, CONFIG
from factorylib.prompts import build_prompt, correction
from factorylib.provider import Failed, Unavailable, interactive_or, tail_text
from factorylib.worktrees import reading_copy


def as_worker(cmd):
    """With github.auth "app", agents run as their own account (github.app.worker_user)
    so they can't reach the Factory GitHub App broker or change what decides a merge.
    The account keeps its own CLI sign-ins; nothing here passes keys across."""
    if not APP_MODE:
        return cmd
    wrapper = isolate.worker_exec(CONFIG)
    if not wrapper:
        raise Unavailable("github.auth is \"app\" but github.app.worker_user isn't set, so agents would run as the "
                          "coordinator account; see docs/GITHUB-APP.md")
    return wrapper + list(cmd)


def run_watched(cmd, watch, **kw):
    """subprocess.run, with each line of the output also given to `watch` as it comes."""
    if not watch:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kw)
    lines, (out, into) = [], os.pipe()

    def read():
        with open(out, encoding="utf-8", errors="replace") as f:
            for line in f:
                lines.append(line)
                watch(line)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        res = subprocess.run(cmd, stdout=into, stderr=subprocess.PIPE, text=True, **kw)
    except subprocess.TimeoutExpired as e:
        os.close(into)
        reader.join(5)
        raise subprocess.TimeoutExpired(e.cmd, e.timeout, "".join(lines), e.stderr) from None
    except BaseException:
        os.close(into)
        raise
    os.close(into)
    reader.join(30)  # something it left running may still hold the pipe
    res.stdout = "".join(lines)
    return res


def run_agent(cmd, limit, watch=None, **kw):
    """Run an agent CLI for at most `limit` seconds, as the worker account in App mode.
    This account can't kill the worker's processes there: killing sudo leaves the agent
    running. So the worker's own timeout(1) ends it, and ours is only a backstop."""
    if not APP_MODE:
        return run_watched(cmd, watch, timeout=limit, **kw)
    cmd = as_worker(["timeout", "-k", "10", str(limit), *cmd])
    started = time.monotonic()
    res = run_watched(cmd, watch, timeout=limit + 30, **kw)
    if res.returncode in (124, 137, -9) and time.monotonic() - started >= limit:
        raise subprocess.TimeoutExpired(cmd, limit, res.stdout, res.stderr)
    return res


def worker_scratch(prompt):
    """A folder the worker account makes for itself (mode 700) with the prompt in it, for
    a CLI running as that account: it can't enter a folder this account makes privately.
    Everything in it is read, written and removed as the worker, so a link the agent
    leaves there never makes the coordinator open one of its own files."""
    make = ('umask 077; d=$(mktemp -d "${TMPDIR:-/tmp}/factory-agent-XXXXXXXXXX") || exit 1; '
            'cat > "$d/prompt.md" || { rm -rf "$d"; exit 1; }; printf %s "$d"')
    res = subprocess.run(as_worker(["sh", "-c", make]), cwd="/", input=prompt, capture_output=True, text=True)
    if res.returncode != 0 or "/factory-agent-" not in res.stdout:
        raise Unavailable(f"the worker account couldn't make its scratch folder: "
                          f"{(res.stderr or res.stdout).strip()[-300:] or f'exit {res.returncode}'}")
    return res.stdout


def fetch_last(scratch, last_file):
    """The CLI's last message, if it wrote one, copied out of the worker's folder."""
    res = subprocess.run(as_worker(["cat", "--", f"{scratch}/last.md"]), cwd="/", capture_output=True)
    if res.returncode == 0:
        last_file.write_bytes(res.stdout)


class CliAgent:
    builds = True
    writes_file = False
    shows = "output"
    program = None

    def command(self, task, conf, files, session=None):
        raise Unavailable(f"provider type {conf.get('type')!r} isn't one the harness knows "
                          f"(openai-chat, codex-cli, opencode-cli, aider-cli, or a custom `command`)")

    def read(self, stdout, last_file):
        """(final text, usage): cost is None when the CLI doesn't report one."""
        return (last_file.read_text() if last_file.exists() else stdout,
                {"input": 0, "output": 0, "cached": 0, "cost": None})

    def session(self, stdout):
        return None

    def tools(self, event):
        """The tools that start or end in one event it printed, as (id, name, ok, seconds) for Activity.tool."""
        return ()

    def _command(self, task, conf, files, session):
        """The adapter's command line, or the provider's own `command` with `{model}`, `{cwd}`,
        `{prompt_file}` and `{last_message}` filled in."""
        if not conf.get("command"):
            return self.command(task, conf, files, session)
        if task.model == CURRENT and any("{model}" in a for a in conf["command"]):
            raise Unavailable("this provider's command needs a model name, so `current` can't run it")
        subs = {"model": task.model, "cwd": str(files.cwd), "prompt_file": str(files.prompt),
                "last_message": str(files.last)}
        return [a.format(**subs) for a in conf["command"]], False

    def check(self, name, conf, wanted):
        if conf.get("command"):
            return True, f"{name}: {conf.get('type')}"
        binary = conf.get("bin") or self.program
        if not binary:
            return False, (f"{name}: unknown provider type {conf.get('type')!r} (use openai-chat, codex-cli, opencode-cli, "
                           f"aider-cli, or a custom `command`)")
        ok = shutil.which(binary)
        return bool(ok), f"{name}: {conf.get('type')}" + ("" if ok else f" (`{binary}` isn't on PATH)")

    def run(self, task, conf, bad=None):
        binary = conf.get("bin") or self.program
        if not conf.get("command"):
            if not binary:
                self.command(task, conf, None)
            if not shutil.which(binary):
                raise Unavailable(f"`{binary}` isn't installed or on PATH")
        if task.role == "intake" and not Path(task.job["worktree"]).exists():
            with reading_copy(task.job) as copy:
                return self._ask(replace(task, job={**task.job, "worktree": str(copy)}), conf, bad)
        return self._ask(task, conf, bad)

    def _ask(self, task, conf, bad):
        cwd = Path(task.job["worktree"])
        if not cwd.exists():
            raise Failed(f"worktree {cwd} doesn't exist")
        session = bad.session if bad else None
        if session:  # the CLI still has the whole conversation
            prompt = correction(task.role, bad, "resumed")
        else:
            _, prompt = build_prompt(task, "cli")
            if bad:
                prompt += "\n\n# Correction\n\n" + correction(task.role, bad, "new")
        with tempfile.TemporaryDirectory(prefix="factory-agent-") as tmp:
            last_file = Path(tmp) / "last.md"
            scratch = worker_scratch(prompt) if APP_MODE else None
            if not scratch:
                (Path(tmp) / "prompt.md").write_text(prompt)
            files = SimpleNamespace(cwd=cwd, prompt=f"{scratch or tmp}/prompt.md", last=f"{scratch or tmp}/last.md")
            cmd, on_stdin = self._command(task, conf, files, session)
            res = self._run(cmd, prompt if on_stdin else "", task, conf, cwd, scratch, last_file)
            text, usage = self.read(res.stdout, last_file)
        priced = True
        if usage["cost"] is None:
            c = 0.0 if conf.get("free") else price(task.ref, usage["input"], usage["output"], usage["cached"])
            priced = c is not None
            usage["cost"] = c or 0.0
        usage["priced"] = priced
        out = extract_file(task.role, text)
        check_answer(task.role, out, text, task.provider, usage,
                     None if conf.get("command") else self.session(res.stdout))
        return out, usage

    def _run(self, cmd, stdin, task, conf, cwd, scratch, last_file):
        # Saved keys reach the CLI too (aider and opencode read OPENROUTER_API_KEY and
        # friends); anything you exported wins.
        env = {**saved_keys(), **os.environ}
        env.update({k: secret(v) or "" for k, v in (conf.get("env") or {}).items()})
        env["FACTORY_AGENT"] = "1"
        name = task.provider
        try:
            # stdin is always closed or a pipe, never this worker's terminal: a CLI that
            # tries to ask gets EOF and ends, instead of waiting for an answer forever.
            res = run_agent(cmd, conf.get("timeout_s", 3600 if task.role == "builder" else 900),
                            watch=task.activity and (lambda line: task.activity.line(line, self.tools)),
                            cwd=cwd, input=stdin, env=env)
            if scratch:
                fetch_last(scratch, last_file)
        except subprocess.TimeoutExpired as e:
            raise interactive_or(name, tail_text(e.stdout, e.stderr), f"{name} timed out")
        except OSError as e:  # e.g. a custom command that doesn't exist
            raise Failed(f"{name} couldn't start: {e}")
        finally:
            if scratch:
                subprocess.run(as_worker(["rm", "-rf", "--", scratch]), cwd="/", capture_output=True)
        if res.returncode != 0:
            tail = tail_text(res.stderr, res.stdout)
            raise interactive_or(name, tail, f"{name} exited {res.returncode}: {tail}")
        return res
