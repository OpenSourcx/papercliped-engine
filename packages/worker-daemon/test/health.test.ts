import { readFileSync } from "node:fs";
import { cp, mkdtemp, rm, writeFile } from "node:fs/promises";
import type { CpuInfo } from "node:os";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { Capabilities } from "@papercliped-engine/worker-fabric";
import { HealthCollector, parseNvidiaSmi, parseUnit, type HealthSources } from "../src/health.ts";

// Recorded from a real Jetson; see fixtures/orion/README.txt.
const ORION = join(import.meta.dirname, "fixtures/orion");
const recorded = (f: string) => readFileSync(join(ORION, f), "utf8");

const caps = (gpu: Capabilities["gpu"]): Capabilities => ({
  os: { name: "Ubuntu", version: "24.04" }, arch: "arm64", hostname: "private-host", cpu: { model: "test", cores: 1 }, memMb: 8192, gpu,
  storage: [], tools: {}, inference: null, networks: [], workspaceRoot: tmpdir(),
});
const target = (gpu: Capabilities["gpu"] = { present: true, kind: "jetson" }) => ({ workspaceRoot: tmpdir(), ollamaUrl: "http://ollama.test:11434", caps: caps(gpu) });
const unit = (load: string, active: string) => `LoadState=${load}\nActiveState=${active}`;
const cpu = (user: number, idle: number) => [{ model: "test", speed: 0, times: { user, nice: 0, sys: 0, idle, irq: 0 } }] as CpuInfo[];
/** An Ollama that answers these paths, and 404 for every other. */
const ollama = (paths: Record<string, unknown>) => (async (u: string) => {
  const path = new URL(u).pathname;
  return path in paths ? new Response(JSON.stringify(paths[path])) : new Response("no", { status: 404 });
}) as typeof fetch;
const refused = (async () => { throw new Error("refused"); }) as typeof fetch;
/** Every source missing. */
const nothing: HealthSources = { root: "/nonexistent", exec: async () => null, fetchFn: refused, cpus: () => [], memory: () => ({ totalMb: 0, availableMb: null }) };
const unavailable = {
  cpu: { pct: null, tempC: null }, memory: { totalMb: null, usedMb: null }, disk: { totalGb: null, freeGb: null },
  gpu: { pct: null, tempC: null, memUsedMb: null, memTotalMb: null }, services: { ollama: null, tailscaled: null },
  ollama: { answering: false, version: null, loaded: null },
};

