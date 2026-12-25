"""How a command stops with a message, and what started it.

    fail("gate", "no such job", code=2)     prints "gate: no such job" to stderr and exits 2
    started_by_board()                      whether the board started this command
"""

import os
import subprocess
import sys
from pathlib import Path


def fail(command, message, code=1):
    print(f"{command}: {message}", file=sys.stderr)
    sys.exit(code)


def started_by_board():
    parent = str(os.getppid())
    try:
        args = Path(f"/proc/{parent}/cmdline").read_bytes().decode(errors="replace").split("\0")
    except OSError:  # no /proc: ask ps
        try:
            args = subprocess.run(["ps", "-o", "command=", "-p", parent], capture_output=True, text=True,
                                  timeout=5).stdout.split()
        except (OSError, subprocess.SubprocessError):
            return False
    return any(a.replace("\\", "/").endswith("factory/bin/board") for a in args)
