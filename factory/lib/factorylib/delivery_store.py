"""Protected grouped App history and coordinator evidence.

The delivery directory is provisioned by the owner with the broker's read group.
No Git operation in this module opens a worker repository as coordinator.
"""
import json
import os
import pwd
import re
import selectors
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from factorylib import isolate
from factorylib.files import read_json
from factorylib.schema import setting
from factorylib.transitions import Refused

CONFIG = "[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = true\n"
MAX_PACK = 512 * 1024 * 1024


def config(root):
    return read_json(Path(root) / "factory/config.json") or {}


def enabled(root):
    return setting(config(root), "github.auth") == "app"


def private(root):
    conf = config(root)
    repo = setting(conf, "github.repo")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise Refused("Delivery requires an explicit configured repository")
    path = isolate.ensure_store(isolate.approvals_dir(conf, repo))
    checkout = Path(root).resolve()
    delivery = Path(setting(conf, "github.app.delivery_store"))
    if (path.resolve() != path or path == checkout or checkout in path.parents
            or delivery == path or delivery in path.parents or path in delivery.parents
            or isolate.own_private_dir(path, os.getuid())):
        raise Refused("Unsafe coordinator evidence directory")
    return path


def evidence(root, kind, name):
    if not re.fullmatch(r"[a-zA-Z0-9-]+", name):
        raise Refused("Invalid evidence identity")
    folder = private(root) / kind
    folder.mkdir(mode=0o700, exist_ok=True)
    if isolate.own_private_dir(folder, os.getuid()):
        raise Refused("Unsafe delivery evidence directory")
    path = folder / (name + ".json")
    verify_file(path)
    return path


def verify_file(path):
    if os.path.lexists(path):
        st = path.lstat()
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                or st.st_nlink != 1 or st.st_mode & 0o022):
            raise Refused(f"Unsafe protected evidence file: {path}")


def job_path(root, name, *, create=False):
    folder = evidence(root, "delivery-jobs", name).parent / name
    if create:
        folder.mkdir(mode=0o700, exist_ok=True)
    if os.path.lexists(folder) and isolate.own_private_dir(folder, os.getuid()):
        raise Refused("Unsafe protected job evidence folder")
    path = folder / "job.json"
    verify_file(path)
    return path


def python():
    """The system interpreter both accounts run. Never one the worker could have replaced."""
    for path in ("/usr/bin/python3", "/usr/local/bin/python3"):
        real = Path(path).resolve()
        trail = {real, *real.parents, *Path(path).parents}
        if real.is_file() and all(p.stat().st_uid == 0 and not p.stat().st_mode & 0o022 for p in trail):
            return path
    raise Refused("Delivery needs the system's own python3 in /usr/bin or /usr/local/bin")


def environment():
    return {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent",
            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_NO_REPLACE_OBJECTS": "1", "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "Factory", "GIT_AUTHOR_EMAIL": "factory@localhost",
            "GIT_COMMITTER_NAME": "Factory", "GIT_COMMITTER_EMAIL": "factory@localhost"}


def command(path, *args):
    return ["git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.ext.allow=never",
            "-c", "core.fsync=all",
            "--git-dir", str(path), *args]


def run_git(path, *args, **kwargs):
    # Bound decompression and object parsing even for a malicious compressed pack.
    limit = ("import os,resource,sys; "
             "resource.setrlimit(resource.RLIMIT_AS,(1610612736,)*2); "
             "resource.setrlimit(resource.RLIMIT_FSIZE,(536870912,)*2); "
             "resource.setrlimit(resource.RLIMIT_CPU,(120,)*2); "
             "os.execvp(sys.argv[1],sys.argv[1:])")
    return subprocess.run([python(), "-I", "-c", limit, *command(path, *args)],
                          env=environment(), cwd="/", timeout=120, umask=0o027, **kwargs)


def initialize(path):
    path.mkdir(mode=0o750, exist_ok=True)
    subprocess.run(["git", "init", "--bare", "--template=", str(path)], env=environment(),
                   capture_output=True, check=True, timeout=30, umask=0o027)
    (path / "config").write_text(CONFIG)


def validate(path):
    uid = os.getuid()
    for item in [path, *path.parents]:
        st = item.lstat()
        if (not stat.S_ISDIR(st.st_mode) or st.st_uid not in (0, uid)
                or st.st_mode & 0o022 and not (st.st_uid == 0 and st.st_mode & stat.S_ISVTX)):
            raise Refused(f"Unsafe delivery parent: {item}")
    validate_entries(path)


