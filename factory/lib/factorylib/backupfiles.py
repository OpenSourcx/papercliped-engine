"""The jobs a backup copies, and what every backup target shares.

    job_ids(args), files_of(job_id), safe_name(rel)
    Refused     why a backup can't run
"""

import subprocess
from functools import partial
from pathlib import Path

from factorylib import jobfile
from factorylib.cli import fail
from factorylib.project import CONFIG, JOBS, REPO
from factorylib.schema import setting
from factorylib.transitions import Refused

B = setting(CONFIG, "backups")
SKIP = {"__pycache__"}
die = partial(fail, "backup")


def run(cmd, check=True, **kw):
    res = subprocess.run(cmd, cwd=kw.pop("cwd", REPO), capture_output=True, text=True, **kw)
    if check and res.returncode != 0:
        raise Refused(f"`{' '.join(cmd[:3])}` failed: {(res.stderr or res.stdout).strip()[-400:]}")
    return res


def job_ids(args):
    if args == ["--all"]:
        return sorted(p.name for p in JOBS.iterdir() if p.is_dir() and jobfile.JOB_ID.match(p.name)) if JOBS.exists() else []
    for a in args:
        if not jobfile.JOB_ID.match(a):
            die(f"{a!r} isn't a job id (like 004-dark-mode)")
    return args


def files_of(job_id):
    root = JOBS / job_id
    for p in sorted(root.rglob("*")):
        if p.is_file() and not SKIP & set(p.relative_to(root).parts):
            yield p, p.relative_to(root).as_posix()


def safe_name(name):
    if not name or name.startswith("/") or ".." in Path(name).parts:
        die(f"{name!r} isn't a file in a job folder")
    return name
