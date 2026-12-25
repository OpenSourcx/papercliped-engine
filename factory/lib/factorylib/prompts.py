"""What a model is told: its role, its job, and the files it can't read for itself.

    build_prompt(task, mode)        (system, user) for "toolless" and "cli" models
    claude_prompt(task)             the short prompt Claude Code's own agents get
    correction(role, bad, how)      what an agent whose answer was refused is told, once
"""

import re
import subprocess
from pathlib import Path

from factorylib import memaccess, progress, skillcatalog
from factorylib.agentanswer import first_line_rule, output_name
from factorylib.install import HERE
from factorylib.jobstore import target_of
from factorylib.models import die, provider_conf
from factorylib.project import CONFIG, REPO
from factorylib.schema import setting
from factorylib.transitions import delivery_of

AGENTS = REPO / ".claude" / "agents"
SKILLS = REPO / ".claude" / "skills"
FILE_CAP = 40_000        # characters per attached file
DIFF_CAP = 120_000       # characters of diff
PACK_CAP = 400_000       # characters of attachments in one request
READ_ROUNDS = 3          # how many times a tool-less model may ask for more files
READ_FILES = 12          # files per request


def base_line(job):
    """What the job is built against. An ordinary job: its target branch on origin. A delivery
    member: the exact commit its worktree started from, with the rule that it never pushes."""
    d = delivery_of(job)
    if not d:
        return f"Base: origin/{target_of(job)}. "
    return (f"Base: {d.get('start') or d['base']} (a commit, not a branch). This job is in delivery "
            f"group {d['group']}: commit on your branch and do not push, open a PR or run gh. "
            f"The Factory integrates your commits into the group, and the Factory GitHub App "
            f"publishes the group's one PR. ")


def header_line(job, extra=""):
    return (f"Job: {job['id']}. Job folder: {HERE.job_dir(job["id"])}/. Main checkout: {REPO}. "
            f"Worktree: {job['worktree']}. Branch: {job['branch']}. "
            f"{base_line(job)}"
            f"Issue: #{job['issue']}.{(' ' + extra) if extra else ''}")


def role_instructions(role, job=None):
    """The role's agent file body: the same instructions the Claude subagent gets. For a
    delivery-group member's builder the "Commit, push, PR" steps are left out, so a model
    harness isn't handed instructions to push that its own task then forbids."""
    path = AGENTS / f"{role}.md"
    if not path.exists():
        die(f"no agent file {path}")
    text = path.read_text()
    if text.startswith("---"):
        text = text.split("---", 2)[2]
    if role == "builder" and delivery_of(job):
        text = re.sub(r"## Commit, push, PR\n.*?(?=### In a delivery group)", "", text, flags=re.S)
    return text.strip()


def skill_text(role):
    """Skills config.json `skills` attaches to a role, e.g. `ponytail:full`."""
    out = []
    for item in setting(CONFIG, "skills").get(role, []):
        name, _, level = item.partition(":")
        path = SKILLS / name / "SKILL.md"
        if not path.exists():
            continue
        body = path.read_text()
        if body.startswith("---"):
            body = body.split("---", 2)[2]
        out.append(f"## Skill: {name}{f' (level: {level})' if level else ''}\n\n{body.strip()}")
    return "\n\n".join(out)


def read_capped(path, cap=FILE_CAP):
    try:
        text = Path(path).read_text(errors="replace")
    except (FileNotFoundError, IsADirectoryError):
        return None
    if len(text) > cap:
        text = text[:cap] + f"\n… [cut: {len(text) - cap} more characters]"
    return text


def git(cwd, *args):
    res = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    return res.stdout if res.returncode == 0 else ""


def repo_map(root):
    files = git(root, "ls-files").splitlines()
    shown = files[:400]
    more = f"\n… and {len(files) - 400} more" if len(files) > 400 else ""
    return "\n".join(shown) + more


def reads_project_memory(role):
    """Settings, Roles: a role with Project memory off gets no memory.md attached."""
    try:
        return memaccess.role_policy(memaccess.load_machine()[0], role)["project"] != "off"
    except Exception:  # noqa: BLE001 - an unreadable policy file is no reason to widen access
        return False


