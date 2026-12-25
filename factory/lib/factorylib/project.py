"""This project's settings as the job commands use them, read once from factory/config.json.

    REPO, FACTORY, JOBS, BIN    folders
    LABELS, BASE, CONCURRENCY   the issue labels, the default target branch, how many jobs run at once
    APP_MODE, AS_APP, ...       how Factory acts on GitHub
"""

import json
import os

from factorylib.cli import fail
from factorylib.install import HERE
from factorylib.schema import setting

REPO = HERE.repo
FACTORY = REPO / "factory"
JOBS = FACTORY / "jobs"
BIN = FACTORY / "bin"
CONFIG = json.loads((FACTORY / "config.json").read_text())
LABELS = setting(CONFIG, "labels")
BASE = setting(CONFIG, "base_branch") or fail("settings", "factory/config.json has no base_branch: the branch jobs start from, like main")
CONCURRENCY = setting(CONFIG, "concurrency")
# How Factory acts on GitHub for PR creation and merges. "gh" (the default) is the
# operator's own gh login, as before. "app" is the Factory GitHub App through its
# broker (factory/bin/ghapp): short-lived repo-scoped tokens that never reach this
# process, and never a fallback to a personal token.
AUTH = setting(CONFIG, "github.auth")
APP_MODE = AUTH == "app"
GUARDED_PATHS = setting(CONFIG, "github.guarded_paths")
# With github.app.act_as_app, Factory's own comments and labels, and closing a rejected PR, go
# out as the App too. With a publish mirror (a bare repository the broker reads), so do pushes.
AS_APP = APP_MODE and setting(CONFIG, "github.app.act_as_app") is True
PUBLISH_MIRROR = os.path.expanduser(str(setting(CONFIG, "github.app.publish_mirror"))) if APP_MODE else ""
# "review": guarded work needs an approver's GitHub review of the exact head, and nothing on the
# board or in a terminal replaces it. "factory" (the default): the guarded step in Accept.
BY_REVIEW = setting(CONFIG, "github.approve_with") == "review"
MERGING = setting(CONFIG, "merging") is not False
NO_MERGING = ("Factory doesn't merge in this project (config.json merging is false). "
              "Follow the project's own release process on GitHub")
