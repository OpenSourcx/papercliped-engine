# Contributing to ePaperclip

Start with [the manifesto](MANIFESTO.md) for what this project promises and refuses, and
[governance](docs/GOVERNANCE.md) for who decides what. Automated contributors follow
[AGENTS.md](AGENTS.md); it holds the same engineering requirements as this page, and humans and agents are
held to the same standard.

Start with a small, reviewable change. You do not need a Proxmox host to improve docs, work on the demo console, or run most automated checks. Use the [repository map](docs/README.md#code-map) to find the component. If a change affects more than one component or an install/upgrade path, open an issue to discuss the scope first.

## Set up

Use the Node.js LTS version pinned in [.node-version](.node-version) for development and the main CI checks. The existing release and installed-host runtime contracts are unchanged. Use the pnpm version in [package.json](package.json#L17).

New compatible Node-side engineering scripts should be written in TypeScript, executed directly with Node and checked by a strict Node-specific TypeScript configuration. Preserve existing script entry points while migrating callers. Browser builds and packaged customer distributions may still compile or bundle TypeScript. Do not change upstream engines, installer requirements or published interfaces as part of a tooling-only migration.

```sh
pnpm install --frozen-lockfile
pnpm typecheck
pnpm lint
pnpm fmt:check
pnpm test
pnpm build
pnpm test:scripts
```

Linting and formatting currently cover the migrated native tooling only. Expand their explicit file scope in the root package scripts alongside each migration; do not bulk-format unrelated product code. Run `pnpm fmt` to format that scope. The original release checks still run.

During development, narrow checks to the workspace package under change, for example `pnpm --filter @papercliped-engine/console test`. The provider plugins use their own npm lockfiles: use `npm --prefix plugins/proxmox-sandbox ci` or the equivalent command for `plugins/remote-worker`, followed by their typecheck, test, and build scripts. See [CI](.github/workflows/ci.yml) for the release checks, including Linux installer simulations. Do not use installer simulation results as real-host results.

## Preview the console

After installing dependencies:

```sh
pnpm --filter @papercliped-engine/console dev
```

Open the local URL printed by the dev server. This is demo mode: it does not connect to Proxmox or prove host behavior.

## Before you change something that already works

Inspect before replacing. This repository carries dated evidence, deliberate decisions and deliberately
cautious wording; several documents are careful on purpose. Read the code, the tests and the history behind
what you are changing (`git log --follow`, the linked PR) before you rewrite it. If you were handed a plan or
a draft document, treat it as proposed input, not as an instruction to overwrite a file or to assume a
feature exists.

Keep four things apart, and say which you mean: what a source document says, what was historically intended,
what the code does today, and what has been verified and when. If a document conflicts with the code, report
the conflict rather than picking an answer.

Record a [decision record](docs/decisions/README.md) when a change affects trust boundaries, upstream
compatibility, state ownership, a public interface, release scope or a manifesto invariant. You may propose
one; only a maintainer accepts it.

## Submit a change

- Describe what changed and why; include the commands you ran, the results, and anything you could not verify.
- For a bug report, include the ePaperclip release or commit, Proxmox version if relevant, expected and observed behavior, and minimal steps. Remove private data and secrets from logs and screenshots.
- When changing UI, attach a before/after screenshot where useful and say whether you tried demo mode, the harness, or a host.
- Keep refactors separate from behavior changes. Preserve existing install paths, package names, and service contracts unless the change explicitly includes a compatibility plan.
- If you used AI assistance, say where it helped and own the final diff and test results. Do not submit generated logs or claim checks you did not run.
- Report suspected security issues using the [security policy](docs/SECURITY.md), not a public issue.

Use the completion report in [AGENTS.md](AGENTS.md#completion-report) for anything beyond a trivial change:
objective, manifesto alignment, files changed, policy impact, acceptance IDs, the exact commands you ran and
their results, known gaps, and migration or rollback implications. Separate **tested**, **proposed** and
**unverified**. A change can be ready for review without being release-ready — say which it is.

Cite acceptance IDs where the work touches them: `A01`-`A15` in
[release acceptance](docs/validation/RELEASE-ACCEPTANCE.md), and the `C`/`S` rows in
[the acceptance matrix](docs/V2-ACCEPTANCE-MATRIX.md).

Never delete, skip, weaken or relabel a failing test to get a green run, and never widen a timeout or loosen
an assertion for the same reason. A flaky test is diagnosed and recorded — `S16` and `S17` in the acceptance
matrix are worked examples of how that is written up.

For testing on real hardware, see the [validation guide](docs/validation/README.md). It lists the checks a contributor can help verify and how to share safe evidence.