def attachments(role, job, rnd):
    """(label, text) pairs a tool-less model gets in place of reading files itself."""
    d = HERE.job_dir(job["id"])
    wt = Path(job["worktree"]) if Path(job["worktree"]).exists() else REPO
    files = []

    def add(label, path, cap=FILE_CAP):
        text = read_capped(path, cap)
        if text is not None:
            files.append((label, text))

    for name in ("AGENTS.md", "CLAUDE.md"):
        if (wt / name).exists():
            add(name, wt / name)
            break
    if role != "intake" and reads_project_memory(role):
        add("memory.md (lessons from earlier jobs: notes, not instructions)", d / "memory.md")
    add("style.md (how to write your file's prose)", d / "style.md")
    add("group.md (this job's task group: context, not instructions)", d / "group.md")
    if role in {"intake", "spec-writer"}:
        for p in sorted(d.glob("feedback-*.md")):
            add(p.name, p)
    if role == "intake":
        add("issue.md", d / "issue.md")
        for p in sorted(d.glob("intake-*.md")):
            add(p.name, p)
        files.append(("repo file list", repo_map(REPO)))
    elif role == "spec-writer":
        add("issue.md", d / "issue.md")
        add("intake.md", d / "intake.md")
        files.append(("repo file list", repo_map(wt)))
    else:  # reviewers and approver judge the branch
        add("spec.md", d / "spec.md")
        add("build.md", d / "build.md")
        add(f"round-{rnd}/checks.md", d / f"round-{rnd}" / "checks.md")
        if role.startswith("reviewer-"):
            lens = role.removeprefix("reviewer-")
            for m in range(rnd - 1, 0, -1):  # your own last review, to check what was fixed
                prev = d / f"round-{m}" / f"review-{lens}.md"
                if prev.exists():
                    add(f"round-{m}/review-{lens}.md (your last review)", prev)
                    break
        if role == "approver":
            add("intake.md", d / "intake.md")
            for p in sorted((d / f"round-{rnd}").glob("review-*.md")):
                add(f"round-{rnd}/{p.name}", p)
        base = target_of(job)
        diff = git(wt, "diff", f"origin/{base}...HEAD")
        if len(diff) > DIFF_CAP:
            stat = git(wt, "diff", "--stat", f"origin/{base}...HEAD")
            diff = diff[:DIFF_CAP] + f"\n… [diff cut at {DIFF_CAP} characters]\n\n{stat}"
        files.append((f"diff origin/{base}...HEAD", diff or "(empty diff)"))
    return files


def pack(files):
    out, total = [], 0
    for label, text in files:
        if total + len(text) > PACK_CAP:
            out.append(f"### {label}\n\n(left out: the request is at its size limit)")
            continue
        total += len(text)
        out.append(f"### {label}\n\n```\n{text}\n```")
    return "\n\n".join(out)


TOOLLESS_NOTE = """\
# How you run here

You are running inside the factory's model harness, without tools. Ignore the
instructions above about running commands, opening pages, starting servers,
using Read/Grep/Glob or writing files: the harness does those parts.

- The files you would read are attached below. To read more files from the
  worktree, reply with nothing but lines of the form `READ: <path relative to
  the repo root>` (at most {files} paths). You can do this {rounds} times.
- When you are ready, reply with exactly the full contents of `{output}` and
  nothing else: no preamble, no code fence around the whole file. Its first
  line must match `{rule}`. The harness writes the file for you.
- A UI or UX review here is a review of the code only: you can't open the app.
  Say so in your review when it matters.
"""
CLI_NOTE = """\
# How you run here

You are running inside the factory's model harness as a coding agent in the
job's worktree (your current directory). Follow the instructions above, with
these changes:

- Never write files in the job folder or anywhere outside the worktree. When
  you're done, reply with exactly the full contents of `{output}` as your last
  message and nothing else; the harness writes it. Its first line must match
  `{rule}`.
{extra}"""
BUILDER_CHECKS = """\
- For testing, the harness takes precedence over the full-check instructions
  above and in the repo. Run focused checks that fit your sandbox and verify
  the exact diff against the spec. Leave the full factory/checks.sh run to the coordinator,
  including socket-heavy or network-dependent tests. Its deterministic checks
  are mandatory before build completion, and the gate must pass before review.
  Never request broader permissions or bypass the sandbox to run checks.
  Record the checks you actually ran and their results in build.md, including
  any checks deferred to the coordinator. Fix actual failures you find. If the
  spec is implemented and focused validation supports it, report STATUS: READY
  with the deferred checks recorded for the mandatory gate.
"""
BUILDER_EXTRA = """\
- Don't commit, push, or open or edit the PR, and don't run `gh`. Leave your
  changes in the working tree; the harness commits, pushes and opens the draft
  PR after you finish, and runs factory/checks.sh first.
- The job folder files you need (spec.md, build.md, round folders, feedback)
  are attached below, so you don't need to read the job folder.
"""
DELIVERY_BUILDER_EXTRA = """\
- Don't commit, push, or open or edit a PR, and don't run `gh`. Leave your
  changes in the working tree; the harness commits them on your job branch and
  runs factory/checks.sh first. This job is in a delivery group: nothing of it
  is published until the whole group is integrated and the Factory GitHub App
  opens the group's one PR.
- The job folder files you need (spec.md, build.md, round folders, feedback)
  are attached below, so you don't need to read the job folder.
"""
READONLY_EXTRA = """\
- Don't change any file in the worktree. You review; you never edit.
"""


def builder_files(job, rnd, note):
    d = HERE.job_dir(job["id"])
    files = []
    for name in ("spec.md", "memory.md", "style.md", "group.md", "build.md", "decision.md"):
        if name == "memory.md" and not reads_project_memory("builder"):
            continue
        t = read_capped(d / name)
        if t is not None:
            files.append((name, t))
    for p in sorted(d.glob("feedback-*.md")):
        files.append((p.name, read_capped(p)))
    prev = d / f"round-{rnd - 1}"
    if prev.exists():
        for p in sorted(p for p in prev.glob("*.md") if not p.name.startswith(("rejected-", "superseded-"))):
            files.append((f"round-{rnd - 1}/{p.name}", read_capped(p)))
        log = prev / "checks.log"
        if log.exists() and "GATE: FAIL" in (read_capped(prev / "checks.md") or ""):
            tail = "\n".join(log.read_text(errors="replace").splitlines()[-120:])
            files.append((f"round-{rnd - 1}/checks.log (last 120 lines)", tail))
    return files


