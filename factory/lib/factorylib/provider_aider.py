"""Aider. It takes the prompt as a file and prints what it used as text."""

import re

from factorylib.agentcli import CliAgent
from factorylib.models import CURRENT


class Aider(CliAgent):
    program = "aider"

    def command(self, task, conf, files, session=None):
        return ([conf.get("bin", self.program), *([] if task.model == CURRENT else ["--model", task.model]),
                 "--yes-always", "--no-auto-commits", "--no-stream", "--no-pretty", "--no-check-update",
                 *conf.get("args", []), "--message-file", str(files.prompt)], False)

    def read(self, stdout, last_file):
        # "Tokens: 2.1k sent, 3.2k cache hit, 300 received. Cost: $0.01 message, ..." (no Cost for unpriced models)
        usage = {"input": 0, "output": 0, "cached": 0, "cost": None}
        kept = []
        for line in stdout.splitlines():
            if not line.startswith("Tokens: "):
                kept.append(line)
                continue
            for n, unit, what in re.findall(r"([\d.]+)([kM]?) (sent|received|cache hit)", line):
                usage[{"sent": "input", "received": "output", "cache hit": "cached"}[what]] += \
                    int(float(n) * {"": 1, "k": 1_000, "M": 1_000_000}[unit])
            cost = re.search(r"Cost: \$([\d.]+) message", line)
            if cost:
                usage["cost"] = (usage["cost"] or 0) + float(cost.group(1))
        return "\n".join(kept), usage
