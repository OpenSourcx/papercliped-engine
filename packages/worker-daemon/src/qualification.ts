import { execFile } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync, renameSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { codingProfile, workerLimits, type Capabilities, type CodingQualification } from "@papercliped-engine/worker-fabric";
import { inferenceEnvironment } from "./environment.ts";

export function readQualifications(dir: string): CodingQualification[] {
  try {
    const data = JSON.parse(readFileSync(join(dir, "qualifications.json"), "utf8"));
    return Array.isArray(data) ? data.filter((q) => q?.suite === "slug-v1" && typeof q.model === "string" && typeof q.passed === "boolean" && Number.isFinite(q.testedAt)) : [];
  } catch { return []; }
}

const NAMES = [["LunchVoice Hub", "lunchvoice-hub"], ["  Foo__BAR!!!  ", "foo-bar"], ["api", "api"], ["A---B", "a-b"], ["Room 101", "room-101"]] as const;
const EMPTY = ["", "   ", "!!!", "___"];
const q = (s: string) => JSON.stringify(s);

/** What the model sees. The decision is made by `judge`, in this process, so generated code can't report its own pass. */
const TEST = `import unittest
from slug import slugify
class SlugTests(unittest.TestCase):
    def test_names(self):
        for text, expected in [${NAMES.map(([text, expected]) => `(${q(text)}, ${q(expected)})`).join(", ")}]:
            with self.subTest(text=text): self.assertEqual(slugify(text), expected)
    def test_empty(self):
        for text in [${EMPTY.map(q).join(", ")}]:
            with self.subTest(text=text), self.assertRaises(ValueError): slugify(text)
`;

const MARK = "slug-v1-results ";
/** Calls the generated function on the inputs it is given and prints what came back. It knows no expected answer. */
const CALL = `import sys, json
out = sys.stdout
sys.stdout = sys.stderr
sys.path.insert(0, ".")
from slug import slugify
results = []
for text in json.loads(sys.argv[1]):
    try: results.append({"value": slugify(text)})
    except ValueError: results.append({"error": "ValueError"})
    except Exception as e: results.append({"error": type(e).__name__})
print("${MARK}" + json.dumps(results), file=out, flush=True)
`;

/** Compares the returned values and errors with the expected ones; returns what is wrong, or nothing for a pass. */
function judge(output: string): string[] {
  const lines = output.split("\n").filter((l) => l.startsWith(MARK));
  let results: unknown;
  try { results = lines.length === 1 ? JSON.parse(lines[0]!.slice(MARK.length)) : null; } catch { results = null; }
  if (!Array.isArray(results) || results.length !== NAMES.length + EMPTY.length) return ["the generated function did not return one result for every input"];
  const want = [...NAMES.map(([text, value]) => ({ text, value, error: undefined })), ...EMPTY.map((text) => ({ text, value: undefined, error: "ValueError" }))];
  return want.flatMap((w, i) => {
    const got = results[i] as { value?: unknown; error?: unknown } | null;
    return got && got.value === w.value && got.error === w.error ? [] : [`slugify(${q(w.text)}) gave ${JSON.stringify(got)}, expected ${w.error ?? q(w.value!)}`];
  });
}

export interface CommandResult { ok: boolean; output: string }
export type QualificationExec = (command: string, args: string[], cwd: string, env: NodeJS.ProcessEnv) => Promise<CommandResult>;
const exec: QualificationExec = (command, args, cwd, env) => new Promise((resolve) => {
  execFile(command, args, { cwd, env, timeout: 180_000, killSignal: "SIGKILL", maxBuffer: 1024 * 1024 }, (e, stdout, stderr) => resolve({ ok: !e, output: `${stdout}\n${stderr}${e ? `\n${e.message}` : ""}` }));
});

