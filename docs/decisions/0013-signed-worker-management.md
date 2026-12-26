# 0013. Six signed management actions on a worker, three of them as root

- **Date:** 2026-12-25
- **Status:** proposed
- **Approving maintainer:** _none yet_
- **Supersedes / Superseded by:** _none_

## Context

An administrator can adopt, drain and revoke a worker from the console, but restarting Ollama, reading a log or updating the worker
means signing in to that computer. Issue #97 asks for these from the console.

What is true in the repository today:

- The worker daemon runs as an unprivileged user, and **agent commands run as that same user**. Anything the daemon may do, an agent
  on that worker may do too, including changing `config.json`.
- `ollama.service` and the installed program in `/opt/epaperclip-worker` belong to root, and the system journal isn't readable by the
  worker's user. So three of the six actions, restart Ollama, read logs and update, can't work without root.
- An earlier attempt (commit `478f4b46`) checked a signature only for updates, so any agent on the worker could have restarted Ollama.

The maintainer approved the privilege for these six actions in issue #97 on 2026-12-25. This record stays `proposed` until a
maintainer accepts it here, because agents may propose and not approve.

## Alternatives considered

- **Do nothing.** No new privilege, and every restart or update needs a sign-in on the machine.
- **Run the daemon as root.** Simple, and gives every agent on the worker root. Rejected.
- **A sudo rule for each command** (`systemctl restart ollama`). Agents share the user, so each could use it at any time. Rejected.
- **Add the worker's user to the `systemd-journal` group.** Every agent could then read all system logs. Rejected.
- **SSH from the host.** A standing credential with a shell behind it. Rejected.
- **A root daemon with a socket.** It needs the same signature check and adds a process that is always running. Rejected.
- **A list of used request ids** instead of a time that only goes up. More state, and it needs expiry to be right. Rejected.

## Decision

1. The host can ask a worker for exactly six actions: `restart-worker`, `restart-ollama`, `model-pull`, `model-remove`, `logs` and
   `update`. Another action needs a new decision.
2. The host signs every request with its fabric key, for one worker. It is valid for 2 minutes and works once. The daemon checks it.
3. Root is used only for `restart-ollama`, `logs` and `update`, by one root-owned script that takes no arguments and **checks the
   signature, worker, age and single use itself**. Permission to start the script must never be enough to make it do anything.
4. An administrator installs the helper on the worker, as root, with the host's fingerprint. The worker installer and the host never
   install it, and the host can't replace it.
5. Only signed-in Proxmox administrators can send a request. API tokens, organization control tokens and Pin can't.
6. Actions that interrupt work are refused until the worker is drained and idle.
7. A worker whose program its own user can change (`--user`) can't be managed.

## Consequences

- Restarts, logs, models and updates no longer need a sign-in on the machine.
- Workers installed with `--user`, including the reference node Orion, need a system-wide install first. Macs can't be managed.
- A console update replaces the program only. A changed systemd unit or a new helper needs the administrator on the machine.
- The signed text is now a contract between host, daemon and helper. A change to it needs a new format label.
- Anything added to the helper must not read a file, or run a program, that the worker's user can change.

## Security implications

This **widens** authority: a new trust boundary from the host service to root on a worker, for three fixed actions. It exists only
where an administrator installs the helper. [Security](../SECURITY.md#managing-a-workers-machine) lists what a compromised host
service could do with it. Agents gain nothing, because they don't hold the host's key.

## Acceptance IDs

None. No row covers managing a worker's machine.

## Migration and recovery

Nothing changes for a worker until its administrator installs the helper. Older workers and older hosts keep working together; the
host refuses management requests to a worker that doesn't report the capability.

To back out on one worker, run `sudo ./install-manage.sh --remove`. To back out altogether, revert the change and remove the helper
from each worker that has it. A failed update puts the previous version back by itself; `install.sh --rollback` does it by hand.
