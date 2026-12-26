# Architecture and governance decisions

Decisions that affect trust boundaries, upstream compatibility, state ownership, public interfaces, release
scope or a manifesto invariant are recorded here as numbered Architecture Decision Records.

The form follows the convention Home Assistant uses in its
[architecture repository](https://github.com/home-assistant/architecture) — numbered files under a single
directory, with Status, Context, Decision and Consequences — extended with the sections this project needs
(security implications, acceptance IDs, migration and recovery, and a named approver). Home Assistant's
[template](https://github.com/home-assistant/architecture/blob/master/EMPTY-ADR.md) defaults Status to
`Accepted` and documents no superseding rule; both are deliberately changed here. A record authored by a
contributor starts `proposed`, and superseding is explicit.

## Rules

- **Numbered and immutable.** `NNNN-kebab-case-title.md`, allocated in order. A decision that changes is
  **superseded** by a new record, not rewritten. The old record stays, with its status updated and a link
  forward.
- **Status is exactly one of** `proposed` · `accepted` · `superseded` · `rejected`.
- **Agents may propose, not approve.** A record requiring maintainer authority stays `proposed` until a
  maintainer approves it and is named in it. This is a governance rule, not a formality — see
  [AGENTS.md](../../AGENTS.md#must-not).
- **No fabricated acceptance.** Do not record a decision as `accepted` because it seems obviously right, and
  do not invent an approver.
- **Link, don't duplicate.** An ADR explains *why*; the authority documents state the rule.
- **A `proposed` record carries reasoning, not authority.** Citing one cites its argument, not a settled
  answer, and it cannot be relied on to permit anything. Only an `accepted` record is an implementation
  contract. See [ADR 0009](0009-operator-override-and-proposed-decisions.md).

Start from [the template](TEMPLATE.md).

## Index

| ADR | Title | Status |
| --- | --- | --- |
| [0001](0001-record-architecture-and-governance-decisions.md) | Record architecture and governance decisions | proposed |
| [0002](0002-agents-md-canonical-claude-md-import.md) | AGENTS.md is canonical; CLAUDE.md imports it | proposed |
| [0003](0003-keep-flat-docs-layout.md) | Keep the flat `docs/` layout | proposed |
| [0004](0004-single-canonical-security-policy.md) | One canonical security policy, with a root pointer | proposed |
| [0005](0005-model-routing-and-acp-terminology.md) | Model routing and ACP: name what exists | **superseded** by 0010 |
| [0006](0006-resource-group-is-the-canonical-term.md) | "Resource group" is the canonical term | proposed |
| [0007](0007-release-acceptance-maps-onto-existing-matrix.md) | Release acceptance maps onto the existing matrix | proposed |
| [0008](0008-codeowners-and-protections-proposed-only.md) | Code owners and branch protection are proposed, not applied | proposed |
| [0009](0009-operator-override-and-proposed-decisions.md) | The operator override, and what a proposed decision is worth | proposed |
| [0010](0010-model-orc-label-and-gate-sequencing.md) | "Model Orc" is the project label for completing and verifying model orchestration | proposed |
| [0011](0011-dedicated-repository-map.md) | A dedicated, discoverable repository map | proposed |
| [0012](0012-mode-choice-is-the-hard-gate.md) | A human's mode choice is the hard gate on Pin execution | **accepted** |
| [0013](0013-signed-worker-management.md) | Six signed management actions on a worker, three of them as root | proposed |

One record is **`accepted`**: [0012](0012-mode-choice-is-the-hard-gate.md), a maintainer product decision,
which is therefore an implementation contract at its place in
[the authority order](../../AGENTS.md#authority-and-conflict-handling). Records 0001-0004, 0006-0011 and 0013 are
`proposed`: they carry reasoning, not authority, and should not be cited as settled. One record (0005) is
`superseded` and kept for the trail.
