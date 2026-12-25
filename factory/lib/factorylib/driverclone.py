"""Job backups in Google Drive, through rclone. It has the same methods as ComposioDrive.
"""

import re
import shutil

from factorylib.backupfiles import B, run
from factorylib.jobfile import JOB_ID
from factorylib.project import JOBS, REPO
from factorylib.transitions import Refused


class Drive:
    def __init__(self):
        d = B["rclone"]
        self.remote = d["remote"]
        self.folder = d["folder"].strip("/")
        self.project = d["project"] or REPO.name
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", self.remote):
            raise Refused("backups.rclone.remote is a name like gdrive")

    def base(self, *parts):
        return f"{self.remote}:" + "/".join([self.folder, self.project, *parts])

    def ready(self):
        if not shutil.which("rclone"):
            return False, "rclone isn't installed (sudo apt install rclone, or https://rclone.org/install/)"
        res = run(["rclone", "listremotes"], check=False)
        if f"{self.remote}:" not in res.stdout.split():
            return False, (f"rclone has no remote called {self.remote}: run "
                           f"`factory/bin/settings drive connect {self.remote}`")
        return True, f"Google Drive via rclone, in {self.base()}"

    def push(self, job_id):
        run(["rclone", "copy", str(JOBS / job_id), self.base(job_id), "--exclude", "__pycache__/**"])

    def list(self):
        res = run(["rclone", "lsf", "--dirs-only", self.base()], check=False)
        return sorted(l.rstrip("/") for l in res.stdout.split() if JOB_ID.match(l.rstrip("/")))

    def files(self, job_id):
        res = run(["rclone", "lsf", "-R", "--files-only", self.base(job_id)])
        return [l for l in res.stdout.splitlines() if l]

    def cat(self, job_id, name):
        return run(["rclone", "cat", self.base(job_id, name)]).stdout

    def pull(self, job_id, dest):
        run(["rclone", "copy", self.base(job_id), str(dest)])
