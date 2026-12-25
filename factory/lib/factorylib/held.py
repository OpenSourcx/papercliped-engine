"""Records that are kept and shown, and that nothing acts on until their owner decides.

    jobs(root)          {id: held job}      groups(root)    {id: held group}
    job(root, job_id)   one held job, or None
    member(root, issue, job)   (group, member) of a held group that names this issue or job, or (None, None)

A held job has id, issue, title, stage, type, state and why. Two kinds of record are held:
  needs-owner-revalidation   a grouped App job or group from before the protected store. Its files alone
                             prove nothing, so it is never started, integrated, approved or published.
  needs-newer-factory        a job saved in a format this version can't read, left by a rollback.

With `store=False` the protected store is never opened, and a job or group that belongs in it has a third state:
  in-protected-store         its real record is the coordinator's.

Reading one takes no lock and writes nothing. Loading one for a command is still refused
(jobstore.load, groupstore.load); this only lets every other job go on. A file that is simply
damaged isn't held: it stays an error.
"""

from pathlib import Path

from factorylib import delivery_store, groupstore, jobfile
from factorylib.files import read_json
from factorylib.schema import setting

LEGACY, NEWER, STORED = "needs-owner-revalidation", "needs-newer-factory", "in-protected-store"
WHY = {LEGACY: "made before protected delivery; only the owner's migration makes it usable (docs/GROUP-DELIVERY-ISOLATION.md)",
       NEWER: "saved by a newer Factory; update this install to go on with it",
       STORED: "its record is in the protected store; see the board"}


def _delivery(root, find, name, store):
    """The state of a grouped App record outside the protected store, or None when the store's own record decides."""
    if not setting(delivery_store.config(root), "github.app.delivery_store"):
        return LEGACY
    return STORED if not store else None if find(root, name).exists() else LEGACY


def job(root, job_id, store=True):
    if not jobfile.JOB_ID.fullmatch(job_id):
        return None
    path = groupstore.jobs_dir(root) / job_id / "job.json"
    if not path.is_file():
        return None
    raw = read_json(path)
    if not isinstance(raw, dict) or raw.get("id") != job_id or type(raw.get("issue")) is not int:
        return None
    if jobfile.newer(raw):
        state = NEWER
    elif delivery_store.enabled(root) and raw.get("delivery") and not jobfile.problem(raw):
        state = _delivery(root, delivery_store.job_path, job_id, store)
    else:
        state = None
    if state is None:
        return None
    text = {k: raw[k] if isinstance(raw.get(k), str) else None for k in ("title", "stage", "type")}
    return {"id": job_id, "issue": raw["issue"], **text, "state": state, "why": WHY[state]}


def jobs(root):
    d = groupstore.jobs_dir(root)
    found = (job(root, p.name) for p in sorted(d.iterdir())) if d.is_dir() else ()
    return {j["id"]: j for j in found if j}


def groups(root):
    return {gid: g for gid, (g, state) in group_states(root).items() if state == LEGACY}


def group_states(root, store=True):
    """{id: (group, state)} for every App delivery group whose file isn't the record that decides."""
    if not delivery_store.enabled(root):
        return {}
    out = {}
    folder = groupstore.groups_dir(root)
    for gid in sorted(d.name for d in folder.iterdir() if groupstore.ID.fullmatch(d.name)) if folder.is_dir() else ():
        g = groupstore.legacy(root, gid)
        state = _delivery(root, lambda r, n: delivery_store.evidence(r, "groups", n), gid, store) if g else None
        if state:
            out[gid] = (g, state)
    return out


def member(root, issue=None, job=None):
    return groupstore.find_member(groups(root).values(), issue=issue, job=job)
