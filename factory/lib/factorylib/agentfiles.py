"""Reading the files agents write: a verdict line, `KEY: value` lines, a `## Section`.

    first_line(path), header(path), section(path, heading), after_heading(path)
    section_of(text, heading)               the same from text already read
    set_aside(path)     keep a file that no longer counts under another name
"""

import re


def first_line(path):
    return path.read_text(errors="replace").split("\n", 1)[0].strip() if path.exists() else None


def header(path):
    """KEY: value lines at the top of an agent's file, up to the first blank line."""
    fields = {}
    for line in path.read_text(errors="replace").splitlines():
        if not line.strip():
            break
        key, _, value = line.partition(":")
        fields[key.strip().upper()] = value.strip()
    return fields


def section_of(text, heading):
    """Body of a `## heading` section, or None."""
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else None


def section(path, heading):
    return section_of(path.read_text(), heading)


def set_aside(path):
    """Keep a file that no longer counts as superseded-<name>-<n>.md."""
    if path.exists():
        n = len(list(path.parent.glob(f"superseded-{path.stem}-*.md"))) + 1
        path.rename(path.with_name(f"superseded-{path.stem}-{n}.md"))


def after_heading(path):
    return path.read_text().split("\n", 1)[1].strip()
