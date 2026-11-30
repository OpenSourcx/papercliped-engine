# 0001. Record architecture and governance decisions

- **Date:** 2026-11-30
- **Status:** proposed
- **Approving maintainer:** _none yet_
- **Supersedes / Superseded by:** _none_

## Context

This repository has 139 commits, 79 pull requests and 31 published releases, and it carries real
architectural decisions that are currently recorded only in prose scattered across `docs/`, in PR
descriptions, and in commit messages. Several are load-bearing: running the upstream engine pinned and
unforked (`docs/ENGINE.md`, roadmap Phase 2), refusing a second orchestrator
(`docs/WORKER-FABRIC.md` §1, `V1-COMPLETENESS.md`), and keeping the broker as the sole Proxmox token holder
(`docs/ARCHITECTURE.md` "Trust model").

Nothing distinguishes a decision from a description, so a later contributor — human or agent — cannot tell
which sentences may be revised in passing and which are commitments. Two merged documents already reference
`docs/RELEASE-PLAN.md`, which exists only on the unmerged branch `chore/release-plan` (PR #22), so the
authority trail is already broken in at least one place.

## Alternatives considered

- **Do nothing.** Decisions stay in prose and PR bodies. Cheapest, and the failure mode is exactly what this
  work had to untangle: a proposed document set that assumed features existed and contradicted settled
  choices.
- **A single DECISIONS.md.** Simpler to start, but it grows monotonically, invites editing history in place,
  and gives no stable identifier to cite from an ADR reference check.
- **GitHub Discussions only**, as Home Assistant does for debate. Good for discussion; not durable or
  reviewable in-tree, and this repository has zero issues and no discussions in use.
- **Numbered ADR files** (chosen).

## Decision

Record decisions as numbered ADRs in `docs/decisions/`, using `TEMPLATE.md`. Status is one of `proposed`,
`accepted`, `superseded`, `rejected`. A decision that changes is superseded by a new record; records are not
rewritten.

A contributor — including an agent — may author a record. Only a maintainer may move it to `accepted`, and
the approving maintainer is named in the record.

## Consequences

Changes to trust boundaries, upstream compatibility, state ownership, public interfaces, release scope or a
manifesto invariant now need a record, which is extra work on exactly the changes that deserve it. A
reviewer gains a stable identifier to point at. `scripts/governance-checks.test.mjs` can check the index, the
numbering and the status vocabulary mechanically.

Decisions already made in prose are not retro-fitted wholesale. ADRs 0002–0008 record the ones this
governance pass actually had to settle; the rest stay where they are until something reopens them.

## Security implications

None directly. Indirectly positive: a security exception now has a required, reviewable home with a named
approver, instead of becoming a sentence in a PR description.

## Acceptance IDs

None. ADRs are a process control, not an acceptance row.

## Migration and recovery

Additive. Nothing moves. Backing this out means deleting `docs/decisions/` and the ADR checks in
`scripts/governance-checks.test.mjs`.
