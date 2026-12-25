# Upstream practice review, 2026-11-30

Primary sources consulted while designing this repository's governance, what each actually says, and why a
practice was adopted, adapted or rejected here.

Outside material is **evidence, not authority**. Nothing below overrides
[the manifesto](../MANIFESTO.md) or [security](SECURITY.md). Every practice was adapted to this
repository rather than copied, and where a source could not be retrieved that is stated instead of guessed.

Fetch dates: all 2026-11-30.

---

## 1. Agent instructions: root and scoped

**Source:** <https://agents.md/> — the AGENTS.md format, which the page states is "stewarded by the Agentic
AI Foundation under the Linux Foundation", with a spec repository at
<https://github.com/agentsmd/agents.md>.

What it says:

- Canonical filename `AGENTS.md`, "at the root of the repository". No required fields: "AGENTS.md is just
  standard Markdown."
- Nested files: "Place another AGENTS.md inside each package. Agents automatically read the nearest file in
  the directory tree, so the closest one takes precedence." The FAQ puts it bluntly: "The closest AGENTS.md
  to the edited file wins; explicit user chat prompts override everything."
- Separation of concerns: "README.md files are for humans", while AGENTS.md carries "the extra, sometimes
  detailed context coding agents need".
- It lists a long roster of agents that read it, including Codex, Jules, Factory, Aider, goose, opencode,
  Zed, Cursor, Gemini CLI, Copilot's coding agent and Windsurf.

**Adopted:** `AGENTS.md` at the root as the canonical source, and the README/AGENTS split — this repository
already keeps `README.md` task-oriented for humans after PR #78, so the split was a natural fit.

**Adapted, deliberately narrowed:** "closest file wins" is a sensible default for build commands and style,
but it is the wrong default for authority. Under it, a subtree could acquire a security exception simply by
placing a file nearer the code. [AGENTS.md](../AGENTS.md#authority-and-conflict-handling) therefore allows a
nested file to *tighten or supplement only*, never to weaken an invariant or grant an exception, and
`scripts/governance-checks.test.mjs` asserts that any nested file says so and contains no exception
language.

**Why it fits:** this repository has 359 commits authored by Claude, 34 by Claude Code, 28 by OpenCode and 1
by Codex, and `V1-COMPLETENESS.md` §5 documents one lead agent plus four bounded subagent lanes in separate
worktrees. More than one agent family works here, so a single-vendor instruction file would have been
inadequate.

---

## 2. Claude Code imports and the two-file problem

**Source:** <https://code.claude.com/docs/en/memory> (the documented home of Claude Code memory; the older
`docs.claude.com/en/docs/claude-code/memory` path 301-redirects there).

What it says:

- Project memory is `./CLAUDE.md` or `./.claude/CLAUDE.md`; user memory `~/.claude/CLAUDE.md`; project-local
  `./CLAUDE.local.md`, which should be gitignored; managed policy at
  `/etc/claude-code/CLAUDE.md` on Linux and WSL.
- Import syntax is `@path/to/import`. "Relative paths resolve relative to the file containing the import,
  not the working directory." Imports nest to "a maximum depth of four hops", and are skipped inside code
  spans and fenced code blocks.
- `AGENTS.md` is read natively (Claude Code v2.1.277 or later): "Claude Code can read `AGENTS.md` as your
  project instructions, so a repository already set up for other coding agents works without adding a
  `CLAUDE.md`, an import, or a setting." **But**: "By default, Claude reads `AGENTS.md` only when you have no
  `CLAUDE.md` in your working directory or above it", and when both exist it reads "Your `CLAUDE.md` files
  only".
- Discovered files are "concatenated into context rather than overriding each other", and "if two
  instructions contradict each other, Claude may pick one arbitrarily".
- Subdirectory files load on demand "once Claude reads, writes, or edits another file in that subdirectory".
- A symlink (`ln -s AGENTS.md CLAUDE.md`) is possible, but the page warns that Edit and Write "refuse to
  write through a symlink", and a Windows clone may get a plain-text file.

**Adopted:** a one-line `CLAUDE.md` containing `@AGENTS.md`. This is the documented import route; it
survives either setting of the project-instructions option, costs nothing extra in context because imported
files load with their importer, and uses one of the four available hops.

**Rejected:** the symlink (Edit/Write refusal, Windows), and duplicating the text into both files.

