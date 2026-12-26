import { spawn } from "node:child_process";
import { randomBytes, randomInt } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync, renameSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { codingProfile, workerLimits, type Capabilities, type CodingQualification } from "@papercliped-engine/worker-fabric";
import { inferenceEnvironment } from "./environment.ts";
import { Runner } from "./runner.ts";

export function readQualifications(dir: string): CodingQualification[] {
  try {
    const data = JSON.parse(readFileSync(join(dir, "qualifications.json"), "utf8"));
    return Array.isArray(data) ? data.filter((q) => q?.suite === "slug-v1" && typeof q.model === "string" && typeof q.passed === "boolean" && Number.isFinite(q.testedAt)) : [];
  } catch { return []; }
}

/** What `epaperclip-worker status` prints. A stored result counts only while the worker still reports it: same model digest, Aider, account and context. */
export function codingStatus(stored: CodingQualification[], reported: CodingQualification[]): string {
  return stored.map((q) => {
    const result = `${q.passed ? "passed" : "failed"} slug-v1`;
    const current = reported.some((r) => r.model === q.model && r.digest === q.digest && r.testedAt === q.testedAt);
    return `${q.model}: ${current ? result : `needs a new check (${result} on ${new Date(q.testedAt).toISOString().slice(0, 10)}, but the model, Aider, account or context changed, or Ollama is not reachable)`}`;
  }).join(", ") || "not qualified";
}

