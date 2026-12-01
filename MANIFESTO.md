# The ePaperclip manifesto

**Run agents on your own infrastructure without handing them your infrastructure.**

This document states enduring product intent and the invariants that follow from it. It is deliberately
short and slow to change. Dated progress, phase status and test outcomes belong in
[the roadmap](docs/ROADMAP.md) and [validation](docs/validation/README.md), never here.

## Who this is for

Operators who already own the machine: a Proxmox VE host or cluster, run by a person or a small team, who
want to delegate real work to AI agents without granting those agents the host. Homelab operators,
small studios, agencies and internal platform teams who cannot justify a second cloud account, a second
orchestrator, or becoming a Kubernetes team to run a few agents.

## Why switch

| If you use | What ePaperclip has to earn |
| --- | --- |
| Upstream Paperclip | The same organizations, agents, tasks and approvals, with managed isolated execution on your own Proxmox host instead of hand-built workers or a third-party sandbox account, plus a documented migration and recovery path. |
| The stock Proxmox console | A coherent daily operating experience, Pin, scoped automation and team notifications, while the stock console at `:8006` stays installed as the emergency route. |
| Both, stitched together | One traceable path from a task to the model, the environment, the result and the audit record, under one identity, instead of reconciling disconnected dashboards. |

Earning this is a claim about tested behavior, not about intent. Where it is not yet earned, the roadmap
and validation pages say so.

## Non-negotiable principles

1. **Operator sovereignty.** The operator keeps ultimate authority: to inspect, to change, to revoke
   delegation, to stop execution, and to recover the machine without ePaperclip running at all. An
   independent recovery route must always exist.
2. **Least privilege.** Every actor gets the narrowest authority that does its job. Workloads never receive
   host credentials, system-wide tokens, or privileges granted "for convenience". Host administration is a
   separate trust domain from workload identity.
3. **Isolation by design.** Agents run only in authorized environments. Organization and resource-group
   boundaries are enforced at a trusted boundary, not merely displayed in a console.
4. **Explicit authority.** Every privileged operation is authorized for a specific actor, action, resource and
   scope. Neither Pin nor any agent holds implicit administrative authority. Consequential operations
   require explicit approval bound to the exact action.
5. **Fail closed.** Missing policy, an unavailable sandbox, a broken provider or a failed authorization denies
   execution. It never falls back to running on the host, to a wider privilege, or to a model the operator
   did not authorize.
6. **Accountability.** Every agent run is attributable to its organization, agent, environment, model and
   outcome. Sensitive actions record requester, approver where one is required, executor and result, without
   recording secrets.
7. **Rights and revocation.** Permissions are inspectable, changeable and revocable by the operator.
   Revocation takes effect on queued and subsequent operations, and the residual access window for work
   already running is documented rather than hidden.
8. **Real workflows over showcases.** A mock, a screenshot, a setting, a green build or a single passing API
   call is not a completed user journey. Integrate the real system and test its failure paths.
9. **Upstream respect.** Paperclip and Proxmox VE are independent projects with their own licences and
   identities. Preserve them, keep the integration boundary maintainable, and document compatibility and
   deviation.
10. **Honesty about state.** Distinguish verified, failed, blocked and untested. Missing evidence is not a
    pass. Never market an unverified capability as complete.
11. **Coherent evolution.** Prefer changes that strengthen one operating experience. Do not introduce a
    parallel source of truth, a second orchestrator, or a bypass around an established boundary for
    convenience.

## Upstream boundaries

