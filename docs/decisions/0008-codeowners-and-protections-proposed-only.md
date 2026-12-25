# 0008. Code owners and branch protection are proposed, not applied

- **Date:** 2026-11-30
- **Status:** proposed
- **Approving maintainer:** _none yet_
- **Supersedes / Superseded by:** _none_

## Context

The governance task asked for ownership and review enforcement, with the explicit constraint that
`CODEOWNERS` be added only for maintainer permissions that can actually be verified, and that repository
protection settings not be changed.

Verified facts, 2026-11-30:

- `GET /repos/OpenSourcx/papercliped-engine/branches/main/protection` → `404 Branch not protected`.
- `GET /repos/OpenSourcx/papercliped-engine/rulesets` → `[]`.
- `GET /repos/OpenSourcx/papercliped-engine/private-vulnerability-reporting` → `{"enabled": false}`.
- Secret scanning, secret-scanning push protection and Dependabot security updates all report `disabled`.
- `GET /repos/OpenSourcx/papercliped-engine/collaborators` → `403`, blocked by the environment's API proxy.
  **The collaborator list could not be read.**
- No `CODEOWNERS` file exists in `.github/`, the root or `docs/`.

GitHub's own documentation is unambiguous about the consequence: "The people you choose as code owners must
have write permissions for the repository", and users and teams "must have explicit `write` access to the
repository". It also states that "If any line in your CODEOWNERS file contains invalid syntax, that line
will be skipped", and that for an unknown user "a code owner will not be assigned".

So a `CODEOWNERS` file written from guessed handles would not fail loudly. It would sit in the tree looking
like ownership while assigning none — the exact "mock as production" pattern the manifesto forbids.

This is also not a new gap. `docs/V2-ACCEPTANCE-MATRIX.md` row `S11` already records "Branch protection on
`main`" as `Blocked-by-named-prerequisite (owner action)`, observed as a 404 on 2026-11-08. It was still a
404 on 2026-11-30, 22 days later.

## Alternatives considered

- **Commit a `CODEOWNERS` with inferred handles** from commit authorship (`KpnWorld`, `Othniel`). Commit
  authorship does not imply write access, cannot be checked from here, and a wrong guess produces silent
  non-enforcement. Rejected.
- **Commit `CODEOWNERS` with a placeholder like `@OWNER-HANDLE`.** Every line invalid, every line skipped;
  worse than absent because it looks configured.
- **Apply the branch protection ruleset directly.** Explicitly out of scope, and it would change how the
  repository accepts contributions without the owner's decision.
- **Say nothing about settings.** Leaves the single largest governance gap undocumented.
- **Document exact proposed settings, apply none** (chosen).

## Decision

No repository setting is changed, and no `CODEOWNERS` file is committed.

The exact proposed `CODEOWNERS` content is recorded as a fenced block in
[governance](../GOVERNANCE.md#ownership-and-review), annotated with the write-access requirement and with
GitHub's precedence rule (last matching pattern wins; `!` negation unsupported; paths case sensitive), ready
for a maintainer to place at `.github/CODEOWNERS` once handles are confirmed.

The proposed ruleset for `main` and the other settings are recorded in
[governance](../GOVERNANCE.md#proposed-repository-settings), each alongside its verified current state and
the date of verification.

Governance documents must distinguish a check defined in YAML from a protection actually active. A workflow
file proves a job runs; only a ruleset or branch protection makes it required to merge, and only a `CODEOWNERS`
file plus a protection rule makes code-owner review mandatory — GitHub's documentation is explicit that
`CODEOWNERS` alone only requests reviews.

## Consequences

The repository gains a complete, reviewable settings proposal and no false impression of enforcement. The
checks in `scripts/governance-checks.test.mjs` run in CI and are real, but they are lint-grade checks on
documents, and the governance page says so rather than implying they gate anything.

`S11` stays open and now has a second dated observation. A maintainer with admin rights can apply the
proposal in a few minutes; nobody else can.

## Security implications

Significant, and worth stating plainly: with `main` unprotected, force pushes and direct pushes to the
default branch are possible, and no CI check is required to merge. Every protective statement in this
governance work is therefore advisory until a maintainer configures the repository. Enabling private
vulnerability reporting additionally has no substitute — until it is on, there is no private channel for a
reporter to use, whatever `docs/SECURITY.md` recommends.

If a bypass actor is configured on the eventual ruleset, record who and why: a bypass actor can merge without
the rules.

## Acceptance IDs

`S11`. Supports A15 and
[release acceptance enforcement status](../validation/RELEASE-ACCEPTANCE.md#enforcement-status).

## Migration and recovery

Nothing applied, so nothing to revert. Applying the proposal later is additive and reversible by deleting
the ruleset and the `CODEOWNERS` file.
