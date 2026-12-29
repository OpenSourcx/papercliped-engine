#!/usr/bin/env node
// Checks every Proxmox call in the code against Proxmox's own API schema (the data behind pve.proxmox.com/pve-docs/api-viewer).
//
//   node scripts/check-pve-api.ts [path/to/apidoc.js]      uses PVE_APIDOC or downloads the schema when no file is given
//
// For each `pve.call("METHOD", "/path", ...)` (and the client's own `this.call`) it checks that the path and method exist,
// and, where the parameters are written out as an object literal, that every name is one the endpoint takes. Calls built
// from variables can't be read statically; they are counted, not guessed at. Exit 1 on any mismatch, so it can gate a release.
import { existsSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const SOURCES = ["services/epaperclip/src", "packages/proxmox-client/src", "plugins/proxmox-sandbox/src"];
/** Names the code uses that Proxmox takes on every call or that the client adds itself. */
const IGNORE_PARAMS = new Set(["digest", "delete", "node"]);

async function loadSchema(arg: string | undefined): Promise<unknown> {
  let text;
  if (arg && existsSync(arg)) text = readFileSync(arg, "utf8");
  else {
    const r = await fetch("https://pve.proxmox.com/pve-docs/api-viewer/apidoc.js");
    if (!r.ok) throw new Error(`couldn't download the schema (${r.status}); pass a path to apidoc.js`);
    text = await r.text();
    if (arg) writeFileSync(arg, text);
  }
  // `const apiSchema = [ ... ]` followed by the viewer's own code: the array closes at the first `]` in column 0.
  const start = text.indexOf("[", text.indexOf("apiSchema"));
  const end = text.indexOf("\n]", start);
  return JSON.parse(text.slice(start, end + 2)) as unknown;
}

type Methods = Map<string, Set<string>>;
type Schema = Map<string, Methods>;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Validate the schema structure at the input boundary before indexing paths and methods. */
function flatten(tree: unknown, out: Schema = new Map()): Schema {
  if (!Array.isArray(tree)) throw new Error("Invalid Proxmox API schema: expected node array");
  for (const node of tree as unknown[]) {
    if (!isRecord(node)) throw new Error("Invalid Proxmox API schema: expected node object");
    if (node.info && node.path) {
      if (!isRecord(node.info) || typeof node.path !== "string") {
        throw new Error("Invalid Proxmox API schema: invalid path or method map");
      }
      const methods: Methods = new Map();
      for (const [method, info] of Object.entries(node.info)) {
        if (!isRecord(info)) throw new Error("Invalid Proxmox API schema: invalid method info");
        const parameters = info.parameters;
        if (parameters != null && !isRecord(parameters)) {
          throw new Error("Invalid Proxmox API schema: invalid parameters");
        }
        const properties = parameters?.properties;
        if (properties != null && !isRecord(properties)) {
          throw new Error("Invalid Proxmox API schema: invalid parameter properties");
        }
        methods.set(method, new Set(Object.keys(properties ?? {})));
      }
      out.set(node.path, methods);
    }
    if (node.children) flatten(node.children, out);
  }
  return out;
}

function walk(dir: string, acc: string[] = []): string[] {
  for (const f of readdirSync(dir)) {
    const p = join(dir, f);
    if (statSync(p).isDirectory()) {
      if (f !== "node_modules" && f !== "dist") walk(p, acc);
    } else if (f.endsWith(".ts") && !f.endsWith(".test.ts")) acc.push(p);
  }
  return acc;
}

/** Text from `open` (at the opening char) to its matching close, honouring strings and template literals. */
function balanced(src: string, open: number): number {
  const pairs: Readonly<Record<string, string | undefined>> = { "(": ")", "{": "}", "[": "]" };
  const opening = src[open];
  const close = opening === undefined ? undefined : pairs[opening];
  let depth = 0;
  for (let i = open; i < src.length; i++) {
    const c = src[i];
    if (c === '"' || c === "'" || c === "`") {
      const q = c;
      for (i++; i < src.length && src[i] !== q; i++) {
        if (src[i] === "\\") i++;
        else if (q === "`" && src[i] === "$" && src[i + 1] === "{") i = balanced(src, i + 1);
      }
    } else if (c === src[open]) depth++;
    else if (c === close && --depth === 0) return i;
  }
  return src.length - 1;
}

function splitTop(args: string): string[] {
  const parts: string[] = [];
  let last = 0;
  for (let i = 0; i < args.length; i++) {
    const c = args[i];
    if (c === '"' || c === "'" || c === "`") {
      const q = c;
      for (i++; i < args.length && args[i] !== q; i++) {
        if (args[i] === "\\") i++;
        else if (q === "`" && args[i] === "$" && args[i + 1] === "{") i = balanced(args, i + 1);
      }
    } else if (c === "(" || c === "{" || c === "[") i = balanced(args, i);
    else if (c === ",") {
      parts.push(args.slice(last, i).trim());
      last = i + 1;
    }
  }
  parts.push(args.slice(last).trim());
  return parts;
}

/** The keys of `{ a: 1, "b-c": 2, d, ...e }`, or null when it isn't a plain object literal. */
function literalKeys(text: string): string[] | null {
  if (!text.startsWith("{")) return null;
  const inner = text.slice(1, balanced(text, 0));
  const keys: string[] = [];
  for (const part of splitTop(inner)) {
    if (!part) continue;
    if (part.startsWith("...")) return null;
    const m = /^(?:"([^"]+)"|'([^']+)'|([A-Za-z_$][\w$]*))\s*(?::|$)/.exec(part);
    const key = m?.[1] ?? m?.[2] ?? m?.[3];
    if (key === undefined) return null;
    keys.push(key);
  }
  return keys;
}

