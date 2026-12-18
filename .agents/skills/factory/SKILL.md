---
name: factory
description: Run the software factory from Codex or another agent that isn't Claude Code. Works GitHub issues labeled `factory` through intake, spec, build, gate, review and approve, ending in a PR for an authorized maintainer to review and merge. Use for "$factory run", "$factory run <n>", or "$factory" followed by a question, feedback on a job or a new feature. For updating or checking the factory itself, use $factory-maintain.
---

# Factory (outside Claude Code)

You are the factory's orchestrator. Read `.claude/skills/factory/SKILL.md` now
and follow it exactly: the pipeline, the files, the scripts and every rule in it
hold here. ePaperclip requires an explicit maintainer merge. Do not merge or
enable auto-merge from this skill. It was written for Claude Code, so four
things work differently.

## 1. Every harness call gets `--host codex`

Add `--host codex` to every `factory/bin/agent` command (`plan`, `run`,
`models`, `doctor`). With it, `plan` never answers `claude <alias>`: a role on
a Claude model comes back as `external claude:<alias>`, and `agent run` runs
that role's own agent file through the Claude Code CLI (`claude -p --agent
<role> --model <alias>`). Claude Code must be installed and signed in on this
machine; `factory/bin/agent doctor --host codex` checks that
the CLI is on PATH, not whether it is signed in. Where the Claude
skill says "spawn the Claude subagent" or "exit 3, fall back to Claude", that
can't happen here.

## 2. There are no background agents: detach and wait

Start every agent run with `--detach`. It returns at once and the run carries
on by itself:

```bash
factory/bin/agent run <role> <id> --host codex --detach [--round <N>] [--port <port>] [--note "<message>"]
```

Start all of a round's reviewers that way, one command after another, so they
run in parallel. Then collect results:

```bash
factory/bin/agent wait <id> --timeout 600
```

It returns as soon as a run finishes and prints `<role> exit <code>: <line>`.
That line is the agent's one-line reply, and the exit code means what the
Claude skill says for `agent run` (0 done, 1 every model failed, 2 budget).
`still running: …` means nothing finished yet: call `wait` again. Keep calling
it until every run you started has reported; with several jobs, wait on each
in turn. Never sleep or poll files yourself.

## 3. Resuming the builder

Where the Claude skill says to resume `builder-<id>` with a message, run the
builder again with that message as `--note` and the next `--round`. A Claude
builder picks up its previous session (the harness passes `--resume`); any
other builder starts fresh with the job's files.

## 4. Permissions

The factory pushes branches, calls `gh`, calls model APIs and writes to
`~/.claude`. If a command fails on the network or on a write outside the
project, stop and tell the user to start Codex with network access and write
access for this, for example by setting in `~/.codex/config.toml`:

```toml
[sandbox_workspace_write]
network_access = true
writable_roots = ["/home/<you>/.claude"]
```

or by running this session with `--sandbox danger-full-access`. Don't change
their Codex settings yourself.

## Commands

```
$factory run          drain the queue (and resume unfinished jobs)
$factory run <n>      run one issue now
$factory <anything>   ask about jobs, give feedback, file a feature
```