/** Adds one result to the stored ones. The new file doubles as the lock, so two checks at once can't drop each other's result. */
async function publish(dir: string, report: CodingQualification) {
  const target = join(dir, "qualifications.json");
  const lock = `${target}.lock`;
  for (;;) {
    try { writeFileSync(lock, "", { mode: 0o600, flag: "wx" }); break; }
    catch (e) { if ((e as NodeJS.ErrnoException).code !== "EEXIST") throw e; }
    // Holding it takes milliseconds: an old one was left by a check that was killed.
    try { if (Date.now() - statSync(lock).mtimeMs > 10_000) rmSync(lock, { force: true }); } catch { /* released meanwhile */ }
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  writeFileSync(lock, JSON.stringify([...readQualifications(dir).filter((q) => q.model !== report.model), report], null, 2));
  renameSync(lock, target);
}

const NAMES = [["LunchVoice Hub", "lunchvoice-hub"], ["  Foo__BAR!!!  ", "foo-bar"], ["api", "api"], ["A---B", "a-b"], ["Room 101", "room-101"]] as const;
const EMPTY = ["", "   ", "!!!", "___"];
const q = (s: string) => JSON.stringify(s);

const pick = (from: string, max: number) => Array.from({ length: randomInt(1, max + 1) }, () => from[randomInt(from.length)]).join("");
/** Inputs the model never saw, new for every check, with the answer the rule in the prompt gives. */
function hiddenCases(): (readonly [string, string])[] {
  return Array.from({ length: 12 }, () => {
    const words = Array.from({ length: randomInt(2, 5) }, () => pick("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", 8));
    const gap = () => pick(" -_.,!/", 3);
    return [`${gap()}${words.map((w, i) => (i ? gap() : "") + w).join("")}${gap()}`, words.join("-").toLowerCase()] as const;
  });
}

/**
 * What the model sees. `judge` decides in this process, and also on hidden cases, so printing the visible answers is not
 * a pass. It is still evidence, not proof: this code runs as the worker account, which can change the stored result.
 */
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
function judge(output: string, names: (readonly [string, string])[]): string[] {
  const lines = output.split("\n").filter((l) => l.startsWith(MARK));
  let results: unknown;
  try { results = lines.length === 1 ? JSON.parse(lines[0]!.slice(MARK.length)) : null; } catch { results = null; }
  if (!Array.isArray(results) || results.length !== names.length + EMPTY.length) return ["the generated function did not return one result for every input"];
  const want = [...names.map(([text, value]) => ({ text, value, error: undefined })), ...EMPTY.map((text) => ({ text, value: undefined, error: "ValueError" }))];
  return want.flatMap((w, i) => {
    const got = results[i] as { value?: unknown; error?: unknown } | null;
    return got && got.value === w.value && got.error === w.error ? [] : [`slugify(${q(w.text)}) gave ${JSON.stringify(got)}, expected ${w.error ?? q(w.value!)}`];
  });
}

export interface CommandResult { ok: boolean; output: string }
export type QualificationExec = (command: string, args: string[], cwd: string, env: NodeJS.ProcessEnv) => Promise<CommandResult>;
/** Runs one command in its own process group, and returns only when nothing it started is left running. Interrupting this process stops the command too. */
export async function execBounded(command: string, args: string[], cwd: string, env: NodeJS.ProcessEnv, timeoutMs = 180_000): Promise<CommandResult> {
  // The tag finds processes that left the group, the same way a cancelled job's are found.
  const owner = `qualify-${randomBytes(8).toString("hex")}`;
  const child = spawn(command, args, { cwd, env: { ...env, EPAPERCLIP_LEASE_OWNER: owner }, detached: true, stdio: ["ignore", "pipe", "pipe"] });
  const kill = () => { try { if (child.pid) process.kill(-child.pid, "SIGKILL"); } catch { /* already gone */ } };
  const out = { stdout: "", stderr: "" };
  let why = "";
  const stop = (reason: string) => { why ||= reason; kill(); };
  for (const s of ["stdout", "stderr"] as const) child[s].setEncoding("utf8").on("data", (d: string) => { if (out[s].length + d.length > 1024 * 1024) stop("too much output"); else out[s] += d; });
  // The command has its own group, so Ctrl-C or a closed terminal reaches only this process.
  const signals = ["SIGINT", "SIGTERM", "SIGHUP"] as const;
  let interrupted: NodeJS.Signals | undefined;
  const interrupt = (s: NodeJS.Signals) => { interrupted ??= s; stop(`interrupted by ${s}`); };
  for (const s of signals) process.on(s, interrupt);
  const closed = new Promise<void>((resolve) => { child.on("close", () => resolve()); });
  const timer = setTimeout(() => stop(`timed out after ${timeoutMs} ms`), timeoutMs);
  const code = await new Promise<number | null>((resolve) => { child.on("exit", resolve); child.on("error", (e) => { why ||= e.message; resolve(null); }); });
  clearTimeout(timer);
  kill();
  try { await new Runner({ out() {}, exit() {} }).cancelAndWait(owner); } catch (e) { why ||= (e as Error).message; }
  for (const s of signals) process.off(s, interrupt);
  if (interrupted) {
    // End the way the signal would have, before a result is stored for a check that did not finish.
    process.kill(process.pid, interrupted);
    await new Promise(() => {});
  }
  // A process that dropped the tag could hold the pipes open for ever.
  await Promise.race([closed, new Promise((resolve) => setTimeout(resolve, 1000))]);
  child.stdout.destroy();
  child.stderr.destroy();
  if (code !== 0) why ||= `${command} exited with ${code ?? "a signal"}`;
  return { ok: !why, output: `${out.stdout}\n${out.stderr}${why ? `\n${why}` : ""}` };
}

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
  const run = o.execute ?? execBounded;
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
    const names = [...NAMES, ...hiddenCases()];
    const t = await run("python3", ["-I", "-c", CALL, JSON.stringify([...names.map(([text]) => text), ...EMPTY])], dir, { PATH: env.PATH, PYTHONDONTWRITEBYTECODE: "1" });
    const wrong = judge(t.output, names);
    if (!intact) wrong.push("the qualification tests were modified");
    output += `\n${t.output}${wrong.map((w) => `\nFAIL: ${w}`).join("")}`;
    passed = a.ok && t.ok && !wrong.length;
  } catch (e) { output += `\n${(e as Error).message}`; }
  finally { rmSync(dir, { recursive: true, force: true }); }
  const report: CodingQualification = { suite: "slug-v1", model: o.model, digest: model.digest, aiderVersion: c.tools.aider, executedAs: `${c.execution.uid}:${c.execution.user}`, maxContext, passed, testedAt: Date.now() };
  mkdirSync(o.dir, { recursive: true });
  await publish(o.dir, report);
  writeFileSync(join(o.dir, "qualification-last.log"), output, { mode: 0o600 });
  return report;
}
