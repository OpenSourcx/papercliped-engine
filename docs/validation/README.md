# ePaperclip validation

Use this page to see what has actually been run, what did not work, and where outside help is useful. Functional checks here are not a security certification.

## Maintainer host check: 2026-11-30

A read-only preflight identified Proxmox VE 9.2.27. ePaperclip was not installed. The host serves unrelated workloads, and no designated disposable test target was identified. No ePaperclip runtime checks were run as part of this preflight, and no changes were made to the host. In particular, this is **not** an install or compatibility result for Proxmox 9.2.27.

## Isolated nested Proxmox: 2026-11-30

A fresh, single-node x86_64 guest booted Proxmox VE 9.2.2 using the official 9.2-1 installer image after its SHA-256 matched the vendor publication. The test used isolated networking and synthetic data. The native Proxmox API answered after boot. A clean signed APT install of ePaperclip **v1.0.2** completed after verification of the published archive key fingerprint and release checksum. The host service and pinned Paperclip engine **2026.1023.0** reported healthy. These are nested results, not a clean bare-metal result.

## Historical host observations

APT and dpkg records from an x86_64 Proxmox host show ePaperclip v1.0.0 installed on November 14, 2026. On November 15, package upgrades went through v1.0.1, v1.0.2, and v1.0.3-rc1; the final v1.0.3 package was installed on November 16 and removed and purged on November 22. These records verify package-level install, upgrade, and uninstall events. They do not establish a fresh host, independent signature verification, working runtime after each update, or successful rollback or reinstall.

On an earlier Proxmox installation running ePaperclip **v1.0.2**, the Paperclip engine served chat and adapter requests. The dashboard's host-summary request failed. A successful Flow Compare agent run was not verified. These are historical observations, not current results and not a full fresh-install, upgrade, or rollback test.

For automated coverage see [CI](../../.github/workflows/ci.yml) and the [historical real-engine harness](../E2E.md), which drives the real console and engine against a **fake Proxmox**. Release notes and the [stable-v1 ledger](../STABLE-V1-LEDGER.md) give their own dated evidence. Do not combine these into a claim that a physical host passed.

## Automated baseline: 2026-11-30

Separate from Proxmox host results. Linux x86_64 development sandbox, Node 24.22.3, pnpm 10.28.0, source commit `131b13a47f3620e738878dc8db7fcea7194cecfe`.

| Check | Observed result |
| --- | --- |
| Locked dependency install, workspace typecheck and build | Pass. |
| Release and repository scripts | 28 passed on Linux. A Windows attempt did not pass (19 passed, 9 failed); its errors included Windows file paths and unavailable POSIX tools. |
| Workspace tests | 2,224 passed (including all 663 console tests), 15 failed, and 22 were skipped. The failures were in the host-service suite and included Unix-socket permission errors, timeouts, and a DNS-related assertion in this environment. The full suite did not pass; compare with GitHub CI. These are not host results. |
| Remote worker provider | Typecheck and build passed; 5 tests passed. |
| Proxmox sandbox provider | Typecheck and build passed; 112 tests passed, 5 skipped. One SSH integration suite could not initialize because the Linux sandbox denied network-interface enumeration. |
| Worker installer simulation | 76 passed, 1 failed (packaged daemon capability reporting); requires a rerun outside this test environment. |
| Proxmox API schema comparison | Blocked in this run: schema download returned HTTP 403. |

