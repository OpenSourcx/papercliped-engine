# Reconciliation report, 2026-11-30

Reconciling a supplied ten-document governance package against this repository as it actually stands.

- **Base:** `main` at `af744294b7125a7d7761de863966da7ad0acefa4` ("build(deps): bump the github-actions group
  with 5 updates (#79)", 2026-11-30 16:37:59 +0000).
- **Scope investigated:** all 139 commits reachable from `main`, 38 tags, 105 remote branches, 79 pull
  requests (15 open), 31 published releases, 0 issues (none has ever been opened), 4 workflows, 1,066
  tracked files.
- **Method:** the supplied package was treated as **proposed input**, not as an instruction to overwrite
  files or to assume a feature exists.

## How to read the evidence classes

Four different things get confused in this subject area, so each row names which it is:

| Class | Meaning |
| --- | --- |
| **source** | What a document in the repository says. |
| **intent** | What was historically planned or promised, from a roadmap, plan or PR description. |
| **observed** | What the code does today, cited to a path and where useful a line. |
| **verified** | A dated run with recorded evidence, and the environment it ran in. |

An unqualified claim is none of these and was not used.

---

## A. Preserve

Material that the proposed package would have overwritten, replaced or contradicted, and that is kept.

| # | Item | Class | Evidence | Why it is preserved |
|---|---|---|---|---|
| P1 | `docs/ARCHITECTURE.md` (147 lines) | source + observed | Layer diagram, component table, "Trust model" (broker is sole token holder; company vs system scope), resource-group field table with the pool/range/tag conjunction rule, automations rule schema, console/VNC relay framing, IAC sign-in flow, firewall lock-out guard | The proposed `docs/architecture/ARCHITECTURE.md` is a thinner, non-implementation-grounded contract. Replacing this would have discarded the only written description of how the token boundary, the console relay and the lock-out guard actually work. |
| P2 | `docs/SECURITY.md` (248 lines) | source | Reporting route; threat model; "What is enforced, and where"; pre-v1 audit split into "Fixed" / "Checked, no issue found"; "The routine webhook door"; release signing and key rotation; "Accepted, with reasons"; "Needs the owner" | Audit findings and accepted risks cannot be reconstructed. See [ADR 0004](decisions/0004-single-canonical-security-policy.md). |
| P3 | `docs/V2-ACCEPTANCE-MATRIX.md` | verified | `C1`-`C20`, `S1`-`S17`, `X1`-`X2`, each with owner, PR/commit, tested build, procedure, evidence, blocker, status, deployment, rollback; eight-value status vocabulary | The proposed contract declared "every row begins NOT RUN", which would have erased all of it. See [ADR 0007](decisions/0007-release-acceptance-maps-onto-existing-matrix.md). |
| P4 | `docs/validation/README.md` | verified | Dated 2026-11-30: read-only host preflight (PVE 9.2.27, ePaperclip not installed); nested PVE 9.2.2 signed v1.0.2 install; historical APT/dpkg install-upgrade-purge records; automated baseline at `131b13a` with 2,224 passed / 15 failed / 22 skipped; CI runs 176 (failure) and 184 (pass at `b037f30`) | The evidence of record. Updated by PR #78 hours before this work began. |
| P5 | `docs/ROADMAP.md` | intent | ~90 itemised checkboxes across 5 phases plus explicit v2 deferrals | The proposed 6-phase roadmap would have replaced a detailed, honest plan with a coarse one. Gates were added **additively** instead. |
| P6 | `docs/README.md` code map | source | Directory-to-responsibility table | Serves the purpose the proposed `docs/development/REPOSITORY-MAP.md` claims; already current as of PR #78. |
| P7 | `CONTRIBUTING.md` | source + verified | Real setup commands (`pnpm install --frozen-lockfile`, `typecheck`, `test`, `build`, `test:scripts`), per-provider `npm --prefix` commands, demo-mode caveat, AI-assistance disclosure rule | Commands are real and verified by CI. The proposed guide invents none of them but also states none; replacing it would have removed working instructions. |
| P8 | `V1-COMPLETENESS.md`, `docs/STABLE-V1-LEDGER.md`, `docs/STABILITY-GRADEBOOK.md`, `docs/PARITY.md`, `docs/evidence/` | verified | 318 / 265 / 71 / 445 lines and 4 evidence files; `PARITY.md` is machine-parsed by `scripts/parity.mjs` with >200 rows | Unique dated evidence. `PARITY.md` additionally has a schema enforced by `scripts/parity.test.mjs`. |
| P9 | The "no second orchestrator" commitment | source + intent | `docs/WORKER-FABRIC.md` §1 "Source-backed plan: no second orchestrator"; `V1-COMPLETENESS.md:163`, `:310`; `docs/WORKER-USE-CASE.md:134` | A proposed phase named "Model Orc" would have reversed a repeated, deliberate decision by implication. See [ADR 0005](decisions/0005-model-routing-and-acp-terminology.md). |
| P10 | CI hardening | observed | `.github/workflows/ci.yml`: top-level `permissions: contents: read`, all actions pinned to 40-char SHAs, `persist-credentials: false`; `release.yml` escalates per job only (`contents: write` in `publish`, `id-token: write` in `publish-npm`) | Already least-privilege, landed via PR #78's security follow-up. The checks added here assert it rather than change it. |
| P11 | Cautious product wording | source | `README.md`: "In active development. A version tag identifies a build; it is not a production-readiness claim"; "Agent workflows are experimental" | Deliberately honest and consistent with the manifesto's honesty invariant. |

---

## B. Conflict

Where the proposed package contradicts the repository. Each is resolved by a recorded decision.

| # | Conflict | Proposed | Actual | Class | Resolution |
|---|---|---|---|---|---|
| C1 | **"Environment group" is foundational vocabulary** | `MANIFESTO`, `ARCHITECTURE` use "environment group" throughout | The string `environment group` occurs **0 times** in the repository. The implemented term is **resource group**: 45 occurrences across `docs/`, defined in `docs/ARCHITECTURE.md` as pool + vmidRange + tag + limits + profiles, and implemented in `services/host-broker/` | observed | Keep "resource group". [ADR 0006](decisions/0006-resource-group-is-the-canonical-term.md); mapping in [governance](GOVERNANCE.md#terminology). |
| C2 | **"Model Orc" is an unbuilt phase** | Roadmap Phase 1, "Model Orc", all acceptance `NOT RUN` | No component bears that name. Routing exists: `packages/task-router`, `packages/model-eval`, `services/epaperclip/src/task-router-assign.ts`, `task-router-jev.ts`; `V1-COMPLETENESS.md:164` describes classifier, routing table, TypeSafe client, rules fallback, eval harness, and records TypeSafe "**not configured**; the deterministic rules fallback is the routing path". Model catalogue moved to worker-fabric in `8c26f3e`. Further work open in PR #28, PR #29 | observed + source | Use real names; `A03` records that no real model has executed. [ADR 0005](decisions/0005-model-routing-and-acp-terminology.md). |
| C3 | **"ACP container setup and lifecycle" is an unbuilt phase** | Roadmap Phase 2 | ACP is integrated. Bridges `@agentclientprotocol/claude-agent-acp` and `@agentclientprotocol/codex-acp` installed in the sandbox template at engine-matched versions (`docs/PROXMOX-SANDBOX.md:126`, `plugins/proxmox-sandbox/template/versions.sh`); per-agent lane selector at `apps/console/src/pages/org/live/LiveAgentTabs.tsx:189`; the host service deliberately sets `adapterConfig.engine = "cli"` for unchosen lanes because ACP over polling SSH "costs about ten ssh calls a second per run" (`docs/PROXMOX-SANDBOX.md:238`, `services/epaperclip/src/containers.ts:1691`) | observed | Separate the **ACP lane** (built, non-default by design) from the **agent container lifecycle** (untested on a host). `A04` covers the latter. [ADR 0005](decisions/0005-model-routing-and-acp-terminology.md). |
| C4 | **Nested documentation tree** | `docs/architecture/`, `docs/security/`, `docs/development/` | Flat: 66 files directly under `docs/`; only `design/`, `evidence/`, `synth/`, `validation/` are subdirectories. `docs/SECURITY.md` is linked from `README.md`, `CONTRIBUTING.md`, `docs/README.md`, `docs/validation/README.md`; PR #78 had just verified "64 relative links and anchors resolved" | observed | Keep flat; adopt only `docs/validation/RELEASE-ACCEPTANCE.md` and `docs/decisions/` at proposed paths. [ADR 0003](decisions/0003-keep-flat-docs-layout.md). |
| C5 | **All acceptance rows begin NOT RUN** | "No implementation evidence was supplied with this draft; every row begins NOT RUN" | 31 releases; nested clean install, upgrade and rollback all passed; CI run 184 passed at `b037f30` | verified | Seed rows with actual status. [ADR 0007](decisions/0007-release-acceptance-maps-onto-existing-matrix.md). |
| C6 | **Root `SECURITY.md` with full normative content** | Proposed trust-and-boundary contract at the root | `docs/SECURITY.md` already canonical and linked as the reporting route | source | Root file is a signpost only. [ADR 0004](decisions/0004-single-canonical-security-policy.md). |
| C7 | **"Proxmox VE remains the hypervisor" framed as new** | Manifesto principle | Already the settled strategy: `docs/ARCHITECTURE.md` "Upstream strategy"; `README.md` "Project boundaries"; `docs/VISION.md` "running unchanged underneath" | source | Kept, with the same meaning and upstream facts verified. |

---

## C. Duplicates and superseded

| # | Item | Finding | Class | Action |
|---|---|---|---|---|
| D1 | Repository map | Proposed `docs/development/REPOSITORY-MAP.md` duplicates `docs/README.md` "Code map" | source | Not created. `docs/README.md` stays the single map. |
| D2 | Documentation index | Proposed `docs/README.md` (authority table) would replace the existing navigation index | source | Merged additively: two rows added, authority order summarised with a link to the single definition in `AGENTS.md`. |
| D3 | Acceptance contract | Proposed `RELEASE-ACCEPTANCE.md` overlaps `docs/V2-ACCEPTANCE-MATRIX.md` | verified | Layered, not duplicated: `A` rows cite subsumed `C`/`S` rows; a check asserts the citation exists. |
| D4 | `docs/VISION.md` vs `MANIFESTO.md` | Both state product intent. `VISION.md` is older and broader ("companies", "resource groups", `SOUL.md`/`MEMORY.md`, two Pin modes, onboarding steps) and contains forward-looking material | source + intent | **Not superseded.** `VISION.md` keeps product vision and detail; `MANIFESTO.md` holds only durable invariants. Flagged as a maintainer decision (M5) because the overlap is real. |
| D5 | Roadmap | Proposed 6-phase roadmap vs existing 5-phase roadmap | intent | Existing kept; a "Dependency order and gates" section (G0-G5) added above it, expressed against real component names. |

---

## D. Missing

Genuine gaps the package correctly identified. All are now added, except where noted.

| # | Gap | Evidence it was missing | Action |
|---|---|---|---|
| X1 | No agent instructions of any kind | No `AGENTS.md`, `CLAUDE.md`, `.claude/`, `.cursor/` anywhere in 1,066 tracked files — while 359 commits are authored by `Claude <noreply@anthropic.com>`, 34 by `Claude Code`, 28 by `OpenCode`, 1 by `Codex` | Added `AGENTS.md` (canonical) + `CLAUDE.md` (`@AGENTS.md` import). [ADR 0002](decisions/0002-agents-md-canonical-claude-md-import.md) |
| X2 | No manifesto | Product intent spread across `README.md`, `docs/VISION.md`, `docs/ARCHITECTURE.md` | Added `MANIFESTO.md` |
| X3 | No decision records | No ADR directory; decisions in prose and PR bodies | Added `docs/decisions/` with README, template and ADRs 0001-0008 |
| X4 | No release gate | `V2-ACCEPTANCE-MATRIX.md` self-describes as "not a sign-off"; nothing said what blocks a release | Added `docs/validation/RELEASE-ACCEPTANCE.md` |
| X5 | No issue or PR templates | `.github/` held only `dependabot.yml` and 3 workflows; 0 issues ever opened | Added PR template, two issue forms, `config.yml` routing security privately |
| X6 | No governance page | No statement of who decides, what wins, or what is maintainer-only | Added `docs/GOVERNANCE.md` |
| X7 | No documentation link checking | No link tooling in `scripts/`, `.github/` or `package.json`; PR #78 verified links by hand | Added `scripts/docs-links.mjs` + checks. **It immediately found a real pre-existing defect** — see N1 |
| X8 | No `CODEOWNERS` | Absent from `.github/`, root and `docs/` | **Not added.** Proposed content recorded instead; see M1 and [ADR 0008](decisions/0008-codeowners-and-protections-proposed-only.md) |
| X9 | No upstream Paperclip migration path | `docs/ENGINE.md` covers the pin and engine upgrades, not operator migration from an existing upstream deployment | Recorded as acceptance row `A13` with status `NOT RUN` and flagged as a scope question (M4) |

---

## E. Inconsistencies found in the repository itself

Not caused by the package; found while reconciling.

| # | Inconsistency | Class | Evidence | Action |
|---|---|---|---|---|
| N1 | Broken heading anchor | observed | `docs/E2E.md:12` linked `UPGRADING.md#what-was-verified-for-2026-1023-0`; the heading is `## What was verified for 2026.1023.0`, which GitHub slugs as `what-was-verified-for-202610230` because it strips dots rather than converting them | **Fixed.** Now caught by `scripts/docs-links.mjs` |
| N2 | Four references to a file that is not on `main` | observed | `docs/V2-ACCEPTANCE-MATRIX.md` cites `RELEASE-PLAN.md` in `C1`, `C3`, `C4`, `S11`, including one markdown link. The file exists only at `docs/RELEASE-PLAN.md` on branch `chore/release-plan` (`c549a2f`), proposed in **PR #22**, still open, base `feat/stable-v1-reconcile` | Link markup removed, reference and provenance preserved, dated note added explaining where the file is and what to do if PR #22 lands |
| N3 | "Companies" vs "organizations" | source | `docs/VISION.md` says "companies" throughout; newer documents and `docs/ORGS.md` say "organizations"; both appear in code and commit messages | **Not changed** — touches user-visible strings. Raised as M5 |
| N4 | `docs/ARCHITECTURE.md` marked "Status: draft" | source | Line 3, while the document is cited as authoritative by `README.md` and `docs/README.md` | **Not changed.** Raised as M6 |
| N5 | Broker deployment state | source + intent | `docs/ARCHITECTURE.md` lists `epaperclip-broker` as "(planned on the host)" and the trust model asserts "Only the broker holds the Proxmox token" as present tense | Noted. Bears directly on `A02`/`A06`; both are `BLOCKED` partly for this reason |
| N7 | **The canonical security policy contradicts shipped behaviour about Pin.** `docs/SECURITY.md:77` lists as an enforced control: "Pin never changes anything itself: action tools only propose". `docs/PIN.md:49-60` documents five permission modes, three of which (**Accept edits**, **Auto**, **Bypass permissions**) execute at once, Bypass "deletes included" | source vs source | Verified in both files | **Not changed** — amending an enforcement claim in the security policy is a maintainer decision. Raised as **M9** |
| N8 | **Duplicate accepted-risk IDs in `docs/SECURITY.md`.** `A-12` at lines 203 and 208; `A-13` at 204 and 209; `A-11` out of sequence at 207 | source | `grep` counts two occurrences each of `A-12` and `A-13` | **Not changed.** Raised as **M10**. A namespace table was added to [governance](GOVERNANCE.md#identifier-namespaces) so a citation can at least be disambiguated in prose |
| N9 | **The Router's fallback chain reads as model substitution.** `docs/ROUTER.md:65`: "So Claude Code, which always names a Claude model, is still answered by DeepSeek or a local model when Anthropic isn't connected." The reconciliation — the chain is operator-curated, therefore authorized — is stated in neither `ROUTER.md` nor `AGENTS.md`. `ROUTER.md` is also absent from `docs/README.md` and carries no status label | source vs source | Verified at `docs/ROUTER.md:3`, `:65`, `:79`; zero matches for `ROUTER` in `docs/README.md` | **Not changed.** Raised as **M11**. A contributor reading only `ROUTER.md` could implement automatic provider fallback believing they were compliant |
| N10 | **Contradiction on agent-container egress.** `docs/PROXMOX-SANDBOX.md:58`: "The provider does not restrict the containers' network … anything stricter … is the operator's policy" — against the isolated bridge, the boot firewall and the management-bridge refusal described in `docs/V1-CLEAN-INSTALL.md:17` | source vs source + observed | Verified in both | **Not changed.** Raised as **M12**. A protected-boundary row for container network policy was added to [governance](GOVERNANCE.md#protected-boundaries) |
| N11 | **`docs/VISION.md:20`** says the stock Proxmox UI "stays installed **but hidden**", against `MANIFESTO.md`, `docs/ARCHITECTURE.md:121` ("Unchanged, kept as the emergency console") and `docs/INSTALL.md:3` ("It is never changed"). "Hidden" is never defined | source vs source | Verified in all four | **Partly addressed:** `VISION.md`'s standing is now stated (vision, not authority) in [governance](GOVERNANCE.md#document-standing) and [ADR 0009](decisions/0009-operator-override-and-proposed-decisions.md). The product question is **M13** |
| N12 | **Ceph parity rows marked `done` conflict with the evidence pages.** `docs/PARITY.md` defines `done` as "usable end to end in the console against live Proxmox", while `docs/CLUSTER.md:121-124` says the real Ceph status and OSD-tree shapes have never been seen on real hardware | source vs verified | Verified in both | **Not changed.** Raised as **M14**. This is an honesty-invariant question, not a formatting one |
| N13 | **The kill switch does not stop Pin.** `docs/SAFETY.md:25`: "Agents are paused … Pin and new organization setup are not blocked by it" | source | Verified | Noted. Bears on A09 and A12; no document addresses it when discussing widening Pin's autonomy |
| N14 | **"Only the broker holds the Proxmox token" reads as broader than it is.** `docs/ARCHITECTURE.md:35` says Pin, ePaperclip and agents "cannot reach the hypervisor API directly", while `:119` and `docs/NODE.md:3` describe the host service calling `https://127.0.0.1:8006` as the signed-in user | source | Verified in both | Noted as a wording clarification, not a defect: the broker holds the *token*, the host service uses the *user's ticket*. Both statements are true; the prose does not distinguish them |
| N15 | **Repository-root resolution is not portable in 12 release-critical scripts.** `new URL("../", import.meta.url).pathname` yields `/C:/...` on Windows, which `resolve()` cannot use. Affected: `scripts/package-release.mjs`, `sign-release.mjs`, `sign-worker-release.mjs`, `release-keygen.mjs`, `release-signing.test.mjs`, `build-update-feed.mjs`, `release-notes.mjs`, `gen-notices.mjs`, `engine-lock.mjs`, `parity.test.mjs` (two call sites), `live-engine/host-live.ts` | observed | `git grep 'import.meta.url).pathname' -- scripts` | **Not changed.** These are release-signing and packaging scripts; changing them in a governance PR is out of scope. The two scripts added here use `fileURLToPath` instead. Plausibly related to the Windows failure `docs/validation/README.md` records ("19 passed, 9 failed; its errors included Windows file paths"). Raised as **M15** |
| N6 | Dependabot scope | observed | `.github/dependabot.yml` covers `github-actions` only. The repository has a pnpm workspace, two provider lockfiles (`plugins/proxmox-sandbox`, `plugins/remote-worker`) and `engine/package-lock.json`, none of which are watched; Dependabot **security** updates report `disabled` | Raised as M3 |

---

## F. Unverified

Claims that could not be confirmed. None was asserted as fact anywhere in this work.

| # | Claim | Status | Why |
|---|---|---|---|
| U1 | `@paperclipai/plugin-sdk@2026.1023.0` is the correct published plugin SDK for the pinned engine | **unverified** | The upstream repository landing page (fetched 2026-11-30, HTTP 200) documents a plugin system and sandbox providers but does not name `@paperclipai/plugin-sdk`. `docs.paperclip.ing` was not fetched. The pin is internally consistent: `scripts/worker-fabric-consistency.test.mjs` asserts both providers pin the same SDK at `2026.1023.0` |
| U2 | npm package `paperclipai` metadata (latest version, licence) | **unverified** | `https://www.npmjs.com/package/paperclipai` returned **HTTP 403**. Upstream's README names `paperclipai` as the package to run |
| U3 | Proxmox trademark obligations | **unverified** | No official trademark policy page reachable: `proxmox.com/en/about/company-details/trademark-guidelines` → 404, `/en/about/company-details` → 404, `/en/about/trademark` → 404. `/en/about` and `/en/legal` returned 200 but contain only "Copyright © 2004 - 2026 Proxmox Server Solutions GmbH. All rights reserved." and no trademark clause. The Terms & Conditions PDF was not read. `README.md` and `docs/ARCHITECTURE.md` already assert a trademark constraint; that cautious wording was **left unchanged**, since being careful with a third party's mark is the safe default, but it is not currently backed by a retrievable primary source |
| U4 | Proxmox VE licence | **verified** | `https://pve.proxmox.com/wiki/Main_Page`: "Proxmox VE code is licensed under the GNU Affero General Public License, version 3." Developed by Proxmox Server Solutions GmbH |
| U5 | Whether any CI check is required to merge | **verified negative** | `GET /repos/.../branches/main/protection` → `404 Branch not protected`; `GET /repos/.../rulesets` → `[]`, both on 2026-11-30 |
| U6 | The 15 open PRs' current mergeability and content beyond metadata | **partially verified** | Titles, state, base and head read via the API; PR #22's branch content read from `origin/chore/release-plan`. Other branches were not reviewed in depth and none was modified |

### Inaccessible material

Listed rather than guessed, as required.

| Item | Why inaccessible |
|---|---|
| **The local docs-only governance precursor** referred to in the task brief | **Not on GitHub.** Every one of the 105 remote branches was scanned for `MANIFESTO.md`, `AGENTS.md`, `CLAUDE.md` and `docs/decisions/`: zero matches. No part of that work was reviewed, and nothing here should be read as reconciling against it |
| `OpenSourcx/papercliped-connect`, `OpenSourcx/papercliped` | Separate repositories, outside this session's GitHub scope. `docs/V2-ACCEPTANCE-MATRIX.md` rows `C5`-`C7`, `C20`, `S3`, `S4`, `S8`, `X1`, `X2` depend on them and are reported as that matrix recorded them |
| The V2 customer-test brief | `docs/V2-ACCEPTANCE-MATRIX.md` states its own author could not obtain it: "The V2 brief's own text was not available to this agent (not in either repo, `/project/inbox` or `.agents`)". Still unavailable. `C1`-`C20` therefore remain derived, not authoritative |
| `/project/papercliped` @ `41bc270`, `/project/papercliped-connect` @ `5e1d012`, `/project/inbox`, `.agents` | Local paths cited by `V1-COMPLETENESS.md` §4; not present in this container |
| GitHub collaborator list | `GET /repos/.../collaborators` → **403**, blocked by the environment's API proxy. This is why `CODEOWNERS` was not written |
| `npmjs.com/package/paperclipai` | HTTP 403 |
| Proxmox trademark policy, Proxmox T&C PDF | 404 / not fetched |
| Real Proxmox host | No disposable host in this session, and running an integrated lab was out of scope. No acceptance row was executed |

---

## G. Maintainer decisions required

Nothing below was decided or applied here.

| # | Decision | Why it needs a maintainer | Reference |
|---|---|---|---|
| M1 | Confirm maintainer handles and place `.github/CODEOWNERS` | GitHub requires code owners to have **write** access; the collaborator list is unreadable here, and an unknown user silently assigns no owner | [ADR 0008](decisions/0008-codeowners-and-protections-proposed-only.md), [governance](GOVERNANCE.md#ownership-and-review) |
| M2 | Apply the proposed ruleset for `main` and enable private vulnerability reporting | Owner/admin only. `main` has been unprotected since at least 2026-11-08 (`S11`), and with no private intake channel the policy in `docs/SECURITY.md` has no working route | [governance](GOVERNANCE.md#proposed-repository-settings) |
| M3 | Decide Dependabot and secret-scanning scope | Security updates, secret scanning and push protection all report `disabled`; four dependency manifests are unwatched | N6 |
| M4 | Declare what upstream Paperclip migration is promised | `A13` cannot pass until the supported scope says what is supported. Legitimate answers include "none" | `A13` |
| M5 | Resolve "companies" vs "organizations", and the `VISION.md` / `MANIFESTO.md` boundary | Touches user-visible strings and product identity | N3, D4 |
| M6 | Decide whether `docs/ARCHITECTURE.md` remains "draft" | It is cited as authoritative while labelled draft | N4 |
| M7 | Accept or reject ADRs 0001-0008 | All eight are `proposed`. An agent may author but not approve | [decisions](decisions/README.md) |
| M8 | Decide the disposition of the 15 open PRs, especially #22 (release plan) and #29 ("needs owner product approval") | #22 holds the file four merged rows cite; #29 is marked as needing product approval by its own author | N2 |
| ~~M9~~ | ~~**Reconcile `docs/SECURITY.md`'s Pin claim with `docs/PIN.md`'s permission modes**~~ | **DECIDED 2026-12-01 by Miah** — [ADR 0012](decisions/0012-mode-choice-is-the-hard-gate.md), accepted. A human's explicit choice between Assistant Mode and Agent Mode is the hard gate on Pin execution: Assistant Mode may advise or propose but not execute; Agent Mode executes only within authority already granted, enforced independently of the console; nothing self-selects, self-escalates or falls back silently to a more privileged mode; a missing or unreadable selection denies. The choice is a gate, not a grant, and does not remove action-specific protections. **One part remains open as M16.** | N7 |
| **M16** | **Decide which high-impact actions require their own approval inside Agent Mode**, and amend `docs/SECURITY.md`'s Pin row accordingly | Carved out of M9 by the maintainer and deliberately left open. ADR 0012 settles *whether* Pin may execute, not *which* actions still ask. Where `docs/PIN.md`'s per-action table and `docs/SECURITY.md` differ, the difference is preserved and visible in both. The security row's wording and its test references also need a maintainer edit **plus** verification that the referenced tests cover the mode behaviour — neither is asserted here | N7 |
| M10 | **Fix the duplicate `A-12` / `A-13` accepted-risk IDs** | An accepted-risk citation is currently ambiguous | N8 |
| M11 | **Decide and document what makes a model or provider "authorized"**, and reconcile `docs/ROUTER.md`'s fallback chain with the no-substitution invariant | `A03`'s pass condition requires a disallowed model to fail closed; no document names the enforcement point, and `ROUTER.md` describes behaviour that reads as substitution. Also: add `ROUTER.md` to `docs/README.md` and give it a status label | N9 |
| M12 | **Reconcile `docs/PROXMOX-SANDBOX.md`'s "does not restrict the containers' network" with the isolated bridge**, and document the supported way to permit one internal host | The first can be read as licence to widen egress; and an operator with a real need has no sanctioned path | N10 |
| M13 | **Decide whether the stock console is "hidden" or "unchanged"**, and define what hidden would mean | `docs/VISION.md` and the manifesto disagree, and the difference is an invariant (independent recovery) | N11 |
| M14 | **Re-grade or re-evidence the Ceph parity rows marked `done`** | `PARITY.md`'s definition of `done` is not met by the evidence `docs/CLUSTER.md` records | N12 |
| M15 | **Decide whether to make the release scripts' repository-root resolution portable** | 12 release-critical scripts use `URL.pathname`, which breaks on Windows; may explain the recorded Windows script failures. Touching release signing and packaging needs maintainer sign-off | N15 |

---

## H. How these were found

Rows N7–N14 and M9–M14 were not found by reading the documents in order. They surfaced from six
independent, read-only comprehension exercises, each given one realistic issue and no other context, run
against the governance set added here. All six reached the correct answer; between them they found nine
defects in the documents this work added — all fixed, see
[ADR 0009](decisions/0009-operator-override-and-proposed-decisions.md) — and ten pre-existing ones, recorded
above rather than quietly patched.

Full results, including the issues used and what each session concluded, are in
[the comprehension report](validation/AGENT-COMPREHENSION-2026-11-30.md). Every claim an exercise made was
independently verified before being recorded here; one (N9's missing enforcement point, M11) is recorded as a
question rather than a finding because it rests on an agent's negative search result that was not
re-verified.

## I. Follow-up pass, 2026-11-30

A maintainer review of the first two commits asked for six focused corrections. All were made on the same
branch and draft PR. Three were defects in this work:

| # | Defect | Resolution |
|---|---|---|
| F1 | **An artificial circular prerequisite.** `A03`'s prerequisite list named `A04`, while `A04`'s scenario said the environment "executes" — which, read as needing a real model, needs `A03`. Each gate would have waited for the other | **Removed, without weakening either.** `A04` is exercised with a stand-in harness, which is already this project's practice and on record (`C12`: "Only a stand-in `claude` program ran"; `C17`: "Agent CLI was a stand-in"); `A03` is exercised at the routing layer. Both still require their own real prerequisite. The fully integrated combination is `C12` at G3. See [the acyclicity note](validation/ACCEPTANCE-PROCEDURES.md#no-circular-prerequisite); a check asserts it and cannot pass vacuously |
| F2 | **"Model Orc" was framed too strongly as naming nothing.** The observation was accurate; the inference discarded a deliberate roadmap item because its label did not match a directory name | **Corrected.** "Model Orc" is the project label for *completing and verifying* the model orchestration path — a roadmap item, not a second orchestrator. [ADR 0010](decisions/0010-model-orc-label-and-gate-sequencing.md) supersedes [ADR 0005](decisions/0005-model-routing-and-acp-terminology.md), which is kept with a forward link as the rules require. Completion is now distinguished from verification, ACP container setup/lifecycle remains an explicit prerequisite in its own right, both gates sit ahead of integrated testing, and component qualification is distinguished from full lab acceptance |
| F3 | **Row `D1` was decided too narrowly.** The code map in `docs/README.md` answers "where do I start?"; it is not a repository map | **Revised.** [docs/REPOSITORY-MAP.md](REPOSITORY-MAP.md) created at a flat path with the current tree, component boundaries and state ownership, functional owners stated separately from unverified GitHub handles, and the migration map moved out of `docs/GOVERNANCE.md`. [ADR 0011](decisions/0011-dedicated-repository-map.md). No document was moved |

The other three were additions rather than corrections: per-row runnable procedures for `A01`–`A15`
([acceptance procedures](validation/ACCEPTANCE-PROCEDURES.md)); contributor warnings at the three places
where a document contradicts the new policy ([PIN.md](PIN.md) → M9, [ROUTER.md](ROUTER.md) → M11,
[SECURITY.md](SECURITY.md) → M9 and M2); and portability plus a sharper statement of what the checks are
([governance § what these checks are, and are not](GOVERNANCE.md#what-these-checks-are-and-are-not)).

The warnings state verified current behaviour against the proposed requirement and point at the maintainer
decision. **They resolve nothing**, change no setting, and alter no enforcement claim — the contested rows
and sections are left exactly as they were.

## J. Maintainer decision recorded, 2026-12-01

`M9` was decided by Miah and recorded as
[ADR 0012](decisions/0012-mode-choice-is-the-hard-gate.md), **accepted** — the first accepted record in this
repository, and the first time the authority order's "architecture and **accepted** decision records" tier
has anything in it.

**The decision.** A human's explicit choice between Assistant Mode and Agent Mode is the hard gate on
whether Pin may execute an infrastructure change. Assistant Mode may advise or propose but not execute.
Agent Mode may execute only within authority already granted, enforced independently of the UI. Pin, model
output, an automation, a connected app or another agent may not opt itself in, change the mode, acquire
privileges or fall back silently to a more privileged mode, and a missing, invalid or unreadable selection
denies execution rather than resolving to the more capable mode. The choice is a gate on execution, not a
grant of authority: it is not root, and it does not remove the action-specific protections that apply inside
Agent Mode.

**Aligned:** [MANIFESTO.md](../MANIFESTO.md#pin-is-a-governed-infrastructure-operator) (a strengthening,
approved by the named maintainer, consistent with the manifesto's own amendment rule);
[AGENTS.md](../AGENTS.md) MUST and MUST NOT; [PIN.md](PIN.md) and [SECURITY.md](SECURITY.md) notices;
`A09` and `A07` pass conditions and procedures, with defensive coverage of no selection, unauthorized
selection, allowed transitions, scope, revocation and audit evidence; and checks that assert the gate stays
stated and stays a gate rather than a grant.

**Deliberately left open and visible:** `M16` — which high-impact actions require their own approval inside
Agent Mode, and the consequent edit to `docs/SECURITY.md`'s Pin row. Where that policy's row and
`docs/PIN.md`'s per-action table differ, the difference is preserved in both documents rather than resolved.
`M11` (model and provider fallback) and `M4` (migration scope) are untouched.

**Not asserted:** that the code enforces any of this. ADR 0012 states the policy the implementation is
reviewed against; whether it holds is `A09` (`BLOCKED`) and `A07`, and no acceptance status changed.

## K. What this work did not do

- No merge, no release, no tag, no publish.
- No repository setting, protection, ruleset or security feature changed.
- No deploy, no lab run, no acceptance row executed, no host touched.
- No runtime code changed. The only non-documentation additions are two check scripts and a workflow;
  the only runtime-adjacent edit is one corrected Markdown anchor in `docs/E2E.md`.
- No existing document deleted or moved, and no dated evidence rewritten.