**Why it matters beyond tidiness:** "Claude may pick one arbitrarily" turns two competing instruction files
into a correctness bug, not an aesthetic one. That single sentence is the strongest argument for the
one-canonical-source rule in [governance](GOVERNANCE.md#what-wins-in-a-conflict), and it is why the check
suite asserts `CLAUDE.md` stays thin and carries no `MUST` of its own. The documented behaviour that imports
inside code fences are inert is also why the check requires the `@AGENTS.md` line to be outside a fence — a
fenced import would look right and do nothing.

---

## 3. Architecture decision records

**Source:** <https://github.com/home-assistant/architecture>, template at
<https://github.com/home-assistant/architecture/blob/master/EMPTY-ADR.md>, records under
<https://github.com/home-assistant/architecture/tree/master/adr>, plus
`.adr-dir` containing the single line `adr`.

What it says and shows:

- The repository's stated purpose: "Repo to discuss Home Assistant architecture." Process: "For each topic
  you want to discuss, create a new discussion here", and "If a decision is made, it is recorded as an
  Architecture Decision Record and stored in the ADR folder".
- Filenames follow `NNNN-kebab-case-title.md` — `0001-record-architecture-decisions.md` through
  `0022-integration-quality-scale.md` were observed, including `0008-code-owners.md` and
  `0021-YAML-integration-configuration-deprecation-policy.md`.
- The template's sections are: numbered title, `Date`, `## Status`, `## Context`, `## Decision`,
  `## Consequences`.

**Adopted:** numbered immutable files in one directory, kebab-case titles, and the Status/Context/Decision/
Consequences skeleton. Also adopted: the practice of ADR 0001 being the decision to keep ADRs, which gives
the convention a self-documenting origin.

**Adapted, with two deliberate departures:**

1. **The template's `## Status` default is `Accepted`.** That is wrong for this repository, where an agent
   may author a record but not approve one. Our template defaults to `proposed`, restricts status to
   `proposed` / `accepted` / `superseded` / `rejected`, and the check suite fails an `accepted` record that
   still reads "Approving maintainer: _none yet_".
2. **Home Assistant documents no superseding rule** — nothing in the README, the template, ADR 0001 or
   ADR 0022 says how a decision is replaced. Since the governance standard here requires superseding rather
   than erasing history, our README states it explicitly: a changed decision is superseded by a new record,
   with the old one kept and relinked.

**Added for this project:** `## Alternatives considered`, `## Security implications`, `## Acceptance IDs` and
`## Migration and recovery`. The security and acceptance sections exist because this repository's decisions
are mostly about trust boundaries and about what counts as proof.

**Rejected:** running the process in GitHub Discussions. It suits Home Assistant's scale; this repository
has had zero issues opened and no discussions in use, so in-tree records are the only durable option.

---

## 4. Ownership

**Sources:** <https://github.com/kubernetes/community/blob/master/contributors/guide/owners.md>;
<https://docs.github.com/articles/about-code-owners>;
<https://docs.gitlab.com/user/project/codeowners/> and
<https://docs.gitlab.com/user/project/codeowners/reference/>.

**Kubernetes `OWNERS`.** Per-directory YAML files; "This file applies to everything within the directory,
including the OWNERS file itself, sibling files, and child directories." Keys are `approvers`, `reviewers`,
`labels`, `options` (whose only sub-key `no_parent_owners` excludes parent files), `emeritus_approvers` and
`filters`. It separates two roles: "**Reviewers** look for general code quality, correctness, sane software
engineering, style" versus "**Approvers** look for holistic acceptance criteria, including dependencies with
other features, forwards/backwards compatibility, API and flag definitions". The stated rationale is
scaling and expertise: "The velocity of a project that uses code review is limited by the number of people
capable of reviewing code. The quality of a person's code review is limited by their familiarity with the
code under review." `OWNERS_ALIASES` sits at the repository root, and aliases are preferred over GitHub
Teams "because changes to GitHub Teams are not publicly auditable".

**GitHub `CODEOWNERS`.** Locations are `.github/`, root or `docs/`, searched "in that order", first found
wins. Precedence: "Order is important; the last matching pattern takes the most precedence." The hard
constraint: **"The people you choose as code owners must have write permissions for the repository"**, and
users and teams "must have explicit `write` access". Failure is silent — "If any line in your CODEOWNERS
file contains invalid syntax, that line will be skipped", and for an unknown user "a code owner will not be
assigned". `!` negation "doesn't work". Files must be under 3 MB. Crucially, `CODEOWNERS` alone does not
gate a merge: "Repository owners can update branch protection rules to ensure that changed code is reviewed
by the owners of the changed files."

**GitLab `CODEOWNERS`.** Locations root, `docs/`, `.gitlab/`, first found wins. Same last-match-wins rule:
"Rules defined later in the file take precedence over earlier rules." It adds sections, required-approval
counts (`[Section][2]`), optional sections (`^[Section]`) and `!` exclusions, which GitHub lacks. Enforcement
likewise needs protection: "the merge request's target branch must be protected and Code Owner approval must
be enabled." And a warning worth carrying: "Users and groups who are allowed to push to protected branches
do not need a merge request to merge their feature branches. Thus, they can skip merge request approval
rules, Code Owners included."

**Adopted conceptually, not applied:** the reviewer/approver split is reflected in
[governance](GOVERNANCE.md#who-decides-what), with maintainers holding approval over invariants, trust
boundaries, upstream pins, release scope and settings. The protected-boundary table is this repository's
version of "familiarity with the code under review" — it names the directories where a wrong change is
expensive.

**Deliberately not applied:** no `CODEOWNERS` file was committed. GitHub's write-access requirement is
mandatory and the collaborator list could not be read here (`GET /repos/.../collaborators` → 403 via this
environment's API proxy). Since an unknown handle fails silently, a guessed file would look like ownership
while assigning none — the "mock as production" pattern the manifesto forbids. The proposed content, with
the last-match-wins and no-negation caveats annotated, is recorded in
[governance](GOVERNANCE.md#ownership-and-review) for a maintainer. See
[ADR 0008](decisions/0008-codeowners-and-protections-proposed-only.md).

**Not adopted:** Kubernetes' per-directory `OWNERS` and `OWNERS_ALIASES`. They need `prow` or an equivalent
bot to be meaningful, and they are built for hundreds of contributors. This repository has a handful. The
auditability argument against GitHub Teams is noted and is a reason to prefer explicit handles over a team
if ownership is ever applied here.

---

## 5. Security reporting

**Sources:**
<https://docs.github.com/en/code-security/getting-started/adding-a-security-policy-to-your-repository>;
<https://docs.github.com/en/code-security/security-advisories/working-with-repository-security-advisories/configuring-private-vulnerability-reporting-for-a-repository>.

What they say: the policy is created as `SECURITY.md` from the repository's Security tab. Private
vulnerability reporting is enabled by "Owners and administrators of public repositories", under
**Settings → Advanced Security → Private vulnerability reporting**; reporters then see a "Report a
vulnerability" button on the Advisories page. A custom intake form can be added at
`.github/VULNERABILITY_REPORT.yml`.

**Honest gap in this review:** the security-policy page does **not** enumerate the locations GitHub searches
for a policy file. The CODEOWNERS page confirms `.github/`, root and `docs/` for *that* file, but no primary
source retrieved here confirms the same set for `SECURITY.md`. This repository's policy lives at
`docs/SECURITY.md`, so rather than rely on an unverified assumption, a root `SECURITY.md` signpost was added
that points at it. That guarantees discovery without creating a second policy. See
[ADR 0004](decisions/0004-single-canonical-security-policy.md).

**Applied as a finding, not a change:** private vulnerability reporting was checked and is
**disabled** (`{"enabled": false}`, 2026-11-30), exactly as `docs/SECURITY.md` already warned under "Needs
the owner". So the repository's stated reporting route does not currently work, which is recorded as a
maintainer decision rather than smoothed over. `.github/ISSUE_TEMPLATE/config.yml` routes reporters to the
policy and says so.

---

## 6. Templates

**Sources:**
<https://docs.github.com/en/communities/using-templates-to-encourage-useful-issues-and-pull-requests/about-issue-and-pull-request-templates>;
<https://docs.github.com/en/communities/using-templates-to-encourage-useful-issues-and-pull-requests/creating-a-pull-request-template-for-your-repository>.

Verified paths: issue templates live in `.github/ISSUE_TEMPLATE`, Markdown templates needing `.md` with
`name:` and `about:`, issue forms needing `.yml` with `name:` and `description:`, and the chooser customised
by "adding a config.yml file to the .github/ISSUE_TEMPLATE folder". PR templates may be
`pull_request_template.md` at the root, in `docs/`, or in `.github/`, with a `PULL_REQUEST_TEMPLATE/`
subdirectory for multiple templates. Templates must be on the default branch.

**Adopted at verified paths:** `.github/pull_request_template.md`, `.github/ISSUE_TEMPLATE/config.yml`,
`bug_report.yml` and `decision_record.yml`.

**Adapted to this project's actual failure mode.** The PR template's test table has an **Environment** column
with the five classes from [release acceptance](validation/RELEASE-ACCEPTANCE.md#status-vocabulary), and the
bug form makes environment a required dropdown separating demo mode, unit sandbox, installer simulation,
nested Proxmox and a real host. This repository's recurring credibility problem is conflating those, and
`docs/validation/README.md` goes to real lengths to keep them apart; the templates make that structural
instead of a matter of discipline. `blank_issues_enabled: false` is set because an unstructured "it doesn't
work" report is unactionable for host software.

---

## 7. Release gates and policy CI

**Sources:**
<https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets>
and the available-rules and creating-rulesets pages in that section.

What they say: a ruleset can require a pull request before merging (with approving reviews and code-owner
review as options), require status checks to pass, block force pushes (enabled by default), restrict
deletions (selected by default), require linear history and require signed commits. Rulesets and branch
protection "work alongside each other, and all applicable rules are enforced"; multiple rulesets aggregate
and "the most restrictive version applies", whereas "only one branch protection rule applies". Bypass actors
may include repository admins and organization owners.

**Adopted as a written proposal only.** The exact proposed ruleset is in
[governance](GOVERNANCE.md#proposed-repository-settings): require a PR, require `checks`,
`deploy-simulation` and `governance`, block force pushes, restrict deletions. Rulesets were preferred over a
branch protection rule because they aggregate rather than conflict and are visible to anyone with read
access.

**Not applied.** Changing protections was out of scope, and `main` was verified unprotected on 2026-11-30
(404 on the protection endpoint, `[]` from the rulesets endpoint) — as it was on 2026-11-08, per `S11`.
[Release acceptance](validation/RELEASE-ACCEPTANCE.md#enforcement-status) and
[ADR 0008](decisions/0008-codeowners-and-protections-proposed-only.md) state plainly that a YAML check is
not an active protection.

**Policy CI, adapted from this repository rather than from upstream.** The checks deliberately follow the
existing in-house idiom rather than importing a linting framework: `scripts/parity.mjs` with
`scripts/parity.test.mjs` already parses `docs/PARITY.md` into typed rows and rejects "unknown status",
"unknown priority" and duplicate IDs, and `scripts/worker-fabric-consistency.test.mjs` already asserts
cross-package invariants such as "the worker never receives host credentials: protocol messages carry no
token or Proxmox fields". `scripts/governance-checks.test.mjs` is written in the same shape — `node:test`,
no dependencies, `scripts/*.test.mjs` so `pnpm test:scripts` collects it automatically. Adopting the house
style meant the checks needed no new tooling, no new CI job to run them in the main pipeline, and no new
reviewer knowledge.

**Least privilege, already in place.** `ci.yml`, `release.yml` and `identity-connector.yml` already declare
top-level `permissions: contents: read`, pin every third-party action to a full 40-character commit SHA, set
`persist-credentials: false`, and escalate only per job (`contents: write` in `publish`, `id-token: write`
for npm Trusted Publishing). No workflow uses `pull_request_target`, so untrusted pull-request code never
runs with a write-capable token. The new checks **assert** these properties so they cannot regress, and the
new `governance.yml` holds itself to the same rules.

---

## 8. Upstream dependency stewardship

**Sources:** <https://github.com/paperclipai/paperclip> (HTTP 200, 2026-11-30);
<https://pve.proxmox.com/wiki/Main_Page>; <https://pve.proxmox.com/wiki/User_Management>;
<https://pve.proxmox.com/pve-docs/> and its API viewer at
<https://pve.proxmox.com/pve-docs/api-viewer/>.

**Paperclip.** The upstream repository exists and is public, described as "The open-source app everyone uses
to manage agents at work", MIT-licensed, footer "MIT © 2026 Paperclip Labs, Inc.", 8,729 commits on `master`.
It documents multi-organization support, "Bring Your Own Agent", an org chart for agents, task threads, run
history, approval gates, company/agent/project budgets, adapters (Claude Code, Codex, CLI agents,
HTTP/webhook bots, external adapter plugins), connectors (GitHub, Notion, Railway, or a user's own MCP
server), and an "Instance-wide plugin system with out-of-process workers, capability-gated host services,
job scheduling, tool exposure, and UI contributions". It states that "Sandbox providers extend execution
beyond the local host", and names e2b, Cloudflare, Daytona, Modal, Novita, boxd and self-hosted Kubernetes.

This **corroborates the integration boundary** this repository chose. `plugins/proxmox-sandbox` is a sandbox
provider in a family upstream already supports, which is why `docs/ARCHITECTURE.md` can say "do not fork it"
and mean it. It also corroborates the vocabulary: organizations, agents, tasks, runs, approvals and budgets
are upstream concepts, so `MANIFESTO.md` using them is not invention.

**Not verified:** the landing page does not mention `@paperclipai/plugin-sdk`, which both providers pin at
`2026.1023.0`, and `npmjs.com/package/paperclipai` returned HTTP 403. The pin is internally consistent —
`scripts/worker-fabric-consistency.test.mjs` asserts both providers pin the same SDK version, and that it
matches the engine lockfile — but it is not externally confirmed here. Recorded as `U1`/`U2` in the
[reconciliation report](RECONCILIATION-2026-11-30.md#f-unverified).

**Adopted practice:** treat the engine package version, its lockfile and the matching plugin SDK as one
compatibility set, moved only on a dedicated upgrade branch. That is already `docs/ARCHITECTURE.md`'s
"Upstream strategy" and `docs/ENGINE.md`; this review confirms it against upstream rather than changing it.

**Proxmox VE.** Verbatim from the wiki: "Proxmox VE code is licensed under the GNU Affero General Public
License, version 3", developed and maintained by Proxmox Server Solutions GmbH. On authentication, the
User Management page states that "API tokens allow stateless access to most parts of the REST API from
another system, software, or API client. Exceptions are endpoints that provide access to the virtual machine
or system console. These endpoints require user privileges and cannot be accessed via an API token." Tokens
support privilege separation, where "effective permissions are calculated by intersecting user and token
permissions", the default for new tokens.

Both facts **independently corroborate this repository's design**, which is the useful outcome of checking:
`docs/ARCHITECTURE.md` describes consoles being relayed as the signed-in *user* via `termproxy` and
`vncwebsocket` rather than via a token, which is exactly what upstream requires; and the broker's narrow
scoped token matches upstream's intersected-permission model.

**Could not be verified:** no official Proxmox trademark or branding policy page was reachable
(`/en/about/company-details/trademark-guidelines`, `/en/about/company-details` and `/en/about/trademark` all
404). `/en/about` and `/en/legal` returned 200 and contain only "Copyright © 2004 - 2026 Proxmox Server
Solutions GmbH. All rights reserved." — a copyright notice, not a trademark policy, and the Terms &
Conditions PDF was not read. This repository's existing cautious wording about the Proxmox mark was
therefore **left exactly as it was**: respecting a third party's mark without a retrievable policy is the
safe default, but [reconciliation row `U3`](RECONCILIATION-2026-11-30.md#f-unverified) records that it is
not currently backed by a primary source anyone can fetch.

---

## Summary of disposition

| Practice | Source | Disposition |
| --- | --- | --- |
| Root `AGENTS.md`, README/AGENTS split | agents.md | Adopted |
| "Closest file wins" for nested instructions | agents.md | **Adapted** to tighten-or-supplement only |
| `CLAUDE.md` with `@AGENTS.md` import | Claude Code memory docs | Adopted |
| `CLAUDE.md` as a symlink | agents.md FAQ | Rejected (Edit/Write refusal, Windows) |
| Numbered ADRs, one directory, Status/Context/Decision/Consequences | home-assistant/architecture | Adopted |
| ADR template defaulting to `Accepted` | home-assistant EMPTY-ADR.md | **Rejected**; defaults to `proposed` |
| No documented superseding rule | home-assistant | **Gap filled**; superseding made explicit |
| Reviewer/approver separation | kubernetes/community | Adopted conceptually |
| Per-directory `OWNERS`, `OWNERS_ALIASES` | kubernetes/community | Not adopted (needs prow; wrong scale) |
| `CODEOWNERS` file | GitHub, GitLab docs | **Proposed, not applied** (write access unverifiable) |
| Sections / required counts / `!` exclusions | GitLab | Noted; GitHub lacks them |
| Private vulnerability reporting | GitHub docs | Proposed; verified disabled |
| Root `SECURITY.md` | GitHub docs | Adopted as a signpost only |
| Issue forms, `config.yml`, PR template | GitHub docs | Adopted, with environment classes added |
| Ruleset over branch protection | GitHub docs | Proposed, not applied |
| In-house `scripts/*.test.mjs` policy checks | this repository | Adopted over any new framework |
| One compatibility set for the engine pin | Paperclip upstream + this repository | Confirmed, unchanged |
| Proxmox AGPL-3.0 and token model | Proxmox wiki | Confirmed; corroborates existing design |
| Proxmox trademark policy | — | **Unretrievable**; existing wording left unchanged |
