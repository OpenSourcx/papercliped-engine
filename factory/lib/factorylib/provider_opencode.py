"""OpenCode, run with `opencode run`. It reports its own cost."""

import json

from factorylib.agentcli import CliAgent
from factorylib.models import CURRENT
from factorylib.provider import permissions


class OpenCode(CliAgent):
    program = "opencode"
    shows = "tools"

    def command(self, task, conf, files, session=None):
        # The prompt goes on stdin: `opencode run` quotes a message given as an argument
        # (every " becomes \\"), and Linux caps one argument at 128 KiB.
        return ([conf.get("bin", self.program), "run", *([] if task.model == CURRENT else ["--model", task.model]),
                 "--format", "json", *(["--auto"] if permissions(conf) == "bypass" else []), *conf.get("args", [])], True)

    def read(self, stdout, last_file):
        usage = {"input": 0, "output": 0, "cached": 0, "cost": None}
        texts, cost = [], 0.0
        for line in stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            for node in walk(ev):
                if node.get("type") == "text" and isinstance(node.get("text"), str):
                    texts.append(node["text"])
                tok = node.get("tokens")
                if isinstance(tok, dict):
                    usage["input"] += int(tok.get("input", 0) or 0)
                    usage["output"] += int(tok.get("output", 0) or 0)
                    cache = tok.get("cache")
                    if isinstance(cache, dict):
                        usage["cached"] += int(cache.get("read", 0) or 0)
                if isinstance(node.get("cost"), (int, float)):
                    cost += node["cost"]
        usage["cost"] = cost if cost else None
        return texts[-1] if texts else "", usage

    def tools(self, event):  # it reports a tool once it has ended
        part = event.get("part")
        if event.get("type") != "tool_use" or not isinstance(part, dict):
            return ()
        state = part.get("state") or {}
        took = state.get("time") or {}
        seconds = (took["end"] - took["start"]) / 1000 if {"start", "end"} <= set(took) else None
        return [(part.get("id") or part.get("callID"), part.get("tool"), state.get("status") == "completed", seconds)]


def walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)
