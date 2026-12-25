"""Reviewed skills a step's model may load for itself.

Usage:
  factory/bin/skill list                        what Factory has: revision, licence, source, roles, on or off here
  factory/bin/skill load <skill> <job> <role>   print one for a step (the step's model runs this)

A project turns one on in factory/config.json, for a role and an exact revision:
  "skill_choice": {"builder": ["aihero:tdd@6634aff"]}
Nothing here goes online.
"""

from factorylib import cli, jobfile, skillcatalog
from factorylib.install import HERE
from factorylib.schema import setting


def die(message):
    cli.fail("skill", message)


def show():
    chosen = setting(HERE.read_config(), "skill_choice")
    for entry in skillcatalog.entries().values():
        name = skillcatalog.name_of(entry)
        on = [role for role, names in chosen.items() if name in names]
        print(f"{name}  [{entry['status']}, {entry['license']}]\n  for {entry['use']}\n"
              f"  roles: {', '.join(entry['roles']) or 'none'}; on here for: {', '.join(on) or 'nobody'}\n"
              f"  changed by Factory: {entry['changed']}\n  {entry['source']}")


def main(argv):
    if argv == ["list"]:
        return show()
    if len(argv) == 4 and argv[0] == "load":
        return print(skillcatalog.load(jobfile.lookup(HERE.jobs, argv[2], die), argv[3], argv[1]))
    if argv and argv[0] not in {"-h", "--help"}:
        die("say `list`, or `load <skill> <job> <role>`")
    print(__doc__.strip())
