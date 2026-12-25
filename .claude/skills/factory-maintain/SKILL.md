---
name: factory-maintain
description: Look after the software factory installed in this project. Use when the user asks to update the factory, check that it works, see what version it's on, repair a stuck job, change which models it uses, open the board that shows every project's jobs, put the board on their phone over Tailscale, open the settings window or connect a model provider, or send a fix they made here back to the fork. Also /factory update, /factory doctor, /factory board, /factory phone, /factory settings, $factory-maintain.
---

<!-- Written by skills/build in the Factory repository, from skills/factory-maintain.md. In a project, updates keep your edits. -->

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

## The board

```bash
factory/bin/board              # the main board: every project on this machine, http://localhost:8700/
factory/bin/board --here       # this project's board only
factory/bin/board list         # the projects it shows; add [DIR], remove NAME, scan [DIR]
```

Installing Factory makes it a service that starts when the user signs in:
`factory/bin/board service` says whether it is on and running, and `service enable`,
`service disable` and `service restart` change that. Turn it on or off only when the user asks.
Run by hand, it stays in the foreground, so start it in its own terminal and give the user the address. It serves only the board and each
project's `factory/jobs/`, read only, on this machine. Installs, updates and new
jobs add their project to `~/.factory/projects.json`; the board also finds
installs in the home folder by itself. A project removed with `remove` stays
off until someone adds it again.

## The board on a phone (tailnet plugin)

Opt-in, for users with a private Tailscale network (`/factory phone`):

```bash
factory/plugins/tailnet status         # on or off, the phone address, who's allowed
factory/plugins/tailnet on             # allow the user's own Tailscale login, run `tailscale serve`
factory/plugins/tailnet allow LOGIN    # another Tailscale user; deny LOGIN takes them off
factory/plugins/tailnet off
```

