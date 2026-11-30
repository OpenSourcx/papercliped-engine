# ePaperclip documentation and repository map

## Find a guide

| Task | Start here |
| --- | --- |
| Install or operate a node | [Install](INSTALL.md), [user guide](USER-GUIDE.md), [CLI](CLI.md), [backup](BACKUP.md), [upgrades](UPGRADING.md) |
| Understand the system | [Architecture](ARCHITECTURE.md), [engine integration and agent containers](ENGINE.md), [Proxmox sandbox provider](PROXMOX-SANDBOX.md) |
| Understand exposure and permissions | [Security](SECURITY.md), [Integrated Access Control](ACCESS.md), [vault](VAULT.md), [access and identity](ACCESS-IDENTITY-LINK-CONTRACT.md) |
| Use or work on features | [Machines](MACHINE.md), [cluster](CLUSTER.md), [disks](DISKS.md), [organizations](ORGS.md), [Pin and automations](PIN.md), [connectors](CONNECTORS.md), [workers](WORKER-FABRIC-GUIDE.md) |
| Validate a change | [Contributor checks](../CONTRIBUTING.md), [end-to-end harness](E2E.md), [real-host report and test matrix](validation/README.md) |
| Understand releases and planning | [Releasing](RELEASING.md), [updates](UPDATES.md), [changelog](../CHANGELOG.md), [roadmap](ROADMAP.md), [stable-v1 ledger](STABLE-V1-LEDGER.md) |

Dated handoffs, build plans, and earlier evidence preserve history. Use the guides above for current operating instructions and the validation report for dated outcomes.

## Code map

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
