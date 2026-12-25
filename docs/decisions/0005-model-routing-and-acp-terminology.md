# 0005. Model routing and ACP: name what exists

- **Date:** 2026-11-30
- **Status:** superseded
- **Approving maintainer:** _none yet_
- **Supersedes / Superseded by:** **Superseded by [0010](0010-model-orc-label-and-gate-sequencing.md)**

> **Superseded 2026-11-30.** The observations in this record are accurate and are carried forward. Its
> framing was too strong: a maintainer has since made explicit that "Model Orc" is the project label for
> completing and verifying the existing model orchestration path, not a proposed second orchestrator. Read
> [ADR 0010](0010-model-orc-label-and-gate-sequencing.md) instead. This record is kept, not rewritten, as
> the ADR rules require.

## Context

A proposed roadmap described two components, "Model Orc" and "ACP container setup and lifecycle", as
unbuilt phases to be completed and then independently verified. Neither name matches this repository, and
treating them as greenfield would have misdescribed working code and contradicted a settled decision.

What is actually there, verified at `af74429`:

**Model routing.** No component is called "Model Orc". Routing exists as `packages/task-router` and
`packages/model-eval`, with host-side routes in `services/epaperclip/src/task-router-assign.ts` and
`services/epaperclip/src/task-router-jev.ts`; internally this is "Jev". `V1-COMPLETENESS.md` §4 describes it
as "deterministic classifier, routing table, TypeSafe client, rules fallback, and a model-evaluation
harness", and records that the TypeSafe key "is **not configured**; the deterministic rules fallback is the
routing path". A model catalogue was moved into worker-fabric for host and Pin use in `8c26f3e`. Further
routing work is open and unmerged: PR #28 (task router and model-eval harness) and PR #29 (per-organization
routing switch, marked "needs owner product approval").

**No second orchestrator.** This is an explicit, repeated commitment, not an omission:
`docs/WORKER-FABRIC.md` §1 is headed "Source-backed plan: no second orchestrator";
`V1-COMPLETENESS.md:163` says of Pin "It is not a second orchestrator"; `:310` records "Pin/Jev
interoperability at the API level; no second orchestrator"; `docs/WORKER-USE-CASE.md:134` frames avoiding one
as a user requirement. A phase named "Model Orc" implying an orchestration layer would reverse this without
a decision.

**ACP.** ACP is the Agent Client Protocol and it is already integrated. The sandbox template installs the
bridges `@agentclientprotocol/claude-agent-acp` and `@agentclientprotocol/codex-acp` at versions matching
the pinned engine's lockfile (`docs/PROXMOX-SANDBOX.md:126`, `plugins/proxmox-sandbox/template/versions.sh`).
The console offers a per-agent lane choice (`apps/console/src/pages/org/live/LiveAgentTabs.tsx:189`). Most
importantly, the host service deliberately moves harnesses *off* ACP: `services/epaperclip/src/containers.ts`
sets `adapterConfig.engine = "cli"` on agents that have not chosen a lane, because over a polling SSH
sandbox the ACP default "costs about ten ssh calls a second per run" (`docs/PROXMOX-SANDBOX.md:238`). A lane
a person chose, including `acp`, is never changed.

So ACP is not an unbuilt lifecycle. It is a working, deliberately non-default lane, and the untested thing is
the **agent container lifecycle** on a real host — which `docs/validation/README.md` states plainly: "Agent
container setup, agent task execution and reliability were not tested."

## Alternatives considered

- **Adopt the proposed names.** Would require renaming shipped packages, or keeping planning names that map
  to nothing, and would imply reopening the no-second-orchestrator decision by accident.
- **Rename the existing code to match the proposal.** A large, risky, zero-value rename of merged, released
  code, touching an open PR surface (#28, #29).
- **Record the mapping and keep the real names** (chosen).

## Decision

Use the repository's own names. "Model routing" refers to `packages/task-router`, `packages/model-eval` and
the host routes; "ACP lane" refers to the harness transport; "agent containers" refers to the Proxmox LXC
lifecycle. The planning-name mapping is recorded in
[governance](../GOVERNANCE.md#terminology).

The commitment against a second orchestrator stands. Reversing it requires its own ADR.

Roadmap sequencing is expressed against these real components, and acceptance rows A03 (model routing) and
A04 (agent container lifecycle, including the ACP lane) carry the honest status: routing has never executed a
real model, and the container lifecycle has never run on a host.

## Consequences

The roadmap and acceptance contract now describe work that can actually be located in the tree. Anyone
holding the proposal needs the mapping table. Open PRs #28 and #29 keep their meaning, and #29's
"needs owner product approval" stays a maintainer decision rather than being absorbed into a phase.

## Security implications

Naming has a security edge here. Unauthorized model substitution is a manifesto invariant
(fail closed, explicit authority), and it is enforced in the routing components named above. Describing that
code as not yet existing would have hidden an untested invariant behind a planning label. A03 now states
that the deny and fail-closed paths are covered by unit tests only.

## Acceptance IDs

A03, A04, A12. Relates to `C11` and `C12`.

## Migration and recovery

No code or package renamed; documentation only. Backing out means deleting the terminology table.
