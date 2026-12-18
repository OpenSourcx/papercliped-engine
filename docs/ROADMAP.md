# Roadmap

Each phase ends with something that runs on a real Proxmox host.

No phase below is asserted complete. A checked box means the work landed and its own checks passed in the
environment stated in its PR; it is not a release sign-off. Dated outcomes live in
[validation](validation/README.md), and the release gate is
[release acceptance](validation/RELEASE-ACCEPTANCE.md).

## Dependency order and gates

The phase lists further down are organised by product area and remain the working plan. This section states
the **order in which gates may be passed**, which cuts across them.

Two prerequisite suites sit ahead of integrated remote agent testing. **Both** must be independently
verified before that gate opens; neither substitutes for the other.

| Gate | What it covers | Must be true before it opens |
| --- | --- | --- |
| G0 | Repository inventory, cleanup, restructure and governance adoption | Nothing. Runs continuously, in parallel with everything else. |
| **G1 — Model Orc** | Completing **and verifying** the model orchestration path: authorized selection executes and is recorded; a disallowed model or provider, and an unavailable provider, fail closed | `A03` verified at `nested` or `real-host`. "Model Orc" is this project's label for the work, not a component name and not a second orchestrator — see [ADR 0010](decisions/0010-model-orc-label-and-gate-sequencing.md). The code is `packages/task-router`, `packages/model-eval`, `services/epaperclip/src/task-router-*.ts`. |
| **G2 — ACP container setup and lifecycle** | Agent containers provision, become ready, execute, cancel and clean up, with isolation held and interrupted runs reconciled; the ACP lane exercised as well as the default direct lane | `A04` verified at `nested` or `real-host`. An explicit prerequisite in its own right: it is **not** folded into G1 and is not satisfied by it. |
| G3 — Integrated remote agent acceptance | The full lab run across identity, environment, model, execution, persistence, policy and audit | **G1 and G2 both verified.** Then `A05`, `A06`, `A07`, `A11`. |
| G4 — Supported infrastructure and Pin | Supported host operations, scoped delegation, approvals, automation and team notifications | G3. Then `A08`, `A09`, `A10`. |
| G5 — Release qualification | A declared supported scope is release-qualified | G4, plus `A01`, `A02`, `A12`, `A13`, `A14`, `A15`. |

### Completion is not verification

These are tracked separately and gate differently.

| | What it means | Does it open a gate? |
| --- | --- | --- |
| **Completion** | The path is finished and can run: selection wired end to end, the selection recorded, every denial path reachable. Unit and fake-backed tests pass. | **No.** |
| **Verification** | The behaviour is demonstrated on real supported infrastructure, success and denial, with dated evidence and a named environment class. | **Yes.** |

A gate opens on verification only. "The code is finished" is not a gate condition anywhere in this
repository, and a completed-but-unverified path is exactly the state the manifesto forbids calling done.

### Component qualification is not full lab acceptance

Qualifying `A03` opens G1. Qualifying `A04` opens G2. Neither opens G3, and the two together are a
*precondition* for the integrated run rather than a substitute for it: G3 tests what only appears when
identity, environment, model, execution, persistence, policy and audit run together against one real agent
run. Component tests may run throughout and never stand in for the lab.

