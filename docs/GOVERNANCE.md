# Governance

How authority, ownership and exceptions work in this repository. This page is operational; the invariants it
serves are in [the manifesto](../MANIFESTO.md).

Status note: everything on this page that describes a *repository setting* (branch protection, rulesets,
code owners, private vulnerability reporting) is **proposed** unless this page says it was verified active on
a stated date. Writing a rule in YAML does not make it enforced.

## Who decides what

| Role | Authority |
| --- | --- |
| Maintainer | Approves changes to invariants, trust boundaries, upstream pins, release scope and repository settings. Approves ADRs. Approves releases. |
| Contributor (human or agent) | Proposes changes, supplies evidence, records ADRs as `proposed`. May not self-approve anything in the maintainer column. |
| Security reviewer | A maintainer designated for a change that touches a trust boundary. Reviews before merge. |
| Release approver | A maintainer. Release approval is separate from merge approval. |

An agent may author an ADR, a policy check or a manifesto amendment. It may not accept one.

## What wins in a conflict

The order is defined once, in [AGENTS.md](../AGENTS.md#authority-and-conflict-handling), and applies to
humans and agents alike:

> law and upstream licence obligations → manifesto invariants → security → architecture and accepted
> decisions → release acceptance → roadmap sequencing → the authorized task

Two further rules:

- **More specific may tighten, never loosen.** A nested instruction file, a component README or a task brief
  may add detail or impose a stricter requirement for its scope. It may not create an exception.
- **One canonical source per subject.** Where a second document would restate authority, it links instead.
  `CLAUDE.md` imports `AGENTS.md`; the root `SECURITY.md` points at `docs/SECURITY.md`; `docs/README.md`
  navigates rather than rules.

That last rule exists for a mechanical reason as well as a human one. Claude Code concatenates every memory
file it discovers rather than letting one override another, and its own documentation warns that "if two
instructions contradict each other, Claude may pick one arbitrarily"
([Claude Code memory](https://code.claude.com/docs/en/memory)). Two files that both claim to be the rule are
therefore a real failure mode, not a tidiness problem.

## Agent instruction layout

| Path | Role |
| --- | --- |
| [`AGENTS.md`](../AGENTS.md) | Canonical. The open [AGENTS.md](https://agents.md/) convention; read natively by many agents. |
| [`CLAUDE.md`](../CLAUDE.md) | A supported import (`@AGENTS.md`) so Claude Code loads the same text. |
| nested `AGENTS.md` / `CLAUDE.md` / `.claude/rules/*.md` | Optional, scoped, stricter-or-supplemental only. None exist today. |

Why both files rather than one: Claude Code reads `AGENTS.md` natively only *when there is no `CLAUDE.md`* at
or above the working directory, and reads "Your `CLAUDE.md` files only" when both exist, unless the project
instructions setting is changed. A `CLAUDE.md` whose body is `@AGENTS.md` is the documented import route and
keeps one source of truth under either setting. Imports resolve relative to the importing file and nest to a
maximum of four hops. A symlink would also work but Claude Code's Edit and Write tools refuse to write
through one, so the import is preferred.

Under the AGENTS.md convention, "the closest `AGENTS.md` to the edited file wins; explicit user chat prompts
override everything." This repository's stricter-only rule for nested files is deliberately narrower than
that default, so that a subtree cannot acquire an exception by being closer to the code.

## Ownership and review

Ownership is recorded in the code map in [docs/README.md](README.md#code-map), which is the current source of
truth for "who should look at this".

**Code owners are proposed, not active.** GitHub requires that "The people you choose as code owners must
have write permissions for the repository"
([about code owners](https://docs.github.com/articles/about-code-owners)), and the collaborator list for this
repository could not be read from the environment this proposal was prepared in. Guessing handles would
produce a file that silently assigns no owner — GitHub skips invalid lines and assigns no owner for an
unknown user. The proposed content is therefore recorded here for a maintainer to place at `.github/CODEOWNERS`
once the handles are confirmed:

```
# Proposed. Replace @OWNER-HANDLE / @TEAM with accounts that have write access before committing.
# GitHub: last matching pattern wins; `!` negation is unsupported; paths are case sensitive.

*                                   @OWNER-HANDLE

# Governance and product identity
/MANIFESTO.md                       @OWNER-HANDLE
/AGENTS.md                          @OWNER-HANDLE
/CLAUDE.md                          @OWNER-HANDLE
/docs/GOVERNANCE.md                 @OWNER-HANDLE
/docs/decisions/                    @OWNER-HANDLE

# Trust boundaries — security review required
/docs/SECURITY.md                   @OWNER-HANDLE
/services/host-broker/              @OWNER-HANDLE
/services/epaperclip/src/access/    @OWNER-HANDLE
/plugins/                           @OWNER-HANDLE

# Release and supply chain
/.github/workflows/                 @OWNER-HANDLE
/scripts/sign-release.mjs           @OWNER-HANDLE
/scripts/publish-apt.sh             @OWNER-HANDLE
/deploy/                            @OWNER-HANDLE
/engine/                            @OWNER-HANDLE
```

Note for whoever applies it: a `CODEOWNERS` file by itself only requests reviews. Making code-owner review a
merge requirement needs a branch protection rule or a ruleset in addition.

## Protected boundaries

Changes in these areas require a security review and an ADR, and may not be made by an agent acting alone:

Not on this list, and so needing an ADR but not a security review: the harness transport lane (ACP versus
direct command line). It is a public-interface and release-scope choice, not a trust boundary — but changing
it for all agents reverses documented, user-chosen behaviour and therefore still needs a recorded decision.


| Boundary | Why |
| --- | --- |
| The Proxmox token holder (`services/host-broker/`) | Sole holder of hypervisor credentials. |
| Authentication, sessions and access policy (`services/epaperclip/src/access/`, sign-in paths) | Decides who anyone is. |
| Resource-group definition and enforcement | The isolation boundary between organizations. |
| Model and provider selection | Unauthorized substitution is an invariant breach. |
| Pin's mode gate — how Assistant/Agent Mode is selected, stored, enforced and revoked | The hard gate on whether Pin may execute at all ([ADR 0012](decisions/0012-mode-choice-is-the-hard-gate.md), accepted). Widening it, letting anything self-select, or resolving an ambiguous selection upward is an invariant breach. Which actions still need their own approval inside Agent Mode is open: `M16`. |
| Sandbox and worker providers (`plugins/`) | Where agent code actually executes. |
| Agent container network policy (the isolated bridge and its firewall) | The egress boundary for agent workloads. Note the documentation conflict recorded as M12. |
| The upstream engine pin (`engine/`) | Compatibility set; moves only on a qualified upgrade. |
| Release signing, the APT repository and the update feed (`scripts/`, `deploy/`, `.github/workflows/release.yml`) | Supply chain. |
| Vault and secret handling | Secret exposure. |

## Maintainer-only exceptions

An exception is a documented, scoped, time- or version-bounded deviation. It requires an ADR with status
`accepted`, a named approving maintainer, the security implication, and the condition that ends it.
[docs/SECURITY.md](SECURITY.md) already keeps an "Accepted, with reasons" section; exceptions belong there or
in an ADR that it links.

**Exceptions operate below the invariant line.** They can cover an architecture contract, a default, a scope
boundary or a process step. They **cannot** cover a [manifesto](../MANIFESTO.md#non-negotiable-principles)
invariant: there is no scoped, temporary or bounded form of "host fallback is allowed this once". Changing
an invariant is an *amendment* to `MANIFESTO.md`, which that document already says requires explicit
maintainer approval and a recorded decision. See
[ADR 0009](decisions/0009-operator-override-and-proposed-decisions.md).

No contributor — and no agent — may create an exception by implementing one.

## Document standing

| Document | Standing |
| --- | --- |
| [MANIFESTO.md](../MANIFESTO.md) | Invariants. Amendable only by a maintainer-approved ADR. |
| [docs/SECURITY.md](SECURITY.md) | Mandatory controls. |
| [docs/ARCHITECTURE.md](ARCHITECTURE.md) and `accepted` ADRs | Implementation contracts. |
| [docs/validation/RELEASE-ACCEPTANCE.md](validation/RELEASE-ACCEPTANCE.md) | What counts as proof. |
| [docs/ROADMAP.md](ROADMAP.md) | Sequencing and gates. |
| `proposed` ADRs | Reasoning, not authority. Cite the argument, not a settled answer. |
| [docs/VISION.md](VISION.md) | **Product vision, not authority.** Outside the order above. It may describe intentions the current invariants do not permit; where it conflicts with the manifesto, the manifesto wins. It should not be cited as a specification, although [docs/PLAN-PAPERCLIP-PARITY.md](PLAN-PAPERCLIP-PARITY.md) currently calls it "the product spec" — an inconsistency recorded as a maintainer decision. |
| Dated handoffs, plans, ledgers, evidence pages | Historical record. Evidence of what was true on a date, not a current rule. |

## Security review routing

Report suspected vulnerabilities privately, following [docs/SECURITY.md](SECURITY.md). Do not open a public
issue, and do not put exploit detail or secrets in a PR.

GitHub private vulnerability reporting was **verified disabled** for this repository on 2026-11-30
(`GET /repos/OpenSourcx/papercliped-engine/private-vulnerability-reporting` → `{"enabled": false}`), which
matches the open item `docs/SECURITY.md` already records under "Needs the owner". Until a maintainer enables
it, this repository has no private intake channel, and that is a release-relevant gap rather than a
documentation gap. Only owners and administrators can enable it, under
**Settings → Advanced Security → Private vulnerability reporting**.

## Proposed repository settings

Recorded so a maintainer can apply and verify them. **None of these were applied by the change that added
this page**, and no setting was altered. Verified state as of 2026-11-30:

| Setting | Verified state (2026-11-30) | Proposed |
| --- | --- | --- |
| Branch protection on `main` | Absent. `GET /repos/.../branches/main/protection` → 404 "Branch not protected". | A ruleset targeting `main` (below). |
| Rulesets | None. `GET /repos/.../rulesets` → `[]`. | As below. |
| Private vulnerability reporting | Disabled. | Enable. |
| Secret scanning | Disabled. | Enable, with push protection. |
| Dependabot security updates | Disabled. | Enable. Version updates for `github-actions` are already configured in [dependabot.yml](../.github/dependabot.yml). |
| Code owners | No `CODEOWNERS` file. | See above, after confirming handles. |

Proposed ruleset for `main` — require a pull request before merging; require the checks
`checks`, `deploy-simulation` (both from [ci.yml](../.github/workflows/ci.yml)) and `governance`
(from [governance.yml](../.github/workflows/governance.yml)) to pass; block force pushes; restrict
deletions. Keep an agreed recovery
path: if a bypass actor is configured, record who and why, because a bypass actor can merge without the
rules and GitLab's equivalent documentation is blunt that such actors "can skip merge request approval
rules, Code Owners included".

This repository already carries the long-standing open item `S11 Branch protection on main` in
[docs/V2-ACCEPTANCE-MATRIX.md](V2-ACCEPTANCE-MATRIX.md), recorded as a 404 on 2026-11-08. It was still a 404
on 2026-11-30. Its status is unchanged: blocked on owner action.

## Identifier namespaces

Three `A`-prefixed namespaces exist and are easy to confuse. Always write them as shown:

| Written | Means | Lives in |
| --- | --- | --- |
| `A01`–`A15` | A mandatory release-acceptance row | [release acceptance](validation/RELEASE-ACCEPTANCE.md) |
| `A-01`–`A-15` | An accepted risk | [docs/SECURITY.md](SECURITY.md), "Accepted, with reasons" |
| `ADR 0001`–`0009` | A decision record | [docs/decisions/](decisions/README.md) |

`docs/SECURITY.md` currently has duplicate `A-12` and `A-13` entries and an out-of-sequence `A-11`, so an
accepted-risk citation is presently ambiguous. Recorded as M10.

## Terminology

| Term used in planning material | Term used in this repository | Note |
| --- | --- | --- |
| Environment group | **Resource group** | Same concept. `resource group` is the implemented and documented term; `environment group` appears nowhere in the codebase. Use "resource group". |
| Model Orc | **Model routing** (`packages/task-router`, `packages/model-eval`, `services/epaperclip/src/task-router-*.ts`, internally "Jev") | Routing and model-selection components that exist today. Not a second orchestrator, which this project has explicitly decided against. Distinct again from the **Router** ([docs/ROUTER.md](ROUTER.md)), which fronts model connections and walks an operator-curated fallback chain; see M11. |
| ACP container lifecycle | **ACP lane** plus **agent containers** | Two separate things. ACP is the Agent Client Protocol lane for talking to a harness; agent containers are the Proxmox LXC lifecycle. See [ADR 0005](decisions/0005-model-routing-and-acp-terminology.md). |

## Document map and migration

Documentation in this repository is **flat under `docs/`**. A nested proposal
(`docs/architecture/`, `docs/security/`, `docs/development/`) was considered and not adopted; see
[ADR 0003](decisions/0003-keep-flat-docs-layout.md). No existing document was moved, so no inbound link
broke, and no redirect was needed.

If you were handed a plan that references the nested paths, this is the mapping:

| Proposed path | Actual canonical path |
| --- | --- |
| `docs/architecture/ARCHITECTURE.md` | [docs/ARCHITECTURE.md](ARCHITECTURE.md) |
| `docs/security/SECURITY.md` | [docs/SECURITY.md](SECURITY.md) |
| `docs/development/ROADMAP.md` | [docs/ROADMAP.md](ROADMAP.md) |
| `docs/development/REPOSITORY-MAP.md` | [docs/README.md](README.md#code-map) |
| `docs/validation/RELEASE-ACCEPTANCE.md` | [docs/validation/RELEASE-ACCEPTANCE.md](validation/RELEASE-ACCEPTANCE.md) — adopted at the proposed path |
| `docs/decisions/README.md` | [docs/decisions/README.md](decisions/README.md) — adopted at the proposed path |

## Enforcement

Reviewable checks live in [`scripts/governance-checks.test.mjs`](../scripts/governance-checks.test.mjs) and
[`scripts/docs-links.mjs`](../scripts/docs-links.mjs). They follow the repository's existing
`scripts/*.test.mjs` convention, so `pnpm test:scripts` picks them up automatically and they already run
inside [CI](../.github/workflows/ci.yml). A separate read-only
[governance workflow](../.github/workflows/governance.yml) runs the same two checks with no dependency
install, so a documentation-only pull request gets an answer in seconds and there is a named check to
require.

What they check:

| Check | What it asserts |
| --- | --- |
| Documentation links | Every relative link and heading anchor in tracked Markdown resolves, using GitHub's own slug rules. |
| Authority documents | The canonical files exist at their canonical paths. |
| Agent-instruction consistency | `CLAUDE.md` imports `@AGENTS.md` outside a code fence, defers to it, stays thin, and states no rules of its own. |
| Security policy | The root file points at `docs/SECURITY.md`, stays a signpost, and the canonical policy keeps its reporting section. |
| Agent instruction content | `AGENTS.md` keeps its required sections and still forbids host fallback, unauthorized model substitution, faking a green run, self-granted exceptions and a second orchestrator. |
| Manifesto | The durable commitment and each named invariant are present, and dated progress is routed elsewhere. |
| Decision records | The index matches disk both ways, numbers are unique, every status is in the vocabulary, required sections exist, and an `accepted` record names its approving maintainer. |
| Release acceptance | `A01`-`A15` each appear once in order, every status is one of the four words, every row cites what it subsumes, every `PASS` names its environment class, and the blocking rule is still stated. |
| Workflow least privilege | No `pull_request_target`; every workflow has a top-level `permissions` block that grants no write; every third-party action is pinned to a full 40-character commit SHA; checkout never persists credentials. |
| Terminology | `environment group` is not reintroduced outside the mapping table. |
| Nested instructions | Any nested `AGENTS.md`/`CLAUDE.md` states that it only tightens or supplements, and grants no exception. |

| Acceptance procedures | Every row links to its own procedure section, and each procedure carries prerequisites, steps, evidence, failure conditions and a security boundary. |
| Prerequisite acyclicity | `A03` and `A04` do not name each other as prerequisites. |
| Roadmap intent | The Model Orc label, the completion-versus-verification distinction and the no-second-orchestrator commitment are all still stated. |
| Repository map | The map exists and carries the tree, boundaries, the ownership distinction and the migration table. |

The link check found a real pre-existing defect on its first run: `docs/E2E.md` linked a heading anchor in
`docs/UPGRADING.md` that GitHub does not generate, because GitHub strips dots from headings rather than
converting them to hyphens. It is fixed, and the check now prevents the class.

### What these checks are, and are not

| | Lint-grade checks (what exists) | Review and ruleset enforcement (what does not) |
| --- | --- | --- |
| What it does | Reads this repository's own files and fails a job when a document, link, identifier or workflow permission has drifted | Decides whether a change may be merged |
| Where it runs | `pnpm test:scripts` locally, and the `checks` and `governance` jobs in CI | A branch ruleset or branch protection rule, plus `CODEOWNERS` for owner review |
| Status | **Active.** Verified green at the head of this branch | **Not configured.** `main` verified unprotected and rulesets `[]` on 2026-11-30; no `CODEOWNERS` file |
| What a green run proves | The documents are internally consistent and the workflow permissions have not regressed | Nothing — it is not a gate |
| What it cannot prove | That any security control works; that any acceptance row passes; that a boundary is enforced at runtime | — |

So: a check defined in YAML proves a job runs. Only a ruleset or branch protection makes it **required** to
merge, and only a `CODEOWNERS` file **plus** a protection rule makes code-owner review mandatory — GitHub's
own documentation is explicit that `CODEOWNERS` alone requests reviews rather than requiring them. Until a
maintainer configures those, every check here is advisory, and nothing in this governance set gates a merge.

These checks are also not evidence for any acceptance row. They run at the `unit` environment class, which
[the contract](validation/RELEASE-ACCEPTANCE.md#status-vocabulary) states can never qualify a row.