def validate_entries(path):
    uid = os.getuid()
    for item in [path, *path.rglob("*")]:
        st = item.lstat()
        if (st.st_uid != uid or st.st_mode & 0o022 or
                not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode) and st.st_nlink == 1)):
            raise Refused(f"Unsafe delivery entry: {item}")
        if item.name in {"alternates", "http-alternates", "grafts", "shallow", "commondir", "replace"} or item.suffix == ".promisor" or "system.posix_acl_access" in os.listxattr(item) or "system.posix_acl_default" in os.listxattr(item):
            raise Refused(f"External Git history: {item}")
    if (path / "config").read_text() != CONFIG:
        raise Refused("Unexpected delivery Git configuration")


def repository(root, *, create=False):
    conf = config(root)
    path = Path(setting(conf, "github.app.delivery_store"))
    if not path.is_absolute() or path.resolve() != path or path == Path(root) or Path(root) in path.parents:
        raise Refused("Configure an absolute protected github.app.delivery_store outside the checkout")
    # Owner provisions the directory and its read group before use.
    if not path.is_dir():
        raise Refused("The protected delivery directory must be provisioned by the owner")
    # Validate parents before initializing.
    for item in [path, *path.parents]:
        st = item.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid not in (0, os.getuid()) or (
                st.st_mode & 0o022 and not (st.st_uid == 0 and st.st_mode & stat.S_ISVTX)):
            raise Refused(f"Unsafe delivery parent: {item}")
    if path.lstat().st_uid != os.getuid() or path.lstat().st_mode & 0o022:
        raise Refused("Delivery directory must belong to the coordinator")
    wrapper = isolate.worker_exec(conf)
    if not wrapper:
        raise Refused("Delivery requires the isolated worker")
    probe = subprocess.run([*wrapper, python(), "-I", "-c",
        "import os,sys; print(os.getuid()); print(int(os.access(sys.argv[1], os.X_OK)))", str(path)],
        cwd="/", capture_output=True, text=True, timeout=30)
    worker_uid = pwd.getpwnam(setting(conf, "github.app.worker_user")).pw_uid
    if worker_uid in (0, os.getuid()) or probe.returncode or probe.stdout.split() != [str(worker_uid), "0"]:
        raise Refused("Worker can traverse delivery storage or isolation probe failed")
    if not any(path.iterdir()):
        if not create:
            raise Refused("Protected delivery repository is not initialized")
        initialize(path)
    validate(path)
    return path


def worker_pack(wrapper, source, head, destination):
    """The worker sees only a pipe. It never inherits a writable pack file descriptor."""
    script = ("import os,resource,sys; "
              "resource.setrlimit(resource.RLIMIT_AS,(1610612736,)*2); "
              "resource.setrlimit(resource.RLIMIT_CPU,(110,)*2); "
              "os.execve('/usr/bin/git', ['git','-c','safe.directory='+sys.argv[1],"
              "'-C',sys.argv[1],'pack-objects','--stdout','--revs'], " + repr(environment()) + ")")
    cmd = [*wrapper, "timeout", "-k", "5", "110", python(), "-I", "-c", script, str(source)]
    deadline = time.monotonic() + 120
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          cwd="/") as proc:
        try:
            proc.stdin.write((head + "\n").encode())
            proc.stdin.close()
            with selectors.DefaultSelector() as reader:
                reader.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not reader.select(remaining):
                        raise Refused("Worker pack export timed out")
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    if destination.tell() + len(chunk) > MAX_PACK:
                        raise Refused("Worker pack exceeds the delivery size limit")
                    destination.write(chunk)
            if proc.wait(timeout=max(0.01, deadline - time.monotonic())):
                raise Refused("Worker pack export failed")
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Refused("Worker pack export failed") from exc
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


def import_pack(root, source, head):
    """Export as worker, verify in a new quarantine, then copy verified pack bytes."""
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        raise Refused("Delivery requires an exact SHA-1 commit")
    destination = repository(root, create=True)
    wrapper = isolate.worker_exec(config(root))
    with tempfile.TemporaryDirectory(dir=private(root)) as temp:
        quarantine = Path(temp) / "quarantine"
        initialize(quarantine)
        with tempfile.TemporaryFile(dir=temp) as pack:
            worker_pack(wrapper, source, head, pack)
            pack.seek(0)
            verify_pack(quarantine, pack, head)
            pack.seek(0)
            result = run_git(destination, "index-pack", "--strict", "--stdin", stdin=pack, capture_output=True)
            if result.returncode:
                raise Refused("Verified delivery pack could not be imported")
    return destination


