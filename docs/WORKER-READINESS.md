# Portable worker readiness and resource admission

Worker Fabric is the execution layer for Paperclip's existing agents, runs and threads. A device is a worker node; a thread's subsequent runs retain their workspace through the existing reusable lease contract. This change does not create another orchestrator, task queue, agent identity or conversation store.

## Installation and adoption

The Linux service installer supports amd64 and arm64, Node.js 22+, and systemd. Per-user installation uses the user's systemd manager; boot persistence requires lingering. Other architectures, non-systemd systems and distributions incompatible with the Node/Python binaries require their own packaging and validation. “Any Linux device” is the portability goal, not a claim that every distribution has been tested. GPU support and local inference are optional: a CPU-only node can run repository tools, builds and tests while its agent calls an authorized cloud model.

Use the existing signed worker release and `deploy/worker/install.sh`. Its `--check`, verified `--tarball`, `--user`, upgrade, rollback and uninstall paths remain intact. The node keeps its identity, configuration and workspaces on upgrades. Pair it with the existing console's Workers → Add worker flow and scope it to the intended organizations. Tailscale is optional; the worker makes an outbound authenticated connection using a configured transport.

Tools must be installed for the worker's execution account. A binary in `/home/miah/.local/bin` does not qualify the system account `epaperclip-worker`. The installed command wrapper changes to the service account when invoked through sudo. For a per-user install, leave out `sudo` in all the commands below:

```sh
sudo epaperclip-worker install-aider
sudo epaperclip-worker caps
```

`install-aider` installs pinned `aider-chat==0.86.2` into that account's private Python venv and links it into `~/.local/share/epaperclip/bin`. That folder comes first on the PATH the worker uses for tool detection, the coding check and jobs, so a global `aider` never replaces the pinned one. The worker's own Node.js still comes before any `node` in `~/.local/bin`. Python 3 and venv support must already be installed. It does not download or load models, change Ollama's listener, install swap or grant administrative access to the coding worker. The execution shell retains the service account's ordinary development permissions.

## What is ready

Tool discovery, model inventory and coding qualification are separate. `caps` reports the actual execution username/uid and tool versions. Installed models are not presented as passing coding checks.

For a local coding lane, drain the worker in the console, let current commands and inference finish, and free enough physical RAM for a cold-load test. Stop unused models through the configured Ollama endpoint if necessary. Keep the worker daemon running so the test uses its inference gate. Then:

```sh
sudo epaperclip-worker qualify --model qwen2.5-coder:3b
```

The command runs one Aider whole-file edit against the slug fixture that failed on Orion. It checks repeated separators, trimming, lowercase, digits and empty results. The tests are supplied to the model read-only and must be unchanged afterwards. The worker then runs the generated function in a separate Python process that gets only the inputs, and compares the returned values and errors with the expected ones itself. Besides the visible cases it uses new random ones for every check, which the model never sees, so code that prints or hard-codes the visible answers fails. The Aider process must also exit successfully. Interrupting the command, or closing its terminal (also under `nohup`), stops the check and stores no result. The bounded attempt has a timeout and no automatic test-reflection loop. Failed tests produce a failed qualification and a nonzero exit code.

**The check is not a sandbox.** It runs model-written code as the worker account, with everything that account can read and change, as ordinary jobs do. That includes the stored result, so a pass is evidence, not proof: code that deliberately edits that file could still fake one. Closing that needs isolation this version does not have. When a command of the check ends or times out, the processes it started are stopped too. For models you don't trust, use a separate worker or user.

Evidence is stored in the worker state directory as `qualifications.json` and `qualification-last.log`. Afterwards, refresh capabilities in the console and then select **Stop draining**: until you do, the worker takes no jobs. Eligibility is tied to the exact model digest, Aider version, execution account and bounded context; changing those invalidates the reported check, and `epaperclip-worker status` then says that the model needs a new check. Passing this small fixture does not establish repository-scale coding competence. Every real coding task still needs its own tests and a bounded retry/escalation policy.

Only the models below can be checked by this version. An environment that names any other `localModel` gets no work until someone changes it, and the refusal says what to change: choose a supported model or clear the local model. The console offers only models that have passed on an adopted worker.

Known coding profiles are 1.5B (2048 MiB / 2048 context), 3B (3072 MiB / 4096 context), and 7B (7168 MiB / 4096 context). These are admission estimates, not kernel-enforced memory limits. The 8 GB Orion cannot admit the 7B profile with system headroom. Keep its existing swap as overflow protection; it never increases the scheduler's RAM capacity.

## Upgrading

Environments that already name a local model get no work until that model passes the check on a matching worker. Run `install-aider` and `qualify` there, refresh its capabilities, or clear the environment's local model to use cloud models. An environment that names a model outside the list above stays refused until it is changed. Workers, saved leases and slot settings carry over. A worker still running the previous version keeps taking jobs that need no local model; its free-memory reading can be too high inside a memory-limited container until it is upgraded.

### Rolling back the host

The previous host version does not know about unconfirmed stops or protect a path whose files are still to be removed. It would free those slots early, and could delete the files of a new job on the same path. Before rolling back the host, drain every worker and wait until each one shows 0 active leases in the console (a lease that is still stopping counts) and no removal is owed: every worker's `cleanup` list under `settings.fabric.workers` in the host's `state.json` must be empty. If a worker can't reconnect to finish, keep it drained or revoke it. Rolling back only the worker daemon does not need this.

## Scheduling and scaling

