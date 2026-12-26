# Security

ePaperclip replaces the Proxmox web interface on port 443 and acts on Proxmox as the person who signed in. A flaw here is
a flaw on someone's hypervisor, so this page says what the product defends, how, where in the code, what was found when it
was audited before v1 and what is left. Every fixed finding has a test that tries the attack (listed with it); run them all
with `pnpm test` and `bash deploy/test/run.sh`.

## Reporting a vulnerability

Please report privately, not in a public issue. **Never include exploit detail, escape procedures or
secrets in a public issue, a pull request or any repository document.**

> **Verified 2026-11-30: there is currently no working private channel.** GitHub private vulnerability
> reporting is **disabled** for this repository
> (`GET /repos/OpenSourcx/papercliped-engine/private-vulnerability-reporting` → `{"enabled": false}`), which
> confirms the open item under ["Needs the owner"](#needs-the-owner) below. Only an owner or administrator
> can enable it, under **Settings → Advanced Security → Private vulnerability reporting**. Recorded as
> maintainer decision **[M2](RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required)**; **no setting
> was changed**. Until it is enabled, step 1 below cannot be followed — hold the report and ask a maintainer
> to open a channel rather than filing details publicly.

1. Use GitHub's private vulnerability reporting on the repository (Security tab, "Report a vulnerability"). The owner needs
   the feature switched on for the repository (Settings, Code security); until it is, there is no private channel listed
   here and that is an open item (see "Needs the owner").
2. Include the version (`/opt/epaperclip/VERSION`), what you did, what you expected and what happened. A request that
   shows it (curl is fine) beats a description.
3. Please give us 90 days before publishing, and don't test against hosts that aren't yours.

What counts: anything that lets someone act on a host as a person they are not, see or change what Proxmox would not let
them, run code on the host, read the vault, get past the page's content security policy, or make the update path install
something that wasn't published. What doesn't: needing a Proxmox administrator (they are root-equivalent already), needing
a shell on the host, or findings in Proxmox, the engine or Node.js themselves (report those upstream).

## Threat model

**What is protected**

| Asset | Where it lives |
| --- | --- |
| Proxmox tickets and CSRF tokens of signed-in people | Host service memory only. The browser holds an opaque session id. |
| Managed engine passwords, connector API keys, Proxmox API-token secrets (ePaperclip API tokens, automations, the agent-container sandbox), the SSH key | `/var/lib/epaperclip/state.json`, sealed with AES-256-GCM by `vault.key` (0600, same directory, mode 0700). |
| The engine's data and its secrets | `/var/lib/epaperclip-engine`, `/etc/epaperclip/engine.env` (0600, root). Loopback only. |
| The host itself | Whatever the three services and the update helper can reach. |

**Who is who**

| Actor | Trust |
| --- | --- |
| A visitor with no account | Nothing. Can reach the sign-in routes, `GET /api/health`, `GET /api/realms`, static files. |
| A signed-in Proxmox user | Exactly what Proxmox lets that user do. ePaperclip adds no authority; it must never add any. |
| A Proxmox administrator (Sys.Modify on `/`) | Root-equivalent on the hypervisor already (node shell, ACLs, storage). Also the engine's instance admin, and may change connectors, agent containers, updates. |
| An ePaperclip API token | The person it belongs to, minus what the token's flags take away (read-only, privilege-separated). |
| The browser and any page in it | Untrusted input. Another site in the same browser must not be able to act as the person. |
| Model providers, the release feed, the catalog, certificate authorities, Proxmox's own answers | Untrusted data. Never run, never trusted as markup, never trusted as a link target. |
| The engine (Paperclip) | Trusted for its own data, not for deciding what a Proxmox user may do on the host. It listens on loopback and runs as its own user. |
| The host service process | Unprivileged (`epaperclip`), sandboxed by systemd. Its compromise is serious (it holds users' tickets and the vault) but must not become root: the update path is the only bridge and treats the service as hostile. |

**Trust boundaries that matter**

1. Browser to host service (HTTPS 443): sessions, CSRF, Origin, CSP, rate limits.
2. Host service to Proxmox (loopback, TLS verified against the cluster CA): always as the person or as a Proxmox API token.
3. Host service to engine (loopback): the person's managed account; the service account only for jobs ePaperclip itself authorises.
4. Host service (unprivileged) to the update helper (root): one request file in a folder the service owns.
5. Host service to the outside: model providers, the release feed, vendor checksum files, the signed catalog.
6. Release to host: tarball, `.deb`, npm package, Node.js, the engine's npm packages.
7. Host service to a worker's root, only where an administrator installed the management helper on that worker: one signed request
   on standard input. See [Managing a worker's machine](#managing-a-workers-machine).

## Agent containers and the engine's MCP servers

The engine listens on host loopback in authenticated mode, so an agent container cannot reach it. Paperclip hands each agent two MCP server addresses on that loopback port. The provider gives a container that port through an SSH reverse forward it opens itself (the container's sshd allows `AllowTcpForwarding remote` and `PermitListen 127.0.0.1:3100`, nothing else), ending at a relay on host loopback that forwards exactly `GET`/`POST /mcp/runtime-tools` and `POST /api/mcp/project-tools`. The agent's own run-scoped bearer token goes through unchanged and the engine still authenticates it; the relay adds no credential, drops cookies and unlisted headers, and rejects every other path or method (`plugins/proxmox-sandbox/src/mcp-relay.ts`, tests in `test/mcp-relay.test.ts`). What it does not do: it is not a general proxy, and other engine routes are as unreachable from a container as before.

## Managing a worker's machine

Status: `proposed` in [ADR 0013](decisions/0013-signed-worker-management.md). It is off until an administrator runs
`install-manage.sh` as root on a worker, and tests with stand-ins for sudo and systemd are the only evidence so far.

**The boundary.** A worker's agents run as the same user as its daemon, so nothing that user can do or write is trusted by root.
That user may start one root-owned script through sudo, with no arguments. The script acts only on a request signed by the host key
that an administrator pinned as root, naming this worker, at most 2 minutes old and newer than every request before it. It runs
fixed commands for three actions: restart Ollama, print the last 200 lines of one of two logs, install a worker release. For the
release it downloads the files itself from this project's GitHub releases and checks them against its own copy of the release key,
one update at a time, so that nothing can swap the files after the check.

Log text is the worker's to choose. The host cuts it to 256 KiB before it looks for secrets, so a hostile worker can't keep the host
busy.

A log read through the root helper passes through the worker's own service before the host redacts it. Agents on that worker run as
the same user as that service, so one of them could read it.

**What a compromised host service could now do** on a worker with the helper:

- restart Ollama and the worker, ignoring the drain rule, which the host enforces (the daemon still refuses while it runs a command or a generation);
- read those two services' last log lines without redaction, because redaction happens on the host;
- fill the disk with models or delete them;
- move the worker to any newer worker version that this project signed, but not to an older one or to other software.

It could not get a root shell, run its own program as root, or read other files through the helper. It could already run any command
there as the worker's user, by handing it a job.

**To take it back:** `sudo ./install-manage.sh --remove` on the worker. Revoking the worker in the console stops requests over the
channel but leaves the helper installed.

## What is enforced, and where

> **Notice, updated 2026-12-01. `M9` is decided; one part of it remains open.**
>
> **Decided — [ADR 0012](decisions/0012-mode-choice-is-the-hard-gate.md), accepted.** Whether Pin may execute
> an infrastructure change is gated on **an explicit choice by an authorized human** between Assistant Mode
> and Agent Mode. Assistant Mode may advise or propose but not execute; Agent Mode may execute only within
> authority already granted, enforced **independently of the console**. Pin, model output, an automation or
> another agent may not opt itself in, change the mode, acquire privileges, or fall back silently to a more
> privileged mode, and a missing or unreadable selection denies execution. The choice is a gate, not a
> grant: it is not root and does not remove action-specific protections.
>
> **Pin policy, not a verified enforcement claim.** [ADR 0012](decisions/0012-mode-choice-is-the-hard-gate.md)
> governs execution. Assistant Mode only advises or proposes infrastructure changes. In Agent Mode the
> default is Ask, with Allow once, Always allow within scope, or Never. Human-enabled bypass skips only
> routine prompts and cannot override denies, mandatory approvals, or underlying access controls.
> **Still open (M16):** the maintainer decision on the exact inventory of high-impact actions requiring separate approval.
> Runtime evidence is still required under [A09](validation/ACCEPTANCE-PROCEDURES.md#a09-pin-gate-g4)
> and [A07](validation/ACCEPTANCE-PROCEDURES.md#a07-policy-enforcement-and-revocation-gate-g3).
>
> This table also has **no row** for agent-container network policy, although an isolated bridge and a boot
> firewall are configured on the documented clean-install path: **M12**.

| Rule | Where | Test |
| --- | --- | --- |
| Sessions: 256-bit random id, `HttpOnly; SameSite=Strict; Secure`, `__Host-` prefix over HTTPS, 2 h idle / 12 h absolute, never reused across sign-ins, ended when the person's access is removed or their password changes; kept sealed in the vault so a restart or upgrade does not sign anyone out (expiry and every way of ending a session still apply and are written at once; API-token principals are never stored) | `sessions.ts`, `app.ts` | `security.test.ts`, `iac.test.ts`, `sessions-persist.test.ts` |
| Every POST, PUT, PATCH and DELETE under `/api` needs `X-EPC-Request: 1` and a same-host `Origin` (or a valid Bearer token), enforced centrally before routing; read-only tokens can't pass it | `app.ts` (`handle`, `requireSameSite`), `access-tokens.ts` (`guard`) | `security.test.ts` |
| WebSockets (consoles, engine events): same-host `Origin` and a session cookie before the upgrade; VNC sessions are one-time, 30 s, bound to the session | `app.ts` (`socketPrecheck`), `console.ts`, `engine.ts` | `security.test.ts`, `app.test.ts`, `engine.test.ts` |
| Sign-in limits: 8 failures per address or per person (however the name is typed) in 15 minutes; wrong second-factor codes count too and aren't reset by starting over; 5 tries per two-factor step; body must arrive within 30 s | `app.ts` (`LoginLimiter`, `userKey`), `http.ts` | `security.test.ts` |
| Every change runs as the person against Proxmox, so Proxmox's permissions decide; inputs are checked against narrow patterns before they reach it (names, volume ids, file names, URLs, firewall fields, hardware strings) | `app.ts`, `features/*`, `firewall.ts`, `hardware.ts` | `app.test.ts` and each feature's tests |
| Anything ePaperclip does with its own authority (engine service account, device-role side effects, organization membership) first checks the caller's own right: org owners/admins, or the Proxmox permission to hand out ACLs | `iac.ts`, `app.ts` | `iac.test.ts` |
| API tokens: `epc_<id>_<secret>`, salted SHA-256 stored, constant-time compare, always hashed (no id oracle), 1 to 366 days, per-token rate limit, per-address failure lock, mapped to a real Proxmox token so Proxmox enforces expiry and removal; can't create tokens, change passwords or two-factor, mint Proxmox tokens, open consoles or approve plans; privilege-separated ones don't get the person's engine access | `features/access-tokens.ts`, `features/access.ts`, `engine.ts` | `access-tokens.test.ts`, `security.test.ts` |
| `/engine/api` proxy: **route allow-list** (only the engine routes the console's client uses, `engine-allow.ts`, kept equal to the client's list by a test and exercised against the real engine by the E2E harness), fixed header allow-list both ways (no cookies or Authorization through, no `Set-Cookie` back), dot segments / empty segments / encoded slashes refused, auth routes blocked, the managed-sandbox-only setting can't be turned off, replies can't run as a page of this origin (`sandbox` CSP, active types download) | `engine.ts`, `app.ts` (`engineGuard`) | `engine.test.ts`, `containers.test.ts` |
| Content security policy on every response: `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'`, plus `nosniff`, `no-referrer`, `X-Frame-Options: DENY`, HSTS, `COOP/CORP: same-origin`. The console has no inline code, no HTML sinks, no third-party loads; links from outside data must be plain http(s) | `app.ts` (`baseHeaders`), `apps/console` | `app.test.ts`, `apps/console/test/security.test.ts`, `check:design` |
| Secrets never leave: connector keys and token secrets are sealed, returned only as last four characters or once at creation, scrubbed from provider errors, job logs and Proxmox errors | `vault.ts`, `connectors.ts`, `containers.ts`, `features/nodeCerts.ts` | `pin.test.ts`, `containers.test.ts`, `access-tokens.test.ts` |
| Outbound fetches (vendor checksum files, the catalog): https only, no addresses on this network by name or by DNS answer, 3 redirects, 2 MB, 15 s. Provider calls go to fixed hosts | `vendorFetch.ts`, `connectors.ts` | `vendorFetch.test.ts` |
| The Store's catalog is shown only if signed by a pinned Ed25519 key, unexpired, with a sequence number that never goes down (also across restarts); entries are validated, text can't carry markup | `packages/marketplace`, `app.ts` | `security.test.ts`, `app.test.ts`, `packages/marketplace` tests |
| Historical Pin controls (not evidence of the target approval policy): plan steps are parsed strictly, labelled by the server, approved one at a time by the signed-in owner (not a token), destructive ones need a typed phrase; automations act through their own scoped Proxmox token and only notify on `protected` machines; chats are limited to 20 a minute and 3 at once per person | `pin.ts`, `features/pin-agent.ts`, `features/pin-automations.ts` | `pin.test.ts`, `pin-runtime.test.ts`, `pin-model.test.ts` |
| Connected apps (OAuth 2.1 and `/mcp`): public clients only with PKCE S256; redirect addresses https or loopback, matched exactly, never redirected to when wrong (app-specific schemes such as `cursor://` only when a Proxmox administrator listed the exact address or a prefix, with a typed confirmation, and never `javascript`, `data`, `file`, `blob`, `about`, `vbscript`, `ws`, `wss` or non-loopback `http`); codes 60 s and single use (reuse ends the connection); refresh tokens rotate and reuse ends the connection; only salted hashes of tokens kept; each connection acts through a Proxmox API token of the approving person (sealed), so Proxmox decides; Read only connections get a Proxmox client that cannot send anything but GET; host changes are plans unless the person opted in, and even then only non-destructive ones (start, snapshot) run at once: destructive steps are always plans the person approves with their own typed phrase (a phrase the app sends is ignored) and `protected` machines are refused; organization limits checked on every id; rate limits on registration, token, consent, MCP and tool calls; consent only from a signed-in browser session; metadata endpoints get open CORS, nothing else changes, CSP intact | `features/connect*.ts`, `app.ts` | `connect.test.ts` |
| Connections: addresses checked (http only on your own network, no metadata addresses, no credentials), keys sealed and redacted from provider errors, administrators only; agents' sign-in answers rebuilt from an allow-list and the login runs in the agent container via the engine, never on the host; adapters enabled only if built in or installed from the signed catalog after the registry's integrity hash matched | `features/connect-catalog.ts`, `connect-connections.ts`, `connect-login.ts`, `connect-adapters.ts` | `connect-connections.test.ts`, `connect-login.test.ts`, `connect-adapters.test.ts` |
| Updates: the service writes a request file (fixed shape); a root helper re-validates it, treats the shared folder as hostile (real-directory check, O_NOFOLLOW read, private log, rename-into-place), refuses older releases, checks the release's SHA-256, runs the installer's staged install with automatic rollback | `features/pin-update.ts`, `deploy/epaperclip-update.*`, `deploy/install.sh` | `deploy/test/run.sh update_helper` |
| Managing a worker's machine: signed-in Proxmox administrators only, no API tokens, no Control API or Pin route; six fixed actions; each request signed, for one worker, valid 2 minutes, single use; the root helper checks all of it again itself; every request and refusal recorded; logs redacted | `fabric/hub.ts`, `fabric/redact.ts`, `features/fabric.ts`, `packages/worker-fabric/src/manage.ts`, `packages/worker-daemon/src/manage.ts`, `deploy/worker/epw-admin`, `deploy/worker/install-manage.sh` | `fabric-manage.test.ts`, `packages/worker-daemon/test/manage.test.ts`, `deploy/worker/test/run.sh` |
| systemd sandboxes: host service and engine run unprivileged with `NoNewPrivileges`, `ProtectSystem=strict`, no home, private `/tmp` and devices, kernel protections, restricted address families, `UMask=0077`, hidden `/proc`, memory caps; the engine has no capabilities at all | `deploy/*.service` | `deploy/test/run.sh` (unit contents) |
| Installer: pinned, checksum-verified Node.js; engine and provider from their lockfiles with integrity hashes and `--ignore-scripts`; secrets written once with 0600; stage, test-start, swap, roll back | `deploy/install.sh` | `deploy/test/run.sh` |

## Findings from the pre-v1 audit

Severity is the audit's judgement of impact with the existing deployment model. "Fixed" means a change and a test that
fails without it.

### Fixed

| ID | Severity | Finding | Fix and test |
| --- | --- | --- | --- |
| F-01 | High | The root update helper wrote its log and status through fixed names inside `/var/lib/epaperclip/update`, a folder the unprivileged host service owns. A link named `log` or `status` made root truncate (`: >`), append to or `chmod 0644` any file (`/etc/shadow`, a key). Replacing the folder by a link, a pipe or directory in place of `request`, and a swap between check and read were open too. | The helper steps into the real directory (`cd -P`) and checks it, reads the request with `dd iflag=nofollow,nonblock`, builds log and status in its private `/tmp` and puts them in place by renaming a fresh file over the name. `deploy/test/run.sh update_helper` (links, swapped folder, pipe, folder). |
| F-02 | High | An ePaperclip API token that "acts as you" could create or regenerate Proxmox API tokens (`POST/PUT /api/access/users/:id/tokens`) with no expiry and `privsep=false`, returning the secret: a permanent credential that escapes the token's 366-day limit, its revocation and the audit pin; and `PUT` could loosen another token's privilege separation. | Token principals get 403 `ticket_only` on both routes. `security.test.ts` "a token can't mint…". |
| F-03 | Medium | `GET /api/iac` read organizations and their members as the engine's instance admin (service account) for everyone, so any signed-in Proxmox user saw every organization's name, id and role mapping. | Non-administrators read through their own engine account. `iac.test.ts` "only sees their own organizations". |
| F-04 | Medium | `PUT /api/iac/users/:id {deviceRole}` ran its engine and session side effects (end all of the target's sessions, flip their engine-admin flag) even when the Proxmox ACL step needed no write, so Proxmox never said no. Anyone able to read ACLs could sign out any user or demote an engine admin until their next sign-in. | The caller must hold `Permissions.Modify` at `/` first. `iac.test.ts` "can't use that to sign others out". (Whether Proxmox lets every audit-level account read ACLs depends on the version; the test double allows it.) |
| F-05 | Medium | An organization's `admin` could make anyone (themselves) an `owner`, or demote or remove an owner: the change is made as the engine's instance admin, which skips the engine's own rule about who may do that. | Admins can't grant owner or touch owners; owners and Proxmox administrators can. `iac.test.ts` "an organization's admin can't make themselves…". |
| F-06 | Medium | A privilege-separated API token (meant to hold only the permissions given to it in Proxmox) was served the person's full engine access through `/engine/api`, resource groups and Pin's organization tools, because the engine knows the person, not the token. | `EngineGateway.loginFor` refuses privilege-separated tokens (403 `token_scope`). `security.test.ts` "never gets the person's engine access"; `docs/API.md`. |
| F-07 | Medium | Wrong second-factor codes weren't counted: a correct password reset the failure record, so guessing could restart without limit (Proxmox's own TOTP lock is the only other layer). Names typed differently (`sam`+`pve`, `sam@pve`, `SAM@PVE`) had separate records. | Codes count against the person and the address until a full sign-in; one record per person. `security.test.ts` "sign-in limits". |
| F-08 | Medium | The catalog's anti-rollback sequence floor lived only in memory, so after a restart an older but unexpired signed copy was accepted again. | The floor is kept in the state file. `security.test.ts` "won't go back… after the service restarts". |
| F-09 | Medium | Every signed-in person could start unlimited Pin chats; each spends the organization's model key and holds a connection and up to six provider calls. | 20 a minute and 3 at once per person (429). `pin.test.ts` "chat cost and load limits". |
| F-10 | Low | The update helper would install any release number it was asked for, including an old vulnerable one, from a request the unprivileged service writes. | Releases older than the running one are refused (`rollback` is the way back). `update_helper` scenario. |
| F-11 | Low | Vendor and catalog fetches blocked IPs and `localhost` by spelling only: `localhost.`, `x.localhost`, single-label and `.internal` names, and any name whose DNS answer is a private or metadata address passed. | More names refused, and the connection's DNS answer is checked (any private answer refuses). `vendorFetch.test.ts`. |
| F-12 | Low | The session cookie could be planted from a sibling domain or over plain HTTP (no `__Host-` prefix). New sign-ins already issue fresh ids, so this was a login-CSRF / session-confusion risk. | `__Host-epc_session` over HTTPS. `security.test.ts` "session cookie". |
| F-13 | Low | Sessions survived a password change; whoever had the old password kept a live session for up to 12 h. | Changing a password (own or by an administrator) ends the person's other sessions. `iac.test.ts` "changing a password". |
| F-14 | Low | Before sign-in, a request body could trickle in for up to the 6 h upload limit, holding a connection (and a descriptor) per attacker socket. | JSON bodies must arrive within 30 s (408, connection closed). `security.test.ts` "slow requests". |
| F-15 | Low | Links built from outside data (a CA's terms-of-service URL, a subscription's shop URL, a release page) weren't checked to be http(s). The CSP already stops `javascript:` from running, so this was defence in depth. | `httpUrl()`; a test keeps new links from skipping it. `apps/console/test/security.test.ts`. |
| F-16 | Low | A route that forgot `ctx.sameSite()` would have been cross-site reachable and open to read-only tokens. None did (all routes were audited), but nothing enforced it. | Central enforcement for POST/PUT/PATCH/DELETE under `/api`. `security.test.ts` "cross-site requests", "read-only token". |
| F-17 | Info | `from-source.sh` put its GitHub token on `git`'s command line, readable with `ps`. | Passed through git's environment. |
| F-18 | Info | systemd: other processes were visible in `/proc`; the root update unit had no kernel hardening. | `ProtectProc=invisible`, `RemoveIPC`; update unit protects kernel tunables, modules, clock, personality, realtime. |
| F-19 | Info | No cross-origin isolation headers. | `Cross-Origin-Opener-Policy` and `Cross-Origin-Resource-Policy: same-origin`. |
| F-20 | High | Release signing. The one-click update (a root helper), `get.sh`, `install.sh` and the tarball were protected only by a SHA-256 published next to the file, so anyone able to publish a release (a stolen GitHub account or token) could get root on every host that updates. | Detached Ed25519 signatures. CI signs a manifest (file name, version, SHA-256, size) with a key that is a CI secret; the public key is pinned in the repository (`deploy/release-signing.pub`), shipped in every release, and inlined into the `get.sh` each release carries. `get.sh`, `install.sh --tarball`, the npm command and the root helper verify the signature, the manifest's checksum, the version (the one asked for, and not older than installed) with `openssl` before anything is unpacked, and refuse otherwise. See "Release signing" below. Tests: `deploy/test/run.sh signing get npm update_helper` and `scripts/release-signing.test.mjs`. |

### Checked, no issue found

CSRF and Origin handling (header and Origin both required; `null`, look-alike hosts and unparsable origins refused);
session fixation (ids are never taken from the client; sign-in always issues a new one); path traversal in static files,
ISO/template/upload/backup/restore routes (file names, storage ids and volume ids are matched against narrow patterns and
`..` is refused; static paths are resolved and prefix-checked); header and response splitting (no user data in headers;
`Set-Cookie` carries only the random id; JSON bodies are `JSON.stringify`'d); open redirects (the service never redirects);
shelling out (the host service's only child process is `ssh` with a fixed argument vector, a validated IP and user, and a
private 0600 key directory); Proxmox parameter injection (form-encoded by `URLSearchParams`, path segments encoded, and
Proxmox checks the person's rights for whatever arrives); SSRF through connector tests (fixed provider hosts) and
download-from-URL (Proxmox fetches, as the person, like its own UI); engine proxy path tricks and the managed-sandbox guard
(case, encoding, method, repeated keys, oversized bodies: `containers.test.ts`); WebSocket origin checks; timing of token
checks; secrets in logs and errors; XSS sinks in the console (none: no `dangerouslySetInnerHTML`, `innerHTML`, `eval`;
Pin's Markdown preview renders text only); file modes (state 0600 in a 0700 directory, vault key 0600 and re-tightened,
engine settings 0600 root, installer secrets 0600).

## The routine webhook door

By default the host exposes nothing without a sign-in except the login page, its assets, the realm list, the login notice and the health check. A Proxmox administrator can open one more door per organization: `POST /hooks/routines/<id>/fire`, so a service on the internet (GitHub, a build server) can start a routine. The risk, in words:

- **Anyone who can reach the host can send that request.** Whether it does anything is up to the engine: for a trigger with signing mode `none`, knowing the 24-hex address is the only secret, and a leaked address lets anyone start the routine (and so spend an agent's budget) until the trigger's address is rotated. Prefer the signed modes (GitHub or HMAC), which the engine verifies against the sender's signature headers; the host forwards those headers and the body byte for byte for that reason.
- **What the door does not do.** It forwards to exactly the engine's public fire route; it has no other path or method, does not accept or forward cookies or other headers, and never reaches the rest of the engine. It cannot be used to read anything: the answer is the engine's status and JSON for that one call. It answers 404 for unknown triggers, closed organizations and wrong paths alike, so it doesn't reveal which triggers exist.
- **Limits.** JSON only, 64 KiB, 15 s to send the body, 60 requests a minute per address, 30 per trigger, 600 overall. A flood costs a 429, not an engine call. Behind a shared proxy all callers share one address (see A-05).
- **Exposure.** It is the same port as the console, so opening an organization makes this one path reachable wherever the console is. Putting the host on the internet at all is the administrator's decision; a reverse proxy that only forwards `/hooks/` is the way to expose just this door.
- **Who decides.** Only Proxmox administrators, in a browser session; each change is in the audit log. Closing it again takes effect at once.

Tests: `access-people.test.ts` (the door, with a stand-in engine) and the real-engine E2E stage "routine webhooks from outside".

## Release signing

What is signed. Each release has `epaperclip.tar.gz`, `epaperclip.manifest.json` and `epaperclip.manifest.sig`. The manifest
is `{ format, name, version, sha256, size }`; the signature is a detached Ed25519 signature (base64) over the manifest's bytes.
The manifest binds the file name, the exact version and the content hash together, so a validly signed manifest can't be
paired with another tarball (hash), a newer request can't be answered with an old release (version), and a manifest can't be
edited (signature).

What checks it, all with `openssl pkeyutl -verify -rawin` (OpenSSL 1.1.1 or newer; Debian and Proxmox have it) and fail closed,
before anything is extracted or run:

| Path | Key it uses |
| --- | --- |
| The root update helper (`deploy/epaperclip-update.sh`, the console's Update button) | `/opt/epaperclip/update/release-signing.pub`, installed by the running version (root's). Also checks the manifest's version equals the requested one and is not older than the running one. |
| `get.sh` (the copy a release carries) | The key written into that file when the release was built. Refuses a release older than the installed one unless `EPC_ALLOW_DOWNGRADE=1`. |
| `install.sh --tarball <file>` | The installed key, else `deploy/release-signing.pub` next to the script. |
| `npx epaperclip` | `payload/release-signing.pub` in the package; the command verifies (node's Ed25519) and unpacks to a private folder. |

A build that has no key pinned (the state of the repository until the maintainer runs `scripts/release-keygen.mjs`) installs
nothing and says to run that script. CI refuses to build a tag without the `RELEASE_SIGNING_KEY` secret.

Check a download by hand:

```sh
base64 -d < epaperclip.manifest.sig > sig.bin
openssl pkeyutl -verify -pubin -inkey release-signing.pub -rawin -in epaperclip.manifest.json -sigfile sig.bin
sha256sum epaperclip.tar.gz    # must equal the "sha256" in the manifest
```

### Rotating the key

A new key can only arrive inside a release that the old key signed, because every installed copy trusts the key it was
installed with and nothing else. Steps (`docs/RELEASING.md` has the commands):

1. On a trusted machine make the new pair without touching the CI secret: `node scripts/release-keygen.mjs --public-out new.pub`
   (it prints the new private key once; keep it aside). Do not use `--set-secret` yet: it would replace the secret at once, the
   bridge release would then be signed by the new key, and installed hosts (which still trust the old one) would refuse it.
2. Replace `deploy/release-signing.pub` with the new public key and tag a release (the bridge release). The CI secret still
   holds the OLD private key, so this release is signed by the old key and carries the new public key. Hosts update to it (the helper
   verifies it with the old key and installs the new key).
3. Wait until most hosts have updated, then set the secret `RELEASE_SIGNING_KEY` to the new private key. Every later release is signed by the new key.
4. Destroy the old private key. Hosts that skipped the bridge release can't verify new releases: they refuse with a clear
   message and must be reinstalled once with `get.sh` from the newest release.

If the key is lost or stolen the steps can't be followed safely (a thief signs a bridge release too). Publish an advisory, build a
new key, and have every host reinstall with `get.sh` from a copy of the repository verified out of band.

## Accepted, with reasons

| ID | Risk | Why it stays |
| --- | --- | --- |
| A-01 | Proxmox administrators are root-equivalent and are also the engine's instance admins. The console can't and doesn't limit them. | By design: "Integrated Access Control". The managed-sandbox-only guard keeps agents off the host even for them. |
| A-02 | Whoever compromises the host service process gets what it holds: live tickets, the vault key beside the sealed secrets, Proxmox token secrets for API tokens and automations. The vault protects a copied `state.json`, not a compromised process. | Inherent to acting as many users without their passwords. Mitigated by the sandbox, an unprivileged user, no shell, and the helper treating the service as hostile. |
| A-03 | "Download from URL" asks Proxmox to fetch any http(s) address, so it can reach the LAN from the hypervisor. | Proxmox does this itself, as the person, with its own checks; ePaperclip adds the same permission test. |
| A-04 | Pin sends machine names, tags, configuration (minus secrets by key name) and organization summaries to the model provider the administrator chose; a hostile name can try to steer the model. | Disclosed here; no provider is used until an administrator adds its key. The model can only propose; the server builds every plan label and the person approves each step, with typed phrases for destructive ones. |
| A-05 | Rate limits count by socket address. Behind a shared NAT one person's failures lock the group, and there is no trusted-proxy mode. | The service is meant to be reached directly on 443. |
| A-06 | DNS rebinding to the LAN address. | Served only over HTTPS with the node certificate; a rebinding host fails certificate checks. (`EPC_DEV_HTTP=1` is for local development only.) |
| A-07 | Any signed-in person can rewrite `state.json` by saving Pin settings repeatedly (each save is an fsynced whole-file write). | Low impact on a single host; needs an account. Worth a per-person write limit later. |
| A-08 | Read-only API tokens can't call `POST /api/mcp` (the MCP endpoint offers only read tools, but the central change guard refuses every POST). | Fails closed; use a normal token or the REST routes. A functional gap, not a weakness. |
| A-09 | A privilege-separated API token can still read the owner's Pin inbox, plans and automation list: ePaperclip's own per-person state, which Proxmox ACLs don't govern. | Read-only, and only the owner's own data; the token's reach into Proxmox and the engine is what separation limits. Revisit if tokens are ever handed to third parties. |
| A-10 | The agent-container template is created with `nesting=1` (containers inside the container). It stays unprivileged, with no bind mounts or raw `lxc.*` settings (the provider refuses a template that has them). | Lets tools that use containers work inside an agent's sandbox. Drop it from `plugins/proxmox-sandbox/template/build-template.sh` if you don't need that. |
| A-12 | Open registration: anyone who can reach the device can register an OAuth client (needed so apps can connect). A registered app can do nothing until a signed-in person approves it on the consent page, which shows the host the app will return to. Registrations are rate-limited and unapproved ones expire after a day. | Dynamic registration is how MCP apps connect; the approval is the control. A person can still approve a look-alike app: the consent page shows the return host to help. |
| A-13 | The Proxmox token behind a connection can only be deleted with its owner's ticket. When an app is revoked by its own refusal path (reuse detected, expiry) the token is ejected from ePaperclip at once but its Proxmox copy is queued and deleted the next time that person (or an administrator) opens Connected apps. The token's secret is already gone from the vault, so it can't be used. | Proxmox does not let API tokens delete tokens. |
| A-14 | An app allowed to "act without asking" can start machines and take snapshots at once (no typed phrase), so a prompt-injected app that was granted this can start machines and add snapshots. Destructive steps (shutdown, stop, reboot, delete, rollback) can no longer be run by an app: they are always a plan the signed-in person approves with their own typed phrase (closed 2026-10: an app can no longer supply the phrase). | The setting is off by default, per app, shown on the consent page; `protected` machines are refused; Proxmox permissions still apply. |
| A-15 | A custom-scheme redirect address (`cursor://...`) an administrator allowed can be claimed by any program on a computer, which would then receive the sign-in code of a person who approves there (PKCE means it still needs the verifier the real app holds). | Refused by default; listed per exact address or prefix with a typed confirmation, audited, removable at once; the consent page shows the full address and warns; the denied schemes can never be listed. |
| A-16 | Log redaction works by pattern. A secret in a form it doesn't know, printed by Ollama or the worker, reaches the administrator who reads the log. | Administrators only, nothing is stored, and the tab says to read a log before sharing it. |
| A-11 | GitHub Actions in `.github/workflows/release.yml` are pinned by major tag, not commit. | Common practice; pinning by SHA is a hardening step for the owner. |
| A-12 | OpenID Connect sign-in relies on the identity provider and on Proxmox's check of `state` and `code`; the host adds a one-use, browser-bound nonce cookie (so a login link can't be planted in someone else's browser) and the sign-in limiter. | The provider's own security is outside ePaperclip. |
| A-13 | WebAuthn keys are tied to the address Proxmox is configured with; an administrator who changes it can invalidate existing keys. The Sign-in policy screen says so and one factor of another kind is recommended. | Inherent to WebAuthn and to Proxmox keeping one address. |

## Needs the owner

1. **Release signing: code fixed (F-20); key custody is the maintainers'.** The mechanism below is only as strong as the
   private key's custody. Open items: generate the key once on a maintainer's own machine (`docs/RELEASING.md`), keep the
   GitHub secret `RELEASE_SIGNING_KEY` limited to the release workflow (a protected tag rule and a `release` environment with
   required reviewers are worth adding), keep an offline backup of the key, and decide who may rotate it. Until the key is
   generated no release can be built or installed (that is deliberate). Not covered: the very first install through
   `curl | bash` trusts the `get.sh` it downloads (it carries the key); a person who wants more fetches `get.sh` from a
   pinned commit of the repository, or verifies `epaperclip.manifest.json` by hand with the public key in the repository
   (`openssl pkeyutl -verify`, see below). The `.deb` is covered by the APT repository's GPG signature, not by this key.
2. **Engine API surface (Medium, narrowed).** `/engine/api` now forwards only the routes the console uses (an allow-list),
   so engine routes nobody listed, including future ones, are closed. Still to confirm with the real engine: that
   managed-sandbox-only blocks every adapter that would run a command on the host (not just the local adapter), because
   the listed agent routes remain open to the signed-in person.
3. **Automation tokens (fixed).** Automation tokens now expire (90 days by default, up to 366, chosen when the automation is
   made), the owner is told a week before, the automation stops cleanly when its token ends, and **Renew** (Pin >
   Automations, or `POST /api/pin/automations/:id/renew`) extends the Proxmox token and the host's record together. They
   appear in the Proxmox token list under the name `epcauto-<id>`. Automations made before this change have no end date
   until they are renewed once. ePaperclip API tokens can be renewed and rotated the same way (Access control > API tokens).
4. **A private way to report.** Enable GitHub private vulnerability reporting for the repository (and, if wanted, add a
   security mailbox); this page deliberately lists no address that doesn't exist yet.
5. **Hardening not applied because it can't be tested without real systemd:** `SystemCallFilter` for the host service and
   engine (the `ssh` client and Node need a considered list), `ProcSubset=pid`, `PrivateUsers`. Run them under
   `systemd-analyze security` on a Proxmox host before enabling.

## Private container execution helper (shared-console finding closed)

The former container command path typed framed scripts into Proxmox's shared dtach console. That exposed commands/output to other console users, disabled echo and could interrupt their foreground program. The path has been removed entirely. VMs still use the QEMU guest agent.

`epaperclip-exec.socket` accepts one bounded JSON request per connection at `/run/epaperclip-exec/exec.sock` (root:epaperclip, 0660). Each connection starts a separate root service using only the root-owned helper and bundled Node under `/opt/epaperclip/exec/`. The unprivileged web service keeps its sandbox, including NoNewPrivileges and ProtectSystem=strict; connecting to an existing Unix socket does not require filesystem write access to its directory. PrivateTmp does not hide `/run`.

The helper treats the caller as untrusted. It validates a positive integer guest id, the local node, a local LXC configuration and running status; independently calls `https://127.0.0.1:8006/api2/json/access/permissions?path=/vms/<id>` with the person's ticket or token, verifying TLS against the cluster CA and local node hostname; and requires `VM.Console`. Socket group membership alone never authorizes execution. A compromised web service cannot substitute its assertion of identity/permissions, but can exercise privileges of credentials it already holds. VM.Console already grants a container-root console; this helper does not provide host-shell execution. Authorized container-root commands are not a sandbox for hostile root code or container escape vulnerabilities.

The helper sends scripts on stdin to a private `lxc-attach`, never in argv, never through a tty. Before sending user code, it moves the attached shell into a new cgroup inside that container's existing cgroup. Timeout kills that cgroup, covering reparented/session-detached children without signalling unrelated container processes. On a normal exit the cgroup is frozen, any background processes are moved back to the container's cgroup (as a command typed in its console would leave them), and the cgroup is removed; if they can't be moved, they are killed instead. If isolation is unavailable, it refuses before sending the script. Requires Linux unified cgroup v2 (`cgroup.kill`), as provided by supported Proxmox hosts. The root unit keeps ProtectSystem=strict with host writes allowed only to its runtime directory and cgroups. Root access, namespace entry, guest mounts/devices, /proc and writable cgroups are necessary; the unit explains these sandbox exceptions. The helper cannot make malicious container-root code safe, including code deliberately moving itself to a different cgroup.

Requests are limited to 1 MiB, execution to five minutes, concurrent runs to two per container (root-owned flock slots shared by service instances), accepted connections to 32. Collection is bounded to 256 KiB; returned output to 64 KiB, with a truncation flag. Request reception and local API/status checks have deadlines. Journald receives only the authenticated user, guest id, duration, exit code and received/returned byte counts. Scripts, command output and credentials are never logged. Credentials live only for the request. Local socket peers must belong to the epaperclip group; the socket's parent and lock files are root-owned.

Cross-node container execution and file browsing now fail with guidance to open ePaperclip on the hosting node. They formerly used Proxmox's node-routed console proxy; no remote helper forwarding is implemented.