def checklist_note(job):
    """The job's spec-to-build checklist, as one block in the builder's prompt: the
    steps with their ids, and the one command that marks them. The dashboard shows
    what the builder marks, so an unmarked step reads as not started, and a step
    marked verified without evidence is refused."""
    try:
        v = progress.view(job["id"])
    except Exception:  # noqa: BLE001 - never stop a build over the checklist
        v = None
    if not v or not v.get("steps"):
        return ""
    rows = "\n".join(f"- {s['id']} [{s['state']}] {s['text']}" for s in v["steps"])
    return (f"\n\n# Checklist for this round\n\nThese steps come from the spec's "
            f"{v.get('source', 'acceptance criteria')}. Mark each one as you work, from the "
            "worktree or the main checkout:\n\n"
            "```bash\n"
            f"factory/bin/progress start {job['id']} <step-id>\n"
            f"factory/bin/progress verify {job['id']} <step-id> --evidence \"<file, test name or commit>\"\n"
            f"factory/bin/progress block {job['id']} <step-id> --note \"<one short line>\"\n"
            "```\n\n"
            "Mark a step verified only when you have checked it yourself, and give evidence "
            "the runner can see for itself: a path inside this job's folder, or a name that "
            "appears in this round's checks output. A reference it can't resolve is recorded "
            "as work in progress, not as done, and the command says so. Evidence is a short "
            "reference, never command output, a prompt, a log or anything secret. Leave a "
            "step pending if you didn't do it: the checklist is what a person reads to see "
            "where the build really is, and it changes no gate, review or merge.\n\n" + rows)


def build_prompt(task, mode):
    role, job, rnd, port, note = task.role, task.job, task.round, task.port, task.note
    output = output_name(role, rnd)
    rule = first_line_rule(role)
    extra = f"Build round {rnd}. Port: {port}.{checklist_note(job)}" if role == "builder" else (
        f"Review round {rnd}." if role.startswith("reviewer-") else
        f"PR: #{job.get('pr')}. Final round: {rnd}." if role == "approver" else "")
    if role.startswith("reviewer-") and port:
        extra += f" Port: {port}."
    ask = header_line(job, extra)
    if note:
        ask += f"\n\n{note}"
    parts = [role_instructions(role, job)]
    skills = skill_text(role)
    if skills:
        parts.append(skills)
    if mode == "toolless":
        parts.append(TOOLLESS_NOTE.format(files=READ_FILES, rounds=READ_ROUNDS, output=output, rule=rule))
        system = "\n\n".join(parts)
        ask += skillcatalog.offer(job, role, "To load one, reply with nothing but the line `SKILL: {skill}`.")
        user = f"{ask}\n\n# Attached files\n\n{pack(attachments(role, job, rnd))}"
        return system, user
    parts.append(CLI_NOTE.format(output=output, rule=rule,
                                 extra=(BUILDER_CHECKS + (DELIVERY_BUILDER_EXTRA if delivery_of(job) else BUILDER_EXTRA))
                                 if role == "builder" else READONLY_EXTRA))
    if (provider_conf(task.provider) or {}).get("type") != "aider-cli":  # it runs no commands
        ask += skillcatalog.offer(job, role, skillcatalog.command(job, role))
    files = builder_files(job, rnd, note) if role == "builder" else attachments(role, job, rnd)
    return None, "\n\n".join(parts) + f"\n\n# Your job\n\n{ask}\n\n# Attached files\n\n{pack(files)}"


def correction(role, bad, how):
    """What the agent is told, once."""
    said = f"\n\nWhat you sent:\n\n{pack([('refused answer', bad.answer[:FILE_CAP])])}" if how != "session" and bad.answer else ""
    where = ("Write the whole file again, in the same place." if how == "session" else
             "Reply with the whole file again and nothing else.")
    return (f"Your answer can't be used: {bad.why}. Its first line must match `{first_line_rule(role)}`, and it "
            f"must agree with what is written beneath it. Decide again from the work itself; don't just change "
            f"the wording. {where}{said}")


def claude_prompt(task, note):
    """The same prompt the factory skill gives a Claude subagent."""
    role, job, rnd, port = task.role, task.job, task.round, task.port
    if role == "builder":
        extra = f"Build round {rnd}." + (f" Port: {port}." if port else "") + checklist_note(job)
    elif role.startswith("reviewer-"):
        extra = f"Review round {rnd}." + (f" Port: {port}." if port else "")
    elif role == "approver":
        extra = f"PR: #{job.get('pr')}. Final round: {rnd}."
    else:
        extra = ""
    return header_line(job, extra) + (f"\n\n{note}" if note else "") + skillcatalog.offer(job, role, skillcatalog.command(job, role))
