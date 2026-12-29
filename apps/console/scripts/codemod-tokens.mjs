#!/usr/bin/env node
// Compatibility entry point; package commands invoke the native TypeScript implementation.
import { runTokenCodemod } from "./codemod-tokens.ts";
runTokenCodemod();
