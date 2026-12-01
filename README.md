# ePaperclip

ePaperclip is an open-source console that runs alongside Proxmox VE. Use it to manage VMs, containers, storage, and backups from one interface. The stock Proxmox console stays available on port 8006, and people sign in with their existing Proxmox permissions.

It also includes **Pin**, an optional assistant and automation interface, and organization and agent features powered by a pinned, unmodified release of the independent [Paperclip](https://github.com/paperclipai/paperclip) engine. The Proxmox sandbox provider runs managed agents in LXC containers; see [agent container setup](docs/ENGINE.md#agent-containers).

> **In active development.** A version tag identifies a build; it is not a production-readiness claim. The console is available to try on a disposable test node. Agent workflows are experimental: don't rely on them for unattended or production work. See [verified results and known gaps](docs/validation/README.md).

## Start here

| If you want to. | Go to |
| --- | --- |
| Preview the console without a host | [Run the demo locally](CONTRIBUTING.md#preview-the-console) |
| Install on a disposable Proxmox node | [Install guide and signing key](docs/INSTALL.md) |
| Use a running instance | [User guide](docs/USER-GUIDE.md) |
| See what worked and what still needs testing | [Validation and known gaps](docs/validation/README.md) |
| Find your way around the code or contribute | [Contributor guide](CONTRIBUTING.md) and [repository map](docs/README.md) |
| Understand permissions or report a security issue | [Security policy and threat model](docs/SECURITY.md) |
| Understand what this project promises and refuses | [Manifesto](MANIFESTO.md) |
| Contribute as an AI agent, or configure one | [Repository instructions](AGENTS.md) |
| Know who decides what, and what blocks a release | [Governance](docs/GOVERNANCE.md) and [release acceptance](docs/validation/RELEASE-ACCEPTANCE.md) |

A working demo or passing CI run does not validate installation on your host. Start on a spare test node and keep the stock console available. For an existing installation, read the [backup](docs/BACKUP.md) and [upgrade](docs/UPGRADING.md) guides before making changes.

## Project boundaries

Proxmox VE provides the hypervisor and host API. This repository contains the ePaperclip console, host service, providers, and packaging around the pinned Paperclip engine. Paperclip remains a separate upstream project, and Papercliped Connect is a separate remote-access service, not a requirement to use the local console. See [architecture](docs/ARCHITECTURE.md) and [engine integration](docs/ENGINE.md) for details.

## License

[ePaperclip is MIT-licensed](LICENSE). See [NOTICE](NOTICE) and [third-party licenses](THIRD_PARTY_LICENSES.md) for attribution. Proxmox VE is AGPL-3.0 and a trademark of Proxmox Server Solutions GmbH; ePaperclip is not affiliated with Proxmox.
