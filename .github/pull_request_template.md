<!--
The completion report below is required by AGENTS.md and CONTRIBUTING.md, for human and automated
contributors alike. Delete a section only if you replace it with "none" and that is true.
Separate tested, proposed and unverified. A change can be ready for review without being release-ready.
-->

## Objective

<!-- What this change does, and the issue or request it serves. -->

## Manifesto alignment

<!-- Which invariant this serves, and any invariant it approaches. See MANIFESTO.md. -->

## Files and components changed

## Policy and trust-boundary impact

<!-- "none" is a valid answer. If this touches a protected boundary listed in
     docs/GOVERNANCE.md#protected-boundaries, say so and request security review. -->

## Acceptance IDs

<!-- A01-A15 from docs/validation/RELEASE-ACCEPTANCE.md, and C/S rows from
     docs/V2-ACCEPTANCE-MATRIX.md. "none" is valid. -->

## Decision records

<!-- Link any ADR this proposes or relies on. A change to trust boundaries, upstream compatibility,
     state ownership, a public interface, release scope or a manifesto invariant needs one.
     You may propose; only a maintainer accepts. -->

## Tests

<!-- The exact commands you ran and their results. Name the environment: unit / simulated /
     fake-Proxmox / nested / real-host. Use PASS, FAIL, BLOCKED, NOT RUN.
     Do not list a command you did not run. -->

| Command | Environment | Result |
| --- | --- | --- |
| `pnpm typecheck` | | |
| `pnpm test` | | |
| `pnpm build` | | |
| `pnpm test:scripts` | | |

## Known failures, gaps and unverified paths

<!-- State them. Omitting a known gap is the failure this section exists to prevent. -->

## Migration and rollback

## Needs maintainer approval

<!-- Anything you are not authorised to decide. -->

---

- [ ] I did not delete, skip, weaken or relabel a failing test, widen a timeout or loosen an assertion to get a green run.
- [ ] Mocks and fakes in this change are used for unit tests only, not presented as integration or lab evidence.
- [ ] No secrets, real customer data, tokens, host names or IPs in the diff, logs or screenshots.
- [ ] Affected documentation is updated in this PR.
- [ ] If I used AI assistance, I say where, and I own this diff and these results.
