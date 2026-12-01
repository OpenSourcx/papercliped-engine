# 0004. One canonical security policy, with a root pointer

- **Date:** 2026-11-30
- **Status:** proposed
- **Approving maintainer:** _none yet_
- **Supersedes / Superseded by:** _none_

## Context

A proposed document set included a root `SECURITY.md` containing a full trust-and-boundary contract. The
repository already has `docs/SECURITY.md`: 248 lines covering the reporting route, a threat model, what is
enforced and where, the findings of a pre-v1 audit split into "Fixed" and "Checked, no issue found", release
signing and key rotation, an "Accepted, with reasons" section, and a "Needs the owner" section. It is linked
as the reporting route from `README.md`, `CONTRIBUTING.md`, `docs/README.md` and `docs/validation/README.md`.

Adding a second security document with normative content would create precisely the competing authority that
[ADR 0002](0002-agents-md-canonical-claude-md-import.md) exists to avoid, and on the one subject where an
ambiguous answer is most expensive.

Separately: `docs/SECURITY.md` records, under "Needs the owner", that GitHub private vulnerability reporting
must be enabled and that "this page deliberately lists no address that doesn't exist yet". That claim was
checked on 2026-11-30: `GET /repos/OpenSourcx/papercliped-engine/private-vulnerability-reporting` returned
`{"enabled": false}`. The document is accurate and the gap is real.

## Alternatives considered

- **Replace `docs/SECURITY.md` with the proposed root file.** Destroys audit findings, accepted-risk records
  and dated owner items that nobody can reconstruct. Rejected outright.
- **Add a full root `SECURITY.md` alongside it.** Two normative security documents. Rejected.
- **Add nothing at the root.** Defensible, since GitHub also looks in `docs/`. But a root `SECURITY.md` is
  what contributors look for first, and GitHub's own documentation page for adding a policy does not
  enumerate the locations it searches, so relying on `docs/` discovery is an unverified assumption.
- **A root pointer with no normative content** (chosen).

## Decision

`docs/SECURITY.md` remains the single canonical security policy. The root `SECURITY.md` is a short signpost
that states where the policy is and carries no rules of its own.

The normative material in the proposed draft that `docs/SECURITY.md` does not already cover is folded into
`docs/SECURITY.md` or into [release acceptance](../validation/RELEASE-ACCEPTANCE.md) under the rows it
proves, rather than into a second policy file.

## Consequences

One place to read and one place to change. Contributors and GitHub both find a policy at the root. The
pointer must be kept in step if the canonical path ever moves;
`scripts/governance-checks.test.mjs` asserts the pointer resolves and stays non-normative.

## Security implications

Directly protective. A contributor or agent following the wrong security document is the failure this
prevents. The verified-disabled state of private vulnerability reporting is now recorded with its date in
[governance](../GOVERNANCE.md#security-review-routing) and treated as release-relevant rather than cosmetic:
until it is enabled, this repository has no private intake channel.

## Acceptance IDs

Supports A15 and the security-review routing in
[release acceptance](../validation/RELEASE-ACCEPTANCE.md#enforcement-status).

## Migration and recovery

No existing link changes. Backing out means deleting the root pointer.
