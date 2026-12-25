# 0011. A dedicated, discoverable repository map

- **Date:** 2026-11-30
- **Status:** proposed
- **Approving maintainer:** _none yet_
- **Supersedes / Superseded by:** _none_

## Context

The supplied governance package proposed `docs/development/REPOSITORY-MAP.md`. The
[reconciliation report](../RECONCILIATION-2026-11-30.md#c-duplicates-and-superseded) declined it as row
`D1`, on the grounds that `docs/README.md`'s "Code map" already serves the purpose.

That was half right. The code map is a good ten-row orientation table — which directory to start in — and
PR #78 had just refreshed it. It is not a repository map. It does not carry the actual tree, it does not
state component boundaries or which component owns which state, it does not distinguish a functional owner
from a GitHub handle nobody has verified, and it does not record where the proposed document paths went.
Folding all of that into a navigation table inside `docs/README.md` would overload a page whose job is
wayfinding.

Two further pressures make a dedicated page worth it:

- **Ownership is currently unstatable in the usual way.** `CODEOWNERS` was deliberately not committed,
  because GitHub requires code owners to have write access and the collaborator list could not be read
  (`GET /collaborators` → 403). See [ADR 0008](0008-codeowners-and-protections-proposed-only.md). But
  *functional* ownership — which component is responsible for which contract — is knowable from the code
  and is useful now. The two kinds of ownership need to be on the page together, clearly separated, so that
  nobody mistakes "this component owns network policy" for "this person approves network policy".
- **The proposed-to-current path mapping has nowhere permanent to live.** It currently sits in
  [governance](../GOVERNANCE.md#document-map-and-migration), which is about authority, not layout.

## Alternatives considered

- **Leave it as row `D1`, nothing created.** Cheapest, and it leaves a real gap: a new contributor has no
  single page showing the tree with boundaries, and the migration map is filed under authority.
- **Create it at the proposed `docs/development/REPOSITORY-MAP.md`.** Contradicts
  [ADR 0003](0003-keep-flat-docs-layout.md), which keeps `docs/` flat, for no benefit.
- **Expand `docs/README.md`'s code map in place.** Overloads a wayfinding page, and buries the tree and the
  ownership distinction inside a table of links.
- **A dedicated `docs/REPOSITORY-MAP.md`, flat, linked from the code map** (chosen).

## Decision

Create `docs/REPOSITORY-MAP.md`. It carries the current tree, component boundaries with the state each
component owns, **functional owners stated separately from unverified GitHub handles**, and the
proposed-to-current documentation migration map moved out of `docs/GOVERNANCE.md`.

`docs/README.md`'s code map stays as the ten-row orientation table and links to the full map. Nothing is
duplicated: the code map answers "where do I start?", the repository map answers "what is this and who owns
it?".

**No document is moved.** [ADR 0003](0003-keep-flat-docs-layout.md) stands: the map records where the
proposed paths correspond to current ones, and performs no mechanical relocation of linked historical
documents. Dated handoffs, plans, ledgers and evidence pages keep their paths and their inbound links.

This revises reconciliation row `D1` from "not created" to "created at a flat path, with scope the code map
does not cover". The reconciliation report is annotated rather than rewritten.

## Consequences

A new contributor, or a new tester reading the acceptance procedures, gets one page that explains the shape
of the repository. The ownership distinction is made explicit on the page where someone would otherwise
assume it — a map that said "owner" without qualification would read as approval authority, which is
precisely the false impression [ADR 0008](0008-codeowners-and-protections-proposed-only.md) exists to avoid.

Cost: one more page to keep current. The tree in it will drift as directories are added; the link check
catches broken paths, but it cannot tell that a new top-level directory is missing from the table. That is
noted on the page.

## Security implications

None directly. Mildly protective: naming which component owns which trust-boundary contract makes it harder
to add a write path in the wrong layer, and the explicit "these handles are unverified" column prevents the
map from being read as a list of people who can approve a security change.

## Acceptance IDs

None. Supports `A15` (documentation matching the tested build) and the governance gate `G0`.

## Migration and recovery

Additive. The migration table moves from `docs/GOVERNANCE.md` to the new page, with governance linking
forward, so no inbound link breaks. Backing out means deleting the page and restoring the table.
