"""Job backups: copies of factory/jobs/ somewhere other than this disk.

Off by default (factory/jobs/ is local state, gitignored, as upstream has it).
Turn it on in the board's settings (Project tab) or config.json `backups`:

  "backups": {"enabled": true, "to": "composio",
              "composio": {"folder": "factory-backups"},
              "rclone":   {"remote": "gdrive", "folder": "factory-backups"},
              "repo":     {"branch": "factory-jobs", "push": true}}

  to: composio  Google Drive through the Composio CLI on this machine, which keeps
                the Composio and Google sign-ins (no key in the factory, no Google
                Cloud project). Sign in with `composio login`, then connect Drive in
                the settings window or with `factory/bin/composio connect`. Each job
                is one file, <folder>/<project>/<job-id>.factory-job.json, rewritten
                in place on each backup.
  to: rclone    Google Drive through rclone, for machines without Composio
                (`factory/bin/settings drive connect`). Files go to
                <remote>:<folder>/<project>/<job-id>/.
  to: repo      a branch of its own (factory-jobs) in this repo, never main.
                Private repos only: a public repo would publish issue text and logs.

Usage:
  factory/bin/backup status              what's set up, and whether it can run
  factory/bin/backup push [JOB...|--all] copy jobs to the backup (the factory does
                                         this by itself when a job finishes or waits on you)
  factory/bin/backup list                job ids in the backup
  factory/bin/backup get JOB [FILE]      print a file from a backed-up job (no FILE: list
                                         its files), without restoring it; for questions
                                         about old jobs and for agents that need the context
  factory/bin/backup pull JOB|--all [--force]
                                         restore jobs into factory/jobs/ (keeps local copies
                                         unless --force)

Backed-up job files hold issue text, specs, reviews and check logs. Keys are
never in them (keys live in ~/.factory/secrets.json).
"""

import shutil
import sys
import tempfile
from pathlib import Path

from factorylib.backupbranch import Branch
from factorylib.backupfiles import B, die, job_ids, safe_name
from factorylib.drivecomposio import ComposioDrive
from factorylib.driverclone import Drive
from factorylib.project import JOBS
from factorylib.transitions import Refused


def target():
    to = B["to"]
    if to == "composio":
        return ComposioDrive()
    if to in {"rclone", "drive"}:  # "drive" is what early v2.1 configs called rclone
        return Drive()
    if to == "repo":
        return Branch()
    raise Refused("backups.to is composio, rclone or repo")


def cmd_status():
    if not B["enabled"]:
        print("job backups: off (turn them on in the board's settings, Project tab, or config.json backups.enabled)")
    t = target()
    ok, how = t.ready()
    print(f"{'ready' if ok else 'not ready'}: {how}")
    return 0 if ok else 1


def cmd_push(args, quiet=False):
    if not B["enabled"]:
        if quiet:
            return
        die("job backups are off (config.json backups.enabled)")
    t = target()
    ok, how = t.ready()
    if not ok:
        die(how)
    ids = job_ids(args or ["--all"])
    if not ids:
        return
    if isinstance(t, Branch):
        changed = t.push_jobs(ids)
        if not quiet:
            print(f"backed up {len(ids)} job(s) to {how}" if changed else "nothing changed since the last backup")
        return
    for job_id in ids:
        t.push(job_id)
    if not quiet:
        print(f"backed up {len(ids)} job(s) to {how}")


def main(argv):
    if not argv or argv[0] in {"-h", "--help", "help"}:
        print(__doc__.strip())
        return 0
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "status":
            return cmd_status()
        if cmd == "push":
            quiet = "--quiet" in rest
            cmd_push([a for a in rest if a != "--quiet"], quiet=quiet)
            return 0
        t = target()
        ok, how = t.ready()
        if not ok:
            die(how)
        if cmd == "list":
            for j in t.list():
                print(j)
        elif cmd == "get":
            if not rest or len(rest) > 2:
                die("usage: factory/bin/backup get JOB [FILE]")
            job_id = job_ids(rest[:1])[0]
            if len(rest) == 1:
                for name in t.files(job_id):
                    print(name)
            else:
                sys.stdout.write(t.cat(job_id, safe_name(rest[1])))
        elif cmd == "pull":
            force = "--force" in rest
            ids = [a for a in rest if a != "--force"]
            ids = t.list() if ids == ["--all"] else job_ids(ids)
            if not ids:
                die("usage: factory/bin/backup pull JOB|--all [--force]")
            for job_id in ids:
                dest = JOBS / job_id
                if dest.exists() and not force:
                    print(f"{job_id}: kept the local copy (--force replaces it)")
                    continue
                with tempfile.TemporaryDirectory(dir=JOBS.parent) as tmp:
                    t.pull(job_id, tmp)
                    if not (Path(tmp) / "job.json").exists():
                        die(f"{job_id}: not in the backup")
                    if dest.exists():
                        shutil.rmtree(dest)
                    JOBS.mkdir(parents=True, exist_ok=True)
                    shutil.move(tmp, dest)
                    Path(tmp).mkdir()  # TemporaryDirectory cleans up a folder that's there
                print(f"{job_id}: restored")
        else:
            die(f"unknown command {cmd!r}\n\n{__doc__.strip()}")
    except Refused as e:
        die(str(e))
    return 0
