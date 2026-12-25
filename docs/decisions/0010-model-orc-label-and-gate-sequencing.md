# 0010. "Model Orc" is the project label for completing and verifying model orchestration

- **Date:** 2026-11-30
- **Status:** proposed
- **Approving maintainer:** _none yet_
- **Supersedes / Superseded by:** **Supersedes [0005](0005-model-routing-and-acp-terminology.md)**

## Context

[ADR 0005](0005-model-routing-and-acp-terminology.md) reported that "Model Orc" names no component in this
repository and proposed using the implementation names instead. That observation was accurate and is kept
below. The inference drawn from it was too strong.

A maintainer has since made the roadmap intent explicit: **"Model Orc" is the project label for a body of
work — completing and verifying the existing model orchestration path — not a proposed new component.** Read
that way it never implied a second orchestrator, and 0005's framing risked discarding a deliberate roadmap
item because its label did not match a directory name. That is the same mistake, in the opposite direction,
as assuming a feature exists because a document names it.

The underlying facts are unchanged and still hold, verified at `af74429`:

- Orchestration is Paperclip's. ePaperclip adds routing and selection around it:
  `packages/task-router`, `packages/model-eval`, and the host routes
  `services/epaperclip/src/task-router-assign.ts` and `task-router-jev.ts` (internally "Jev").
- `V1-COMPLETENESS.md:164` describes the parts as "deterministic classifier, routing table, TypeSafe
  client, rules fallback, and a model-evaluation harness", and records that the TypeSafe key is "**not
  configured**; the deterministic rules fallback is the routing path".
- The commitment against a *second* orchestrator is explicit and repeated:
  `docs/WORKER-FABRIC.md` §1, `V1-COMPLETENESS.md:163` and `:310`, `docs/WORKER-USE-CASE.md:134`.
- Remaining routing work is open and unmerged: PR #28 and PR #29 (the latter marked by its author as
  needing owner product approval).
- A separate component, the **Router** (`docs/ROUTER.md`), fronts model connections and walks an
  operator-curated fallback chain. Its relationship to the no-substitution invariant is contested and is a
  maintainer decision (M11).

Two further things were conflated and need separating, because they gate differently:

1. **Completion** — finishing the orchestration path so it can run: wiring selection end to end, recording
   the selection, and making every denial path reachable.
2. **Verification** — demonstrating it on real supported infrastructure, including that a disallowed model
   or provider and an unavailable provider fail closed.

Code can be complete and wholly unverified. This repository has shipped that state before, and the manifesto
forbids calling it done.

## Alternatives considered

- **Keep 0005 as written.** Retains the accurate observation but loses the maintainer's roadmap intent, and
  leaves "Model Orc" looking like a rejected idea rather than a live work item.
- **Rename the shipped packages to "Model Orc".** A large rename of merged, released code across an open PR
  surface, for a label. No user-visible benefit.
- **Amend 0005 in place.** Forbidden by the ADR rules this governance set introduced: a decision that
  changes is superseded, not rewritten.
- **Supersede 0005 with a record that keeps its facts and corrects its framing** (chosen). This is also the
  first exercise of the superseding mechanism, which is worth having demonstrated.

## Decision

**1. "Model Orc" is the project label for completing and verifying the model orchestration path.** It is a
roadmap item, not a component name and not a proposed new subsystem. Use it in roadmap and planning
contexts; use the implementation names (`packages/task-router`, `packages/model-eval`,
`services/epaperclip/src/task-router-*.ts`) when referring to code.

**2. No second orchestrator is introduced.** Paperclip remains the orchestrator. Model Orc work completes
and verifies selection, attribution and denial *around* it. The existing commitment stands, and reversing it
would need its own record.

**3. Completion and verification are tracked separately.** A gate opens on verification, never on
completion. "The code is finished" is not a gate condition anywhere in this repository.

**4. ACP container setup and lifecycle remains an explicit prerequisite in its own right.** It is not
folded into Model Orc and is not satisfied by it. 0005's distinction is kept: **ACP** is the Agent Client
Protocol lane for talking to a harness — already integrated, with bridges installed in the sandbox template
(`docs/PROXMOX-SANDBOX.md:126`) and a per-agent lane selector, and deliberately **not** the default because
over a polling-SSH sandbox it "costs about ten ssh calls a second per run" (`docs/PROXMOX-SANDBOX.md:238`,
`services/epaperclip/src/containers.ts:1691`); a lane a person chose, `acp` included, is never changed.
**Agent containers** are the Proxmox LXC provision/readiness/execute/cancel/cleanup lifecycle, which has
never run on a host.

**5. Both prerequisites sit ahead of integrated remote agent testing.** Model Orc (`A03`) and agent
container lifecycle (`A04`) must each be independently verified before the integrated remote agent gate
opens. They may proceed in parallel; neither substitutes for the other, and the integrated gate does not
open on one of them.

**6. Component qualification is not full lab acceptance.** Qualifying `A03` or `A04` individually opens its
own prerequisite gate only. Full lab acceptance is the integrated run across identity, environment, model,
execution, persistence, policy and audit, and it is reached after both prerequisites, not alongside them.

## Consequences

The roadmap keeps the maintainer's label and gains the distinction the label was carrying implicitly. A
reader can now tell which of four things is meant: the work item (Model Orc), the code (task-router et al.),
the harness transport (ACP lane), and the container lifecycle (agent containers).

Cost: one more vocabulary entry, and the slight awkwardness of a label that deliberately does not name a
directory. The terminology table in [governance](../GOVERNANCE.md#terminology) carries it.

Rule 3 means no gate can be passed by finishing code, which will occasionally be frustrating and is the
point. Rule 6 means a qualified `A03` and `A04` still leave the release gate shut.

0005 is marked `superseded` and kept, with a forward link, as the rules require.

## Security implications

Rule 3 is the load-bearing one. Unauthorized model substitution is a manifesto invariant, and the denial
paths that enforce it are currently covered by unit tests only. Allowing a gate to open on completion would
let an unverified fail-closed path be treated as an assurance. Rules 4 and 5 keep the isolation boundary
(agent containers) from being treated as covered by routing work, which touches a different trust boundary
entirely.

Rule 2 preserves the architectural reason the invariant is enforceable at all: one orchestrator means one
place where selection is decided and recorded.

## Acceptance IDs

`A03` (model routing), `A04` (agent container lifecycle), and the gates `G1`, `G2`, `G3` in
[the roadmap](../ROADMAP.md#dependency-order-and-gates). Relates to `C11`, `C12`.

## Migration and recovery

Documentation only. No code, package, path or identifier renamed. `scripts/governance-checks.test.mjs`
asserts the label is defined and that the no-second-orchestrator commitment is still stated. Backing out
means restoring 0005 to `proposed` and reverting the roadmap and terminology edits.
