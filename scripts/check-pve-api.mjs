#!/usr/bin/env node
// Compatibility entry point for existing CI and release scripts.
import { runConformance } from "./check-pve-api.ts";
process.exitCode = await runConformance();
