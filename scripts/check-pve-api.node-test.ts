import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

function fixture(run: (root: string, schema: string, source: string) => void): void {
  const root = mkdtempSync(join(tmpdir(), "epc-api-check-"));
  try {
    const sourceDir = join(root, "services", "epaperclip", "src");
    mkdirSync(sourceDir, { recursive: true });
    mkdirSync(join(root, "scripts"));
    writeFileSync(join(root, "package.json"), '{"type":"module"}');
    for (const name of ["check-pve-api.ts", "check-pve-api.mjs"]) {
      copyFileSync(fileURLToPath(new URL(name, import.meta.url)), join(root, "scripts", name));
    }
    const schema = join(root, "schema.js");
    writeFileSync(
      schema,
      "const apiSchema = [\n" +
        JSON.stringify({
          path: "/example/{id}/read",
          info: { GET: { parameters: { properties: { limit: {}, "field[n]": {} } } } },
        }) +
        "\n];\n",
    );
    run(root, schema, join(sourceDir, "fixture.ts"));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

function cli(root: string, schema: string, name = "check-pve-api.ts") {
  const result = spawnSync(process.execPath, [join(root, "scripts", name), schema], { cwd: root, encoding: "utf8" });
  assert.ifError(result.error);
  assert.equal(result.signal, null);
  return { status: result.status, stdout: result.stdout, stderr: result.stderr };
}

test("conformance accepts literal parameters and reports dynamic calls separately", () =>
  fixture((root, schema, source) => {
    writeFileSync(
      source,
      'pve.call("GET", "/example/123/read", { limit: 2, field0: "x" });\npve.call(method, path);\n',
    );
    const result = cli(root, schema);
    assert.equal(result.status, 0);
    assert.match(
      result.stdout,
      /1 calls matched the schema \(1 with parameters checked\), 1 built from variables and not checked/,
    );
    assert.deepEqual(cli(root, schema, "check-pve-api.mjs"), result);
  }));

test("conformance still rejects unknown path, method and parameter", () =>
  fixture((root, schema, source) => {
    writeFileSync(
      source,
      'pve.call("GET", "/example/123/missing");\npve.call("POST", "/example/123/read");\npve.call("GET", "/example/123/read", { unexpected: 1 });\n',
    );
    const result = cli(root, schema);
    assert.equal(result.status, 1);
    assert.match(result.stdout, /3 problems:/);
    assert.match(result.stdout, /no such path/);
    assert.match(result.stdout, /path exists, but not for POST/);
    assert.match(result.stdout, /unknown parameter: unexpected/);
    assert.deepEqual(cli(root, schema, "check-pve-api.mjs"), result);
  }));

test("malformed schema fails closed rather than producing a passing validation", () =>
  fixture((root, schema, source) => {
    writeFileSync(source, 'pve.call("GET", "/example/123/read");');
    writeFileSync(schema, 'const apiSchema = [\n{"path":"/example/123/read","info":{"GET":null}}\n];');
    const result = cli(root, schema);
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /Invalid Proxmox API schema/);
  }));
