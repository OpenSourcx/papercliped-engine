"""What an agent is doing right now, for a person watching the board: which kind of tool, when, how long, how it ended.

    Activity(folder, role, shows)       one agent's run, kept in <job>/runs/activity-<role>.json
        .line(text, tools)              one line it printed; the adapter's tools(event) finds the tools in it
        .close()                        it ended
    doing(folder, since, at)            what may be shown of the runs that started after `since` and still go on

Only the names in TOOLS, times and yes or no are ever written, and the reader takes nothing else: a command, a path,
a prompt or an answer has no way in. It is a picture for a person. Nothing decides anything by it, and no problem
with it reaches the run.
"""

import json
import re
import time

from factorylib.files import read_json, write

TOOLS = {"a command": {"bash", "shell", "command_execution", "powershell", "bashoutput", "killshell"},
         "reading": {"read", "list", "ls", "notebookread"},
         "editing": {"edit", "write", "multiedit", "notebookedit", "patch", "apply_patch", "file_change"},
         "searching": {"grep", "glob", "codesearch", "toolsearch"},
         "the web": {"webfetch", "websearch", "web_search"},
         "a subagent": {"task", "agent", "collab_tool_call"},
         "its to-do list": {"todowrite", "todoread", "todo_list", "taskcreate", "taskupdate", "tasklist"},
         "a skill": {"skill"}}
OTHER = "another tool"
NAMES = {raw: name for name, raws in TOOLS.items() for raw in raws}
SHOWS = ("tools", "output", "nothing")  # what a provider lets us see: its tools, only that it printed something, or neither
KEPT, SIZE = 8, 8000
ROLE = re.compile(r"activity-([a-z][a-z-]{0,40})\.json")


class Activity:
    def __init__(self, folder, role, shows):
        self.path = folder / "runs" / f"activity-{role}.json"
        self.now = {"shows": shows, "started_at": time.time(), "last_at": time.time(), "ended": False, "tools": []}
        self.open, self.written = {}, 0
        self.save()

    def save(self):
        self.written = time.time()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write(self.path, json.dumps(self.now))
        except OSError:
            pass

    def line(self, text, tools):
        try:
            self.now["last_at"] = time.time()
            event = json.loads(text) if text.startswith("{") else None
            changed = [self.tool(*said) for said in (tools(event) if isinstance(event, dict) else ())]
            if changed or time.time() - self.written > 2:
                self.save()
        except Exception:  # noqa: BLE001 - an event nobody expected is only one we don't show
            pass

    def tool(self, ident, name=None, ok=None, seconds=None):
        """A tool that starts (ok None) or ends. One that is only reported at its end is both."""
        row = self.open.get(ident)
        if row is None:
            if name is None:
                return
            row = {"tool": NAMES.get(str(name).lower(), OTHER), "at": time.time(), "seconds": None, "ok": None}
            self.open[ident] = row
            self.now["tools"] = [*self.now["tools"], row][-KEPT:]
        if ok is not None:
            row.update(ok=bool(ok), seconds=round(time.time() - row["at"] if seconds is None else float(seconds), 1))
            del self.open[ident]

    def close(self):
        self.now.update(ended=True, last_at=time.time())
        self.save()


def number(value):
    return value if type(value) in (int, float) and 0 <= value < 1e11 else None


def doing(folder, since=0, at=None):
    at, out = at or time.time(), []
    for path in sorted((folder / "runs").glob("activity-*.json")):
        try:
            role = ROLE.fullmatch(path.name)
            said = read_json(path) if role and not path.is_symlink() and path.stat().st_size <= SIZE else None
            if not isinstance(said, dict) or said.get("ended") is not False or said.get("shows") not in SHOWS:
                continue
            if None in (number(said.get("started_at")), number(said.get("last_at"))) or said["started_at"] < since:
                continue
            row = {"role": role[1], "shows": said["shows"], "age": max(0, int(at - said["last_at"])),
                   "minutes": max(0, int((at - said["started_at"]) // 60)), "tool": None}
            tool = said["tools"][-1] if isinstance(said.get("tools"), list) and said["tools"] else None
            if isinstance(tool, dict) and tool.get("tool") in {*TOOLS, OTHER} and number(tool.get("at")) is not None:
                ended = type(tool.get("ok")) is bool
                row.update(tool=tool["tool"], ok=tool["ok"] if ended else None,
                           seconds=int(number(tool.get("seconds")) or 0) if ended else max(0, int(at - tool["at"])))
            out.append(row)
        except (OSError, ValueError):
            continue
    return out[:8]
