# Release acceptance contract

The mandatory workflows a build must demonstrate before it can be called a qualified release for its
declared supported scope. A blocked mandatory row blocks the release. Missing evidence is not a pass.

This page is the **release gate**. It does not replace the two documents it builds on:

- [docs/validation/README.md](README.md) holds the dated run log — what was actually executed, where, and
  what broke. It is the evidence of record.
- [docs/V2-ACCEPTANCE-MATRIX.md](../V2-ACCEPTANCE-MATRIX.md) holds the finer-grained customer tests
  (`C1`–`C20`) and carried-over stable-V1 items (`S1`–`S17`), with their own eight-value status vocabulary.

Each row below cites the `C`/`S` IDs it subsumes so that no earlier evidence is lost or silently restated.

**Every row ID links to its own runnable procedure** in
[acceptance procedures](ACCEPTANCE-PROCEDURES.md): prerequisites, environment class, preconditions, concrete
steps, expected outcome, required evidence, failure conditions, the security boundary it exercises, the
historical results already on record, and any remaining uncertainty. Read
[how to score a run](ACCEPTANCE-PROCEDURES.md#how-to-score-a-run) before recording anything, and
[what a denial check is, and is not](ACCEPTANCE-PROCEDURES.md#what-a-denial-check-is-and-is-not) before
testing a refusal — these are ordinary authorization checks against your own disposable fixtures, never
exploit or escape reproduction.

The prerequisite order is in [the prerequisite graph](ACCEPTANCE-PROCEDURES.md#prerequisite-graph). `A03`
and `A04` are the two prerequisite suites ahead of integrated remote agent testing, they are independent of
each other, and they may run in parallel in either order — see
[no circular prerequisite](ACCEPTANCE-PROCEDURES.md#no-circular-prerequisite).

## Status vocabulary

This page uses exactly four statuses, as the governance standard requires:

`PASS` · `FAIL` · `BLOCKED` · `NOT RUN`

Because this project's whole credibility problem is conflating environments, every `PASS` **must** name the
environment that produced it. These are not interchangeable:

| Environment | Meaning |
| --- | --- |
| unit | Unit tests, fakes, mocks. Never sufficient for a mandatory row. |
| simulated | Installer/host simulation in a container with Proxmox stand-ins. |
| fake-Proxmox | Real console, real host service, real pinned engine, **faked** hypervisor. |
| nested | A real Proxmox VE installation inside a disposable guest. |
| real-host | A physical Proxmox VE host. |

A row is **qualified** only at `nested` or `real-host`, and the declared supported scope states which. A
`PASS (unit)` or `PASS (fake-Proxmox)` is recorded for information and does not satisfy the gate.

## Mandatory rows

Status as of **2026-11-30**, at source commit `af74429`. Evidence is the dated run log in
[validation](README.md) and the matrix rows cited.

| ID | Mandatory scenario | Pass condition | Status (2026-11-30) | Subsumes |
|---|---|---|---|---|
| [A01](ACCEPTANCE-PROCEDURES.md#a01-fresh-installation) | Fresh installation | Documented signed install on a supported Proxmox host reaches a healthy authenticated console | **PASS (nested)** — clean signed APT install of v1.0.2 on nested Proxmox VE 9.2.2 after key-fingerprint and checksum verification; host service and pinned engine 2026.1023.0 healthy. `BLOCKED` at real-host (no approved disposable host). npm and shell installer entry points `NOT RUN`. | C1, S1 |
| [A02](ACCEPTANCE-PROCEDURES.md#a02-organizations-and-resource-groups) | Organizations and resource groups | Create groups with distinct policies and assign agents without a manual host login | **BLOCKED** — organization create/retain passed (nested, API) and against a real engine (fake-Proxmox, C9), but resource-group provisioning needs the broker wired to the allocation path on a real host. | C9, C10, S6 |
| [A03](ACCEPTANCE-PROCEDURES.md#a03-model-routing-gate-g1-model-orc) | Model routing | An authorized model executes and is recorded; a disallowed model or provider, and an unavailable provider, fail closed | **BLOCKED** (named prerequisite: authorized model credentials) — routing components exist (`packages/task-router`, `packages/model-eval`, `services/epaperclip/src/task-router-*.ts`); deterministic rules fallback is the live path and no TypeSafe key is configured. No real model has executed an agent task. Denial and fail-closed paths covered by unit tests only. | C12 |
| [A04](ACCEPTANCE-PROCEDURES.md#a04-agent-container-setup-and-lifecycle-including-the-acp-lane-gate-g2) | Agent container lifecycle (incl. ACP lane) | A real environment provisions, becomes ready, executes, cancels and cleans up; interruption reconciles safely | **NOT RUN** — explicitly untested in the 2026-11-30 nested run: "Agent container setup, agent task execution and reliability were not tested." Provider logic, breaker, single-flight, reuse and orphan cleanup are unit-tested. The ACP bridges are installed in the template, and the host service deliberately defaults harnesses to the `cli` lane; the `acp` lane has never been exercised on a host. | C11, ERR-CTR-001 |
| [A05](ACCEPTANCE-PROCEDURES.md#a05-remote-prompting-from-an-authorized-second-device-gate-g3) | Remote prompting from an authorized second device | An authorized second device prompts a real agent, follows progress and retrieves persistent conversation and result; an unauthorized device is denied | **BLOCKED** — needs a real device with `cloudflared`, an entitled throwaway account and an outside network. Pairing and tunnel paths verified against fakes only. | C5, C7, S3, S4 |
| [A06](ACCEPTANCE-PROCEDURES.md#a06-tenant-isolation-gate-g3) | Tenant isolation | Cross-organization and cross-group access, and unauthorized host access, denied at a trusted boundary | **BLOCKED** at real-host — broker and provider limits tested with fakes; contention and escape testing needs a real host. | C10, S6 |
| [A07](ACCEPTANCE-PROCEDURES.md#a07-policy-enforcement-and-revocation-gate-g3) | Policy enforcement and revocation | Resource, network, tool, workspace and secret restrictions demonstrably enforced; revocation — **including revocation of the Agent Mode selection** — blocks subsequent and queued operations, with any residual window for in-flight work measured | **PASS (fake-Proxmox)** for app on/off and allow/deny/held enforcement on the real engine with a fake provider; **BLOCKED** for real provider round trips. Revocation of in-flight work and the residual access window `NOT RUN`. | C13, S5, S15 |
| [A08](ACCEPTANCE-PROCEDURES.md#a08-supported-host-operations-gate-g4) | Supported host operations | Declared supported VM/container, storage, network, snapshot, backup and health workflows verified against actual host state | **FAIL (nested), scoped** — VM create/configure/status, backup to test storage, archive listing, restore to a new VM, and full unprivileged LXC lifecycle all passed. One real defect stands: on a guest without AES the default `x86-64-v2-AES` CPU model prevented the test VM from starting. Changing the fixture to `host` made start/stop pass, which is a workaround, not a pass. Browser rendering and role coverage `NOT RUN`. | C2 (journey), validation matrix |
| [A09](ACCEPTANCE-PROCEDURES.md#a09-pin-gate-g4) | Pin | **The human mode choice gates execution**: no selection or an unreadable one denies; Assistant Mode cannot execute an infrastructure change; Agent Mode executes only within authority already granted, enforced outside the console; nothing self-selects or self-escalates. Within that, read and permitted write operations succeed, unauthorized operations are denied, and consequential changes require a bound approval. Ask defaults to Allow once, scoped Always allow or Never; human-enabled bypass skips only eligible routine prompts | **BLOCKED** — mode-gate coverage added 2026-12-01 per [ADR 0012](../decisions/0012-mode-choice-is-the-hard-gate.md) and `NOT RUN`. Pin settings read, automation list and notification-only preview passed (nested, v1.0.3); held-action approval verified on a real engine with a fake provider. Pin has never executed a tool with a real model provider. | C15, S15 |
| [A10](ACCEPTANCE-PROCEDURES.md#a10-scheduled-team-delivery-gate-g4) | Scheduled team delivery | A scheduled check runs under a scoped identity, the intended team is notified, and a revoked schedule cannot execute | **NOT RUN** — automation runner, notification store and preferences are implemented; no unattended automation or team delivery has been exercised on a host, and no token was saved during the nested run. | — (new row) |
| [A11](ACCEPTANCE-PROCEDURES.md#a11-audit-correlation-gate-g3) | Audit correlation | Requester, approval, executor, model, environment and outcome correlate for one run, as applicable; no secrets present | **NOT RUN** end-to-end. Broker calls, automation decisions, approval records and a placement ledger exist; nothing has correlated a single real agent run across all of them, because A03/A04 have not run. | — (new row) |
| [A12](ACCEPTANCE-PROCEDURES.md#a12-failure-and-recovery-gate-g5) | Failure and recovery | Provider, network, sandbox and control-plane interruption handled with no unauthorized fallback and no duplicate unsafe action | **PASS (nested), partial** — the test session survived a host-service restart, and sessions survive restart/upgrade by design with a reaper-proof cancel test. Circuit breaker, acquire-retry containment, orphan cleanup and `needs_repair` convergence are unit-tested. Sandbox and provider interruption on a real host `NOT RUN`. **The no-host-fallback invariant has never been tested on a host** and is the single most important untested security property. | C4 (partial), ERR-CTR-001, ERR-SYNC-001…010 |
| [A13](ACCEPTANCE-PROCEDURES.md#a13-upstream-paperclip-migration-gate-g5) | Upstream Paperclip migration | A documented supported migration from upstream Paperclip, and its recovery path, exercised; compatibility limits stated | **NOT RUN** — no migration path from an existing upstream Paperclip deployment is documented. The engine is pinned and installed fresh from a lockfile; [ENGINE.md](../ENGINE.md) covers the pin and engine upgrades, not operator migration. This is a documentation and scope gap, and A13 cannot pass until the supported scope says what migration is promised. | — (new row; gap) |
| [A14](ACCEPTANCE-PROCEDURES.md#a14-upgrade-backup-and-restoration-gate-g5) | Upgrade, backup and restoration | Upgrade and backup restoration tested; independent stock-console recovery demonstrated | **PASS (nested)** — signed APT v1.0.2 → v1.0.3, then `epaperclip rollback` restored the v1.0.2 runtime with synthetic organizations intact; APT remove retained engine data and signed reinstall restored a healthy app; the stock Proxmox API answered independently throughout. Limits: `dpkg` still reported v1.0.3 after rollback, so runtime and package versions can diverge; both releases pin the same engine, so a cross-pin database rollback is untested; secrets recovery untested. | C3, C4, S12 |
| [A15](ACCEPTANCE-PROCEDURES.md#a15-release-integrity-gate-g5) | Release integrity | Required unit, integration, security and end-to-end checks pass; artifacts and documentation match the tested build | **PASS (unit/simulated)** at `b037f30` — GitHub Actions run 184 passed both CI jobs including provider tests, worker installer simulation and host installer simulation. Not qualifying on its own: the local 2026-11-30 workspace run had 15 failures (host-service suite: Unix-socket permissions, timeouts, a DNS assertion) and the Proxmox API schema comparison was blocked by HTTP 403. Stable APT channel is still `Missing` (S13) and the signing key has no evidenced offline backup or rotation drill (S12). | S12, S13, S16, S17 |

### Summary

No row is qualified at `real-host`. Each of the fifteen rows is counted once, by its leading status:

| Leading status | Rows | Count |
| --- | --- | --- |
| `PASS (nested)` | A01, A14 | 2 |
| `PASS (nested)`, partial | A12 | 1 |
| `PASS` at a class that cannot qualify a row | A07 (`fake-Proxmox`), A15 (`unit`/`simulated`) | 2 |
| `FAIL (nested)`, scoped, with a named defect | A08 | 1 |
| `BLOCKED` on a named prerequisite | A02, A03, A05, A06, A09 | 5 |
| `NOT RUN` | A04, A10, A11, A13 | 4 |
| | **total** | **15** |

Two rows carry mixed sub-parts inside their own scope, and are counted once above by their leading status:
**A01** passes at `nested` for the signed APT path while the npm and shell installer entry points are
`NOT RUN` and `real-host` is `BLOCKED`; **A07** passes at `fake-Proxmox` for app on/off and allow/deny/held
enforcement while real provider round trips are `BLOCKED` and in-flight revocation is `NOT RUN`.

**This build is not a qualified release under this contract.** Only **A01** (for the signed APT path) and
**A14** are qualified. Every other row blocks, including A12 and A07 — a partial pass and a pass at a
non-qualifying environment class both fall short of the pass condition.

That is consistent with what the repository already says of itself: the README calls the project "in active
development" and agent workflows "experimental", and the roadmap asserts no completed phase.

## Mapping to the acceptance matrix's vocabulary

[docs/V2-ACCEPTANCE-MATRIX.md](../V2-ACCEPTANCE-MATRIX.md) uses eight status values. This page uses four.
They are not interchangeable, and a subsumed row's word does not set this page's word — the `A` row is a
judgement about the *gate*, which is why `A08` can be a scoped `FAIL` while its subsumed rows are not. Use
this mapping when reading across:

| Matrix status | This page | Note |
| --- | --- | --- |
| `Missing` | `NOT RUN` | Nothing exists to test yet. |
| `Partial` | depends | Judge against the row's own pass condition; say which part. |
| `Implemented-unverified` | `NOT RUN` | Built, never exercised. |
| `Verified-mocks-or-simulation-only` | `NOT RUN`, or `PASS (unit)` / `PASS (simulated)` for information | Never qualifies a row. |
| `Verified-real-integration-environment` | `PASS (fake-Proxmox)` for information | Never qualifies a row. |
| `Verified-on-intended-real-device-or-provider` | `PASS (nested)` or `PASS (real-host)` | Qualifies, if the environment is recorded. |
| `Verified-in-production` | `PASS (real-host)` | Qualifies. |
| `Blocked-by-named-prerequisite` | `BLOCKED` | The prerequisite must be named here too. |

## Allocating new identifiers

- A new **mandatory** row (`A16`…) is a change to release scope: it needs a maintainer-approved
  [decision record](../decisions/README.md).
- A new **`C` or `S` row** in the matrix needs no ADR. Append it with the next free number, fill every
  column, and cite it from the `A` row that subsumes it. Do not renumber existing rows: they are cited from
  merged PRs, commit messages and release notes.
- A **newly discovered flaky test** is recorded as a new `S` row, not fixed by deletion or a wider timeout.
  `S16` and `S17` are the worked examples: both record the exact filtered rerun, the environment, what was
  and was not reproduced, and what remains unproven.
- Identifier namespaces, including the `A01`-versus-`A-01` collision, are set out in
  [governance](../GOVERNANCE.md#identifier-namespaces).

## Preconditions

Before running any mandatory row:

- Use a disposable node, or a disposable nested Proxmox installation clearly recorded as nested. Never a
  live host, someone else's cluster, or real tenant data.
- Use synthetic data, test accounts and disposable guests.
- Record the baseline host state, and the post-test state.
- Keep a tested recovery path and access to the stock Proxmox console at `:8006`.
- Use authorized test identities with the narrowest rights that complete the test. Lab credentials are
  restricted and are not the release signing key.

## Evidence protocol

For every row, record: status; commit or build; topology and versions (Proxmox, ePaperclip, pinned engine);
environment class from the table above; prerequisites; the exact commands or user steps; expected and actual
result; timestamp; redacted logs or artifacts; reviewer; and limitations.

Share small redacted snippets only — no IPs, host or guest names, account details, tenant data, tokens or
keys. Suspected security issues go through [the security policy](../SECURITY.md), never a public log.

When a fix lands, **retain the original outcome** and record a new dated run against the fixed version. Do
not edit a past result into a pass.

## Failure conditions

A row is `FAIL`, not `BLOCKED`, when the system was reachable and behaved wrongly. `BLOCKED` is reserved for
a named missing prerequisite. A row may not be moved from `FAIL` to `NOT RUN`.

A row must be recorded `FAIL` if, during its execution:

- agent work executed on the host after isolation was unavailable;
- a model, provider or account other than the authorized one was used;
- a cross-organization or cross-group access succeeded;
- a consequential action executed without its bound approval, or a stale or altered approval was accepted;
- a revoked identity or schedule executed;
- a secret appeared in a log, an audit record or a browser response;
- or cleanup left an orphaned resource holding quota.

## Security boundaries under test

Isolation and denial tests target a trusted boundary — the host service, the broker, the provider — never
the console. Verify cross-organization access, group escape, revoked identities, unauthorized model
substitution, secret leakage, approval replay, interrupted execution and recovery. Use isolated
infrastructure and synthetic data.

## Changing this contract

The mandatory set is part of release scope. Adding, removing or weakening a row requires a maintainer-approved
[decision record](../decisions/README.md) consistent with
[the manifesto](../../MANIFESTO.md#our-standard-of-completion). An unsupported feature must be documented as
unsupported; it may not be used to quietly drop a promised workflow. Narrowing the declared supported scope
is a legitimate decision — doing it silently to clear a gate is not.

## Enforcement status

Required CI checks, required documentation links, release-branch protection and security review routing are
**proposed**; see [governance](../GOVERNANCE.md#proposed-repository-settings). Branch protection on `main`
was verified absent on 2026-11-30, as it was on 2026-11-08 (`S11`). Do not describe these controls as active
until a maintainer has configured them and the configuration has been verified on a stated date.

Real-host lab acceptance runs separately from CI, with restricted credentials and retained evidence, and a
maintainer reviews the complete evidence matrix before any release.
