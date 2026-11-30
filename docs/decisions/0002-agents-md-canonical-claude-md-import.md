# 0002. AGENTS.md is canonical; CLAUDE.md imports it

- **Date:** 2026-11-30
- **Status:** proposed
- **Approving maintainer:** _none yet_
- **Supersedes / Superseded by:** _none_

## Context

Before this change the repository had no agent instruction file of any kind: no `AGENTS.md`, no `CLAUDE.md`,
no `.claude/rules/`, no `.cursor/` rules. Agents have nonetheless done a large share of the work here — 359
commits are authored by `Claude <noreply@anthropic.com>` and 28 by `OpenCode`, and `V1-COMPLETENESS.md` §5
documents multi-agent lanes in separate worktrees. The engineering standard those agents were held to lived
only in prose and in reviewers' heads.

Two conventions are relevant. [AGENTS.md](https://agents.md/) is an open format, stewarded by the Agentic AI
Foundation under the Linux Foundation, read by a long list of agents; its rule is that "The closest
AGENTS.md to the edited file wins; explicit user chat prompts override everything." Claude Code reads
`CLAUDE.md`, and since v2.1.277 also reads `AGENTS.md` natively — but, per
[its documentation](https://code.claude.com/docs/en/memory), "By default, Claude reads `AGENTS.md` only when
you have no `CLAUDE.md` in your working directory or above it", and when both exist it reads "Your
`CLAUDE.md` files only".

The same documentation notes that discovered memory files are "concatenated into context rather than
overriding each other", and that "if two instructions contradict each other, Claude may pick one
arbitrarily". Two files that each claim to be the rule is therefore a genuine correctness problem.

## Alternatives considered

- **`CLAUDE.md` only.** Excludes every non-Claude agent, and this repository demonstrably uses more than one.
- **`AGENTS.md` only.** Correct for most agents, but a Claude Code session that later gains any `CLAUDE.md`
  at or above the working directory would stop reading it, silently.
- **Both files with full duplicated content.** Guarantees the contradiction the vendor documentation warns
  about, and doubles the edit cost of every rule change.
- **`ln -s AGENTS.md CLAUDE.md`.** Suggested by the AGENTS.md FAQ for compatibility. Rejected because Claude
  Code's Edit and Write tools refuse to write through a symlink, and a Windows clone may receive a
  plain-text file instead of a link.
- **`CLAUDE.md` containing `@AGENTS.md`** (chosen) — the documented import route.

## Decision

`AGENTS.md` at the repository root is the canonical agent instruction source. `CLAUDE.md` contains the
import `@AGENTS.md` and no normative content of its own.

Nested instruction files are permitted but may only add scoped detail or impose a **stricter** rule for their
subtree. They may not weaken an invariant, grant an exception, or claim repository-wide authority. This is
deliberately narrower than the AGENTS.md convention's "closest file wins", so that a subtree cannot acquire
an exception merely by sitting closer to the code.

## Consequences

One file to edit. Any agent honouring either convention gets the same text. The import costs nothing in
context terms — imported files load with the importing file either way — and nests to at most four hops,
which this one-hop use is comfortably inside.

A maintainer must still configure each harness to load the file; `AGENTS.md` says so in its closing line.
Neither file is a security control.

## Security implications

Neither file enforces anything; both are reviewed-against standards. Recording the stricter-only rule for
nested files closes a real escalation path, in which a deeply placed instruction file grants itself an
exception that the root file forbids.

## Acceptance IDs

None.

## Migration and recovery

Additive; no existing file changed meaning. `scripts/governance-checks.test.mjs` asserts that `CLAUDE.md`
imports `AGENTS.md` and carries no competing rules, so the pair cannot silently drift apart. Backing out
means deleting both files.
