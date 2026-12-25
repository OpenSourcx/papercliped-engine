"""Job backups on a branch of their own in the project's repository, for private ones only.
It has the same methods as ComposioDrive.
"""

import os
import re
import subprocess
import tempfile
from pathlib import Path

from factorylib.backupfiles import B, files_of, run
from factorylib.project import CONFIG, REPO
from factorylib.repoprivacy import visibility
from factorylib.schema import setting
from factorylib.transitions import Refused


class Branch:
    def __init__(self):
        self.branch, self.push_remote = B["repo"]["branch"], B["repo"]["push"]
        if not re.fullmatch(r"[A-Za-z0-9._/-]{1,80}", self.branch) or self.branch in {"main", "master", setting(CONFIG, "base_branch")}:
            raise Refused("backups.repo.branch must be a branch of its own, not the base branch")
        self.ref = f"refs/heads/{self.branch}"

    def ready(self):
        if visibility(REPO, CONFIG)[0]:
            return False, "this repo is public (or GitHub didn't say), so job backups can't go into it; use Google Drive"
        return True, f"branch {self.branch} in this repo" + (", pushed to origin" if self.push_remote else ", not pushed")

    def head(self):
        res = run(["git", "rev-parse", "--verify", "-q", self.ref], check=False)
        return res.stdout.strip() or None

    def fetch(self):
        if self.push_remote:
            run(["git", "fetch", "-q", "origin", f"+{self.ref}:{self.ref}"], check=False)

    def push_jobs(self, ids):
        """Commit job folders to the branch with a scratch index: the checkout,
        its index and HEAD are never touched."""
        self.fetch()
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
            parent = self.head()
            run(["git", "read-tree", parent or "--empty"], env=env)
            for job_id in ids:
                run(["git", "rm", "-r", "--cached", "-q", "--ignore-unmatch", f"jobs/{job_id}"], env=env)
                for path, rel in files_of(job_id):
                    blob = run(["git", "hash-object", "-w", str(path)]).stdout.strip()
                    run(["git", "update-index", "--add", "--cacheinfo", f"100644,{blob},jobs/{job_id}/{rel}"], env=env)
            tree = run(["git", "write-tree"], env=env).stdout.strip()
            if parent and run(["git", "rev-parse", f"{parent}^{{tree}}"]).stdout.strip() == tree:
                return False
            msg = f"factory job backup: {', '.join(ids)}"
            commit = run(["git", "commit-tree", tree, *(["-p", parent] if parent else []), "-m", msg],
                         env={**env, "GIT_AUTHOR_NAME": "factory", "GIT_AUTHOR_EMAIL": "factory@localhost",
                              "GIT_COMMITTER_NAME": "factory", "GIT_COMMITTER_EMAIL": "factory@localhost"}).stdout.strip()
            run(["git", "update-ref", self.ref, commit] + ([parent] if parent else []))
        if self.push_remote:
            run(["git", "push", "-q", "origin", f"{self.ref}:{self.ref}"])
        return True

    def list(self):
        self.fetch()
        if not self.head():
            return []
        res = run(["git", "ls-tree", "--name-only", self.ref, "jobs/"], check=False)
        return sorted(l.split("/", 1)[1] for l in res.stdout.split() if "/" in l)

    def files(self, job_id):
        self.fetch()
        res = run(["git", "ls-tree", "-r", "--name-only", self.ref, f"jobs/{job_id}/"])
        return [l.split("/", 2)[2] for l in res.stdout.splitlines() if l]

    def cat(self, job_id, name):
        self.fetch()
        return run(["git", "show", f"{self.ref}:jobs/{job_id}/{name}"]).stdout

    def pull(self, job_id, dest):
        for name in self.files(job_id):
            out = Path(dest) / name
            out.parent.mkdir(parents=True, exist_ok=True)
            data = subprocess.run(["git", "show", f"{self.ref}:jobs/{job_id}/{name}"], cwd=REPO,
                                  capture_output=True, check=True).stdout
            out.write_bytes(data)
