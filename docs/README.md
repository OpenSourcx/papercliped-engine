# ePaperclip documentation and repository map

## Find a guide

| Task | Start here |
| --- | --- |
| Install or operate a node | [Install](INSTALL.md), [user guide](USER-GUIDE.md), [CLI](CLI.md), [backup](BACKUP.md), [upgrades](UPGRADING.md) |
| Understand the system | [Architecture](ARCHITECTURE.md), [repository map](REPOSITORY-MAP.md), [engine integration and agent containers](ENGINE.md), [Proxmox sandbox provider](PROXMOX-SANDBOX.md), [model Router](ROUTER.md) |
| Understand exposure and permissions | [Security](SECURITY.md), [Integrated Access Control](ACCESS.md), [vault](VAULT.md), [access and identity](ACCESS-IDENTITY-LINK-CONTRACT.md) |
| Use or work on features | [Machines](MACHINE.md), [cluster](CLUSTER.md), [disks](DISKS.md), [organizations](ORGS.md), [Pin and automations](PIN.md), [connectors](CONNECTORS.md), [workers](WORKER-FABRIC-GUIDE.md) ([readiness and memory](WORKER-READINESS.md)) |
| Validate a change | [Contributor checks](../CONTRIBUTING.md), [end-to-end harness](E2E.md), [real-host report and test matrix](validation/README.md) |
| Run an acceptance row | [Acceptance procedures](validation/ACCEPTANCE-PROCEDURES.md) and [the release gate](validation/RELEASE-ACCEPTANCE.md) |
| Understand releases and planning | [Releasing](RELEASING.md), [updates](UPDATES.md), [changelog](../CHANGELOG.md), [roadmap](ROADMAP.md) and its [release checklist](ROADMAP.md#release-checklist), [stable-v1 ledger](STABLE-V1-LEDGER.md) |
| Know what the project promises, who decides, and what blocks a release | [Manifesto](../MANIFESTO.md), [governance](GOVERNANCE.md), [release acceptance](validation/RELEASE-ACCEPTANCE.md), [decision records](decisions/README.md) |
| See how the governance set was reconciled, and where the documents still disagree | [Reconciliation](RECONCILIATION-2026-11-30.md), [comprehension exercises](validation/AGENT-COMPREHENSION-2026-11-30.md), [upstream practice review](UPSTREAM-PRACTICE-REVIEW.md) |
| Contribute as an agent, or configure one | [Repository instructions](../AGENTS.md) |

Feature notes: [Cloudflare access](CLOUDFLARE-ACCESS-IMPLEMENTATION.md), [GitHub sign-in](GITHUB-OAUTH.md), [worker fabric UI](WORKER-FABRIC-UI.md). Historical, dated: [PinView UI hand-off](HANDOFF-PINVIEW-UI.md), [worker fabric UI notes](WORKER-FABRIC-UI-NOTES.md).

Dated handoffs, build plans, and earlier evidence preserve history. Use the guides above for current operating instructions and the validation report for dated outcomes.

Authority between these documents is defined once, in [AGENTS.md](../AGENTS.md#authority-and-conflict-handling), and applies to humans and agents alike. In short: manifesto invariants, then security, then architecture and accepted decisions, then release acceptance, then roadmap sequencing, then the task at hand. A more specific document may tighten a rule but never loosen one.

## Code map

The full tree, component boundaries, state ownership and the documentation migration map are in
[the repository map](REPOSITORY-MAP.md). The table below is the short orientation version.

| Directory | Start here when changing. |
| --- | --- |
| [`apps/console/`](../apps/console/) | Browser console, routes, components, styles, and demo UI. |
| [`services/epaperclip/`](../services/epaperclip/) | The local host API and integration with Proxmox, the console, Paperclip, and Pin. |
| [`services/host-broker/`](../services/host-broker/) | Proxmox resource-group provisioning and broker policies. |
| [`packages/`](../packages/) | Shared libraries: `proxmox-client`, `engine-client`, `automations`, worker fabric/daemon, routing, and marketplace support. |
| [`engine/`](../engine/) | The upstream Paperclip version and its dependency lock; not a source fork. |
| [`plugins/`](../plugins/) | The Proxmox LXC and remote-worker providers for the engine. |
| [`deploy/`](../deploy/) and [`npm/`](../npm/) | Host and worker installers, systemd units, APT and npm distribution, and installer simulations. |
| [`scripts/`](../scripts/) and [`.github/workflows/`](../.github/workflows/) | Repository checks, package/release tooling, and CI jobs. |
| [`marketplace/`](../marketplace/) and [`brand/`](../brand/) | Published plugin catalog material and branding assets. |

For a new change, start from one of these directories rather than a dated handoff. Keep the test in the same component when possible.
