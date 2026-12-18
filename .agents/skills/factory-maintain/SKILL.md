---
name: factory-maintain
description: Look after the software factory installed in this project. Use when the user asks to update the factory, check that it works, see what version it's on, repair a stuck job, change which models it uses, or send a fix they made here back to the fork. Also /factory update, /factory doctor, $factory-maintain.
---

# Maintaining the factory

The factory in this project is a copy of the fork recorded in
`factory/.source.json`. These scripts look after it. Run them from the
project's root. In Codex, add `--host codex` to `factory/bin/agent` commands.

## Update to the latest fork

```bash
factory/bin/update --check      # what would change; changes nothing
factory/bin/update              # apply
```

Show the user the `--check` output in a few lines, then apply. It refuses
while a job is in progress: finish the job first, or rerun with `--force` only
if the user says so. How it treats files: a file this project never edited is
replaced with the fork's; a file it edited (reviewers tailored to the stack,
`config.json` values) keeps those edits and gets the fork's changes merged in;
`checks.sh` and `factory/jobs/` are never touched. A conflict leaves the file
as it is and writes `<file>.factory-merge` with conflict markers (exit 4):
resolve each one with the user, copy it over the original, delete the
`.factory-merge` file.

After an update, run the health check below, then show `git diff --stat` and
offer to commit. Commit only when the user says so.

## Health check

Run these and report one line each, then what to fix:

```bash
factory/bin/update --status          # version, commits behind, local edits, unresolved merges, busy jobs
factory/bin/agent doctor             # every model provider the config uses is reachable
factory/bin/agent models             # each role's model chain
gh auth status                       # gh can push and manage labels
gh label list --search factory       # factory, factory:needs-info, factory:needs-human exist
bash factory/checks.sh               # passes on the default branch
factory/bin/job summary              # every job and its stage
```

A missing label: create it as `INSTALL.md` step 2 does. A failing `doctor`
line: the provider's CLI isn't installed, its key isn't set, or the local
server isn't running; tell the user which, since installs and keys are theirs.

## Repair

- A job that looks stuck: `factory/bin/job sync <id>` and
  `factory/bin/job summary <id>`, then read the job's newest file's first line.
  Running the factory again (`/factory run`, or `$factory run` in Codex)
  resumes every unfinished job from its files.
- Worktrees left behind: `git worktree list`, then `git worktree prune`.
- Never edit `job.json` or delete a job folder, worktree or branch unless the
  user asks; the scripts refuse illegal moves for a reason.

## Change models

Edit `roles`, `routing` and `surface_reviewers` in `factory/config.json` (see
`docs/MODELS.md` in the fork, or `factory/config.multi-model.example.json`
there). Then run `factory/bin/agent models` and `factory/bin/agent doctor`.
Updates keep these values.

## Send a fix back to the fork

```bash
factory/bin/update --diff > /tmp/factory-fix.patch
```

That is every edit this project made to factory files (not `checks.sh`). To
put a fix in the fork: in the fork's clone (`clone` in
`factory/.source.json`), apply the general parts with `git apply`, leaving out
anything specific to this project, then commit and push there only when the
user asks. Every other project gets it on its next `factory/bin/update`.
