import { chmodSync, mkdirSync, mkdtempSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { execFile, execFileSync } from "node:child_process";
import { describe, expect, it } from "vitest";
import { cgroupMemory, parseMeminfo, parseVmStat } from "../src/memory.ts";
import { commandEnvironment, inferenceEnvironment, workerPath } from "../src/environment.ts";
import { qualifyCoding, readQualifications, type QualificationExec } from "../src/qualification.ts";
import { contextLimit, type Capabilities } from "@papercliped-engine/worker-fabric";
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
