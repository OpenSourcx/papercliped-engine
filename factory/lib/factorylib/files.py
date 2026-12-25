"""Reading and writing Factory's own files, so that nobody ever sees half of one.

    read_json(path)             what is in it, or None when it is missing or isn't JSON
    write(path, text)           whole or not at all; makes the folder
    write_json(path, data)
        private=True            for you alone: the file, and its folder
    read_jsonl(path), append_jsonl(path, row)   one JSON value a line; a line that isn't JSON is skipped
    locked(path)                a `with` block that one process at a time can be in; `path` is the lock file
"""

import fcntl
import json
import os
import stat
import secrets
from contextlib import contextmanager
from pathlib import Path


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def write(path, text, private=False):
    path = Path(os.path.abspath(path))
    # Walk the directory chain with descriptors. A worker cannot redirect a write
    # into coordinator evidence by swapping a job directory for a symlink.
    flags = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open("/", flags)
    tmp = None
    try:
        for part in path.parent.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=directory)
            except FileNotFoundError:
                try:
                    os.mkdir(part, dir_fd=directory)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        parent = os.open(".", os.O_RDONLY | os.O_DIRECTORY, dir_fd=directory)
        os.close(directory)
        directory = parent
        if private:
            os.fchmod(directory, 0o700)
        tmp = f".{path.name}.{secrets.token_hex(16)}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        with os.fdopen(fd, "w") as f:
            f.write(text)
            os.fchmod(f.fileno(), 0o600 if private else 0o644)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path.name, src_dir_fd=directory, dst_dir_fd=directory)
        tmp = None
        os.fsync(directory)
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp, dir_fd=directory)
            except FileNotFoundError:
                pass
        os.close(directory)


def write_json(path, data):
    write(path, json.dumps(data, indent=2) + "\n")


def read_jsonl(path):
    out = []
    try:
        with open(path) as f:
            for ln in f:
                ln = ln.strip()
                if ln:
                    try:
                        out.append(json.loads(ln))
                    except ValueError:
                        continue
    except OSError:
        pass
    return out


def append_jsonl(path, row, private=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600 if private else 0o644)
    with os.fdopen(fd, "a") as f:
        f.write(json.dumps(row) + "\n")


@contextmanager
def locked(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open_lock(path) as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def open_lock(path):
    """Open a lock without following a final symlink or truncating any file."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(f"Not a regular lock file: {path}")
    return os.fdopen(fd, "r+")
