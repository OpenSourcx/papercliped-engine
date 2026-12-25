"""Does a reviewer's or the approver's file agree with its own first line?

One rule for every provider, for sessions and the runner, and for a group's evidence:
  VERDICT: PASS     needs a Findings section with nothing in it ("None.").
  VERDICT: CHANGES  needs at least one finding.
  APPROVE           needs an "Acceptance criteria" list with every item met.
  ESCALATE          has no rule: a person decides anyway.
Notes never count as findings. Imported by agent, job and group; it runs nothing.
"""

import re

REVIEW = re.compile(r"VERDICT:\s*(PASS|CHANGES)")
NOTHING = {"", "none", "no findings", "n/a", "nothing"}
NUMBERED = re.compile(r"\d+[.)]\s+\S")
ITEM = re.compile(r"(?:[-*+]|\d+[.)])\s+\S")
STATUS = re.compile(r"(?:[:;|(\u2013\u2014]|\s-)\s*(not met|unmet|not yet met|(?:partially|partly|mostly) met|met)\b", re.I)


def first_line(text):
    return text.split("\n", 1)[0].strip()


def section(text, heading):
    """Everything under each `## <heading>`, up to the next heading of that level. None
    when there is no such section. Headings inside a code block are not headings."""
    found, on, fence = None, False, None
    for line in text.splitlines():
        mark = re.match(r"\s*(`{3,}|~{3,})", line)
        if mark and fence is None:
            fence = mark[1]
        elif mark and mark[1].startswith(fence):
            fence = None
        elif fence is None and re.match(r"#{1,2}\s", line):
            on = line.lstrip("#").strip().rstrip(":").lower() == heading.lower()
            if on and found is None:
                found = []
            continue
        if on:
            found.append(line)
    return None if found is None else "\n".join(found).strip()


def plain(text):
    return re.sub(r"[*_`]", "", text)


def has_findings(text):
    """Whether a Findings section names anything. Only a bare "None." (or the like) is empty."""
    lines = [re.sub(r"^(?:[-+]|\d+[.)])\s+", "", plain(l).strip()).rstrip(".").strip().lower()
             for l in text.splitlines()]
    return any(l not in NOTHING for l in lines)


def criteria(text):
    """The list items of an Acceptance criteria section, each with its continuation lines.
    In a numbered list only the numbers are criteria; bullets between them belong to the
    item above."""
    lines, items = text.splitlines(), []
    start = NUMBERED if any(NUMBERED.match(line) for line in lines) else ITEM
    for line in lines:
        if start.match(line):
            items.append(line)
        elif items:
            items[-1] += "\n" + line
    return items


def review_problem(text):
    m = REVIEW.fullmatch(first_line(text))
    if not m:
        return "the first line isn't VERDICT: PASS or VERDICT: CHANGES"
    findings = section(text, "Findings")
    if findings is None:
        return f"it says {m[1]} but has no `## Findings` section"
    if m[1] == "PASS" and has_findings(findings):
        return "it says PASS but lists findings (only \"None.\" may be there; observations go under Notes)"
    if m[1] == "CHANGES" and not has_findings(findings):
        return "it says CHANGES but lists no finding"
    return None


def decision_problem(text):
    first = first_line(text)
    if first == "ESCALATE":
        return None
    if first != "APPROVE":
        return "the first line isn't APPROVE or ESCALATE"
    return acceptance_problem(text)


def acceptance_problem(text):
    """Acceptance proof for automatic approval or guarded human escalation."""
    items = criteria(section(text, "Acceptance criteria") or "")
    if not items:
        return "it says APPROVE but lists no acceptance criteria"
    for item in items:
        said = [s.lower() for s in STATUS.findall(plain(item))]
        if not said or set(said) != {"met"}:
            what = plain(item).split("\n")[0][:80]
            return (f"it says APPROVE but a criterion isn't met: {what!r}" if said else
                    f"it says APPROVE but a criterion doesn't say `: met`: {what!r}")
    return None


def problem(role, text):
    """Why this role's file contradicts itself, or None. Roles without a verdict have no rule."""
    if role.startswith("reviewer-"):
        return review_problem(text)
    return decision_problem(text) if role == "approver" else None
