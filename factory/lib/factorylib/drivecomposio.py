"""Job backups in Google Drive, through the Composio CLI: one file for each job.

    ComposioDrive().ready(), .push(job_id), .list(), .get(job_id, file), .pull(job_id)
"""

import json
import time
from pathlib import Path

from factorylib import composio
from factorylib.backupfiles import files_of
from factorylib.jobfile import JOB_ID
from factorylib.project import CONFIG, REPO
from factorylib.schema import setting
from factorylib.transitions import Refused

FOLDER_MIME = "application/vnd.google-apps.folder"
BUNDLE = ".factory-job.json"
MAX_FILE = 2_000_000


def files_in(data):
    """The file list in a Drive tool's answer, wherever Composio nests it."""
    if isinstance(data, list):
        if all(isinstance(x, dict) and "id" in x for x in data):
            return data
        for x in data:
            found = files_in(x)
            if found:
                return found
    if isinstance(data, dict):
        for key in ("files", "items"):
            if isinstance(data.get(key), list):
                return [x for x in data[key] if isinstance(x, dict) and "id" in x]
        for v in data.values():
            found = files_in(v)
            if found:
                return found
    return []


def id_in(data):
    if isinstance(data, dict):
        for key in ("id", "fileId", "file_id"):
            if isinstance(data.get(key), str):
                return data[key]
        for v in data.values():
            found = id_in(v)
            if found:
                return found
    return None


def q(text):
    return text.replace("\\", "\\\\").replace("'", "\\'")


class ComposioDrive:
    def __init__(self):
        self.cz = composio
        self.c = setting(CONFIG, "backups.composio")
        self.folder = self.c["folder"].strip("/")
        self.project = self.c["project"] or REPO.name
        self._ids = {}

    def run(self, slug, args):
        try:
            return self.cz.execute(self.c, slug, args)
        except self.cz.ComposioError as e:
            raise Refused(str(e))

    def ready(self):
        s = self.cz.status(CONFIG)
        if not s["connected"]:
            step = s.get("next") or {}
            why = s["message"] + (f" ({s['error']})" if s.get("error") else "")
            return False, (f"{why}: {step['say']}" + (f": {step['command']}" if step.get("command") else "")
                           if step else why)
        return True, f"Google Drive via Composio ({s['using']}), in {self.folder}/{self.project}"

    def find(self, name, parent=None, folder=False):
        query = f"name = '{q(name)}' and trashed = false"
        query += f" and mimeType {'=' if folder else '!='} '{FOLDER_MIME}'"
        if parent:
            query += f" and '{q(parent)}' in parents"
        hits = files_in(self.run("GOOGLEDRIVE_FIND_FILE", {"q": query}))
        return hits[0]["id"] if hits else None

    def folder_id(self, create):
        key = (self.folder, self.project)
        if key in self._ids:
            return self._ids[key]
        parent = None
        for name in [*self.folder.split("/"), self.project]:
            found = self.find(name, parent, folder=True)
            if not found:
                if not create:
                    return None
                args = {"name": name, **({"parent_id": parent} if parent else {})}
                found = id_in(self.run("GOOGLEDRIVE_CREATE_FOLDER", args))
                if not found:
                    raise Refused(f"Google Drive didn't return an id for folder {name}")
            parent = found
        self._ids[key] = parent
        return parent

    def bundle(self, job_id):
        files, skipped = {}, []
        for path, rel in files_of(job_id):
            if path.stat().st_size > MAX_FILE:
                skipped.append(rel)
                continue
            try:
                files[rel] = path.read_bytes().decode("utf-8")  # read_text would turn CRLF into LF
            except UnicodeDecodeError:
                skipped.append(rel)
        return json.dumps({"format": "factory-job-backup/1", "project": self.project, "job": job_id,
                           "saved": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                           "files": files, "skipped": skipped}, indent=1, ensure_ascii=False)

    def push(self, job_id):
        parent = self.folder_id(create=True)
        name = job_id + BUNDLE
        text = self.bundle(job_id)
        existing = self.find(name, parent)
        if existing:
            self.run("GOOGLEDRIVE_EDIT_FILE", {"file_id": existing, "content": text, "mime_type": "application/json"})
        else:
            self.run("GOOGLEDRIVE_CREATE_FILE_FROM_TEXT", {"file_name": name, "text_content": text,
                                                           "mime_type": "application/json", "parent_id": parent})

    def list(self):
        parent = self.folder_id(create=False)
        if not parent:
            return []
        # No `name contains`: Drive matches it as a prefix of the name, so it can't find a suffix.
        query = f"'{q(parent)}' in parents and trashed = false"
        names = [f.get("name", "") for f in files_in(self.run("GOOGLEDRIVE_FIND_FILE", {"q": query}))]
        return sorted({n[:-len(BUNDLE)] for n in names if n.endswith(BUNDLE) and JOB_ID.match(n[:-len(BUNDLE)])})

    def load(self, job_id):
        parent = self.folder_id(create=False)
        file_id = parent and self.find(job_id + BUNDLE, parent)
        if not file_id:
            raise Refused(f"{job_id} isn't in the backup")
        data = self.run("GOOGLEDRIVE_DOWNLOAD_FILE", {"fileId": file_id})
        content = data.get("downloaded_file_content", data) if isinstance(data, dict) else data
        if isinstance(content, dict):
            url = content.get("s3url") or content.get("url")
            if not url or not url.startswith("https://"):
                raise Refused("Composio's download answer had no file in it")
            import urllib.request
            with urllib.request.urlopen(url, timeout=60) as resp:
                content = resp.read().decode("utf-8")
        try:
            bundle = json.loads(content)
        except (TypeError, ValueError):
            raise Refused(f"{job_id}: the backup file isn't a factory job backup")
        if bundle.get("format") != "factory-job-backup/1" or not isinstance(bundle.get("files"), dict):
            raise Refused(f"{job_id}: the backup file isn't a factory job backup")
        return bundle

    def files(self, job_id):
        return sorted(self.load(job_id)["files"])

    def cat(self, job_id, name):
        files = self.load(job_id)["files"]
        if name not in files:
            raise Refused(f"{job_id} has no {name} in the backup")
        return files[name]

    def pull(self, job_id, dest):
        for name, text in self.load(job_id)["files"].items():
            if name.startswith("/") or ".." in Path(name).parts:
                continue
            out = Path(dest) / name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(text.encode("utf-8"))  # byte for byte, CRLF included