- **Paperclip is independent and unforked.** ePaperclip runs the published
  [Paperclip](https://github.com/paperclipai/paperclip) engine at an exact pinned version, installed from a
  lockfile, unmodified. Host awareness, resource groups and Pin are added through the host service, the
  console and provider plugins — the extension points upstream already offers — not by patching the engine.
  Moving to a new upstream version is a deliberate, separately qualified change.
- **Proxmox VE remains the hypervisor.** ePaperclip does not replace, re-implement or wrap away Proxmox VE.
  Upstream packages stay unchanged and authoritative for hypervisor resource state. ePaperclip replaces the
  daily *operating experience*, and the stock console remains available for recovery and for operations
  ePaperclip does not support.
- **Licence and name obligations are real.** Proxmox VE is distributed under the GNU Affero General Public
  Licence, version 3, and is developed by Proxmox Server Solutions GmbH. ePaperclip is MIT-licensed and is
  not affiliated with, or endorsed by, Proxmox Server Solutions GmbH. Attribution lives in [NOTICE](NOTICE)
  and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

## Organizations and resource groups are foundational

They are not a feature layered on later; they are how authority is expressed.

- An **organization** owns agents, tasks, goals, budgets, approvals and connectors.
- A **resource group** is that organization's bounded slice of the machine: a Proxmox pool, a VMID range, a
  tag, and hard limits on guests, cores, memory, disk and lease lifetime. A guest belongs to a group only if
  pool, range and tag all agree.
- Agents are assigned to policy-bound capacity, networks, tools, secrets and workspaces by assignment — never
  by handing a person a host login or by building each container by hand.

Groups separate workloads by trust level as well as by workload. Cross-organization and cross-group access is
denied at a trusted boundary, and that denial is a tested property, not a UI state.

> **Terminology.** Some planning material calls this an *environment group*. In this repository the
> implemented and documented term is **resource group**. The two refer to the same concept; see
> [the governance guide](docs/GOVERNANCE.md#terminology) for the mapping.

## Pin is a governed infrastructure operator

Pin is the operator's assistant for running the machine, and it is bound by the same policy as anything else.

**The hard gate is a human's explicit choice of mode.** An authorized human chooses Assistant Mode or Agent
Mode, and nothing else opens that gate. **Assistant Mode may advise or propose but may not execute
infrastructure changes. Agent Mode may execute only within authority already granted, enforced independently
of the interface.** Pin, model output, an automation or another agent may not opt itself in, change the mode,
acquire privileges, or fall back silently to a more privileged mode; a missing or unreadable selection denies
execution rather than resolving to the more capable mode. The choice is a gate on execution, not a grant of
authority: it is not root, and it does not remove the action-specific protections that apply inside Agent
Mode. See [ADR 0012](docs/decisions/0012-mode-choice-is-the-hard-gate.md).

- Pin answers questions, gives grounded recommendations, executes operations it is permitted to execute, and
  proposes the rest for approval.
- Pin holds **system scope**, not root. It is not a second orchestrator, it does not reach the hypervisor API
  directly, and it has no blanket host privilege.
- Language never executes directly. Pin turns intent into a validated rule or a typed plan that a
  deterministic component carries out within hard limits. In the mode where the operator approves, a firing
  rule asks first — and that downgrade is enforced in code, not in a prompt.
- Consequential and scheduled actions carry explicit, bounded authorization and an audit record.

## What we are not

Not a cosmetic Proxmox skin. Not a Paperclip installer. Not an unrestricted root assistant. Not a replacement
hypervisor. Not a collection of disconnected AI tools. And not a demo presented as production: a mock,
simulation or fake-backed run is never evidence that the real path works.

## Our standard of completion

A contribution is complete when its intended behavior, security boundaries, failure handling, documentation
and relevant tests are demonstrated — not when it builds.

A release is qualified only when every mandatory workflow in its declared supported scope passes
[the release acceptance contract](docs/validation/RELEASE-ACCEPTANCE.md) on real supported infrastructure. A
blocked mandatory row blocks the release. Missing evidence is not a pass.

## Authority and stewardship

This manifesto defines product identity and invariants. It is operationalized by
[agent instructions](AGENTS.md), [the contributor guide](CONTRIBUTING.md),
[governance](docs/GOVERNANCE.md), [architecture](docs/ARCHITECTURE.md),
[security](docs/SECURITY.md), [the roadmap](docs/ROADMAP.md),
[release acceptance](docs/validation/RELEASE-ACCEPTANCE.md) and
[decision records](docs/decisions/README.md).

Changing product identity or any invariant above requires explicit maintainer approval and a recorded
decision. Neither an agent nor an ordinary feature contribution may redefine them in passing.