G1 and G2 may proceed in parallel. Their contracts are in [architecture](ARCHITECTURE.md) and their
decisions in [decision records](decisions/README.md). **They do not depend on each other** — `A04` is
exercised with a stand-in harness, and `A03` at the routing layer — so neither can block the other; see
[the acceptance procedures](validation/ACCEPTANCE-PROCEDURES.md#no-circular-prerequisite). Cleanup and tests
accompany every gate.

Three rules apply to every gate:

- **A blocked mandatory acceptance row means no qualified release.** Scope may be narrowed by a recorded
  maintainer decision; it may not be narrowed to clear a gate quietly.
- **Independent verification means a separate run, on real supported infrastructure, recorded with its own
  date and evidence.** A passing unit suite, a fake-Proxmox harness or an installer simulation does not
  open a gate.
- **Do not run the integrated lab opportunistically.** It needs a disposable host, authorized test
  identities and retained evidence; see
  [release acceptance preconditions](validation/RELEASE-ACCEPTANCE.md#preconditions).

G1 and G2 are both currently unopened: `A03` has never executed a real model, and `A04` was explicitly not
tested in the 2026-11-30 nested run.

## Release checklist

A gate-level summary of the milestones between today and the final product, which is G5: a declared
supported scope that passes [release acceptance](validation/RELEASE-ACCEPTANCE.md) on real supported
infrastructure, per the [manifesto](../MANIFESTO.md). The phase lists below remain the full working plan;
each milestone names only the unchecked phase items it needs. There are no dates here. A gate opens on
verification only, and this list orders the work by dependency. Nothing below is ticked: a box is ticked when
its evidence exists, in the environment named.

### G0: repository cleanup and governance (continuous)

- [ ] **Do:** keep the docs index, repository map and decision records in step with the tree.
  **Depends on:** nothing. **Evidence:** `node scripts/docs-links.mjs` reports 0 problems; no acceptance row.

### G1: Model Orc

- [ ] **Do:** run a real authorized model through the routing path and record it; show a disallowed model or
  provider, and an unavailable provider, failing closed.
  **Depends on:** [M11](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required) (what counts as an authorized model). The code exists; verification has not happened.
  **Evidence:** `A03` at `nested` or `real-host` (currently BLOCKED).

### G2: ACP container setup and lifecycle

- [ ] **Do:** provision, ready, execute, cancel and clean up a real agent container on the direct and ACP
  lanes, with interrupted runs reconciled.
  **Depends on:** [M12](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required) (sandbox network). Independent of G1. The code exists; verification has not happened.
  `A04` uses a stand-in harness, so the Phase 2 container-session engine item is listed under G3, which needs
  it, not here.
  **Evidence:** `A04` at `nested` or `real-host` (currently NOT RUN).

### G3: integrated remote agent acceptance

- [ ] **Do:** run the full lab on a disposable host with authorized test identities: remote prompting,
  tenant isolation, policy and revocation, audit correlation. Includes running the broker against a real host
  (Phase 1) and the container-session engine items (Phase 2).
  **Depends on:** G1 and G2 verified. **Evidence:** `A05`, `A06`, `A07`, `A11`.

### G4: supported infrastructure and Pin

- [ ] **Do:** verify the declared host operations, Pin's mode gate and approvals, and scheduled team
  delivery. Includes the Pin system skills (Phase 3) and the IAC backend and its users and permissions sync
  (Phase 4).
  **Depends on:** G3; [M16](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required) (Agent Mode high-impact action inventory).
  **Evidence:** `A08`, `A09`, `A10`.

### G5: release qualification (the final product)

- [ ] **Do:** close the remaining mandatory rows: organizations and resource groups, failure and recovery at
  full scope, upstream migration, and release integrity. Includes the installer clean-host tests and first
  release, the marketplace signing key (Phase 4), and the installer ISO and vault root key (Phase 5).
  **Depends on:** G4; [M4](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required) (`A13` migration scope); [M2](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required) and [M3](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required) (release integrity).
  **Evidence:** `A01`, `A02`, `A12`, `A13`, `A14`, `A15`, all at a qualifying environment class.

### Not yet assigned to a gate

These unchecked phase items appear under no milestone above. Whether each one gates G5 or moves to v2 is a
maintainer decision; until it is recorded, none of them is claimed to be in or out of the release.

- Phase 2: host service vault, managed engine accounts and `/engine/api` proxy; resource groups in the
  company model; company memory options.
- Papercliped, native: session limits by organization and host tools for Full control sessions; remote access
  setup for web apps; this device's MCP endpoint as an agent tool source.
- Phase 3: natural language to automation rules; creating companies on request; update awareness for Proxmox
  packages and the engine version.
- Phase 4: the remaining Paperclip pages; Store ISO and template removal and plugin updates; disk management;
  certificates, disks and ZFS, HA and replication.

### After G5: v2 goals

- [ ] **Do:** the deferred items under "v2 goals" below. **Depends on:** G5. **Evidence:** no acceptance row.

## Phase 1: the host core (in progress)

- [x] Proxmox API client
- [x] Host broker: resource groups, Pin system scope, protected guests, lease expiry, audit log, HTTP API
- [x] Automations engine: rule schema, validation, plain-language read-back, Assistant and Agent modes
- [ ] Run the broker against a real host with a scoped token and one resource group
- [x] Automation runner: runs on the host service, acts through each automation's own Proxmox token, executes or queues proposals by Pin's mode, keeps run history, bounded retries, pauses itself after repeated failure (`docs/PIN.md`)
- [x] Notifications store and API (task finished, backup failed, device events, approvals, automation results, proposals, update notices) with a quiet inbox and per-person preferences

## Phase 2: ePaperclip

- [x] Engine decision: run the published, pinned `paperclipai` package unmodified (no fork to carry), behind the host service with managed per-user accounts; see `docs/ENGINE.md`
- [x] Install the engine as a locked-down loopback service (private Node, lockfile, secrets generated at install): `epaperclip-engine.service`, `npm ci --ignore-scripts` from `engine/package-lock.json`, test-started as its own user, database copied before an engine upgrade
- [ ] Host service: vault, managed engine accounts, `/engine/api` and events WebSocket proxy
- [ ] Container-session engine: a Paperclip sandbox provider that leases containers from the broker in the company's resource group
- [ ] Resource groups in the company model: creating a company creates its pool, range, tag and limits through the broker; "let Pin decide" sizing
- [x] Connector access per connector: Pin and/or chosen organizations; keys handed to the engine per organization; subscription sign-in inside agent containers (`docs/CONNECTORS.md`; the engine-facing parts are unchecked against a real engine)
- [ ] Company memory options when creating a company manually

## Papercliped, native (v1)

- [x] Connected apps page on demo data: device MCP address and per-app setup steps, the API only / Full / Agent only switch, sessions with Read only or Full control, organization and agent limits capped by the owning user, activity
- [x] Read-only MCP endpoint on the host service (`POST /api/mcp`, Bearer ePaperclip API tokens, Pin's read tools, Proxmox decides what each token sees): the part of the bridge that is small and safe to ship now
- [x] Papercliped bridge on the device: MCP at `/mcp`, OAuth 2.1 authorization code with PKCE and dynamic client registration, consent and revoke screens, Read only and Full control, host changes as plans by default, audit trail and rate limits (`docs/CONNECTORS.md`). The plan below is what was built; direct power tools exist behind a per-app opt-in.
- [x] Papercliped bridge, the exact plan (built):
  1. OAuth 2.1 authorization server on the host service for MCP clients (authorization code with PKCE, dynamic client registration, consent screen in the console), issuing the same kind of credential as an ePaperclip API token: a real Proxmox API token of the signed-in person, so Proxmox keeps deciding. Scopes are exactly two: Read only (`paperclip:read`) and Full control (`paperclip:control`).
  2. Serve MCP at `/mcp` (today `/api/mcp`, kept as an alias) with the Papercliped tool set; Read only gets the tools `/api/mcp` has now, Full control adds the engine tools through `/engine/api` as the person's managed engine account.
  3. Host-changing tools (power, snapshot) are never run by the bridge directly: they create an Agent mode plan, so a person still approves each step in the console (`docs/PIN.md`). Full control sessions whose user allows it may be given direct power tools later, behind the session limits below.
  4. Revoke from Connected apps (the Proxmox token is deleted), audit every call in the existing audit trail, rate-limit per credential.
- [ ] Session limits by organization, and host tools for Full control sessions whose user allows them
- [ ] Remote access setup for web apps (Tailscale or tunnel connector): claude.ai and ChatGPT need an https address they can reach
- [ ] Wire this device's MCP endpoint in as a tool source for agents through the engine's tool connections

## Phase 3: Pin

- [x] Pin runtime: Assistant and Agent modes, schedules and condition triggers, Agent mode plans approved step by step with typed confirmation and an audit trail (`docs/PIN.md`)
- [x] `SOUL.md` and `MEMORY.md`, editable on Pin's page (stored in the browser until the runtime lands)
- [ ] System skills: guests, storage, network, backups, companies, connectors
- [ ] Natural language to automation rules, confirmed with the plain-language read-back before saving
- [ ] Creating companies on request
- [x] Update awareness: installed vs latest ePaperclip from the public release feed (no telemetry, read by the host only), notify, guided update and rollback through the installer's staged install
- [ ] Update awareness for Proxmox packages and the pinned Paperclip engine version (the engine moves with ePaperclip releases today; Proxmox packages have their own Updates screen)

## Phase 4: the console

- [x] One UI on demo data: Paperclip's style reorganized as a system manager, with home, org dashboards, guests, automations, updates
- [x] Onboarding: organization name, your name, Pin mode, first AI account, Pin's access, device name
- [x] Pin's floating island and the Ask Pin bar
- [x] Integrated Access Control screens: users mirrored as Proxmox users, per-user orgs, tools, connectors, policies
- [x] Design framework: theme presets and user overrides as tokens
- [x] Rail plus context sidebar: device navigation (machines, host tools) and Paperclip's organization navigation
- [x] Machine pages with power, snapshots, hardware and task log; interactive console and host shell on a demo transport
- [x] Organization pages: inbox, decisions, tasks, projects, goals, routines, agents, org chart, costs, activity, connectors, settings
- [x] Pin's quick actions: context-aware actions on hover (touch: in Pin's panel), replacing on-page toolbars
- [x] Usage graphs for machines and the node over Proxmox's timeframes; Summary and Resources pages
- [x] Interactive org chart: pan, zoom, collapse, drag to change reporting lines with loop protection
- [x] Broker usage-history endpoints (`/v1/stats`) and Proxmox client `rrddata` calls
- [x] Live consoles: the host service relays Proxmox's terminal proxy (containers, VM serial consoles, host shell) over a WebSocket, as the signed-in user, behind the same transport
- [x] Pin's own page: mode, what Pin may do, SOUL.md and MEMORY.md, automations, activity log, skills, full chat
- [ ] Paperclip pages still to come through the engine's API: chat, artifacts, workspaces, skills
- [x] Host service (`services/epaperclip`): Proxmox sign-in with two-factor, sessions, acting as the user, console serving with a strict CSP
- [x] Console on live data: host metrics, machines, power, usage graphs, every storage and the root file system, creating containers
- [x] Pin's island shows every suggestion for the page you're on: up to three in the row (actions first), the rest grouped under More
- [x] Installer and systemd unit for a Proxmox VE host (`deploy/`)
- [x] Console on the engine for organizations, agents and tasks, through the host service (tested against fakes; qualification on a real host is tracked in the status ledger)
- [ ] IAC backend: create and update Proxmox users, roles and ACLs from ePaperclip users and policies
- [x] Store: one place for operating systems (newest installers resolved from each vendor's own checksum list and downloaded verified), ready-made container apps, driver disks and plugins; installed/update status, install to a chosen storage, "Create machine" from an installed item. Plugin installs (connectors, agent adapters, Pin skills) are saved on this device; their runtime is not wired to the engine yet
- [x] Store plugins mirror Paperclip's built-in adapter types (enable/disable) with bundled, licensed logos and monogram fallbacks
- [x] Store: signed marketplace index (Ed25519, expiry, no rollback, strict entry formats, npm entries pinned by integrity hash), fetched only by the host service; publish and key scripts in `scripts/`, rotation documented in `marketplace/README.md`
- [x] Installer hardening: preflight checks, pinned and verified private Node.js, staged install with automatic rollback, `--status`/`--rollback`/`--uninstall`, release packaging and workflow, `get.sh` and `from-source.sh`
- [x] Installer tests on simulated hosts in CI (`deploy/test/run.sh`): install, upgrade, rollback, broken versions, services that won't start, preflight refusals, uninstall and purge, the .deb and the npm command, and a real engine install
- [x] Packages: `.deb` with a signed APT repository on GitHub Pages, the `epaperclip` npm package, all running the same installer
- [ ] Installer: test on clean Proxmox 8 and 9 hosts (single node, cluster, ZFS and LVM), publish the first release
- [ ] Marketplace: generate and pin the first-party signing key, create the public catalog repository, CI publish job; install npm entries through Paperclip's adapter and plugin APIs once the runtime exists
- [ ] Store: remove an installed ISO or template from the Store, and update plugins from a published index
- [x] Storage content: browse ISO images, CT templates, backups and disks per storage; delete with confirmation
- [x] Proxmox's template catalog (system and TurnKey) with one-click download; ISO and template upload with progress; download from URL with checksum
- [x] Task log with each task's output; Pin notifies when downloads, uploads and creates finish
- [x] Virtual machines from an ISO, with Proxmox's wizard defaults per OS type (Windows 11 gets UEFI, Secure Boot keys and TPM 2.0)
- [x] Backups: schedules (create, edit, enable, delete), back up now, restore as a new machine or over the original, a Backups tab on every machine
- [x] Network: bridges, VLANs and bonds, staged with a diff, applied or reverted, with a guard on the interface carrying the gateway
- [x] Graphical VM consoles in the browser (noVNC through a one-time, session-bound relay), with Ctrl+Alt+Del, fit and full screen
- [x] Machine hardware editing: cores, sockets, memory, swap, growing disks, adding and editing network devices (MAC kept), name, tags, notes, start at boot
- [x] Snapshots (take, with memory for VMs, roll back, delete) and full clones on live machines
- [x] Firewall at every level (device, host, machine): rules with order and switches, security groups, aliases, IP sets, options and the log, with a guard that keeps this console's port reachable
- [x] DNS and the hosts file (digest-checked), and SDN virtual networks (zones, VNets, subnets with DHCP and SNAT), staged until applied
- [x] Machine actions: delete (name typed; refused while running or protected; purged from backup schedules), convert to template (linked clones from templates), reset, protection switch
- [x] Machine options: start order and delays, boot order, QEMU guest agent, OS type; Proxmox's real task history per machine
- [ ] Disk management (add, detach, move, change the CD), container DNS and features, Cloud-Init, replication, per-machine permissions
- [ ] Users and permissions (the IAC sync backend), certificates, disks and ZFS, HA and replication
- [x] Serve the console on the host (port 443), with the stock Proxmox UI kept on 8006 as the emergency console

## Phase 5: the system

- [ ] Installer ISO on top of upstream Proxmox VE packages, with our own name and branding (the APT repository for ePaperclip itself exists)
- [ ] Vault root key, unlock and recovery
- [x] Kill switch and emergency console documentation (docs/SAFETY.md)

## v2 goals (deferred on purpose; v1 is the main engine working and the UI correct)

- Machine page: AMD SEV and Intel TDX options; OCI image pull; whole-OVA or ESXi import.
- Single-file restore from a backup (needs a binary-capable download in the shared Proxmox client).
- SPICE viewer handoff polish and Open vSwitch interfaces.
- ZFS maintenance (scrub, trim, replace) and Ceph install through the API where Proxmox gains one; until then guided commands.
- GlusterFS storage, if it returns to Proxmox's API.
- Per-machine "backup jobs covering this machine" card; a screen for experimental volume copy; browser file picker for import upload; WireGuard SDN fabrics.
