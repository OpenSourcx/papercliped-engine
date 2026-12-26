# Worker Fabric console UI

Where: Sidebar, Datacenter, **Workers** (`/<device>/datacenter/workers`, detail at `.../workers/:id`). Adopting and assigning are
addressable modals: `?modal=adopt-worker` and `?modal=use-worker`. The area is a feature module (`apps/console/src/features/workers.tsx`),
so it is live-only like Cluster and Disks. Code: `src/pages/workers/`, data layer `src/data/engine/fabric.ts` (contract:
[WORKER-FABRIC.md](WORKER-FABRIC.md) section 4).

## Views

| View | What it shows or does |
| --- | --- |
| Workers list | One card per worker: name, status word with icon (Online, Stale, Offline, Draining, Disabled, Low memory, Revoked), hardware summary, OS and architecture, connection provider and address, GPU, installed models with each coding check result, active shell and inference leases, last seen, CPU load and memory meters when the worker reports them (otherwise "Not reported"). Pending join requests sit on top with the worker's hardware, a check string and Approve/Deny. Revoked workers are listed apart. Environments on workers are listed below. |
| Empty state | Explains adoption in three steps and that no passwords are copied to the machine. |
| Worker detail | Tabs Overview (capabilities, connection: provider, address, connected since, last seen, version, key fingerprint, organization scope, slots; rename), Health (CPU, memory, workspace disk, temperatures, GPU, the Ollama and Tailscale services, Ollama and its loaded models, with the reading's age), Manage (below), Leases, Activity (audit). Actions: Drain / Stop draining, Disable / Enable, Refresh capabilities, Re-pair (offline workers), Revoke (always asks first), Remove record (revoked only). |
| Manage | Restart worker, Restart Ollama and Update worker; download a catalogue model that fits; remove an installed model; read the worker's or Ollama's log; the newest management requests with who asked and the result. Restart, update and remove ask first and name the worker and the effect. |
| Revoke | Confirmation dialog: revoking is permanent for that identity, the connection closes, leases are destroyed, the key goes on a deny list, the computer itself is not touched. |
| Add a worker | Provider choice (Tailscale recommended with its detection state, Local network, Custom; Headscale and a Connect relay are shown as "Not available yet" and cannot be chosen), optional name, organization scope. Then a single-use code and install command with a live countdown. When the worker connects the dialog shows its reported hardware. Expired, used-without-arrival and failed-to-create states each have their own message. |
| Run agents on a worker | Creates the remote-worker environment for an organization: any matching worker or a pinned one, requirements (GPU, architecture, a local model that passed the coding check, tools, memory) and the agents that use it. Says plainly that model choice is a separate setting on the agent. |

## Honest states

Demo: "Workers need a connected device", nothing is fetched. Host without the routes (404): "doesn't offer the Worker Fabric". Fabric
off (`enabled: false` or 503 `fabric_unavailable`): "turned off". 403: administrators only. Network failure: "Can't reach this
device" with Try again. A worker that has not reported capabilities shows "Hardware not reported yet", never made-up numbers.

Health: a value the worker could not read says "Unavailable", with no meter and no zero. "No GPU in this computer", "Not answering"
(Ollama) and "No models loaded" are answers, not missing values. **Stale** is a connected worker whose last reading is older than 45 s, as
judged by the host; the tab keeps the last values, marked as old. A worker that never sent a reading (an older version) stays Online,
and the tab says it needs an update to report health. An offline worker shows no readings.

Manage: while the worker isn't drained and idle, the actions that interrupt work are disabled and the reason is in the text. Offline,
revoked, `--user` and Mac workers each have their own message and no action buttons. Without the helper the tab says management isn't
available and shows the install command with the worker id and host key fingerprint. An older worker is told to install a newer
version first, and an older device says it needs an update. "Update worker" is off when the device doesn't run a released version. A
lost answer is shown as an unknown result, never as done.

## Security notes for the UI

No reusable password or OAuth secret is asked for, stored or shown anywhere. The pairing code is held in component state only (never
local storage, never the URL), is shown once, and is gone when the dialog closes. The browser sends `X-EPC-Request: 1` on every change.

## Checks

`corepack pnpm --filter ./apps/console typecheck | test | build | check:design`; component tests in `apps/console/test/workers.test.tsx`;
browser pass `apps/console/scripts/worker-fabric-audit.mjs` (stubbed API, both palettes, 390 and 1280 px).
