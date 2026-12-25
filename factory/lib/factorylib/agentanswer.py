"""An agent's answer: the file it must write, and whether that file can be used.

    output_name(role, round), first_line_rule(role)
    clean_output(text), extract_file(role, text)    the file inside a model's last message
    check_answer(role, answer, text, ...)           raises BadOutput unless it is usable
    set_aside(job, role, round)                     keep a refused file under another name
"""

import re

from factorylib import verdicts
from factorylib.install import HERE
from factorylib.provider import BadOutput, check_stop

OUTPUT = {  # role → (file in the job folder, regex its first line must match)
    "intake": ("intake.md", r"DECISION:\s*(ACCEPT|NEEDS-INFO|REJECT)"),
    "spec-writer": ("spec.md", r"#\s+\S.*"),
    "builder": ("build.md", r"STATUS:\s*(READY|BLOCKED)"),
    "approver": ("decision.md", r"(APPROVE|ESCALATE)"),
}
REVIEW_FIRST_LINE = r"VERDICT:\s*(PASS|CHANGES)"


def output_name(role, rnd):
    if role.startswith("reviewer-"):
        return f"round-{rnd}/review-{role.removeprefix('reviewer-')}.md"
    return OUTPUT[role][0]


def first_line_rule(role):
    return REVIEW_FIRST_LINE if role.startswith("reviewer-") else OUTPUT[role][1]


def clean_output(text):
    """Strip a fence wrapped around the whole reply, and leading blank lines."""
    t = text.strip()
    m = re.fullmatch(r"```[a-zA-Z]*\n(.*)\n```", t, re.S)
    if m:
        t = m.group(1).strip()
    return t + "\n"


def output_problem(role, text):
    """Why Factory can't take this file as the role's answer, or None."""
    first = text.split("\n", 1)[0].strip()
    if re.fullmatch(first_line_rule(role), first) is None:
        return f"first line {first[:80]!r} doesn't match {first_line_rule(role)}"
    return verdicts.problem(role, text)


def check_answer(role, out, text, provider, usage, session=None):
    """Raise unless `out` is a usable answer. None means there is none, and `text` is what
    the agent said last."""
    if out is None:
        check_stop(provider, text)
        raise BadOutput(f"{provider}'s last message has no line matching {first_line_rule(role)}", usage, text, session)
    why = output_problem(role, out)
    if why:
        raise BadOutput(f"{provider}'s answer was refused: {why}", usage, out, session)


def set_aside(job, role, rnd):
    """Keep an answer that can't be used as rejected-<name>-<n>.md, so nothing reads it as one."""
    dest = HERE.job_dir(job["id"]) / output_name(role, rnd)
    if dest.exists():
        n = len(list(dest.parent.glob(f"rejected-{dest.stem}-*.md"))) + 1
        dest.rename(dest.with_name(f"rejected-{dest.stem}-{n}.md"))


def extract_file(role, text):
    """The output file from a CLI agent's last message: from the first line that
    matches the role's first-line rule to the end."""
    lines = clean_output(text).splitlines()
    for i, line in enumerate(lines):
        if re.fullmatch(first_line_rule(role), line.strip()):
            return clean_output("\n".join(lines[i:]))
    return None