/** Deliberately one bounded attempt: never silently turn a greeting into coding readiness. */
export async function qualifyCoding(o: { dir: string; caps: Capabilities; model: string; gatePort: number; execute?: QualificationExec; fetchFn?: typeof fetch }) {
  const c = o.caps;
  const model = c.inference?.models.find((m) => m.name === o.model);
  const profile = codingProfile(o.model);
  if (!c.execution || !c.tools.aider || !c.tools.python) throw new Error("Install Aider and Python for the worker service account first.");
  if (!model?.digest || !profile) throw new Error("Choose an installed coding model with a known memory profile and digest.");
  if ((c.memory?.availableMb ?? 0) - workerLimits(c).reserveMemoryMb < profile.memoryMb) throw new Error("Not enough available physical memory to qualify this model. Unload other models or use a smaller model; swap is not model memory.");
  const maxContext = Math.min(c.inference?.maxContext ?? 4096, profile.maxContext);
  const env: NodeJS.ProcessEnv = { ...process.env, ...inferenceEnvironment(o.gatePort), PYTHONDONTWRITEBYTECODE: "1" };
  const base = env.OLLAMA_API_BASE!;
  // Must reach the running daemon's gate, never fall back to a raw listener.
  const health = await (o.fetchFn ?? fetch)(`${base}/epaperclip/health`, { signal: AbortSignal.timeout(3000) });
  const status = await health.json() as { gate?: boolean; upstream?: string; maxContext?: number | null; running?: number; queued?: number };
  if (!health.ok || status.gate !== true || (status.maxContext ?? null) !== (c.inference?.maxContext ?? null) || status.upstream !== c.inference?.url) throw new Error("The worker inference gate is unavailable, or its context or model endpoint differs. Restart the worker service before qualifying.");
  if (status.running || status.queued) throw new Error("Drain the worker and wait for its inference queue to empty before qualifying.");
  const dir = mkdtempSync(join(tmpdir(), "epw-qualify-"));
  const run = o.execute ?? exec;
  let output = "";
  let passed = false;
  try {
    writeFileSync(join(dir, "slug.py"), 'def slugify(text):\n    raise NotImplementedError("Implement me")\n');
    writeFileSync(join(dir, "test_slug.py"), TEST);
    writeFileSync(join(dir, "models.yml"), `- name: ollama_chat/${o.model}\n  extra_params:\n    num_ctx: ${maxContext}\n    max_tokens: 1024\n`);
    const a = await run("aider", ["slug.py", "--read", "test_slug.py", "--model", `ollama_chat/${o.model}`, "--weak-model", `ollama_chat/${o.model}`, "--edit-format", "whole", "--model-settings-file", "models.yml", "--map-tokens", "0", "--no-git", "--no-auto-lint", "--no-auto-test", "--no-analytics", "--no-check-update", "--no-show-release-notes", "--yes-always", "--message", "Implement slugify in slug.py only. Lowercase, replace each run outside ASCII a-z and 0-9 with one hyphen, trim leading/trailing hyphens, and raise ValueError for an empty result. Use the Python standard library. Do not modify the tests."], dir, env);
    output = a.output;
    const intact = readFileSync(join(dir, "test_slug.py"), "utf8") === TEST;
    // The tests, and Aider's notes about them, hold the expected answers: leave the process that runs generated code only slug.py.
    const code = readFileSync(join(dir, "slug.py"));
    rmSync(dir, { recursive: true });
    mkdirSync(dir, { mode: 0o700 });
    writeFileSync(join(dir, "slug.py"), code);
    const t = await run("python3", ["-I", "-c", CALL, JSON.stringify([...NAMES.map(([text]) => text), ...EMPTY])], dir, { PATH: env.PATH, PYTHONDONTWRITEBYTECODE: "1" });
    const wrong = judge(t.output);
    if (!intact) wrong.push("the qualification tests were modified");
    output += `\n${t.output}${wrong.map((w) => `\nFAIL: ${w}`).join("")}`;
    passed = a.ok && t.ok && !wrong.length;
  } catch (e) { output += `\n${(e as Error).message}`; }
  finally { rmSync(dir, { recursive: true, force: true }); }
  const report: CodingQualification = { suite: "slug-v1", model: o.model, digest: model.digest, aiderVersion: c.tools.aider, executedAs: `${c.execution.uid}:${c.execution.user}`, maxContext, passed, testedAt: Date.now() };
  mkdirSync(o.dir, { recursive: true });
  const records = [...readQualifications(o.dir).filter((q) => q.model !== o.model), report];
  const target = join(o.dir, "qualifications.json");
  writeFileSync(`${target}.${process.pid}.tmp`, JSON.stringify(records, null, 2), { mode: 0o600 });
  renameSync(`${target}.${process.pid}.tmp`, target);
  writeFileSync(join(o.dir, "qualification-last.log"), output, { mode: 0o600 });
  return report;
}
