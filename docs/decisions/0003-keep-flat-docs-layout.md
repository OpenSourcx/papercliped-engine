# 0003. Keep the flat `docs/` layout

- **Date:** 2026-11-30
- **Status:** proposed
- **Approving maintainer:** _none yet_
- **Supersedes / Superseded by:** _none_

## Context

A proposed governance document set placed authority documents at `docs/architecture/ARCHITECTURE.md`,
`docs/security/SECURITY.md`, `docs/development/ROADMAP.md` and `docs/development/REPOSITORY-MAP.md`.

The repository's actual layout is flat: `docs/ARCHITECTURE.md`, `docs/SECURITY.md`, `docs/ROADMAP.md`, with
66 files directly under `docs/` and only four subdirectories (`design/`, `evidence/`, `synth/`,
`validation/`). Those paths are load-bearing. `docs/SECURITY.md` alone is linked from `README.md`,
`CONTRIBUTING.md`, `docs/README.md` and `docs/validation/README.md`; the flat paths are referenced from
dozens of places including published release notes and merged PR descriptions.

PR #78, merged on 2026-11-30, had just reorganised this navigation deliberately and verified "64 relative
links and anchors resolved".

## Alternatives considered

- **Move the documents to the nested paths.** Matches the proposal. Breaks every inbound link, including
  links in published releases and in external material that nobody can edit. Would need redirect stubs at 4+
  paths, which reintroduces exactly the duplicate-authority problem this pass is meant to remove.
- **Move and leave stub files.** Two files per subject, one of which is a lie by omission. Rejected.
- **Adopt nesting for new documents only**, leaving old ones flat. Produces a layout where `docs/SECURITY.md`
  and `docs/security/` both exist, which is worse than either convention.
- **Keep flat** (chosen).

## Decision

The flat `docs/` layout stays canonical. No existing document is moved by this change.

Two proposed paths are adopted because they do not collide with anything and the directories already exist or
are genuinely new: `docs/validation/RELEASE-ACCEPTANCE.md` and `docs/decisions/`. New governance documents go
at `docs/GOVERNANCE.md`.

The proposed-to-actual mapping is recorded in
[governance](../GOVERNANCE.md#document-map-and-migration) so anyone holding the proposal can translate it.

## Consequences

No inbound link breaks and no redirect is needed, so there is nothing to maintain. `docs/` stays large and
flat, which is a navigability cost that `docs/README.md` already absorbs by grouping documents by task.

Anyone working from the proposed document set must consult the mapping table. That is a one-time cost paid by
few people, against a link-breakage cost that would be paid by everyone.

## Security implications

None. Had the documents moved, the risk would have been real: `docs/SECURITY.md` is the vulnerability
reporting route, and GitHub surfaces a security policy from a known set of locations, so moving it to
`docs/security/SECURITY.md` could have removed it from the Security tab while leaving a plausible-looking
file in the tree.

## Acceptance IDs

None directly. Supports A15, in that documentation must match the tested build.

## Migration and recovery

Nothing to migrate. `scripts/docs-links.mjs` checks every relative link and anchor in tracked Markdown, so a
future move cannot silently break the tree.