After `on`, restart the main board; it then also listens on 127.0.0.1:8701,
which `tailscale serve` exposes on the tailnet only (https://<machine>.<tailnet>.ts.net:8443/).
Only requests carrying an allowed Tailscale login get in. On the phone, a
login named on the allow list (not `*`) can accept, reject or reply on a job
that waits on them; `factory/plugins/tailnet actions off` makes the phone read
only. Settings, keys and sign-ins never open on the phone. Never turn on Tailscale Funnel for it, never bind the board to
another address for it, and don't install Tailscale or change the user's
Tailscale settings yourself: give them the commands from `docs/PHONE.md`.

## Settings (`/factory settings`)

The main board has a settings window (the gear, top right, on
http://localhost:8700/ only): pick each role's model and fallbacks per project,
connect providers, set repo visibility, job backups, output styles and serve
mode, and edit every other value in `config.json`. Start the board and give
the user that address. `docs/SETTINGS.md` in the fork walks through each tab.
The same from a terminal:

```bash
factory/bin/settings show [KEY]          # config.json, or one key (roles.builder)
factory/bin/settings set KEY VALUE       # VALUE is JSON or a plain string
factory/bin/settings check
factory/bin/settings providers           # each provider and whether it's ready
factory/bin/settings detect [--ollama URL] [--add NAME...]  # CLIs and Ollama on this PC; --add puts them in providers
factory/bin/settings openrouter models [--refresh]          # OpenRouter's list with prices (cached a day)
factory/bin/settings openrouter prices   # copy prices of used OpenRouter models into prices_usd_per_mtok
factory/bin/settings key set NAME        # the user types or pipes the key; never put it in a command line
factory/bin/settings login claude|codex  # that CLI's own sign-in
factory/bin/settings privacy [apply]     # what stays out of git; apply fixes .gitignore (commits nothing)
factory/bin/settings serve [self|connected]
factory/bin/settings style [NAME]        # list output styles, or pick one
factory/bin/settings backups status
factory/bin/settings drive connect       # rclone's Google Drive sign-in (the user runs it)
```

Keys go to `~/.factory/secrets.json` (readable only by the user), never into
`config.json` or the repo; `settings check` refuses a config that holds one.
Never read, print or copy a saved key, and never sign in for the user: give
them the command or point them to the Providers tab. `detect` only runs each
CLI's own status command, so it's safe to run for them. Each save backs up the old
`config.json` in `~/.factory/backups/`.

## Change models

Use the settings window, `factory/bin/settings set`, or edit `roles`,
`routing` and `surface_reviewers` in `factory/config.json` (see
`docs/MODELS.md` in the fork, or `factory/config.multi-model.example.json`
there). Then run `factory/bin/agent models` and `factory/bin/agent doctor`.
Updates keep these values. `adaptive` in the same file changes models per job
(by risk and size, and a stronger builder after a failed round);
`factory/bin/agent explain <role> <job>` says why a model ran.

## Output styles

How agents write the prose in their files (summaries, notes, the PR's
description): `output.style` in `config.json` picks one of the styles in
`factory/styles.json` (`full`, `tldr`, `bullets`, `checklist`, `diff-first`,
`visual`, `plain`), and `output.by_role` can pick another for `intake`,
`spec-writer`, `builder`, `reviewer` or `approver`. `factory/bin/job` writes
the pick into each job's `style.md` on every move, so a change reaches the next
agent. A style never changes a file's first line, headings or machine-read
lines. Settings > Output sets it, or `factory/bin/settings style tldr`.

## Repo visibility and privacy

`repo.visibility` is `auto` (ask GitHub through `gh`), `public` or `private`;
when GitHub doesn't answer, the factory treats the repo as public. In a public
repo `factory/jobs/`, `factory/memory/`, `.worktrees/` and `factory/config.json`
stay out of git, and the user can't change that. In a private repo
`config.json` stays tracked unless `repo.track_config` is `false`. Settings >
Project shows each path's state and can fix `.gitignore` and untrack files
(`git rm --cached`, files stay on disk), as does `factory/bin/settings privacy
apply`; it commits nothing, so offer to commit
and commit only when the user says so. Untracking doesn't remove a file from
old commits: say so when a repo goes public.

## Serve mode

`~/.factory/board.json` `serve`: `self` (this machine shows its own board on
localhost only; the phone listener turns everyone away) or `connected` (this
machine is the main host, and other devices reach it over the tailnet plugin).
Unset, it follows the tailnet plugin. Settings > Machine or
`factory/bin/settings serve connected|self` sets it; the board reads it on each
request, so no restart. `connected` needs `factory/plugins/tailnet on`. If the
phone shows "Self-serve mode", that's why.

## Job backups

Off by default (`backups.enabled`). Targets: `composio` (Google Drive through
Composio, the default), `rclone` (Google Drive without Composio) and `repo` (a
`factory-jobs` branch, private repos only).

```bash
factory/bin/backup status              # set up, and can it run?
factory/bin/backup push --all          # copy every job now (the factory also pushes on its own when a job ends or waits)
factory/bin/backup list                # job ids in the backup
factory/bin/backup get JOB [FILE]      # read an old job's file without restoring it
factory/bin/backup pull JOB|--all      # restore into factory/jobs/ (--force replaces a local copy)
factory/bin/composio status            # Composio CLI there, signed in, Google Drive connected?
factory/bin/composio connect           # Google's consent via the CLI, only when none is connected
```

To answer a question about an old job, or to give an agent context from one,
read its files with `factory/bin/backup get JOB` (list) and
`factory/bin/backup get JOB spec.md`. Drive backups go through the Composio
CLI on the board's machine, which keeps its own sign-in; there is no key to
save. Never run `composio logout` or `composio connections remove`, never
pick between several Drive accounts for the user, and never sign in or approve
Google's consent for them: tell them the next step `factory/bin/composio status`
gives. `config.json` holds only the account id and folder.

## Send a fix back to the fork

```bash
factory/bin/update --diff > /tmp/factory-fix.patch
```

That is every edit this project made to factory files (not `checks.sh`). To
put a fix in the fork: in the fork's clone (`clone` in
`factory/.source.json`), apply the general parts with `git apply`, leaving out
anything specific to this project. A fix to a skill goes in its source there,
`skills/<name>.md`, and `skills/build` writes both copies. Then commit and push there only when the
user asks. Every other project gets it on its next `factory/bin/update`.