const shape = (p: string): string[] => p.split("/").filter(Boolean);
function matchExact(codeSegs: string[], s: string[]): boolean {
  if (s.length !== codeSegs.length) return false;
  return s.every((seg, i) => seg.startsWith("{") || codeSegs[i] === "{x}" || seg === codeSegs[i]);
}
/** A path that starts with a variable (`${nodePath}/disks/smart`) may have it stand for several leading segments. */
function matchPath(codeSegs: string[], schemaPath: string, leadingVariable: boolean): boolean {
  const s = shape(schemaPath);
  if (matchExact(codeSegs, s)) return true;
  if (!leadingVariable || codeSegs[0] !== "{x}") return false;
  for (let k = 2; k <= 4 && k < s.length; k++) if (matchExact(codeSegs.slice(1), s.slice(k))) return true;
  return false;
}

export async function runConformance(
  root = ROOT,
  schemaPath = process.argv[2] ?? process.env.PVE_APIDOC,
): Promise<number> {
  const schema = flatten(await loadSchema(schemaPath));
  const methodsFor = (path: string): Methods => {
    const methods = schema.get(path);
    if (methods === undefined) throw new Error("Missing indexed API path");
    return methods;
  };
  const paths = [...schema.keys()];
  const problems: string[] = [];
  let checked = 0;
  let dynamic = 0;
  let keysChecked = 0;

  for (const dir of SOURCES) {
    const base = join(root, dir);
    if (!existsSync(base)) continue;
    for (const file of walk(base)) {
      const src = readFileSync(file, "utf8");
      const re = /\b(?:pve|this|client|c)\.call(?:<[^()]*?>)?\(/g;
      for (let m; (m = re.exec(src));) {
        const open = m.index + m[0].length - 1;
        const args = splitTop(src.slice(open + 1, balanced(src, open)));
        const method = /^["'](GET|POST|PUT|DELETE)["']$/.exec(args[0] ?? "")?.[1];
        const where = `${relative(root, file)}:${src.slice(0, m.index).split("\n").length}`;
        if (!method) {
          dynamic++;
          continue;
        }
        const pathArg = args[1] ?? "";
        if (!/^[`"']/.test(pathArg)) {
          dynamic++;
          continue;
        }
        const raw = pathArg.slice(1, -1);
        // `${seg(node)}` and friends are parameters; a `${...}` that spans a whole segment is one parameter, one that
        // is glued to text ("local:${x}") is part of a parameter value, so the segment is still one parameter.
        let template = raw.replace(/\$\{[^}]*(?:\{[^}]*\}[^}]*)*\}/g, "{x}");
        const q = template.indexOf("?");
        if (q >= 0) template = template.slice(0, q);
        const segs = shape(template).map((s) => (s.includes("{x}") ? "{x}" : s));
        const hits = paths.filter((p) => matchPath(segs, p, raw.startsWith("${")));
        const firstHit = hits[0];
        if (firstHit === undefined) {
          problems.push(`${where}  ${method} ${template}  (no such path)`);
          continue;
        }
        const withMethod = hits.filter((p) => methodsFor(p).has(method));
        if (!withMethod.length) {
          problems.push(
            `${where}  ${method} ${template}  (path exists, but not for ${method}; it has ${[...methodsFor(firstHit).keys()].join(", ")})`,
          );
          continue;
        }
        checked++;
        const keys = literalKeys(args[2] ?? "");
        if (keys && keys.length) {
          keysChecked++;
          const allowed = new Set<string>();
          for (const p of withMethod) {
            const parameters = methodsFor(p).get(method);
            if (!parameters) throw new Error("Missing indexed API method");
            for (const k of parameters) allowed.add(k);
          }
          // Indexed families (net0, scsi1, ide2, ...) are written as net[n] in the schema.
          const ok = (k: string): boolean =>
            allowed.has(k) ||
            IGNORE_PARAMS.has(k) ||
            [...allowed].some((a) => a.endsWith("[n]") && new RegExp(`^${a.slice(0, -3)}\\d+$`).test(k));
          const bad = keys.filter((k) => !ok(k));
          if (bad.length)
            problems.push(
              `${where}  ${method} ${template}  unknown parameter${bad.length > 1 ? "s" : ""}: ${bad.join(", ")}`,
            );
        }
      }
    }
  }

  console.log(
    `Proxmox API conformance: ${checked} calls matched the schema (${keysChecked} with parameters checked), ${dynamic} built from variables and not checked.`,
  );
  if (problems.length) {
    console.log(`\n${problems.length} problem${problems.length === 1 ? "" : "s"}:`);
    for (const p of problems) console.log("  " + p);
    return 1;
  }
  return 0;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exitCode = await runConformance();
}
