"""The list of skills and words the board shows. It only describes: nothing here is fetched, loaded or turned on.

    library(root)       {"skills", "words"} for one project: Factory's list, then the project's own

Factory's list is factory/skills/library.json. A project adds its own in factory/skills/project.json, as `project:<name>`;
that file is never part of Factory, and no other project sees it. What may really be loaded is decided in skillcatalog.
"""

import re
from pathlib import Path

from factorylib import skillcatalog
from factorylib.files import read_json
from factorylib.install import HERE
from factorylib.schema import setting

FIELDS = {"id", "kind", "publisher", "use", "source", "revision", "license"}
SOURCE = re.compile(r"(https://[^\s\"'<>]+)?")


def listed(path, ours):
    """The well-formed entries of one file. A project's file can't use another library's name."""
    raw = read_json(path)
    good = [e for e in raw if isinstance(e, dict) and set(e) == FIELDS and all(isinstance(v, str) and len(v) < 400 for v in e.values())
            and skillcatalog.NAME.fullmatch(e["id"]) and SOURCE.fullmatch(e["source"])
            and e["id"].startswith("project:") != ours] if isinstance(raw, list) else []
    ids = [e["id"] for e in good]
    return [e for e in good if ids.count(e["id"]) == 1]


def words():
    text = (HERE.factory / "glossary.md").read_text()
    return [{"word": word, "means": " ".join(means.replace("*", "").replace("`", "").split())}
            for word, means in re.findall(r"^- \*\*([^*]+):\*\* (.+(?:\n  .+)*)", text, re.M)]


def library(root):
    reviewed, chosen = skillcatalog.entries(), setting(read_json(Path(root) / "factory" / "config.json") or {}, "skill_choice")
    skills = []
    for e in [*listed(HERE.factory / "skills" / "library.json", True), *listed(Path(root) / "factory" / "skills" / "project.json", False)]:
        known = reviewed.get(e["id"])
        ready = bool(known and known["status"] == "reviewed" and known["revision"] == e["revision"])
        name = skillcatalog.name_of(known) if ready else None
        skills.append({**e, "status": "own" if e["id"].startswith("factory:") else "reviewed" if ready else "listed",
                       "note": (known or {}).get("changed", ""), "roles": known["roles"] if ready else [], "name": name,
                       "on": [role for role, names in chosen.items() if ready and role in known["roles"] and name in (names or [])]})
    return {"skills": skills, "words": words()}