def verify_pack(path, pack, head):
    result = run_git(path, "index-pack", "--strict", "--threads=1", "--max-input-size="+str(MAX_PACK), "--stdin", stdin=pack, capture_output=True)
    if result.returncode:
        raise Refused("Invalid delivery pack")
    result = run_git(path, "cat-file", "-t", head, capture_output=True)
    if result.returncode or result.stdout.strip() != b"commit":
        raise Refused("Delivery pack lacks the requested commit")
    if run_git(path, "fsck", "--strict", "--full", head, capture_output=True).returncode:
        raise Refused("Delivery pack has invalid or missing objects")


def export_copy(root, head, destination, *, initialize_copy=False):
    """Feed a standalone copy to Git running as the worker, using only pack bytes."""
    source = repository(root)
    wrapper = isolate.worker_exec(config(root))
    with tempfile.TemporaryFile(dir=private(root)) as pack:
        result = run_git(source, "pack-objects", "--stdout", "--revs",
                         input=(head + "\n").encode(), stdout=pack, stderr=subprocess.DEVNULL)
        if result.returncode:
            raise Refused("Cannot export protected history")
        def worker(*args, **kwargs):
            result = subprocess.run([*wrapper, "env", "-i", *[k+"="+v for k,v in environment().items()],
                                     "git", "-C", str(destination), *args], cwd="/", timeout=120,
                                    capture_output=True, **kwargs)
            if result.returncode:
                raise Refused("Cannot create worker delivery copy")
        if initialize_copy:
            worker("init", "--template=")
        pack.seek(0)
        worker("index-pack", "--strict", "--stdin", stdin=pack)
        if initialize_copy:
            worker("-c", "core.hooksPath=/dev/null", "checkout", "--detach", head)


def worker_git(root, folder, *args):
    wrapper = isolate.worker_exec(config(root))
    if not wrapper:
        raise Refused("No isolated worker configured")
    return subprocess.run([*wrapper, "env", "-i", *[k+"="+v for k,v in environment().items()],
                           "git", "-c", "safe.directory=" + str(folder), "-C", str(folder), "-c", "core.hooksPath=/dev/null", *args],
                          cwd="/", capture_output=True, text=True, timeout=120)

def worker_mkdir(root, path):
    if path.parent != Path(root) / ".worktrees":
        raise Refused("Invalid worker copy path")
    subprocess.run([*isolate.worker_exec(config(root)), "mkdir", "--", str(path)],
                   cwd="/", check=True, timeout=30, capture_output=True)


def worker_remove(root, path):
    if path.parent != Path(root) / ".worktrees":
        raise Refused("Invalid worker copy path")
    subprocess.run([*isolate.worker_exec(config(root)), "rm", "-rf", "--", str(path)],
                   cwd="/", check=True, timeout=60, capture_output=True)


def staging_copy(root, head, destination):
    """Populate a private standalone checkout before granting the worker access."""
    source = repository(root)
    subprocess.run(["git", "init", "--template=", str(destination)], env=environment(),
                   cwd="/", check=True, timeout=30, capture_output=True, umask=0o027)
    with tempfile.TemporaryFile(dir=private(root)) as pack:
        result = run_git(source, "pack-objects", "--stdout", "--revs",
                         input=(head + "\n").encode(), stdout=pack, stderr=subprocess.DEVNULL)
        if result.returncode:
            raise Refused("Cannot export staging history")
        pack.seek(0)
        if run_git(destination / ".git", "index-pack", "--strict", "--stdin",
                   stdin=pack, capture_output=True).returncode:
            raise Refused("Cannot import staging history")
    result = subprocess.run(["git", "-C", str(destination), "-c", "core.hooksPath=/dev/null",
                             "checkout", "--detach", head], env=environment(), cwd="/",
                            timeout=120, capture_output=True, umask=0o027)
    if result.returncode:
        raise Refused("Cannot check out protected staging history")


def worker_rename(root, source, destination):
    if source.parent != Path(root) / ".worktrees" or destination.parent != source.parent:
        raise Refused("Invalid worker copy path")
    subprocess.run([*isolate.worker_exec(config(root)), "mv", "-T", "-n", "--", str(source), str(destination)],
                   cwd="/", check=True, timeout=30, capture_output=True)
    if source.exists():
        raise Refused("Member checkout already exists")
