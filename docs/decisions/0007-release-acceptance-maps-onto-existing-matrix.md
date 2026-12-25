# 0007. Release acceptance maps onto the existing matrix

- **Date:** 2026-11-30
- **Status:** proposed
- **Approving maintainer:** _none yet_
- **Supersedes / Superseded by:** _none_

## Context

A proposed `RELEASE-ACCEPTANCE.md` defined fifteen mandatory rows (`A01`–`A15`) and stated: "No
implementation evidence was supplied with this draft; every row begins NOT RUN."

That statement is true of the draft and false of the repository. This project has an unusually careful
evidence trail:

- `docs/V2-ACCEPTANCE-MATRIX.md` — 20 customer tests (`C1`–`C20`), 17 carried-over stable-V1 items
  (`S1`–`S17`) and 2 cross-repo items, each with owner, PR/commit, tested build, procedure, evidence,
  blocker, status, deployment and rollback. It uses an eight-value status vocabulary that distinguishes
  `Verified-mocks-or-simulation-only` from `Verified-real-integration-environment` from
  `Verified-on-intended-real-device-or-provider` from `Verified-in-production`, and states its own rule:
  "no evidence means not verified. **This is not a sign-off.**"
- `docs/validation/README.md` — a dated run log, updated 2026-11-30, separating a read-only host preflight
  from a nested Proxmox VE 9.2.2 run, from historical APT/dpkg observations, from an automated baseline, and
  recording specific failures (15 host-service test failures; a `403` on the Proxmox API schema download; a
  VM that would not start under the default `x86-64-v2-AES` CPU model).
- `docs/STABLE-V1-LEDGER.md`, `docs/STABILITY-GRADEBOOK.md`, `docs/PARITY.md` (200+ parsed rows),
  `docs/evidence/`, and 31 published releases with notes.

Publishing a contract that declared all of it `NOT RUN` would have destroyed dated evidence, contradicted the
manifesto's honesty invariant, and made the nested install, upgrade and rollback passes disappear.

Equally, the existing matrix is not a release gate. It is a snapshot created on 2026-11-08 "by the
release-engineering agent (miah)", its own caveat notes the V2 brief's text was unavailable to its author, and
it points four times at `docs/RELEASE-PLAN.md`, which is not on `main` — it exists only on `chore/release-plan`
(PR #22, open, base `feat/stable-v1-reconcile`). So its links are broken on `main` and it has no
pass/fail gate semantics.

## Alternatives considered

- **Adopt the draft as written, all rows `NOT RUN`.** Factually wrong and destructive. Rejected.
- **Keep only the existing matrix.** Preserves evidence but leaves no gate: nothing says which rows are
  mandatory or what blocks a release.
- **Replace `C`/`S` IDs with `A` IDs.** Breaks citations in merged PRs, release notes and commit messages
  that reference `ERR-*`, `C*` and `S*` identifiers.
- **Add `A01`–`A15` as a gate layer that cites the `C`/`S` rows it subsumes** (chosen).

## Decision

`docs/validation/RELEASE-ACCEPTANCE.md` is the release gate. It defines the mandatory set `A01`–`A15`, the
four-value status vocabulary (`PASS`/`FAIL`/`BLOCKED`/`NOT RUN`), preconditions, evidence protocol, failure
conditions and security boundaries, and the rule that a blocked mandatory row blocks the release.

It does not replace the evidence documents. Every row cites the `C`/`S` rows it subsumes, and
`docs/validation/README.md` remains the evidence of record. Rows are seeded with the **actual** verified
status at `af74429`, not with `NOT RUN`.

Because this project's recurring failure mode is conflating environments, every `PASS` must name the
environment class that produced it (`unit`, `simulated`, `fake-Proxmox`, `nested`, `real-host`), and only
`nested` or `real-host` can qualify a row.

Two rows are added that the existing matrix did not cover as such — A10 (scheduled team delivery) and A11
(audit correlation) — plus A13 (upstream Paperclip migration), which is recorded as a genuine documentation
and scope gap rather than a test that merely has not been run.

## Consequences

The release question has an answer: this build is not a qualified release, and the blocking rows are named.
Three rows carry a nested pass, one is a scoped fail with a named defect, five are blocked on named
prerequisites, five are not run. No earlier result was overwritten or upgraded.

Two acceptance vocabularies now coexist. That is a real cost, mitigated by the subsumes column and by
`scripts/governance-checks.test.mjs`, which asserts every `A` row cites its subsumed IDs and that both
documents' status words stay inside their declared sets.

A13 exposes a scope question only a maintainer can answer: what migration from upstream Paperclip is
actually promised. Until that is decided, A13 cannot pass.

## Security implications

A12 now states explicitly that the no-host-fallback invariant has never been tested on a host, and names it
the most important untested security property. That was implicit before, spread across a roadmap gap and a
validation caveat. A fail-closed invariant that nobody has tried to break is a documented risk, not an
assurance.

## Acceptance IDs

All of A01–A15, by definition.

## Migration and recovery

Additive. `docs/V2-ACCEPTANCE-MATRIX.md`, `docs/validation/README.md` and the ledgers are unchanged except
for cross-links. The broken `RELEASE-PLAN.md` references are recorded in the reconciliation report rather
than silently deleted, since the file may still land via PR #22. Backing out means deleting the new file.
