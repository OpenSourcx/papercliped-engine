# Repository map

What is in this repository, which component owns which contract, who is responsible, and where the proposed
documentation paths correspond to the current ones.

This is the full map. [docs/README.md](README.md#code-map) keeps the short "where do I start?" table and
links here. See [ADR 0011](decisions/0011-dedicated-repository-map.md) for why both exist.

Accurate at commit `f858a5b` + this branch. The link check catches a broken path but **cannot** tell that a
newly added top-level directory is missing from the tables below — add it when you add the directory.

## Current tree

Tracked file counts, top level:

| Path | Files | What it is |
| --- | --- | --- |
| [`apps/`](../apps/) | 430 | The browser console — the single UI. One workspace package. |
| [`services/`](../services/) | 282 | The host service and the broker. Two workspace packages. |
| [`docs/`](.) | 106 | All documentation, flat, plus `design/`, `evidence/`, `synth/`, `validation/`, `decisions/`. |
| [`packages/`](../packages/) | 87 | Nine shared libraries. |
| [`deploy/`](../deploy/) | 48 | Host and worker installers, systemd units, distribution, installer simulations. |
| [`plugins/`](../plugins/) | 47 | Two Paperclip provider plugins. Outside the pnpm workspace, own lockfiles. |
| [`scripts/`](../scripts/) | 39 | Repository checks, packaging, signing, release tooling. |
| [`brand/`](../brand/) | 20 | Branding assets. |
| [`npm/`](../npm/) | 10 | The `epaperclip` and `epaperclip-worker` npm packages. |
| [`.github/`](../.github/) | 9 | Workflows, dependabot, PR and issue templates. |
| [`marketplace/`](../marketplace/) | 2 | Published plugin catalog material and key rotation notes. |
| [`engine/`](../engine/) | 2 | The pinned upstream Paperclip version and its lockfile. **Not a source fork.** |
| [`factory/`](../factory/) | 183 | The vendored software factory that builds issues into PRs (see [AGENTS.md](../AGENTS.md#software-factory)). |
| [`.claude/`](../.claude/) | 14 | Claude Code agent skills and settings. |
| [`.agents/`](../.agents/) | 3 | Agent skills shared with other harnesses. |

Root files: [`MANIFESTO.md`](../MANIFESTO.md), [`AGENTS.md`](../AGENTS.md), [`CLAUDE.md`](../CLAUDE.md),
[`CONTRIBUTING.md`](../CONTRIBUTING.md), [`README.md`](../README.md), [`SECURITY.md`](../SECURITY.md)
(a signpost to [docs/SECURITY.md](SECURITY.md)), [`CHANGELOG.md`](../CHANGELOG.md),
[`V1-COMPLETENESS.md`](../V1-COMPLETENESS.md), [`LICENSE`](../LICENSE), [`NOTICE`](../NOTICE),
[`THIRD_PARTY_LICENSES.md`](../THIRD_PARTY_LICENSES.md), and the workspace files
`package.json`, `pnpm-workspace.yaml`, `pnpm-lock.yaml`, `tsconfig.base.json`.

The pnpm workspace is `packages/*`, `services/*`, `apps/*`. `plugins/*` are deliberately outside it with
their own npm lockfiles, because the installer shares one `node_modules` between them.

## Component boundaries and state ownership

One authoritative owner per state domain. If you are adding a write path, find its row first.

| Component | Package | Owns (authoritative for) | Must not |
| --- | --- | --- | --- |
| Console | `@papercliped-engine/console` (`apps/console/`) | Presentation and interaction only. | Be the only place a rule is enforced. |
| Host service | `@papercliped-engine/epaperclip` (`services/epaperclip/`) | Sessions, sign-in as the user, console serving, the engine gateway, Pin, routing routes, agent containers. | Hold the broker's Proxmox token, or decide hypervisor resource state. |
| Host broker | `@papercliped-engine/host-broker` (`services/host-broker/`) | **The Proxmox token.** Resource groups, hard limits, protected guests, leases, its audit log. | Be bypassed by any caller reaching the hypervisor API directly. |
| Proxmox client | `@papercliped-engine/proxmox-client` (`packages/proxmox-client/`) | The typed Proxmox API surface. TLS always verified. | Hold credentials or policy. |
| Upstream engine | `engine/` → `paperclipai` pinned | Organizations, agents, tasks, runs, approvals, budgets. **Authoritative.** | Be forked or patched. |
| Proxmox VE | upstream packages | Hypervisor resource state and lifecycle. **Authoritative.** | Be replaced, wrapped away, or hidden. |
| Sandbox provider | `@epaperclip/plugin-proxmox-sandbox` (`plugins/proxmox-sandbox/`) | Agent container lifecycle: clone, start, readiness, run, cleanup; the template. | Grant host privilege, bind mounts or raw `lxc.*`. |
| Remote worker provider | `@epaperclip/plugin-remote-worker` (`plugins/remote-worker/`) | Remote worker execution as a sandbox provider. | Receive a host credential — the protocol carries none. |
| Worker fabric / daemon | `@papercliped-engine/worker-fabric`, `-worker-daemon` | Leases, heartbeats, cancellation; the model catalogue. | Become a second orchestrator. |
| Model routing | `@papercliped-engine/task-router`, `-model-eval` + `services/epaperclip/src/task-router-*.ts` | Classification, routing table, selection and its record. Gate G1, "Model Orc". | Substitute an unauthorized model, provider or account. |
| Router | `services/epaperclip` (see [ROUTER.md](ROUTER.md)) | One local endpoint for model connections; format translation; the operator-curated fallback chain. | — **contested, see [M11](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required).** |
| Automations | `@papercliped-engine/automations` | Deterministic rule evaluation and mode policy. | Execute a destructive action; `destroy` is not available to automations. |
| Pin | `services/epaperclip/src/pin*.ts` | The operator assistant: tools, plans, approvals. | Hold blanket host privilege, or be a second orchestrator. |
| Marketplace / OS library | `@papercliped-engine/marketplace`, `-os-library` | The signed catalog and OS/template resolution. | Accept an unsigned or rolled-back index. |
| Installers | `deploy/`, `npm/` | Install, upgrade, rollback, uninstall; systemd units; distribution. | Accept an unverified artifact. |
| Release tooling | `scripts/` | Packaging, signing, the update feed, repository checks. | Put a signing key anywhere but CI secrets and an offline backup. |

## Ownership: functional owners versus GitHub handles

These are two different things and must not be read as one.

**Functional ownership** — which component is responsible for a contract. Knowable from the code, stated in
the table above, and useful today. It says nothing about who may approve a change.

**Review and approval authority** — who may accept a change. **Not established in this repository.** There is
no `CODEOWNERS` file, and the collaborator list could not be read from the environment this map was prepared
in (`GET /repos/OpenSourcx/papercliped-engine/collaborators` → `403`). GitHub requires that "The people you
choose as code owners must have write permissions for the repository", and an unknown handle is skipped
silently, so no handle is asserted here. See
[ADR 0008](decisions/0008-codeowners-and-protections-proposed-only.md).

| Area | Functional owner (component) | Approval authority |
| --- | --- | --- |
| Product identity and invariants | — | Maintainer. **Handle unverified.** |
| Trust boundaries | broker, host service access paths, providers | Maintainer + security review. **Handle unverified.** |
| Upstream engine pin | `engine/` | Maintainer. **Handle unverified.** |
| Release and supply chain | `scripts/`, `deploy/`, `.github/workflows/release.yml` | Maintainer. **Handle unverified.** |
| Everything else | per the boundary table above | Maintainer. **Handle unverified.** |

Observed commit authorship — `KpnWorld`, `Othniel`, plus agent authors — is **not** evidence of write
access and is deliberately not used here to assign ownership. The proposed `CODEOWNERS` content, for a
maintainer to place once handles are confirmed, is in
[governance](GOVERNANCE.md#ownership-and-review).

## Protected boundaries

Changes in these areas need a security review and a decision record, and may not be made by an agent acting
alone. The authoritative list is
[governance § protected boundaries](GOVERNANCE.md#protected-boundaries); the components are mapped above.

## Documentation migration map

Documentation is **flat under `docs/`** ([ADR 0003](decisions/0003-keep-flat-docs-layout.md)). **No existing
document was moved**, so no inbound link broke and no redirect exists. Dated handoffs, plans, ledgers and
evidence pages keep their paths and their inbound links from merged PRs and published release notes.

If you are working from the proposed package, translate paths with this table:

| Proposed path | Current canonical path | Disposition |
| --- | --- | --- |
| `MANIFESTO.md` | [MANIFESTO.md](../MANIFESTO.md) | Adopted at the proposed path. |
| `AGENTS.md` | [AGENTS.md](../AGENTS.md) | Adopted. Canonical; `CLAUDE.md` imports it. |
| `CONTRIBUTING.md` | [CONTRIBUTING.md](../CONTRIBUTING.md) | Existing file **reconciled additively**, not replaced. |
| `README.md` | [README.md](../README.md) | Existing file **reconciled additively**. |
| `SECURITY.md` (normative, root) | [docs/SECURITY.md](SECURITY.md) | Canonical stays in `docs/`. Root file is a **signpost only** ([ADR 0004](decisions/0004-single-canonical-security-policy.md)). |
| `docs/README.md` (authority table) | [docs/README.md](README.md) | Merged into the existing navigation index. |
| `docs/architecture/ARCHITECTURE.md` | [docs/ARCHITECTURE.md](ARCHITECTURE.md) | Not moved. Existing document preserved. |
| `docs/security/SECURITY.md` | [docs/SECURITY.md](SECURITY.md) | Not moved. |
| `docs/development/ROADMAP.md` | [docs/ROADMAP.md](ROADMAP.md) | Not moved; gates added additively. |
| `docs/development/REPOSITORY-MAP.md` | **this page**, [docs/REPOSITORY-MAP.md](REPOSITORY-MAP.md) | Created flat ([ADR 0011](decisions/0011-dedicated-repository-map.md)). |
| `docs/validation/RELEASE-ACCEPTANCE.md` | [docs/validation/RELEASE-ACCEPTANCE.md](validation/RELEASE-ACCEPTANCE.md) | Adopted at the proposed path. |
| `docs/decisions/README.md` | [docs/decisions/README.md](decisions/README.md) | Adopted at the proposed path. |

Added beyond the package, at flat paths: [GOVERNANCE.md](GOVERNANCE.md),
[RECONCILIATION-2026-11-30.md](RECONCILIATION-2026-11-30.md),
[UPSTREAM-PRACTICE-REVIEW.md](UPSTREAM-PRACTICE-REVIEW.md),
[validation/ACCEPTANCE-PROCEDURES.md](validation/ACCEPTANCE-PROCEDURES.md),
[validation/AGENT-COMPREHENSION-2026-11-30.md](validation/AGENT-COMPREHENSION-2026-11-30.md).

### Documents whose content is contested

Not a layout problem. Each is a maintainer decision, recorded and unresolved:

| Document | Contest | Decision |
| --- | --- | --- |
| [SECURITY.md](SECURITY.md) | States Pin only proposes; [PIN.md](PIN.md) documents three executing modes | [M9](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required) |
| [ROUTER.md](ROUTER.md) | Fallback chain reads as model substitution; no status label; absent from the index until now | [M11](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required) |
| [PROXMOX-SANDBOX.md](PROXMOX-SANDBOX.md) | "Does not restrict the containers' network" versus the isolated bridge | [M12](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required) |
| [VISION.md](VISION.md) | Stock console "hidden" versus "unchanged"; standing versus the manifesto | [M13](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required) |
| [PARITY.md](PARITY.md) | Ceph rows marked `done` against the evidence in [CLUSTER.md](CLUSTER.md) | [M14](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required) |

## Test and evidence layout

Keep these distinguishable; the acceptance contract scores them differently.

| Kind | Where | Counts as |
| --- | --- | --- |
| Unit tests | beside each package, `test/` | `unit` — never qualifies an acceptance row |
| Repository and policy checks | `scripts/*.test.mjs`, run by `pnpm test:scripts` | `unit`, lint-grade |
| Installer simulations | `deploy/test/run.sh`, `deploy/worker/test/run.sh` | `simulated` |
| Real-engine harness | `scripts/live-engine/` | `fake-Proxmox` |
| Dated run log | [validation/README.md](validation/README.md) | the evidence of record |
| Customer and carried rows | [V2-ACCEPTANCE-MATRIX.md](V2-ACCEPTANCE-MATRIX.md) | `C`/`S` rows |
| Release gate | [validation/RELEASE-ACCEPTANCE.md](validation/RELEASE-ACCEPTANCE.md) + [procedures](validation/ACCEPTANCE-PROCEDURES.md) | `A01`–`A15` |

Never remove a failing test as cleanup. A flaky test is recorded as a new `S` row; `S16` and `S17` are the
worked examples.
