---
name: factory-install
description: Install the software factory (KpnWorld/software-factory) into a project, from Claude Code, Codex or any agent that reads skills. Use when the user asks to add, install or set up the factory in a repo, or to make the factory's skills available in another tool.
---

<!-- Written by skills/build in the Factory repository, from skills/factory-install.md. In a project, updates keep your edits. -->

# Installing the factory

## Into a project

Work from the root of the project that should get the factory (a git repo on
GitHub). Keep it in the Linux or WSL file system, not under `/mnt/c`.

1. Get the fork, once per machine:

   ```bash
   SRC=~/software-factory
   [ -d "$SRC" ] || gh repo clone KpnWorld/software-factory "$SRC"
   git -C "$SRC" pull -q
   ```

2. Read `$SRC/INSTALL.md` and follow it. Its step 1 copies the files with:

   ```bash
   python3 "$SRC/factory/bin/update" --install --from "$SRC"
   ```

   which also records the version, so `factory/bin/update` can update the
   project later. The rest of INSTALL.md fills in `factory/checks.sh`, tailors
   the reviewers, creates the labels and checks that everything passes.

3. Tell the user how to run it: `/factory run` in Claude Code, `$factory run`
   in Codex, and `factory/bin/update` to update it later ($factory-maintain).

If the project already has the factory but no `factory/.source.json` (copied
by hand, from upstream or from an older fork), adopt it rather than overwrite
it. Preview with
`python3 "$SRC/factory/bin/update" --install --adopt --from "$SRC" --check`,
show the user, then run it without `--check`. It finds the version the old
install came from and merges the update in, keeping the project's own edits,
`checks.sh` and config values. Resolve any `.factory-merge` conflicts with the
user. Use `--force` (overwrite) only if the user asks for a clean copy.

## Into other tools

The factory's skills live in two folders inside the project, so each tool
finds them with no setup:

- `.claude/skills/` for Claude Code (`/factory`, `/factory-maintain`)
- `.agents/skills/` for Codex and other tools that read the Agent Skills
  folder (`$factory`, `$factory-maintain`)

To have this install skill everywhere, before any project has the factory,
copy its folder to the user's own skills folders (only when the user asks):

```bash
mkdir -p ~/.claude/skills ~/.agents/skills
cp -r ~/software-factory/.claude/skills/factory-install ~/.claude/skills/
cp -r ~/software-factory/.agents/skills/factory-install ~/.agents/skills/
```

Running the pipeline needs Claude Code installed unless every role is set to a
non-Claude model, because the role agents are Claude Code agent files. From
Codex, Claude roles run through the `claude` CLI.
