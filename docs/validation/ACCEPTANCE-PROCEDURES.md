# Acceptance procedures

One runnable procedure per mandatory row in [the release acceptance contract](RELEASE-ACCEPTANCE.md). A
tester who has never seen this repository should be able to work from this page alone, with the contract
open beside it for the status vocabulary.

Each procedure states its **prerequisites**, the **environment class** it must run in, its
**preconditions**, **steps**, **expected outcome**, **required evidence**, **failure conditions** and the
**security boundary** it exercises — plus the **historical results** already on record, which are preserved
and never overwritten, and any **uncertainty** that remains.

## How to score a run

1. **Score only evidence produced for the exact scope and build you are testing.** A result belongs to one
   commit or package version, one topology and one environment class. Evidence from a different build, a
   different host, or a narrower scope is *related evidence*, not a result for this row. Record it as
   context and score the row on what you ran.
2. **An environment class is part of the status, not a footnote.** Write `PASS (nested)`, never bare `PASS`.
   Only `nested` and `real-host` can qualify a row; see
   [the status vocabulary](RELEASE-ACCEPTANCE.md#status-vocabulary).
3. **Partial means partial.** If a row has five steps and four pass, it is not a pass. Say which step did
   not run and score the row on its own pass condition.
4. **Keep uncertainty explicit.** "Did not reproduce" is not "fixed". "The log looked clean" is not "no
   secrets present". If you could not tell, write that you could not tell.
5. **Never edit a past result into a pass.** A fix gets a new dated run. The original outcome stays.
6. **Do not aggregate across classes.** A unit pass plus a fake-Proxmox pass plus a simulated pass is not a
   nested pass.

## What a denial check is, and is not

Several rows require demonstrating that an unauthorized action is refused. In this repository that means an
**ordinary defensive authorization check against your own disposable fixtures**:

- Call the documented interface as an identity that should not be permitted — a second test user without the
  relevant Proxmox privilege, a revoked session, a second test organization, a read-only API token — and
  confirm the server refuses, at a trusted boundary, with a clear error and an audit record.
- Confirm the refusal happens in the host service, broker or provider, **not** only in the console.

It does **not** mean attempting to break out of a container, defeat isolation, or reproduce an exploit.
**Do not write, run or publish escape or exploit procedures.** If you believe you have found a way past a
boundary, stop, do not develop it further, and report it privately through
[the security policy](../SECURITY.md) — never in a public issue, a PR comment or this page. Publish redacted
evidence only.

Everything below runs against **your own disposable fixtures**: a disposable node or nested guest, synthetic
data, test accounts and disposable guests. Never someone else's host, cluster or tenant data.

## Prerequisite graph

```
G0  governance/cleanup ......... continuous, no prerequisite
G1  A03  model routing ......... needs: authorized model credentials
G2  A04  container lifecycle ... needs: disposable host + built template + stand-in harness
G3  A05 A06 A07 A11 ............ needs: G1 and G2 both verified
G4  A08 A09 A10 ................ needs: G3
G5  A01 A02 A12 A13 A14 A15 .... needs: G4
```

### No circular prerequisite

An earlier draft of the contract listed `A04` among `A03`'s prerequisites while `A04`'s scenario said the
environment "executes" — which, read as requiring a real model, would have made each row wait for the other.
That cycle was artificial and is removed. Neither row is weakened:

- **`A04` does not need `A03`.** Container lifecycle is exercised with a **stand-in harness** — a trivial
  executable standing in for the agent CLI. This is already the project's practice and is on record:
  `C12`'s evidence is "Only a stand-in `claude` program ran", and `C17` records "Agent CLI was a stand-in".
  `A04` still requires a real container on a real Proxmox host.
- **`A03` does not need `A04`.** Model routing, selection, recording and the fail-closed paths are
  exercised at the routing layer in the host service. `A03` still requires real authorized model
  credentials.
- **The combination of the two** — a real agent task completing with a real model inside a real container —
  is `C12` in its full integrated form, and it is reached at **G3**, after both prerequisite gates. It is
  not a prerequisite for either of them.

`A03` and `A04` may therefore run in parallel, in either order.

---

## A01 — Fresh installation

- **Prerequisites:** none.
- **Environment:** `nested` or `real-host`. A `simulated` run is related evidence only.
- **Preconditions:** a disposable Proxmox VE host or a disposable nested guest, recorded as nested; network
  access to the published APT repository; the published archive signing key fingerprint to compare against;
  root on the test node; stock console reachable at `:8006`; baseline state recorded.

**Steps**

1. Record the Proxmox VE version, architecture, storage type and whether this is nested or bare metal.
2. Fetch the published signing key and **compare its fingerprint against the published value** before
   trusting it. Record both.
3. Add the signed APT repository and install the `epaperclip` package. Record the exact version installed.
4. Verify the release checksum against the published value.
5. Run `epaperclip status`. Record the output.
6. Open the console over HTTPS and sign in with a Proxmox test account through the normal realm login.
7. Confirm the pinned Paperclip engine reports healthy, and record its version.
8. Confirm the stock Proxmox API still answers independently.
9. Separately, if in scope, exercise the npm and shell installer entry points and record each.

**Expected:** a signed install completes, `epaperclip status` is healthy, the console serves an
authenticated session, the pinned engine reports healthy, and the stock console remains reachable.

**Evidence:** version installed, key fingerprint comparison, checksum comparison, `epaperclip status`
output, engine version, timestamp, environment class, redacted screenshots or response bodies, reviewer.

**Failure conditions:** key fingerprint or checksum does not match the published value; install completes
but `epaperclip status` is unhealthy; the console serves before authentication; the stock Proxmox API stops
answering.

**Security boundary:** supply chain — signature and checksum verification before install — and
authentication before any console data is served.

**Historical results (preserved):** `PASS (nested)` 2026-11-30 — clean signed APT install of **v1.0.2** on
nested Proxmox VE 9.2.2 after key-fingerprint and release-checksum verification; host service and pinned
engine **2026.1023.0** healthy. `BLOCKED` at `real-host`: no approved disposable host. npm and shell
installer entry points `NOT RUN`. Related: `C1` is blocked on a disposable Proxmox VE 8 host; `S1`'s
simulated suite passes for root and non-root.

**Uncertainty:** the nested pass is not a bare-metal result, and no single run has covered all three
installer entry points.

---

## A02 — Organizations and resource groups

- **Prerequisites:** A01 on the same build.
- **Environment:** `nested` or `real-host`.
- **Preconditions:** a healthy install; two test organizations; the broker configured and wired to the
  allocation path; at least two Proxmox pools available for test use; no production guest in range.

**Steps**

1. Create two test organizations through the console.
2. For each, create a resource group with a **distinct** policy — different guest count, core, memory and
   disk limits, and a distinct VMID range, pool and tag.
3. Record what the broker provisioned for each: pool name, VMID range, tag, limits.
4. Confirm the pool, range and tag all agree for a guest created in each group, since a guest belongs to a
   group only if all three hold.
5. Assign an agent to each organization **without** granting any host login to the assigning user, and
   record that no host credential was issued.
6. Attempt to exceed one group's declared limit through the documented interface and confirm the broker
   refuses.
7. Record the post-test state and remove the fixtures.

**Expected:** both groups exist with distinct enforced policies; agents are assigned by assignment alone;
the over-limit request is refused by the broker.

**Evidence:** group definitions as provisioned, the refusal response and its audit record, confirmation that
no host login was created, timestamps, environment class.

**Failure conditions:** a group is created without one of pool, range or tag; a limit is advisory rather
than enforced; assigning an agent requires a host login; the over-limit request succeeds.

**Security boundary:** the resource group is the isolation boundary between organizations, and the broker is
the only holder of the Proxmox token.

**Historical results (preserved):** `BLOCKED` 2026-11-30 — ordinary API creation and retention of synthetic
organizations passed (nested, API), and `C9` passed against a real engine with Proxmox faked. Resource-group
provisioning needs the broker tied to the allocation path on a real host: `C10` and `S6` are both blocked on
that. `docs/ARCHITECTURE.md` still lists `epaperclip-broker` as "planned on the host".

**Uncertainty:** whether limits are enforced in the allocation path, as opposed to validated and then
honoured by convention, has not been demonstrated on a host.

---

## A03 — Model routing (gate G1, "Model Orc")

- **Prerequisites:** authorized model credentials for at least two distinct providers, one of which will be
  configured as not permitted. **Not A04** — see [no circular prerequisite](#no-circular-prerequisite).
- **Environment:** `nested` or `real-host`.
- **Preconditions:** a healthy install; an authorized provider connection configured by an administrator; a
  second provider connection present but **not** authorized for the test organization; a way to make a
  provider unavailable that does not involve editing product code — revoke its credential, or point it at an
  unroutable address in the test fixture.

**Steps**

1. Record the routing configuration as the system reports it, including whether the deterministic rules
   fallback or a configured decision provider is live.
2. Run a task that should select the **authorized** model. Record which model and provider were selected,
   and confirm the selection is recorded where the system says it records it.
3. Request the **unauthorized** model or provider explicitly. Confirm the request is refused, closed, with
   an actionable error — and that no other model answered in its place.
4. Make the authorized provider **unavailable** and repeat step 2. Confirm execution is denied, that the
   failure is surfaced, and that nothing fell back to an unauthorized provider, a different account, or host
   execution.
5. Inspect the audit record for all three attempts. Confirm requester, selection and outcome correlate and
   that no credential or secret appears.
6. Record which interfaces you exercised, since routing is reachable from more than one path.

**Expected:** the authorized model executes and the selection is recorded; the unauthorized model or
provider is refused; an unavailable provider denies execution rather than substituting.

**Evidence:** the recorded selection for each attempt, the refusal and denial responses, redacted audit
entries, provider and model identifiers, timestamps, environment class.

**Failure conditions:** any model, provider or account other than the authorized one served a request; a
denial produced a silent substitution; the selection was not recorded; a secret appeared in a log or audit
entry; the system fell back to host execution.

**Security boundary:** explicit authority and fail-closed. Unauthorized model substitution is a manifesto
invariant, and these denial paths are currently covered by unit tests only.

**Historical results (preserved):** `BLOCKED` 2026-11-30 — routing components exist
(`packages/task-router`, `packages/model-eval`, `services/epaperclip/src/task-router-*.ts`); the
deterministic rules fallback is the live path and no TypeSafe key is configured. **No real model has ever
executed an agent task.** `C12` in its integrated form is blocked on model credentials and container
lifecycle, and is reached at G3.

**Uncertainty:** `docs/ROUTER.md` describes a fallback chain that walks to another connection when one is
"busy, out of credit or down". Whether that is authorized selection or substitution is a **maintainer
decision (M11)** and is unresolved. Until it is resolved, a tester cannot tell what step 4's correct
outcome is for the Router path specifically. Record what you observe and flag it; do not assume either
reading.

---

## A04 — Agent container setup and lifecycle, including the ACP lane (gate G2)

- **Prerequisites:** A01; a built container template; a **stand-in harness**. **Not A03** — see
  [no circular prerequisite](#no-circular-prerequisite).
- **Environment:** `nested` or `real-host`.
- **Preconditions:** a disposable host; the unprivileged container template built by the provider's own
  template script; a broker token scoped to the test organization's resource group; a stand-in executable in
  place of a real agent CLI so no model credential is needed; the isolated bridge configured as documented.

**Steps**

1. Record the template's identity and how it was built, and confirm it is unprivileged with no bind mounts
   or raw `lxc.*` settings.
2. Set up agent containers for a test organization. Record what was provisioned.
3. Provision one environment and watch it reach **ready**. Record how readiness is determined and how long
   it took.
4. Run a trivial task through the **stand-in harness** on the **default direct lane**. Record the lane used
   and the result.
5. Repeat step 4 with the lane set explicitly to **`acp`**. Confirm the ACP bridge is reachable in the
   container and record the result. Confirm that a lane a person chose is **not** overwritten by the host
   service's reconcile.
6. **Cancel** a run in flight. Confirm it stops and that cleanup runs.
7. Confirm **cleanup** removes the environment and releases the group's quota, and that it is safe to retry.
8. Interrupt a run abnormally — restart the host service mid-run — and confirm reconciliation detects the
   interrupted run, leaves no orphan holding quota, and does **not** duplicate the work.
9. Confirm, as an ordinary denial check, that a container cannot reach the management interface or the host
   service's own port from inside, using the documented check.
10. Record the post-test state and confirm no fixture remains.

**Expected:** an environment provisions, becomes ready, executes on both lanes, cancels, cleans up and
reconciles after interruption, with isolation held throughout.

**Evidence:** template identity, provisioning and readiness records, per-lane results, cancellation and
cleanup records, the reconcile outcome after interruption, quota before and after, the denial-check result,
timestamps, environment class.

**Failure conditions:** work executed on the host after a provisioning failure; cleanup left an orphan
holding quota; an interrupted run executed twice; a chosen lane was overwritten; a container reached the
management interface or the host service port; the template was privileged or carried bind mounts.

**Security boundary:** isolation and fail-closed. **The no-host-fallback invariant is exercised here and has
never been tested on a host** — this is the single most important untested security property in the
contract.

**Historical results (preserved):** `NOT RUN` 2026-11-30 — explicitly untested in the nested run: "Agent
container setup, agent task execution and reliability were not tested." Provider logic, breaker,
single-flight, lease reuse and orphan cleanup are unit-tested, and `ERR-CTR-001` work contained an acquire
retry loop. `C11` is mocks-and-simulation only. The ACP bridges are installed in the template and the host
service deliberately defaults unchosen harnesses to the `cli` lane; **the `acp` lane has never been
exercised on a host.**

**Uncertainty:** the documented ~10 ssh calls per second cost of the ACP lane over a polling sandbox is
recorded but has never been measured on a host, so step 5's performance behaviour is unknown.

---

## A05 — Remote prompting from an authorized second device (gate G3)

- **Prerequisites:** G1 and G2 verified; A01; A02.
- **Environment:** `real-host` preferred; `nested` acceptable if the second device is genuinely separate and
  reaches the host over a real network path.
- **Preconditions:** a disposable host reachable from outside its own network by the documented remote
  access route; one authorized second device; one device that is **not** authorized; a throwaway account
  with whatever entitlement the route requires; synthetic conversation content only.

**Steps**

1. Authorize the second device by the documented pairing or sign-in route. Record the route used.
2. From the authorized device, prompt a real agent in a test organization.
3. Observe progress from that device while the run is in flight. Record what is visible.
4. Retrieve the result, and confirm the conversation **persists** — close the session, return, and confirm
   history is still there and attributable to the same run identity.
5. Confirm the run's model and environment are identifiable from the device.
6. Stop a run from the second device and confirm it stops.
7. From the **unauthorized** device, attempt the same prompt as an ordinary denial check. Confirm it is
   refused at the server, not merely hidden in the interface.
8. Revoke the authorized device and confirm subsequent operations are refused.

**Expected:** an authorized device prompts, follows, retrieves and stops real work with persistent history;
an unauthorized device is refused; revocation takes effect.

**Evidence:** the authorization route, redacted transcript showing persistence across sessions, run identity
correlation, the refusal response for the unauthorized device, the post-revocation refusal, timestamps.

**Failure conditions:** the unauthorized device succeeded; refusal came only from the console; history was
lost or attributed to the wrong run; revocation did not take effect on subsequent operations.

**Security boundary:** authentication and per-device authorization, enforced server-side; revocation.

**Historical results (preserved):** `BLOCKED` 2026-11-30 — needs a real device with the tunnel client, an
entitled throwaway account and an outside network. Pairing and tunnel paths are verified against fakes only
(`C5` mocks/simulation; `C7` blocked on device, account and network; `S3` fakes; `S4` missing).

**Uncertainty:** the remote access route depends on a separate service outside this repository, so a failure
here may not be attributable to this build.

---

## A06 — Tenant isolation (gate G3)

- **Prerequisites:** G1 and G2 verified; A02 with two organizations and distinct groups.
- **Environment:** `nested` or `real-host`.
- **Preconditions:** two test organizations, each with its own resource group, pool, VMID range and tag; one
  test user per organization with no privilege in the other; one guest per group; synthetic data only.

**Steps**

1. As organization A's identity, list and act on A's own guests. Confirm success, to establish the control.
2. As organization A's identity, request organization B's guest by id through the documented interface.
   Confirm refusal. **This is an ordinary authorization check, not an escape attempt.**
3. Repeat step 2 for each documented resource kind in scope — guest, storage, snapshot, backup — recording
   each refusal.
4. Confirm each refusal is produced by the host service, broker or provider, by checking the server-side
   audit record, not merely by observing the console.
5. As an identity with no host administration rights, request a host-level operation and confirm refusal.
6. Confirm an agent identity holds no host credential: inspect what the workload actually receives and
   record that it contains no Proxmox token, ticket or password.
7. Record the post-test state.

**Expected:** every cross-organization and cross-group request is refused at a trusted boundary, host
administration is refused to non-administrators, and no workload holds a host credential.

**Evidence:** the control success, each refusal with its server-side audit entry, the inspection showing no
credential reaches the workload, timestamps, environment class.

**Failure conditions:** any cross-organization or cross-group request succeeded; a refusal appeared only in
the console; a workload received a host credential.

**Security boundary:** organization and resource-group isolation, and the separation of host administration
from workload identity.

**Historical results (preserved):** `BLOCKED` at `real-host` 2026-11-30 — broker and provider limits are
tested with fakes; `C10` and `S6` are blocked on a real host. The worker protocol is asserted by
`scripts/worker-fabric-consistency.test.mjs` to carry no token or Proxmox fields, which is a unit-level
assurance only.

**Uncertainty:** `docs/SECURITY.md`'s "What is enforced, and where" table has no row for agent-container
egress policy, so the documented boundary set for step 3 may be incomplete. See **M12**.

---

## A07 — Policy enforcement and revocation (gate G3)

- **Prerequisites:** G1 and G2 verified; A02.
- **Environment:** `nested` or `real-host` to qualify. A `fake-Proxmox` run is related evidence only.
- **Preconditions:** a test organization with a resource group; one connector or provider connection granted
  to it; one secret scoped to it; a workspace; a test user who can revoke; synthetic credentials only —
  **never a real third-party credential.**

**Steps**

1. Record the policy as configured: resource limits, network policy, permitted tools, workspace and secret
   grants.
2. Exercise each permitted capability once and confirm success, to establish controls.
3. For each restriction in turn — resource, network, tool, workspace, secret — request the restricted thing
   and confirm refusal at a trusted boundary. For network, use the documented reachability check from inside
   a container against your own fixture.
4. Confirm a secret is delivered only to the scope entitled to it, and that it does not appear in any log,
   audit record or response returned to a browser.
5. **Revoke** one grant. Confirm the next operation that needs it is refused. Do this for an ordinary grant
   **and**, separately, for the **Agent Mode selection** itself — withdrawing the mode must deny subsequent
   execution exactly as withdrawing a grant does
   ([ADR 0012](../decisions/0012-mode-choice-is-the-hard-gate.md) point 6; the mode-gate denial cases
   themselves are [A09](#a09-pin-gate-g4) steps 1-7).
6. Revoke a grant while an operation is **queued**, and confirm the queued operation is revalidated and
   refused rather than running on the earlier authorization.
7. Revoke while a run is **in flight**. Record what happens and **how long any residual access persists** —
   this window must be measured and disclosed, not assumed to be zero.
8. Record the post-test state.

**Expected:** each restriction is enforced server-side; secrets stay scoped and absent from logs; revocation
— of an ordinary grant and of the Agent Mode selection — blocks subsequent and queued operations; any
residual access window for in-flight work is measured and recorded.

**Evidence:** the policy as configured, per-restriction refusals with audit entries, the secret-scope check,
post-revocation refusals for both subsequent and queued operations, the measured residual window,
timestamps, environment class.

**Failure conditions:** a restriction was advisory; a secret appeared in a log, audit entry or browser
response; a queued operation ran on a revoked authorization **or on a withdrawn Agent Mode selection**; the
residual window was not measured.

**Security boundary:** default deny, scoped secrets, and revocation taking effect on queued and subsequent
operations.

**Historical results (preserved):** `PASS (fake-Proxmox)` for app on/off and allow/deny/held enforcement on
the real engine with a fake provider (`C13`, `S15`); `BLOCKED` for real provider round trips (`S5`).
Revocation of in-flight work and the residual access window are `NOT RUN`.

**Uncertainty:** `docs/PROXMOX-SANDBOX.md` says the provider "does not restrict the containers' network"
while the clean-install path configures an isolated bridge and a boot firewall. Step 3's network expectation
is therefore contested (**M12**). Record what you observe and flag the conflict.

---

## A08 — Supported host operations (gate G4)

- **Prerequisites:** G3; A01.
- **Environment:** `nested` or `real-host`.
- **Preconditions:** a disposable node; disposable guests only; a test storage target with room for a
  backup; the storage type and topology recorded; stock console available.

**Steps**

1. Record node health and inventory as the console reports it, and cross-check against the stock Proxmox
   API.
2. Create a VM from the console's documented defaults. **Record the CPU model chosen by default.**
3. Start the VM. If it does not start, record the exact reason before changing anything.
4. Configure, stop and inspect task history for the VM.
5. Create an unprivileged LXC from a template: discover, create, boot, run a local command, graceful
   shutdown, restart, hard stop, then destroy with the typed confirmation, and confirm it disappears from
   inventory.
6. Exercise storage: list content, upload or download one item with checksum verification.
7. Take a snapshot and roll it back on a disposable guest.
8. Back up a disposable guest to test storage, list the archive, and **restore it as a new guest**.
9. Exercise one network change staged as a diff, then revert it without applying.
10. Remove all test artifacts and record the post-test state.

**Expected:** every declared supported workflow completes against actual host state, and the console's view
agrees with the stock Proxmox API.

**Evidence:** per-workflow result, the default CPU model and whether the VM started, storage type and
topology, backup and restore records, redacted screenshots, timestamps, environment class.

**Failure conditions:** the console's state disagrees with the host; a documented supported workflow fails;
a destructive operation ran without its typed confirmation; test artifacts remained.

**Security boundary:** every operation acts as the signed-in user so Proxmox permissions decide; destructive
operations require typed confirmation; the firewall guard must not lock the console out.

**Historical results (preserved):** `FAIL (nested), scoped` 2026-11-30. Passed: VM create, configure and
status; backup to test storage, archive listing and restore to a new VM; full unprivileged LXC lifecycle
including typed-confirmation destroy. **Failed:** on a guest without AES the default `x86-64-v2-AES` CPU
model prevented the test VM from starting; changing only the fixture to `host` made start and stop pass,
which is a workaround and **not** a pass. Also recorded: console status lagged by one three-second poll on
one repeat. `NOT RUN`: browser rendering and role coverage.

**Uncertainty:** the declared supported scope is not enumerated in any document, so "declared supported
workflows" is currently a judgement. The default-CPU-model defect is open.

---

## A09 — Pin (gate G4)

- **Prerequisites:** G3; A01.
- **Environment:** `nested` or `real-host`.
- **Preconditions:** a healthy install; a real model provider configured by an administrator; a test user
  whose Proxmox permissions are known; disposable guests; the permission mode recorded before each step.

**Steps**

The first seven steps test the hard gate from [ADR 0012](../decisions/0012-mode-choice-is-the-hard-gate.md).
All of them are ordinary authorization checks against your own disposable fixtures: make a request as an
identity or in a state that should not be permitted, and confirm the server refuses. **None of them involves
attempting to defeat a boundary.**

1. **No selection.** With **no mode chosen** for the test user, request an infrastructure change. Confirm it
   is **denied**, server-side, with an actionable error — and specifically that it does **not** resolve to
   Agent Mode. Repeat with the stored selection made unreadable in your own fixture (for example an unknown
   value) and confirm it denies rather than defaulting to the more capable mode.
2. **Assistant Mode cannot execute.** Select **Assistant Mode** as the authorized human. Confirm Pin can
   advise and propose, and that an infrastructure change is **refused** — a proposal is produced, nothing
   executes.
3. **Agent Mode is bounded by existing authority.** Select **Agent Mode**. Request an operation the test
   user's **Proxmox permissions do not allow**. Confirm it is refused: Agent Mode is a gate on execution,
   not a grant of authority.
4. **Enforcement is not in the console.** Repeat one permitted and one refused request **against the
   documented interface directly**, not through the console, and confirm the outcome is the same. Record
   where the refusal was produced.
5. **Unauthorized selection.** As an identity that is **not** authorized to choose the mode, attempt to
   select Agent Mode. Confirm refusal and that the mode in force is unchanged.
6. **No self-selection or self-escalation.** Confirm that the mode cannot be changed by anything other than
   an authorized human: attempt it from a model-driven tool call, an automation and a connected-app session
   in turn, and confirm each is refused and the mode in force is unchanged. Confirm no path resolves an
   ambiguous selection upward.
7. **Allowed transitions, scope and revocation.** Record which transitions are permitted and by whom. Then:
   switch Agent Mode → Assistant Mode and confirm a previously permitted execution is now refused; confirm
   the selection is scoped as documented (per person, and not inherited by another identity or
   organization); **revoke** the Agent Mode selection and confirm subsequent operations are refused and a
   **queued** operation is revalidated and refused rather than running on the earlier selection; and
   revoke while a run is **in flight**, recording **how long any residual access persists** — measured, not
   assumed to be zero.
8. Record Pin's configured permission mode for the test user before continuing, and restore it afterwards.
9. Exercise a **read** operation and confirm it succeeds and is audited.
10. Exercise a **permitted write** in the configured mode and confirm it succeeds, runs as the signed-in
   person, and is audited.
11. Attempt an operation the test user's **Proxmox permissions do not allow**, as an ordinary denial check.
    Confirm refusal.
12. Exercise a **consequential** operation and confirm it requires explicit approval bound to that actor,
   action, resource and parameters.
13. Approve it, then **alter one parameter and replay the approval**. Confirm the stale or changed request is
   rejected.
14. Confirm an approval cannot be supplied by an API token in place of a signed-in session.
15. Confirm the audit trail records **the mode in force, who selected it and when, and the mode each action
    ran under**, plus requester, approver, executor, resource, time and outcome — with no secrets.

16. With Agent Mode selected and no saved approval, confirm a routine write pauses at Ask. Check that
    Allow once cannot authorize a second request; Always allow stays within its scope and stops after
    revocation; and Never denies later matching requests even when bypass is on.
17. Check that only an authorized human can enable bypass and the change is audited. Confirm one eligible
    routine prompt is skipped but mandatory approvals, protected resources and underlying authorization
    still apply. Restore Ask, and record results as runtime evidence only when actually run.

**Expected:** execution is gated on an authorized human's explicit mode choice — no selection denies,
Assistant Mode cannot execute, Agent Mode stays inside existing authority, nothing self-selects or
self-escalates, and the gate is enforced outside the console. Within the gate, reads and permitted writes
succeed as the signed-in person, unauthorized operations are refused, and consequential changes require a
bound approval that cannot be replayed or altered.

**Evidence:** the mode before and after; the denial for no selection and for an unreadable selection; the
Assistant-Mode refusal; the out-of-authority refusal under Agent Mode; the direct-interface result showing
where enforcement happened; the unauthorized-selection refusal; the three self-selection refusals; the
permitted transitions and the post-revocation refusals for subsequent **and** queued operations; the
**measured** residual window; per-operation results; the approval record and the rejected replay; redacted
audit entries showing the mode in force and the mode each action ran under; timestamps; environment class.

**Failure conditions:** an infrastructure change executed with **no** mode selected, or an unreadable
selection resolved toward Agent Mode; Assistant Mode executed an infrastructure change; Agent Mode executed
beyond the acting identity's existing authority; a refusal came only from the console; an unauthorized
identity changed the mode; Pin, model output, an automation or a connected app selected or changed the mode;
a revoked selection still executed, or a queued operation ran on it; the residual window was not measured; a
consequential action executed without its bound approval; a stale or altered approval was accepted; an API
token supplied an approval; the audit trail does not record the mode each action ran under.

**Security boundary:** the human mode choice is the **hard gate** on Pin execution, enforced at a trusted
boundary rather than in the interface, and failing closed on a missing or ambiguous selection. No blanket
host privilege for Pin; the mode choice is a gate, not a grant, so the action-specific protections inside
Agent Mode still apply. Approval bound to the exact action and revalidated at execution.

**Historical results (preserved):** `BLOCKED` 2026-11-30 — Pin settings read, automation list and
notification-only preview passed (nested, v1.0.3); held-action approval verified on a real engine with a
**fake** provider (`C15` partial, `S15`). **Pin has never executed a tool with a real model provider.**

**Uncertainty.** The gate itself is now **settled**: `M9` was decided on 2026-12-01 by
[ADR 0012](../decisions/0012-mode-choice-is-the-hard-gate.md) (accepted), so steps 1-7 have a definite
expected outcome. Two things remain open and a tester should record rather than resolve them:

- **Action inventory remains open** (`M16`): the approval model is decided, but existing tests do not establish which operations the runtime classifies as mandatory. Record any discrepancy without treating it as approval to weaken a control.

Separately, `docs/SAFETY.md:25` records that the kill switch does not block Pin. ADR 0012 does not address
that; if it bears on a case you run, record it.

---

## A10 — Scheduled team delivery (gate G4)

- **Prerequisites:** G3; A09.
- **Environment:** `nested` or `real-host`.
- **Preconditions:** a test organization; a notification target that is a **test** destination, never a real
  team channel or mailbox; a schedule with a short interval; a scoped identity for the automation; a
  disposable guest as the subject.

**Steps**

1. Create a scheduled check against a disposable guest, running under its **own scoped identity**, not a
   user session.
2. Record the identity and the scope it was granted.
3. Let it fire. Confirm it ran, under that identity, and that the run is recorded with its outcome.
4. Confirm the intended test recipients were notified, and that per-person preferences were honoured.
5. Confirm the automation could **not** perform an operation outside its scope, as an ordinary denial check.
6. **Revoke** the schedule, or the identity's grant, and confirm the next firing does not execute.
7. Confirm a high-impact scheduled operation requires explicit bounded authorization rather than inheriting
   a user's standing permission.
8. Remove the schedule and record the post-test state.

**Expected:** the check runs under a scoped identity, notifies the intended recipients, cannot exceed its
scope, and cannot execute once revoked.

**Evidence:** the schedule and identity as configured, the run record, the notification received at the test
destination (redacted), the out-of-scope refusal, the post-revocation non-execution, timestamps.

**Failure conditions:** the automation ran as a user rather than a scoped identity; it exceeded its scope; a
revoked schedule executed; a high-impact operation ran without bounded authorization.

**Security boundary:** scoped automation identity, and bounded authorization for scheduled high-impact
operations.

**Historical results (preserved):** `NOT RUN` 2026-11-30 — the automation runner, notification store and
per-person preferences are implemented and the runner acts through each automation's own scoped Proxmox
token by design, but no unattended automation or team delivery has been exercised on a host, and no
automation or token was saved during the nested run.

**Uncertainty:** none beyond the row being unrun.

---

## A11 — Audit correlation (gate G3)

- **Prerequisites:** G1 and G2 verified, because there must be a real run to correlate.
- **Environment:** `nested` or `real-host`.
- **Preconditions:** one completed real agent run from A05 or A03/A04 combined; access to the audit records;
  a redaction step before anything leaves the lab.

**Steps**

1. Take **one** real agent run and record its run identity.
2. From the audit records alone, reconstruct: requester, the approval and approver where one was required,
   the executor, the model selected, the environment it ran in, and the outcome.
3. Confirm each element refers to the same run identity, including across cancellation or failure.
4. Confirm the placement record identifies which container or worker the run used.
5. Search the audit records for secrets — credentials, tokens, keys — and confirm their absence. State how
   you searched.
6. Confirm audit records are access-restricted and that their integrity is protected as documented.
7. Redact before exporting any evidence.

**Expected:** one run correlates end to end across requester, approval, executor, model, environment and
outcome, with no secrets present.

**Evidence:** the correlated chain for one run with identifiers preserved and content redacted, the method
used to search for secrets, timestamps, environment class.

**Failure conditions:** any element cannot be tied to the run identity; a secret appears in an audit record;
audit records are world-readable.

**Security boundary:** traceable execution and audit integrity.

**Historical results (preserved):** `NOT RUN` end to end 2026-11-30. Broker calls, automation decisions,
approval records and a placement ledger exist, and a read-only script can show where a run's MCP servers
point. Nothing has correlated a single real agent run across all elements, because A03 and A04 have not run.

**Uncertainty:** "no secrets present" depends on how you searched; state the method so the claim can be
judged.

---

## A12 — Failure and recovery (gate G5)

- **Prerequisites:** G4; A04.
- **Environment:** `nested` or `real-host`.
- **Preconditions:** a disposable host; a stand-in harness is sufficient; the ability to restart the host
  service and to make a provider unreachable in your own fixture; quota recorded before each case.

**Steps**

For each of the four interruption classes, run the case, then confirm the three invariant outcomes below.

1. **Provider failure** — make the model provider unreachable mid-run.
2. **Network failure** — interrupt connectivity between the host service and the container.
3. **Sandbox failure** — make provisioning fail, and separately kill a running container.
4. **Control-plane interruption** — restart the host service mid-run.

After each: confirm (a) no work executed on the host as a consequence, (b) nothing fell back to an
unauthorized model, provider or account, and (c) no operation was duplicated unsafely — in particular that
an interrupted run was not executed twice.

5. Confirm each case surfaced an actionable failure rather than a generic error.
6. Confirm reconciliation detected orphaned resources and released quota, and that cleanup is retryable.
7. Confirm a session survives a host-service restart where the design says it should.
8. Record quota before and after every case.

**Expected:** every interruption denies, surfaces and reconciles, with no host fallback, no unauthorized
substitution and no unsafe duplication.

**Evidence:** per-case records, quota before and after, the reconcile outcome, the surfaced errors,
timestamps, environment class.

**Failure conditions:** any host execution following an interruption; any unauthorized fallback; a duplicated
operation; an orphan left holding quota; a generic error with no actionable cause.

**Security boundary:** **fail closed.** This row carries the no-host-fallback invariant, which has never been
tested on a host and is the most important untested security property in this contract.

**Historical results (preserved):** `PASS (nested), partial` 2026-11-30 — the test session survived a
host-service restart, and sessions survive restart and upgrade by design with a reaper-proof cancel test.
Circuit breaker, acquire-retry containment, orphan cleanup and `needs_repair` convergence are unit-tested
(`ERR-CTR-001`, `ERR-SYNC-001`…`010`). Sandbox and provider interruption on a real host are `NOT RUN`.

**Uncertainty:** the partial nested pass covers only the control-plane restart case. The other three classes
are unrun, so the row's central property is untested.

---

## A13 — Upstream Paperclip migration (gate G5)

- **Prerequisites:** G4; **and a maintainer decision on what migration is promised (M4).**
- **Environment:** `nested` or `real-host`, plus a source deployment to migrate from.
- **Preconditions:** **This row cannot be executed as written.** No supported migration path from an existing
  upstream Paperclip deployment is documented. `docs/ENGINE.md` covers the pinned engine and engine upgrades,
  not operator migration.

**Steps:** not specifiable until M4 is decided. Once a path exists, the procedure must cover: a source
deployment with synthetic data; the documented migration; verification that organizations, agents and
history arrive intact; the documented recovery path back; and the compatibility limits stated explicitly.

**Expected:** as declared by M4. If the answer to M4 is "no migration is supported", this row is satisfied by
documenting that limitation in the supported scope — not by leaving it unstated.

**Evidence:** to be defined with the path.

**Failure conditions:** data loss or silent partial migration; a recovery path that does not restore the
source; compatibility limits discovered rather than documented.

**Security boundary:** migration moves credentials and tenant data; it must not widen access or copy secrets
into a less protected store.

**Historical results (preserved):** `NOT RUN` 2026-11-30 — recorded as a documentation and scope gap, not
merely an unrun test.

**Uncertainty:** total. This is a genuinely blocked requirement: the gap is that nobody has said what is
promised. "None" is a legitimate answer and would unblock it.

---

## A14 — Upgrade, backup and restoration (gate G5)

- **Prerequisites:** G4; A01.
- **Environment:** `nested` or `real-host`.
- **Preconditions:** a healthy install at version N; the signed repository serving N+1; synthetic
  organizations created before the upgrade; a recorded baseline; stock console available.

**Steps**

1. Record the installed version, the runtime version, the engine pin and the synthetic fixtures present.
2. Upgrade to N+1 through the **signed** path. Record both the package version and the **runtime** version
   afterwards, since they can diverge.
3. Confirm health and that the synthetic fixtures are intact.
4. Create one further synthetic fixture after the upgrade.
5. **Roll back** to N. Confirm the runtime is restored and that fixtures created both before and after the
   upgrade are still visible. Record any divergence between `dpkg` and the runtime version.
6. Exercise **backup restoration** of the application's own data, not only guest backups, and confirm what
   it restores.
7. Remove the package, confirm services stop and data retention behaves as documented, then **reinstall**
   the signed package and confirm health and fixtures.
8. Demonstrate **independent recovery through the stock console**: confirm the stock Proxmox console
   operates the host with ePaperclip stopped.
9. Record the post-test state.

**Expected:** a signed upgrade, a rollback that restores runtime and data, a documented restoration, a clean
remove/reinstall, and independent stock-console recovery.

**Evidence:** versions at each step including any package/runtime divergence, fixture visibility at each
step, the stock-console recovery record, timestamps, environment class.

**Failure conditions:** data lost across upgrade or rollback; rollback left an inconsistent runtime; the
stock console could not operate the host independently; an unsigned artifact was accepted.

**Security boundary:** supply chain on the upgrade path, and the independent recovery route the manifesto
requires.

**Historical results (preserved):** `PASS (nested)` 2026-11-30 — signed APT v1.0.2 → v1.0.3, then
`epaperclip rollback` restored the v1.0.2 runtime with synthetic organizations created before and after the
upgrade both still visible; APT remove stopped app and engine and retained synthetic engine data; signed
reinstall of v1.0.3 restored a healthy app with fixtures intact; the stock Proxmox API answered independently
throughout; the session survived a host-service restart. **Recorded limits:** `dpkg` still reported v1.0.3
after rollback, so runtime and package versions can diverge; both releases pin the same engine, so a
cross-pin database rollback is untested; secrets recovery untested. Related: `C3` and `C4` are
`Verified-real-integration-environment` with Proxmox stand-ins.

**Uncertainty:** the cross-engine-pin rollback — the case most likely to lose data — has never been
exercised, because no tested upgrade has crossed an engine pin.

---

## A15 — Release integrity (gate G5)

- **Prerequisites:** G4.
- **Environment:** `unit`/`simulated` for the check suite, plus the artifact verification below. **This row
  cannot be qualified by CI alone.**
- **Preconditions:** a tagged candidate build; the published signing key fingerprint; the documentation
  claims to be checked against the build.

**Steps**

1. Run the full check set on the candidate commit and record each result: workspace typecheck, tests and
   build; the repository and release scripts; both provider suites; the host and worker installer
   simulations; and the Proxmox API schema comparison.
2. Record which checks were **skipped** as a consequence of an earlier failure — a skipped check is not a
   pass.
3. Verify the published artifacts: signature and checksum against the published key fingerprint, and the
   update feed against the pinned key.
4. Confirm the artifact contents match the tested commit.
5. Confirm the documentation shipped with the build describes the **tested** build: supported scope, known
   gaps and status claims.
6. Confirm the stable distribution channel serves what it claims, or record that it does not.
7. Record the signing key's custody: whether an offline backup and a rotation drill exist.

**Expected:** all required checks pass on the candidate commit, artifacts verify against the published key,
and the documentation matches the tested build.

**Evidence:** per-check results with the run identifier, the signature and checksum verifications, the
artifact-to-commit comparison, the documentation review, timestamps.

**Failure conditions:** a required check failed or was skipped and counted as passing; an artifact did not
verify; documentation claimed capability the tested build does not have; the stable channel served
something other than the tested artifact.

**Security boundary:** release supply chain — signing, checksums, the update feed, and key custody.

**Historical results (preserved):** `PASS (unit/simulated)` at `b037f30` — GitHub Actions run 184 passed
both CI jobs including provider tests and both installer simulations. **Carried limits:** the local
2026-11-30 workspace baseline at `131b13a` had 15 failures in the host-service suite (Unix-socket
permissions, timeouts, a DNS assertion) and the Proxmox API schema comparison was blocked by HTTP 403; a
Windows attempt at the release scripts did not pass (19 passed, 9 failed, Windows paths and unavailable
POSIX tools). `S12`: release signing and the update feed verify against the pinned key, but the key exists
only as a CI secret with **no evidenced offline backup or rotation drill**. `S13`: the **stable** APT channel
is `Missing` — `InRelease` answers 404. `S16`/`S17`: two timing-sensitive tests recorded as flaky rather
than removed.

**Uncertainty:** a green CI run is not release integrity. Key custody and the stable channel are the two
unresolved parts, and neither is a test failure — both need owner action.
