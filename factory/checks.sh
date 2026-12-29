#!/usr/bin/env bash
# Run the project's non-interactive CI checks from the job worktree.
set -euo pipefail

pnpm install --frozen-lockfile
pnpm typecheck
pnpm lint
pnpm fmt:check
pnpm test
pnpm build
node scripts/check-pve-api.mjs
pnpm test:scripts
npm --prefix plugins/proxmox-sandbox ci
npm --prefix plugins/proxmox-sandbox run typecheck
npm --prefix plugins/proxmox-sandbox test
npm --prefix plugins/proxmox-sandbox run build
npm --prefix plugins/remote-worker ci
npm --prefix plugins/remote-worker run typecheck
npm --prefix plugins/remote-worker test
npm --prefix plugins/remote-worker run build
bash deploy/worker/test/run.sh
