# 0006. "Resource group" is the canonical term

- **Date:** 2026-11-30
- **Status:** proposed
- **Approving maintainer:** _none yet_
- **Supersedes / Superseded by:** _none_

## Context

A proposed document set made "organizations and environment groups" foundational product vocabulary, using
"environment group" throughout.

The string "environment group" appears nowhere in this repository. The implemented and documented term is
**resource group**, with 45 occurrences across `docs/` and use in `docs/ARCHITECTURE.md`, `docs/ORGS.md`,
`docs/SECURITY.md`, `docs/ACCESS.md`, `docs/API.md`, `docs/VISION.md`, `docs/ROADMAP.md`,
`docs/V2-ACCEPTANCE-MATRIX.md` and the host broker itself (`services/host-broker/`, described in
`docs/ARCHITECTURE.md` as exposing "two kinds of caller: Pin (system scope) and companies (resource-group
scope)").

The concept is concrete and already specified: `docs/ARCHITECTURE.md` defines a resource group as a Proxmox
`pool`, a `vmidRange`, a `tag`, `limits` and `profiles`, with the rule that "A guest belongs to a group only
if it is in the pool, in the range and carries the tag. All three must hold."

A related but separate drift exists already: `docs/VISION.md` says "companies", while newer documents say
"organizations", and both appear in code (`feat/stable-v1-reconcile` work used "native org apps"). That is a
real inconsistency, but it is not this decision's to fix.

## Alternatives considered

- **Adopt "environment group".** Requires renaming a shipped broker concept, its API surface
  (`/v1/stats/guests/:vmid` scoping, pool/range/tag), its documentation and its acceptance rows, for a
  synonym. No user-visible benefit.
- **Use both interchangeably.** Guarantees that a reader cannot tell whether two documents describe one
  mechanism or two.
- **Keep "resource group" and record the mapping** (chosen).

## Decision

"Resource group" is the canonical term in this repository. `MANIFESTO.md` uses it, and carries an explicit
note that planning material's "environment group" means the same thing, pointing at the mapping in
[governance](../GOVERNANCE.md#terminology).

The "companies" / "organizations" drift is recorded as an open inconsistency in the reconciliation report
rather than resolved here, because resolving it touches user-visible strings and belongs to a maintainer.

## Consequences

Existing documents, API shapes and acceptance rows keep their vocabulary, and the manifesto does not
introduce a term the code does not use. A reader arriving from the planning material needs one lookup.

## Security implications

None in itself, but the clarity matters: the resource group *is* the isolation boundary between
organizations (A06). A document set that renamed it would have made it harder to tell whether an isolation
test covered the implemented boundary or a proposed one.

## Acceptance IDs

A02, A06, A07. Relates to `C9`, `C10`, `S6`.

## Migration and recovery

Documentation only; no identifier changed. Backing out means editing the manifesto note and the mapping
table.
