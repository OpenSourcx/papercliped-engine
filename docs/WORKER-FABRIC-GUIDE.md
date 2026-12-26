# Worker Fabric guide

Adopt a Linux machine you own as a persistent ePaperclip worker. **Why this exists:** [WORKER-USE-CASE.md](WORKER-USE-CASE.md). Protocol: [WORKER-FABRIC.md](WORKER-FABRIC.md).

## Install on the worker
1. Get `epaperclip-worker-<version>.tar.gz` and its SHA-256 (build: `bash scripts/package-worker.sh`). There is no curl-pipe-shell installer.
2. Root install: `sudo ./install.sh --tarball FILE --sha256 HEX` (system user `epaperclip-worker`, systemd unit, `/workspaces`).
3. No root (what Orion uses): `./install.sh --user --fetch-node --tarball FILE --sha256 HEX --ollama-url http://<node>:11434 --max-context 4096 --slots 1`.
   Files go under `~/.local`, a user systemd unit is created, workspaces are `~/epaperclip-workspaces`. For start at boot a root user must run once: `sudo loginctl enable-linger <user>`.
4. Upgrade: run the installer again with the new tarball (`--rollback` returns to the previous one). Remove: `--uninstall [--purge]`.

## Consumer setup: `epaperclip --worker`

On a worker machine, `epaperclip --worker` is the same CLI as `epaperclip-worker`. The first-run path is:

```sh
epaperclip --worker setup
```

It detects the machine (CPU, RAM, GPU/VRAM, disk, Ollama), recommends models that actually fit, and prints the install
plan. Nothing is installed without an explicit flag:

```sh
sudo epaperclip --worker setup --install-ollama      # run Ollama's official installer
epaperclip --worker setup --pull --model llama3.1:8b # pull the chosen model
epaperclip --worker setup --adopt <code>             # pair with ePaperclip/Pin
```

`epaperclip --worker recommend` shows the device and the model table without changing anything. The recommender uses
conservative memory floors and never suggests a model that does not fit the free disk. GPU recommendations need a
detected NVIDIA/Jetson GPU; otherwise the model is offered as CPU inference and labelled slower.

The same command is available after the worker tarball install (`epaperclip-worker setup`). On a Proxmox host the
`epaperclip` package provides the host commands and delegates `worker` to the worker CLI when it is installed.
In the console open Workers, choose Add worker, pick the network (Tailscale recommended, Local network, Custom), copy the single-use code (15 minutes), and run `epaperclip-worker adopt <code>` on the worker. Without a code a worker may ask to join: approve it in the console after comparing the verification string. `epaperclip-worker status` and `diagnose` show progress.

## Networking
The worker only connects out to the host's Fabric port (`EPC_FABRIC_LISTEN`, default 7843). The channel is Ed25519 authenticated, X25519 key-exchanged and ChaCha20-Poly1305 encrypted by itself, so any network works. Tailscale: install on both machines and join one tailnet. LAN: same subnet. Custom: set `EPC_FABRIC_PUBLIC_URL`.

## Scheduling and models
Environment requirements (arch, tools, gpu, localModel, minFreeMemMb, memoryMb) and optional pinning to one worker pick the worker; shell slots and inference slots are separate. The worker's inference gate (loopback, `OLLAMA_HOST` is set for commands) lets one generation run at a time and queues the rest. Model choice is the agent's setting and is independent of where it runs.

Each job reserves a shell slot and memory before it starts: `memoryMb`, or at least 512 MiB. Both are freed only when the worker confirms that the job's commands have ended. `localModel` must be a model that passed the coding check on that worker: `epaperclip-worker install-aider`, then `epaperclip-worker qualify --model qwen2.5-coder:3b`, then refresh the worker's capabilities in the console. Details and limits: [Worker readiness](WORKER-READINESS.md).

## Health
A worker's page in the console has a Health tab. Every 15 seconds the worker reads its CPU, memory, workspace disk, temperatures, first GPU, the `ollama` and `tailscaled` system services, and what Ollama has loaded. It reads them as its own user, with no extra rights, and never loads a model to do so. "Unavailable" means the worker could not read that value: for example a GPU that is not NVIDIA, a temperature on a Mac, or a service that is not a systemd system service. Health is for you to look at; it never decides where work runs.

**Stale** means the worker is connected but no new reading arrived for 45 seconds. It still takes jobs. If it stays stale, look at the worker's log (see Troubleshooting) and restart the worker service; a workspace disk that no longer answers is one possible cause. **Offline** means the connection itself is gone. An older worker shows no readings and stays Online: upgrade it to see its health.

## Manage the machine from the console
The worker's page has a Manage tab with six actions: restart the worker, restart Ollama, download a model, remove a model, read a log, and update the worker. They need a root helper that you install once on that computer.

**Install it.** The worker must be installed for the whole system (not `--user`), run Linux with systemd, and already be adopted. The Manage tab shows the exact command with both values filled in. In the unpacked worker release, run:

```sh
sudo ./install-manage.sh --worker-id <worker id> --host-key <host key fingerprint>
```

Then choose Refresh capabilities. The script compares the fingerprint with the host key on that computer and installs nothing if they differ. It needs `sudo`, `curl` and OpenSSL 3. A worker installed before this version needs a normal upgrade by hand first.

**Remove it.** `sudo ./install-manage.sh --remove`, or `sudo ./install.sh --uninstall`, which also removes the worker. Without the helper the worker still takes jobs.

**What the host can do on the worker with the helper**
- Restart the ePaperclip Worker service and the Ollama service.
- Read the last 200 lines of those two services' logs.
- Download catalogue models that fit the machine, and remove installed ones.
- Install a newer worker version that the ePaperclip project signed, from the release that matches the host's own version.

**What it can't do through management**
- Run a command, open a shell, or read or change a file you name.
- Restart or read the log of any other service, or reboot the computer.
- Install anything the project didn't sign, an older version, or a file from another address.
- Install or change Ollama, Tailscale, the helper itself or its sudo rule.
- Change which organizations may use the worker.

This list is about management. Agents the host sends to the worker still run ordinary commands there as the worker's user, as before.

**Good to know**
- Drain first: restarts, updates and removing a model wait until nothing runs. Nothing is cancelled for you.
- An update replaces only the worker's program. If the new version doesn't stay up for 12 seconds, the old one comes back. A release that changes the systemd service itself needs a run of `install.sh` by hand, and a newer helper needs `install-manage.sh` again.
- The two computers' clocks must agree: requests expire after 2 minutes and may be at most 30 seconds ahead.
- A lost connection is recorded as "result unknown". Look at the worker before you try again.
- Log redaction recognizes common kinds of keys and tokens, not every possible secret.

## Security
Per-worker Ed25519 identity (`identity.json`, 0600); host key pinned at pairing; revocation is durable and a revoked key can never reconnect; the worker never holds Papercliped, user OAuth or Proxmox credentials; the shell is not sandboxed (it is the service user on your own machine), workspaces separate files, not privileges. Run untrusted agents on a separate worker or user.

## Troubleshooting
`epaperclip-worker diagnose`; `journalctl --user -u epaperclip-worker`; `deploy/worker/orion-probe.sh` for the reference node; offline workers show in the console and new runs get a clear `offline` error.

## Orion runbook (reference node kpnai, 100.93.29.26)
Followed on 2026-11-08 as user `miah` (no root, no Node, no /workspaces): install with the `--user --fetch-node` command above, then `epaperclip-worker adopt <code>`. Not changed: Ollama, Tailscale, the machine's boot configuration.