An execution environment can specify `requirements.memoryMb`, tools, architecture, GPU, and an optional `localModel`. Omit `localModel` for cloud-model execution. Merely running commands on Orion does not require local inference. Configure the cloud provider and its credentials on the agent using the existing engine facilities; no provider credits are purchased or spent by setup or qualification.

| Budget | Behavior |
| --- | --- |
| Shell slots | Newly adopted nodes with at most 8192 MiB default to one lease. Larger nodes use a bounded CPU/RAM-derived default. Existing operator slot settings are preserved; set Orion's existing worker to one slot in the console. |
| Per-job RAM | At least 512 MiB, or the greater explicit budget, legacy `minFreeMemMb`, or known local-model floor. Increase it for builds. |
| System headroom | At least 1024 MiB or 20% of physical memory, whichever is larger. |
| Live telemetry | Linux `MemAvailable`, limited by the tightest cgroup memory allowance, parent groups included. On macOS: free, speculative and inactive pages. Missing or stale readings refuse new placement. Swap usage is reported separately. |
| Warm model | A matching `/api/ps` digest and context credits RAM already occupied by that model. Dedicated VRAM is excluded from RAM credit; unified RAM is counted once. |
| Inference slots | One by default, shared by native Ollama, Aider and local OpenAI-compatible requests. At most 32 waiting inference requests; a full queue returns 429. |

The host selects and reserves capacity synchronously before awaiting workspace creation. Active reservations survive host restart. Failed workspace creation/resume releases its new reservation. Release, stop and destroy retain capacity until the worker reports that nothing is left running for the lease; the host asks again on its regular check and after a reconnect. Until then a stop or destroy is answered with `still_stopping` and the engine gets no receipt, also while the worker is offline. Destroying a lease on a revoked worker completes, because that worker can never reconnect. If only the file removal fails, the lease is destroyed and the removal is retried; the workspace path is not given to another lease before it is done. A stop that was confirmed once stays confirmed, also when the worker goes offline later. A reusable thread workspace cannot be superseded while it still has a running command. Streamed output does not refresh memory telemetry. Taking a kept lease back uses the environment's current requirements and rechecks capacity, organization scope and qualification. A lease that is still active already holds its capacity, so only its local model is checked again.

These estimates intentionally err toward refusing another job; they are not cgroup isolation and cannot prevent an unrelated process or an underestimated build from exhausting RAM. Add nodes to gain execution capacity. Shared use by three people is scheduled through the existing engine; do not promise three simultaneous local generations on Orion. The host remains the existing single authoritative state store—this change does not enable multiple independent hubs writing the same state file.

## Inference endpoints

Commands receive `OLLAMA_HOST` and Aider's `OLLAMA_API_BASE` pointing at the same loopback gate. Job-provided environment values cannot override those injected addresses, so a job that sets its own `OLLAMA_HOST` reaches the worker's configured Ollama instead. A job's own `PATH` is kept, but the pinned tools folder stays in front of it. `EPAPERCLIP_OPENAI_BASE_URL` exposes the gate's `/v1` address for an explicitly configured local OpenAI-compatible client. Cloud `OPENAI_BASE_URL` values are preserved. A general-purpose development shell can still deliberately contact another address; this is routing protection against accidental bypass, not a network sandbox.

The gate supports native generation/chat/embeddings and OpenAI-compatible chat/completions/embeddings/responses/messages/systemone and audio routes through one queue. Audio uploads are forwarded unchanged. A request body may be at most 8 MiB. Native chat/generation context is clamped to the configured cap and known coding profile. A configured `maxContext` always wins over the default below, with one exception: `qwen2.5-coder` models keep their own limit (2048 or 4096 tokens, see the profiles above) even when a larger one is configured, because their memory reservations are sized for it. A larger context would use more memory than was reserved. With no `maxContext` configured the cap follows Ollama's own rule: 4096 with less than 24 GB of GPU memory, and no cap above that, where Ollama picks its larger default. Ollama's OpenAI compatibility does not provide a per-request context-window control: configure and verify a bounded Ollama model alias before using that route for a memory-sensitive workload. Do not infer context enforcement from `max_tokens`. The Aider qualification uses the native Ollama route.

References: [Ollama running models](https://docs.ollama.com/api/ps), [OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility).

## Verification boundary

Automated tests exercise protocol pairing/replay protection, two simulated nodes, real shell execution, reusable workspaces, capacity races, memory accounting, stale telemetry, cancellation, offline release/reconnect, gate queueing and qualification with real Python runs and a simulated model edit. Installer simulations cover install, upgrade, rollback, user mode, signatures and preserved identity/settings. They do not prove GPU performance, a physical reboot, two actual devices or a real engine model run.

The supplied Orion evidence remains: 3B generated about 24–25 tokens/s warm but failed the slug coding task; 7B also failed and had an OOM incident. A short 7B run with swap left only 374 MiB available. Neither model is grandfathered into a passing qualification by this PR. The separate Aider adapter proposed in #26 was closed without merging; its 8 GB → 7B defaults must not be carried forward. Existing engine adapters continue to use the remote-worker provider.

### Still to do on real devices

Run these under the actual worker account after deployment. Record the provider, model, context, test results, memory, swap, timing and run links, and keep failed coding checks visible.

1. Adopt or refresh Orion with one shell slot and one inference slot. Keep its Ollama listener and swap settings. Check its reported tools and account.
2. Run a real engine coding task with an unchanged test suite, and queue a second task while the first holds its lease.
3. Cancel and resume, then interrupt the network and reconnect.
4. Reboot, and check that the service and swap come back.
5. Repeat adoption and a cloud-backed coding task on a second physical Linux worker, and on a Mac.