GitHub Actions [run 176](https://github.com/OpenSourcx/papercliped-engine/actions/runs/46433943931) passed workspace tests, typecheck, build, Proxmox API schema comparison, repository scripts, and the host installer simulation. Its overall result was **failure**: two Proxmox sandbox provider tests for configuring mocked SSH forwarding failed with `kill: Operation not permitted`. The worker installer simulation was skipped in CI after that failure. The fixture was reading the runner’s own SSH daemon PID file. The PR now redirects that lookup to its disposable fixture directory; the real SSH daemon and product code are unchanged. [Follow-up run 184](https://github.com/OpenSourcx/papercliped-engine/actions/runs/46436943565) passed both CI jobs at `b037f30`, including the provider tests, worker installer simulation, and the host installer simulation. This is automated evidence, not a replacement for the nested-host results.

## Real-host test matrix

Run installer lifecycle and write-path checks only on a disposable test node, or a disposable nested Proxmox installation clearly marked as nested. Use synthetic data, test accounts, and disposable guests; never experiment on someone else's live guests or cluster. Keep a tested recovery path and access to the stock Proxmox console.

| Area | Check | Current real-host status |
| --- | --- | --- |
| Installation | Verify signed APT, clean install and native Proxmox availability. | **Pass (nested):** clean v1.0.2 install, ePaperclip service, Paperclip status and stock Proxmox API. npm and shell installer entry points not run. |
| Release lifecycle | Upgrade, verify health and test data, roll back, and verify data again. Check removal and reinstall separately. | **Pass (nested, same engine):** signed APT v1.0.2 → v1.0.3, then `epaperclip rollback` restored the v1.0.2 runtime. Core checks and native Proxmox API passed again. Synthetic organizations created before and after upgrade both remained visible after rollback. `dpkg` still reported v1.0.3, so runtime and package-manager versions can differ. Both releases pin Paperclip 2026.1023.0; database-schema rollback and secrets recovery were not tested. APT remove stopped the app and engine and retained synthetic engine data; reinstalling signed v1.0.3 restored a healthy app and engine, both synthetic organizations were still visible, and the core smoke checks passed again. The test session survived a host-service restart. |
| Console and access | Sign in with representative roles; check node summary, inventory, storage and backups. Verify permitted and denied actions match the roles configured for the test. | **Partial pass (nested, API):** verified TLS, console HTML, health and realm discovery, PAM login and session identity, host summary, machine options/storage discovery, node statistics, task and backup-job lists, logout and old-session revocation. The earlier host-summary failure did not reproduce in this VM. Browser rendering, role coverage and actual backup/restore not run. |
| Nodes and guests | On disposable guests only, check supported VM/LXC operations and test backup/restore. Record storage type and topology. | **Mixed (nested):** blank VM creation, configuration and status passed. On this guest, which does not expose AES, the default `x86-64-v2-AES` model prevented the test VM from starting. Changing only the fixture to `host` in stock Proxmox made Start and Stop pass. This workaround does not make the default pass. Backup to test storage, archive listing, and restore to a new VM passed for a blank disposable fixture. Test artifacts were removed. An unprivileged Debian 13.6 LXC next passed template discovery, create and boot, local command, graceful shutdown, restart, hard stop, and typed-confirmation destroy with inventory disappearance. Native Proxmox warned that systemd 257 may need nesting; nesting was not enabled and the tested actions worked. The console status lagged by one three-second poll on one repeat. This was not an ePaperclip agent run. |
| Organizations and agent containers | Set up a test organization and unprivileged container template, run a harmless test task, check stop/restart behavior and cleanup. | **Partial (nested):** ordinary API creation and retention of synthetic organizations passed. Agent container setup, agent task execution and reliability were not tested. |
| Pin and automations | Check overview, preview and approval; use a harmless rule against a test guest. | **Partial pass (nested):** Pin settings read, automation list and notification-only preview passed on v1.0.3. No automation or token was saved. AI provider execution and unattended automations not run. |
| Workers and optional integrations | Check pairing, task delivery, reconnect, and supported integrations only when the required environments and test accounts exist. | Not run in current check |

## What needs follow-up

- VM creation should offer a CPU model that the host can run, or pick a compatible default. Add a regression check for hosts with and without AES. Treat the observed default-start failure as open.
- Agent workflows are experimental. A responsive engine or a successful synthetic organization check does not establish that agents can run reliably or unattended.

## Repository security follow-up

Public feedback prompted a review of the CI and release workflows. Third-party actions are pinned to full upstream commit SHAs, checkout no longer leaves credentials in Git configuration, and build/test jobs no longer receive release-write or npm OIDC permission. GitHub publication and npm publication use separate jobs. Action updates can be proposed by Dependabot. These changes do not validate the reported scanner score or vulnerability count.

GitHub reported that `main` was not protected when checked on November 30, 2026. Repository settings were not changed by this PR. Recommended next step: add a ruleset for `main` requiring a PR and the stable CI checks, blocking force pushes and deletion, with an agreed recovery path. Review exact scanner findings privately via the [security policy](../SECURITY.md), with the affected commit, scanner and details; don't file an unverified aggregate count as vulnerabilities.

## Record a result

For each run, record date, release/version or commit, package channel, Proxmox version, bare metal vs. nested, single node vs. cluster, storage type, check, expected and actual behavior, and status (**pass**, **fail**, **blocked**, **not run**). Mark test limitations explicitly and link the relevant public issue for a non-sensitive failure when one exists. If a fix lands, retain the original outcome and record a new run against the fixed version.

Share small, redacted evidence snippets only. Remove IPs, host/guest names, account details, tenant data, tokens, keys, and unrelated workloads. For suspected security issues, use the [security policy](../SECURITY.md) instead of public logs or tickets.
