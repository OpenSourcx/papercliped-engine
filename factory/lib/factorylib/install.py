"""One installed Factory: where its files are, its settings, and its other commands.

    from factorylib.install import HERE     the install this copy of the package is in
    HERE.repo, .factory, .bin, .jobs
    HERE.config                             factory/config.json, read once
    HERE.read_config()                      the same file as it is now
    HERE.job_dir(job_id)
    HERE.broker_client()                    factory/bin/ghapp as a module: it runs alone, so it isn't in
                                            this package, and this is the one place that loads it by path

It only reads.
"""

import importlib.machinery
import importlib.util
import json
from functools import cache, cached_property
from pathlib import Path

from factorylib.files import read_json


class Install:
    def __init__(self, repo):
        self.repo = Path(repo)
        self.factory = self.repo / "factory"
        self.bin = self.factory / "bin"
        self.jobs = self.factory / "jobs"

    @cached_property
    def config(self):
        return json.loads((self.factory / "config.json").read_text())

    def read_config(self):
        """factory/config.json as it is now, for a program that keeps running; {} if it can't be read."""
        return read_json(self.factory / "config.json") or {}

    def job_dir(self, job_id):
        return self.jobs / job_id

    @cache
    def broker_client(self):
        loader = importlib.machinery.SourceFileLoader("factory_ghapp", str(self.bin / "ghapp"))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(mod)
        return mod


HERE = Install(Path(__file__).resolve().parents[3])
