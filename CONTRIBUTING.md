# Contributing to ePaperclip

Start with a small, reviewable change. You do not need a Proxmox host to improve docs, work on the demo console, or run most automated checks. Use the [repository map](docs/README.md#code-map) to find the component. If a change affects more than one component or an install/upgrade path, open an issue to discuss the scope first.

## Set up

Use Node.js 22 or newer; [CI](.github/workflows/ci.yml) uses Node 24. Use the pnpm version in [package.json](package.json#L17).

```sh
pnpm install --frozen-lockfile
pnpm typecheck
pnpm test
pnpm build
pnpm test:scripts
```

During development, narrow checks to the workspace package under change, for example `pnpm --filter @papercliped-engine/console test`. The provider plugins use their own npm lockfiles: use `npm --prefix plugins/proxmox-sandbox ci` or the equivalent command for `plugins/remote-worker`, followed by their typecheck, test, and build scripts. See [CI](.github/workflows/ci.yml) for the release checks, including Linux installer simulations. Do not use installer simulation results as real-host results.

## Preview the console

After installing dependencies:

```sh
pnpm --filter @papercliped-engine/console dev
```

Open the local URL printed by the dev server. This is demo mode: it does not connect to Proxmox or prove host behavior.

## Submit a change

- Describe what changed and why; include the commands you ran, the results, and anything you could not verify.
- For a bug report, include the ePaperclip release or commit, Proxmox version if relevant, expected and observed behavior, and minimal steps. Remove private data and secrets from logs and screenshots.
- When changing UI, attach a before/after screenshot where useful and say whether you tried demo mode, the harness, or a host.
- Keep refactors separate from behavior changes. Preserve existing install paths, package names, and service contracts unless the change explicitly includes a compatibility plan.
- If you used AI assistance, say where it helped and own the final diff and test results. Do not submit generated logs or claim checks you did not run.
- Report suspected security issues using the [security policy](docs/SECURITY.md), not a public issue.

For testing on real hardware, see the [validation guide](docs/validation/README.md). It lists the checks a contributor can help verify and how to share safe evidence.
