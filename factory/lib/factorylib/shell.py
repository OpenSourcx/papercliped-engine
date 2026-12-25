"""Running a program, and stopping with a message.

    run(cmd)    its result; a failure is a Refused that says what it printed
    names(list) the first few, and how many more
    die(msg)    stop a `job` command with a message
"""

import subprocess
from functools import partial

from factorylib import cli
from factorylib.project import REPO
from factorylib.transitions import Refused


die = partial(cli.fail, "job")


def run(cmd, cwd=REPO, check=True):
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise Refused(f"`{' '.join(cmd)}` failed: {(res.stderr or res.stdout).strip()}")
    return res


def names(paths):
    return ", ".join(paths[:12]) + (f" and {len(paths) - 12} more" if len(paths) > 12 else "")


def run_quiet(cmd, timeout=8):
    """(exit code, everything it printed), or (None, why) when it didn't run or finish."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                             stdin=subprocess.DEVNULL)
        return res.returncode, (res.stdout + res.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)
