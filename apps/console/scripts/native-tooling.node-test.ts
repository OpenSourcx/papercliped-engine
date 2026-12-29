import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { checkDesign, parseAllowlist, stripComments } from "./check-design.ts";
import { runTokenCodemod } from "./codemod-tokens.ts";

function fixture(run: (root: string) => void): void {
  const root = mkdtempSync(join(tmpdir(), "epc-native-tooling-"));
  try {
    mkdirSync(join(root, "src", "nested"), { recursive: true });
    mkdirSync(join(root, "scripts"));
    writeFileSync(join(root, "package.json"), '{"type":"module"}');
    writeFileSync(
      join(root, "src", "index.css"),
      "/* DESIGN ALLOWLIST\n * allow nested/allowed.tsx | colour | imported brand\n */",
    );
    for (const name of ["check-design.ts", "check-design.mjs", "codemod-tokens.ts", "codemod-tokens.mjs"]) {
      copyFileSync(fileURLToPath(new URL(name, import.meta.url)), join(root, "scripts", name));
    }
    run(root);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

function cli(root: string, name: string, args: string[] = []) {
  const result = spawnSync(process.execPath, [join(root, "scripts", name), ...args], {
    cwd: root,
    encoding: "utf8",
  });
  assert.ifError(result.error);
  assert.equal(result.signal, null);
  return { status: result.status, stdout: result.stdout, stderr: result.stderr };
}

test("design checker keeps comment line numbers and respects scoped allowlists", () =>
  fixture((root) => {
    const css = readFileSync(join(root, "src", "index.css"), "utf8");
    assert.deepEqual(parseAllowlist(css), [
      { path: "nested/allowed.tsx", gates: ["colour"], reason: "imported brand" },
    ]);
    assert.equal(stripComments("// #aabbcc\nconst x = 1").split("\n").length, 2);
    writeFileSync(join(root, "src", "bad.tsx"), '// #aabbcc\nconst x = "text-[13px]";\nconst y = "bg-red-500";');
    writeFileSync(join(root, "src", "nested", "allowed.tsx"), 'const x = "bg-red-500 text-[13px]";');
    const result = checkDesign(root);
    assert.deepEqual(
      result.violations.map(({ gate, file, line }) => [gate, file, line]),
      [
        ["colour", "src/bad.tsx", 3],
        ["type", "src/bad.tsx", 2],
        ["type", "src/nested/allowed.tsx", 1],
      ],
    );
  }));

test("design CLI and compatibility entry point agree on both failure and success", () =>
  fixture((root) => {
    const path = join(root, "src", "card.tsx");
    writeFileSync(path, 'const x = "bg-red-500 text-[13px]";');
    const failed = cli(root, "check-design.ts");
    assert.equal(failed.status, 1);
    assert.match(failed.stdout, /FAIL colour/);
    assert.deepEqual(cli(root, "check-design.mjs"), failed);
    writeFileSync(path, 'const x = "text-compact";');
    const passed = cli(root, "check-design.ts");
    assert.equal(passed.status, 0);
    assert.deepEqual(cli(root, "check-design.mjs"), passed);
  }));

test("codemod preserves dry-run, repeated skip, unknown tokens and idempotence", () =>
  fixture((root) => {
    const original = 'const x = "text-[13px] z-[60] duration-150 text-[99px]";';
    const expected = 'const x = "text-compact z-(--z-modal) duration-(--duration-fast) text-[99px]";';
    const path = join(root, "src", "card.tsx");
    const skipped = join(root, "src", "nested", "skip.tsx");
    const another = join(root, "src", "nested", "another.ts");
    for (const item of [path, skipped, another]) writeFileSync(item, original);
    const options = ["--skip", "skip.tsx", "--skip", "another.ts"];
    assert.equal(runTokenCodemod(root, ["--dry", ...options]), 1);
    assert.equal(readFileSync(path, "utf8"), original);
    assert.equal(runTokenCodemod(root, options), 1);
    assert.equal(readFileSync(path, "utf8"), expected);
    assert.equal(readFileSync(skipped, "utf8"), original);
    assert.equal(readFileSync(another, "utf8"), original);
    assert.equal(runTokenCodemod(root, options), 0);
  }));

test("codemod CLI and compatibility entry point agree without writing files in dry-run", () =>
  fixture((root) => {
    const path = join(root, "src", "card.tsx");
    const original = 'const x = "rounded-[24px]";';
    writeFileSync(path, original);
    const typed = cli(root, "codemod-tokens.ts", ["--dry"]);
    assert.equal(typed.status, 0);
    assert.match(typed.stdout, /1 file would change/);
    assert.deepEqual(cli(root, "codemod-tokens.mjs", ["--dry"]), typed);
    assert.equal(readFileSync(path, "utf8"), original);
  }));
