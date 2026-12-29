#!/usr/bin/env node
// Compatibility entry point for existing tests and callers; new tooling uses check-design.ts.
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { runDesignCheck } from "./check-design.ts";
export * from "./check-design.ts";

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exitCode = runDesignCheck();
}
