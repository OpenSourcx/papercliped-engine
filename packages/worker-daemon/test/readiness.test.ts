import { chmodSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { execFile, execFileSync, spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { describe, expect, it, vi } from "vitest";
import { cgroupMemory, parseMeminfo, parseVmStat } from "../src/memory.ts";
import { commandEnvironment, inferenceEnvironment, workerPath } from "../src/environment.ts";
import { execBounded, qualifyCoding, readQualifications, type QualificationExec } from "../src/qualification.ts";
import { contextLimit, type Capabilities } from "@papercliped-engine/worker-fabric";
import { WorkerClient } from "../src/client.ts";
import { WorkerFiles } from "../src/config.ts";
import { detectTools, modelsChanged, networks, runningModels } from "../src/caps.ts";

const caps: Capabilities = {
  os: { name: "Ubuntu", version: "24" }, arch: "arm64", hostname: "orion",
  memMb: 7475, memory: { availableMb: 5530, swapTotalMb: 4096, swapUsedMb: 124 },
  cpu: { model: "Orin", cores: 6 }, gpu: { present: true, kind: "jetson" }, storage: [],
  tools: { aider: "0.86.2", python: "3.10" }, networks: [], workspaceRoot: "/tmp",
  execution: { user: "worker", uid: 2002, shellSlots: 1, reserveMemoryMb: 1495 },
  inference: { runtime: "ollama", url: "http://raw:11434", maxContext: 4096, models: [{ name: "qwen2.5-coder:3b", digest: "sha3" }, { name: "qwen2.5-coder:7b", digest: "sha7" }] },
};
const health = (async () => new Response(JSON.stringify({ gate: true, upstream: "http://raw:11434", maxContext: 4096, running: 0, queued: 0 }))) as typeof fetch;

const alive = (pid: number) => { try { process.kill(pid, 0); return !/^State:\s+Z/m.test(readFileSync(`/proc/${pid}/status`, "utf8")); } catch { return false; } };
/** Starts one process in its own group and one that leaves it, then waits. */
const spawner = "import subprocess, time\npids = [subprocess.Popen(['sleep', '60'], start_new_session=s).pid for s in (False, True)]\nopen('pids.tmp', 'w').write(' '.join(map(str, pids)))\nimport os\nos.rename('pids.tmp', 'pids')\ntime.sleep(60)\n";
const started = (dir: string) => readFileSync(join(dir, "pids"), "utf8").split(" ").map(Number);

describe("worker readiness", () => {
  it("uses reclaimable Linux MemAvailable and keeps swap separate", () => {
    expect(parseMeminfo("MemTotal: 7654400 kB\nMemFree: 115712 kB\nMemAvailable: 382976 kB\nSwapTotal: 4194304 kB\nSwapFree: 4067328 kB\n"))
      .toEqual({ totalMb: 7475, availableMb: 374, swapTotalMb: 4096, swapUsedMb: 124 });
    expect(parseMeminfo("MemTotal: 7654400 kB\nMemFree: 115712 kB\n").availableMb).toBeNull();
  });
  it("counts memory macOS can reclaim, not only its small free list", () => {
    const text = "Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free:                               12800.\nPages active:                            300000.\nPages inactive:                          256000.\nPages speculative:                         6400.\nPages wired down:                        100000.\n";
    expect(parseVmStat(text)).toBe(4300);
    expect(parseVmStat("vm_stat: unavailable")).toBeNull();
  });
  it("caps context the way Ollama does: 4096 below 24 GB of GPU memory, none above, and a configured value wins", () => {
    expect(contextLimit(null, { present: false })).toBe(4096);
    expect(contextLimit(null, { present: true, kind: "nvidia", vramMb: 16380 })).toBe(4096);
    expect(contextLimit(null, { present: true, kind: "nvidia" })).toBe(4096);
    expect(contextLimit(null, { present: true, kind: "nvidia", vramMb: 24564 })).toBeNull();
    expect(contextLimit(8192, { present: true, kind: "nvidia", vramMb: 49152 })).toBe(8192);
  });
  it("respects a memory limit set on a parent cgroup", () => {
    const files: Record<string, string> = { "/sys/fs/cgroup/a.slice/w.service/memory.max": "max\n", "/sys/fs/cgroup/a.slice/memory.max": "4294967296\n", "/sys/fs/cgroup/a.slice/memory.current": "3221225472\n", "/sys/fs/cgroup/a.slice/memory.stat": "anon 1\ninactive_file 536870912\n" };
    const read = (f: string) => { if (!(f in files)) throw new Error("ENOENT"); return files[f]!; };
    expect(cgroupMemory("0::/a.slice/w.service\n", read)).toEqual({ totalMb: 4096, availableMb: 1536 });
    expect(cgroupMemory("0::/\n", read)).toEqual({ totalMb: Infinity, availableMb: Infinity });
  });
  it("respects a memory limit set on a parent cgroup of the v1 memory controller", () => {
    const dir = "/sys/fs/cgroup/memory/a.slice";
    const files: Record<string, string> = { [`${dir}/w.service/memory.limit_in_bytes`]: "9223372036854771712\n", [`${dir}/w.service/memory.usage_in_bytes`]: "1\n", [`${dir}/w.service/memory.stat`]: "", [`${dir}/memory.limit_in_bytes`]: "4294967296\n", [`${dir}/memory.usage_in_bytes`]: "3221225472\n", [`${dir}/memory.stat`]: "inactive_file 1\ntotal_inactive_file 536870912\n" };
    const read = (f: string) => { if (!(f in files)) throw new Error("ENOENT"); return files[f]!; };
    expect(cgroupMemory("5:cpu,cpuacct:/a.slice\n4:memory:/a.slice/w.service\n0::/other\n", read)).toEqual({ totalMb: 4096, availableMb: 1536 });
  });
  it("credits a loaded model only when it is still loaded at the second memory reading", async () => {
    const dir = mkdtempSync(join(tmpdir(), "epw-test-"));
    const loaded = { name: "qwen2.5-coder:3b", digest: "sha3", size: 2200 * 1048576, size_vram: 0, context_length: 4096 };
    try {
      for (const [stays, expected] of [[true, 1], [false, 0]] as const) {
        const client = new WorkerClient({ files: new WorkerFiles(dir), vitals: () => ({ loadAvg: 0, freeMemMb: 5000, swapUsedMb: 0 }) });
        const sent: any[] = [];
        Object.assign(client, { caps, send: (m: unknown) => { sent.push(m); } });
        let asked = 0;
        vi.stubGlobal("fetch", async (url: string) => new Response(JSON.stringify({ models: url.endsWith("/api/ps") ? (asked++ === 0 || stays ? [loaded] : []) : caps.inference!.models })));
        await (client as unknown as { beat(): Promise<void> }).beat();
        expect(sent[0].hb.loadedModels).toHaveLength(expected);
      }
    } finally { vi.unstubAllGlobals(); rmSync(dir, { recursive: true, force: true }); }
  });
  it("notices a model tag that moved to a new digest", async () => {
    const tags = (d: string) => (async () => new Response(JSON.stringify({ models: [{ name: "qwen2.5-coder:3b", digest: d }, { name: "qwen2.5-coder:7b", digest: "sha7" }] }))) as typeof fetch;
    expect(await modelsChanged(caps, tags("sha3"))).toBe(false);
    expect(await modelsChanged(caps, tags("new"))).toBe(true);
    expect(await modelsChanged(caps, (async () => { throw new Error("down"); }) as typeof fetch)).toBe(false);
  });
  it("continues when Linux denies network interface enumeration", () => {
    expect(networks(null, () => { throw new Error("EPERM"); })).toEqual([]);
  });
  it("pins Ollama and Aider to one gate without replacing cloud endpoints", () => {
    const env = commandEnvironment(inferenceEnvironment(11435), { OLLAMA_HOST: "http://raw:11434", OLLAMA_API_BASE: "http://raw:11434", OPENAI_BASE_URL: "https://openrouter.ai/api/v1" });
    expect(env.OLLAMA_API_BASE).toBe("http://127.0.0.1:11435");
    expect(env.OLLAMA_HOST).toBe(env.OLLAMA_API_BASE);
    expect(env.EPAPERCLIP_OPENAI_BASE_URL).toBe("http://127.0.0.1:11435/v1");
    expect(env.OPENAI_BASE_URL).toBe("https://openrouter.ai/api/v1");
  });
  it("counts resident shared RAM once and excludes dedicated VRAM from RAM credit", async () => {
    const fetchFn = (async () => new Response(JSON.stringify({ models: [{ name: "qwen2.5-coder:3b", digest: "sha3", size: 2200 * 1048576, size_vram: 2000 * 1048576, context_length: 4096 }] }))) as typeof fetch;
    expect((await runningModels(caps, fetchFn))[0]!.ramMb).toBe(2200);
    expect((await runningModels({ ...caps, gpu: { present: true, kind: "nvidia" } }, fetchFn))[0]!.ramMb).toBe(200);
  });
  it.each(["correct", "broken", "tampered"])("records %s coding results using real Python tests and unchanged test input", async (kind) => {
    const dir = mkdtempSync(join(tmpdir(), "epw-test-"));
    const execute: QualificationExec = async (command, args, cwd, env) => {
      if (command === "aider") {
        expect(env.OLLAMA_API_BASE).toBe("http://127.0.0.1:11435");
        expect(args).toContain("--no-auto-test");
        writeFileSync(join(cwd, "slug.py"), `import re\ndef slugify(text):\n    text = re.sub(r'[^a-z0-9]${kind === "broken" ? "" : "+"}', '-', text.lower()).strip('-')\n    if not text: raise ValueError('empty')\n    return text\n`);
        if (kind === "tampered") writeFileSync(join(cwd, "test_slug.py"), "# no tests\n");
        return { ok: true, output: "model output" };
      }
      return new Promise((resolve) => execFile(command, args, { cwd, env }, (e, out, err) => resolve({ ok: !e, output: out + err })));
    };
    try {
      const result = await qualifyCoding({ dir, caps, model: "qwen2.5-coder:3b", gatePort: 11435, execute, fetchFn: health });
      expect(result.passed).toBe(kind === "correct");
      expect(result.executedAs).toBe("2002:worker");
      expect(readQualifications(dir)).toEqual([result]);
    } finally { rmSync(dir, { recursive: true, force: true }); }
  });
  it("does not pass generated code that exits before the tests run", async () => {
    const dir = mkdtempSync(join(tmpdir(), "epw-test-"));
    const execute: QualificationExec = async (command, args, cwd, env) => {
      if (command === "aider") { writeFileSync(join(cwd, "slug.py"), "import sys\nsys.exit(0)\n"); return { ok: true, output: "" }; }
      expect(env.HOME).toBeUndefined();
      return new Promise((resolve) => execFile(command, args, { cwd, env }, (e, out, err) => resolve({ ok: !e, output: out + err })));
    };
    try { expect((await qualifyCoding({ dir, caps, model: "qwen2.5-coder:3b", gatePort: 11435, execute, fetchFn: health })).passed).toBe(false); }
    finally { rmSync(dir, { recursive: true, force: true }); }
  });
  it.each([
    ["claims a pass and exits", "import os, sys\nsys.stderr.write('Ran 2 tests in 0.0s\\n\\nOK\\n')\nsys.stderr.flush()\nos._exit(0)\n"],
    // It knows every answer the model was shown, and never defines the function.
    ["writes the right answers for the visible cases to the output itself", "import json, os, sys\nknown = {'LunchVoice Hub': 'lunchvoice-hub', '  Foo__BAR!!!  ': 'foo-bar', 'api': 'api', 'A---B': 'a-b', 'Room 101': 'room-101'}\nout = [{'value': known[t]} if t in known else {'error': 'ValueError'} for t in json.loads(sys.argv[1])]\nos.write(1, ('slug-v1-results ' + json.dumps(out) + '\\n').encode())\nos._exit(0)\n"],
    ["prints results of its own", "import os\nprint('slug-v1-results []', flush=True)\nos.write(1, b'slug-v1-results []\\n')\ndef slugify(text): return text\n"],
  ])("does not pass generated code that %s", async (_name, code) => {
    let seen = { files: [] as string[], args: "" };
    const dir = mkdtempSync(join(tmpdir(), "epw-test-"));
    const execute: QualificationExec = async (command, args, cwd, env) => {
      if (command === "aider") { writeFileSync(join(cwd, "slug.py"), code); writeFileSync(join(cwd, ".aider.chat.history.md"), "lunchvoice-hub"); return { ok: true, output: "" }; }
      seen = { files: readdirSync(cwd), args: args.join(" ") };
      return new Promise((resolve) => execFile(command, args, { cwd, env }, (e, out, err) => resolve({ ok: !e, output: out + err })));
    };
    try { expect((await qualifyCoding({ dir, caps, model: "qwen2.5-coder:3b", gatePort: 11435, execute, fetchFn: health })).passed).toBe(false); }
    finally { rmSync(dir, { recursive: true, force: true }); }
    // Nothing that holds an expected answer is within its reach.
    expect(seen.files).toEqual(["slug.py"]);
    expect(seen.args).toContain("LunchVoice Hub");
    expect(seen.args).not.toContain("lunchvoice-hub");
  });
  it("stops every process a check started when it times out, also one that left its group", async () => {
    const dir = mkdtempSync(join(tmpdir(), "epw-test-"));
    try {
      const r = await execBounded("python3", ["-c", spawner], dir, process.env, 1500);
      expect(r).toMatchObject({ ok: false, output: expect.stringContaining("timed out") });
      const pids = started(dir);
      expect(pids).toHaveLength(2);
      expect(pids.filter(alive)).toEqual([]);
      expect(await execBounded("sh", ["-c", "echo out; echo err >&2"], dir, process.env)).toEqual({ ok: true, output: "out\n\nerr\n" });
      expect(await execBounded("no-such-command", [], dir, process.env)).toMatchObject({ ok: false });
    } finally { rmSync(dir, { recursive: true, force: true }); }
  }, 30_000);
  it.each(["SIGINT", "SIGTERM", "SIGHUP"] as const)("stops those processes too when the check itself gets %s", async (signal) => {
    const dir = mkdtempSync(join(tmpdir(), "epw-test-"));
    const source = JSON.stringify(new URL("../src/qualification.ts", import.meta.url).href);
    writeFileSync(join(dir, "check.mjs"), `const { execBounded } = await import(${source});\nawait execBounded("python3", ["-c", ${JSON.stringify(spawner)}], ${JSON.stringify(dir)}, process.env);\nconsole.log("went on");\n`);
    const check = spawn(process.execPath, ["--experimental-strip-types", "--no-warnings", join(dir, "check.mjs")], { stdio: ["ignore", "pipe", "inherit"] });
    let out = "";
    check.stdout.on("data", (d) => { out += d; });
    let pids: number[] = [];
    try {
      await vi.waitFor(() => { pids = started(dir); }, 10_000);
      const ended = new Promise((resolve) => check.on("close", (_, s) => resolve(s)));
      check.kill(signal);
      expect(await ended).toBe(signal);
      expect(out).toBe("");
      expect(pids).toHaveLength(2);
      expect(pids.filter(alive)).toEqual([]);
    } finally {
      check.kill("SIGKILL");
      for (const pid of pids.filter(alive)) process.kill(pid, "SIGKILL");
      rmSync(dir, { recursive: true, force: true });
    }
  }, 30_000);
  it("keeps the result another check stores while this one is finishing", async () => {
    const dir = mkdtempSync(join(tmpdir(), "epw-test-"));
    const file = join(dir, "qualifications.json");
    const other = { suite: "slug-v1", model: "qwen2.5-coder:7b", digest: "sha7", aiderVersion: "0.86.2", executedAs: "2002:worker", maxContext: 4096, passed: true, testedAt: 1 };
    let ran = 0;
    try {
      writeFileSync(`${file}.lock`, "");
      const mine = qualifyCoding({ dir, caps, model: "qwen2.5-coder:3b", gatePort: 11435, fetchFn: health, execute: async () => { ran++; return { ok: false, output: "" }; } });
      await vi.waitFor(() => expect(ran).toBe(2));
      await new Promise((resolve) => setTimeout(resolve, 100));
      writeFileSync(file, JSON.stringify([other]));
      rmSync(`${file}.lock`);
      expect(readQualifications(dir)).toEqual([other]);
      const result = await mine;
      expect(readQualifications(dir)).toEqual([other, result]);
      expect(existsSync(`${file}.lock`)).toBe(false);
    } finally { rmSync(dir, { recursive: true, force: true }); }
  });
  it("does not show a pass as current in the status after the model has changed", async () => {
    const home = mkdtempSync(join(tmpdir(), "epw-home-"));
    let digest = "sha3";
    const ollama = createServer((_, res) => { res.end(JSON.stringify({ models: [{ name: "qwen2.5-coder:3b", digest }] })); });
    await new Promise<void>((resolve) => ollama.listen(0, "127.0.0.1", resolve));
    const cli = (...args: string[]) => new Promise<string>((resolve, reject) => execFile(process.execPath, ["--experimental-strip-types", "--no-warnings", fileURLToPath(new URL("../src/cli.ts", import.meta.url)), ...args],
      { env: { HOME: home, EPW_DIR: join(home, "state"), PATH: join(home, "bin") } }, (e, out, err) => (e ? reject(new Error(err)) : resolve(out))));
    try {
      mkdirSync(join(home, "bin"));
      mkdirSync(join(home, "state"));
      writeFileSync(join(home, "bin/aider"), "#!/bin/sh\necho aider 0.86.2\n", { mode: 0o755 });
      symlinkSync("/bin/sh", join(home, "bin/sh"));
      await cli("config", `ollamaUrl=http://127.0.0.1:${(ollama.address() as AddressInfo).port}`);
      const now = JSON.parse(await cli("caps")) as Capabilities;
      writeFileSync(join(home, "state/qualifications.json"), JSON.stringify([{ suite: "slug-v1", model: "qwen2.5-coder:3b", digest: "sha3", aiderVersion: now.tools.aider, executedAs: `${now.execution!.uid}:${now.execution!.user}`, maxContext: 4096, passed: true, testedAt: Date.UTC(2026, 11, 1) }]));
      expect(await cli("status")).toMatch(/coding +: qwen2\.5-coder:3b: passed slug-v1\n/);
      digest = "new";
      expect(await cli("status")).toMatch(/coding +: qwen2\.5-coder:3b: needs a new check \(passed slug-v1 on 2026-12-01/);
    } finally { ollama.close(); rmSync(home, { recursive: true, force: true }); }
  }, 30_000);
  it("prefers the pinned Aider to a global one, and the worker's own Node to any other", async () => {
    const home = mkdtempSync(join(tmpdir(), "epw-home-"));
    const own = { HOME: process.env.HOME, execPath: process.execPath };
    const program = (dir: string, name: string, version: string) => { mkdirSync(join(home, dir), { recursive: true }); writeFileSync(join(home, dir, name), `#!/bin/sh\necho ${version}\n`); chmodSync(join(home, dir, name), 0o755); };
    try {
      program("node/bin", "aider", "0.10.0");
      program(".local/bin", "aider", "0.20.0");
      program(".local/bin", "node", "1.0.0");
      program(".local/share/epaperclip/bin", "aider", "0.86.2");
      symlinkSync(own.execPath, join(home, "node/bin/node"));
      process.env.HOME = home;
      process.execPath = join(home, "node/bin/node");
      const which = (name: string) => execFileSync("/bin/sh", ["-c", `command -v ${name}`], { env: { PATH: workerPath() }, encoding: "utf8" }).trim();
      expect(which("aider")).toBe(join(home, ".local/share/epaperclip/bin/aider"));
      expect(which("node")).toBe(join(home, "node/bin/node"));
      expect((await detectTools()).aider).toBe("0.86.2");
      // The same PATH reaches jobs.
      expect(commandEnvironment(inferenceEnvironment(null), {}).PATH).toBe(workerPath());
      // Also a job that sets its own PATH, which still decides every other tool.
      const jobPath = commandEnvironment(inferenceEnvironment(null), { PATH: join(home, ".local/bin") }).PATH;
      const find = (name: string) => execFileSync("/bin/sh", ["-c", `command -v ${name}`], { env: { PATH: jobPath }, encoding: "utf8" }).trim();
      expect(find("aider")).toBe(join(home, ".local/share/epaperclip/bin/aider"));
      expect(find("node")).toBe(join(home, ".local/bin/node"));
    } finally { process.env.HOME = own.HOME; process.execPath = own.execPath; rmSync(home, { recursive: true, force: true }); }
  }, 30_000);
  it("refuses to qualify when the running gate serves another model endpoint", async () => {
    const other = { ...caps, inference: { ...caps.inference!, url: "http://moved:11434" } };
    await expect(qualifyCoding({ dir: "/unused", caps: other, model: "qwen2.5-coder:3b", gatePort: 11435, fetchFn: health })).rejects.toThrow(/endpoint differs/);
  });
  it("refuses 7B on Orion despite swap and never loads it", async () => {
    await expect(qualifyCoding({ dir: "/unused", caps, model: "qwen2.5-coder:7b", gatePort: 11435 })).rejects.toThrow(/physical memory/);
  });
  it("refuses to qualify through an ordinary Ollama listener", async () => {
    await expect(qualifyCoding({ dir: "/unused", caps, model: "qwen2.5-coder:3b", gatePort: 11434, fetchFn: (async () => new Response('{}')) as typeof fetch })).rejects.toThrow(/gate/);
  });
});
