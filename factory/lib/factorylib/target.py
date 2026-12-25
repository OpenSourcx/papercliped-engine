"""What a job's work is measured against.

    branch(job, default)    the branch the job was created against
    base(job, default)      the ref or commit its changes start from
"""


def branch(job, default):
    """A task group's own target branch, or the project's default: recorded in job.json when the
    job was created and fixed from then on. An older job has none recorded and keeps the default."""
    return (job or {}).get("target_branch") or default


def base(job, default):
    """origin/<target>, or for a delivery-group member the commit its worktree started from (its
    group's tip then, not the project branch)."""
    d = job.get("delivery")
    if isinstance(d, dict) and d.get("mode") == "group":
        return d.get("start") or d["base"]
    return f"origin/{branch(job, default)}"