describe("health readings", () => {
  it("reads a recorded Jetson: temperatures, and the GPU load nvidia-smi does not give", async () => {
    const h = await new HealthCollector({
      ...nothing, root: join(ORION, "root"), memory: () => ({ totalMb: 7485, availableMb: 5485 }),
      exec: async (cmd) => (cmd === "nvidia-smi" ? recorded("nvidia-smi.txt") : unit("loaded", "active")),
      fetchFn: ollama({ "/api/tags": { models: [] }, "/api/ps": JSON.parse(recorded("ollama-ps.json")), "/api/version": JSON.parse(recorded("ollama-version.json")) }),
    }).collect(target());
    expect(h.cpu.tempC).toBe(52.2);
    expect(h.gpu).toEqual({ pct: 0, tempC: 52.5, memUsedMb: null, memTotalMb: null });
    expect(h.memory).toEqual({ totalMb: 7485, usedMb: 2000 });
    expect(h.disk.totalGb).toBeGreaterThan(0);
    expect(h.services).toEqual({ ollama: "running", tailscaled: "running" });
    expect(h.ollama).toEqual({ answering: true, version: "0.40.15", loaded: [] });
  });
  it("reads all four GPU values of an ordinary NVIDIA card, and only plain numbers", async () => {
    const line = "NVIDIA GeForce RTX 4090, 37, 51, 1200, 24564";
    const h = await new HealthCollector({ ...nothing, exec: async (cmd) => (cmd === "nvidia-smi" ? `${line}\nsecond card, 1, 2, 3, 4` : null) }).collect(target({ present: true, kind: "nvidia" }));
    expect(h.gpu).toEqual({ pct: 37, tempC: 51, memUsedMb: 1200, memTotalMb: 24564 });
    expect(parseNvidiaSmi("card, [Unknown Error 9], , 1200 MiB, [N/A]")).toEqual({ pct: null, tempC: null, memUsedMb: null, memTotalMb: null });
  });
  it("has null, never 0, for every source that is missing", async () => {
    const h = await new HealthCollector(nothing).collect({ ...target(), workspaceRoot: "/nonexistent" });
    expect(h).toEqual(unavailable);
  });
  it("has null, never 0, for blank files, blank output and unknown available memory", async () => {
    const root = await mkdtemp(join(tmpdir(), "epw-health-"));
    try {
      await cp(join(ORION, "root"), root, { recursive: true });
      for (const f of ["sys/class/thermal/thermal_zone0/temp", "sys/class/thermal/thermal_zone1/temp", "sys/devices/platform/bus@0/17000000.gpu/load"]) await writeFile(join(root, f), "\n");
      const h = await new HealthCollector({ ...nothing, root, exec: async () => "", memory: () => ({ totalMb: 8192, availableMb: null }) }).collect({ ...target(), workspaceRoot: "/nonexistent" });
      expect(h).toEqual({ ...unavailable, memory: { totalMb: 8192, usedMb: null } });
    } finally { await rm(root, { recursive: true, force: true }); }
  });
  it("says there is no GPU only when the machine has none", async () => {
    expect((await new HealthCollector(nothing).collect(target({ present: false }))).gpu).toBeNull();
    expect((await new HealthCollector(nothing).collect(target({ present: true, kind: "apple" }))).gpu).toEqual(unavailable.gpu);
  });
  it("measures the CPU between two readings, so the first has no percent", async () => {
    const readings = [cpu(100, 900), cpu(130, 970), cpu(130, 970)];
    const c = new HealthCollector({ ...nothing, cpus: () => readings.shift()! });
    expect((await c.collect(target())).cpu.pct).toBeNull();
    expect((await c.collect(target())).cpu.pct).toBe(30);
    expect((await c.collect(target())).cpu.pct).toBeNull(); // no time passed: nothing was measured
  });
  it.each([
    ["active", unit("loaded", "active"), "running"],
    ["inactive", unit("loaded", "inactive"), "stopped"],
    ["failed", unit("loaded", "failed"), "failed"],
    ["activating (starting, or a restart loop)", unit("loaded", "activating"), null],
    ["not found", unit("not-found", "inactive"), null],
    ["without systemctl", null, null],
  ])("reports a service that is %s truthfully", async (_name, show, state) => {
    expect(parseUnit(show)).toBe(state);
    const h = await new HealthCollector({ ...nothing, exec: async (cmd, args) => (cmd === "systemctl" && args.includes("ollama.service") ? show : null) }).collect(target());
    expect(h.services).toEqual({ ollama: state, tailscaled: null });
  });
  it("tells an Ollama that does not answer, one that will not list its loaded models, and one with none loaded apart", async () => {
    const read = async (fetchFn: typeof fetch) => (await new HealthCollector({ ...nothing, fetchFn }).collect(target())).ollama;
    const tags = { models: [] }, version = { version: "0.40.15" };
    expect(await read(refused)).toEqual({ answering: false, version: null, loaded: null });
    expect(await read(ollama({ "/api/tags": tags, "/api/version": version }))).toEqual({ answering: true, version: "0.40.15", loaded: null });
    expect(await read(ollama({ "/api/tags": tags, "/api/version": version, "/api/ps": { models: [] } }))).toEqual({ answering: true, version: "0.40.15", loaded: [] });
    expect(await read(ollama({ "/api/tags": tags, "/api/ps": { models: [{ name: "a:1b", size: 2 * 1048576 }, { name: "b:1b" }] } }))).toEqual({ answering: true, version: null, loaded: [{ name: "a:1b", sizeMb: 2 }, { name: "b:1b", sizeMb: null }] });
  });
  it("only sends GET requests to Ollama, and caps what it is told before sending it on", async () => {
    const asked: string[] = [];
    const answer = ollama({ "/api/tags": { models: [] }, "/api/version": { version: "v".repeat(5000) }, "/api/ps": { models: Array.from({ length: 1000 }, () => ({ name: "m".repeat(5000), size: 1 })) } });
    const h = await new HealthCollector({ ...nothing, fetchFn: (async (u: string, init?: RequestInit) => { asked.push(`${init?.method ?? "GET"} ${new URL(u).pathname}`); return answer(u, init); }) as typeof fetch }).collect(target());
    expect(asked.sort()).toEqual(["GET /api/ps", "GET /api/tags", "GET /api/version"]);
    expect(h.ollama.loaded).toHaveLength(8);
    expect(JSON.stringify(h).length).toBeLessThan(2000);
  });
  it("holds no address, credential, host name or path", async () => {
    const root = await mkdtemp(join(tmpdir(), "private-workspace-"));
    try {
      const h = await new HealthCollector({
        ...nothing, exec: async (cmd) => (cmd === "systemctl" ? `${unit("loaded", "active")}\nprivate-log` : "private-gpu, 1, 2, 3, 4"),
        fetchFn: ollama({ "/api/tags": { models: [] }, "/api/version": { version: "1", host: "private-host" }, "/api/ps": { models: [{ name: "a:1b", size: 1, path: "/private-path" }] } }),
      }).collect({ workspaceRoot: root, ollamaUrl: "http://private-user:private-password@private-ollama:11434", caps: caps({ present: true, kind: "nvidia", name: "private-name" }) });
      expect(h).toMatchObject({ gpu: { pct: 1 }, ollama: { answering: true, loaded: [{ name: "a:1b" }] } });
      expect(h.disk.totalGb).not.toBeNull();
      expect(JSON.stringify(h)).not.toMatch(/private|http|11434|\//);
    } finally { await rm(root, { recursive: true, force: true }); }
  });
});
