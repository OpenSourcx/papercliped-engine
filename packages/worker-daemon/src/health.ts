import { readFile, readdir, statfs } from "node:fs/promises";
import { cpus } from "node:os";
import { join } from "node:path";
import { cleanHealth, type Capabilities, type Health, type ServiceState } from "@papercliped-engine/worker-fabric";
import { ollamaAddresses, probeOllama, sh } from "./caps.ts";
import { memorySnapshot } from "./memory.ts";

/**
 * The machine's current readings, taken as the worker's own user. Whatever can't be read is `null`, and one source that
 * fails leaves the others alone. No address, name or path of this machine goes into a reading.
 */

/** Injected in tests, which read recorded files under `root`. */
export interface HealthSources {
  root?: string;
  exec?: typeof sh;
  fetchFn?: typeof fetch;
  cpus?: typeof cpus;
  memory?: () => { totalMb: number; availableMb: number | null };
}
export interface HealthTarget { workspaceRoot: string; ollamaUrl: string; caps: Capabilities | null }

/** A plain decimal number. Blank text and "[N/A]" are unknown, where `Number("")` would say 0. */
const number = (s: string | null | undefined) => (s && /^-?\d+(\.\d+)?$/.test(s.trim()) ? Number(s) : null);
const round1 = (n: number) => Math.round(n * 10) / 10;

/** The first GPU's line of `nvidia-smi --query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total`. */
export function parseNvidiaSmi(csv: string | null): NonNullable<Health["gpu"]> {
  const [pct, tempC, memUsedMb, memTotalMb] = (csv?.split("\n")[0] ?? "").split(",").slice(-4).map(number);
  return { pct: pct ?? null, tempC: tempC ?? null, memUsedMb: memUsedMb ?? null, memTotalMb: memTotalMb ?? null };
}

/** `systemctl show` of one unit. Only a loaded unit in a settled state says something: a missing or starting one is unknown. */
export function parseUnit(show: string | null): ServiceState | null {
  const value = (key: string) => new RegExp(`^${key}=(.*)$`, "m").exec(show ?? "")?.[1];
  if (value("LoadState") !== "loaded") return null;
  return ({ active: "running", inactive: "stopped", failed: "failed" } as Record<string, ServiceState>)[value("ActiveState") ?? ""] ?? null;
}

/** World-readable GPU load on a Jetson, 0 to 1000; its nvidia-smi only says "[N/A]". The path depends on the release. */
const JETSON_GPU_LOAD = ["bus@0/17000000.gpu/load", "17000000.gpu/load", "gpu.0/load", "17000000.ga10b/load", "gpu.0/devfreq/17000000.gpu/load"];

export class HealthCollector {
  private readonly s: Required<HealthSources>;
  private previous: { idle: number; total: number } | null = null;

  constructor(s: HealthSources = {}) {
    this.s = { root: "/", exec: sh, fetchFn: fetch, cpus, memory: memorySnapshot, ...s };
  }

  async collect(t: HealthTarget): Promise<Health> {
    const memory = this.s.memory();
    const [temps, disk, ollama, ollamaUnit, tailscaledUnit] = await Promise.all([this.temperatures(), this.disk(t.workspaceRoot), this.ollama(t), this.unit("ollama"), this.unit("tailscaled")]);
    return cleanHealth({
      cpu: { pct: this.cpuPercent(), tempC: temps["cpu-thermal"] ?? temps.x86_pkg_temp ?? null },
      memory: { totalMb: memory.totalMb, usedMb: memory.availableMb === null ? null : memory.totalMb - memory.availableMb },
      disk,
      gpu: await this.gpu(t.caps, temps["gpu-thermal"] ?? null),
      services: { ollama: ollamaUnit, tailscaled: tailscaledUnit },
      ollama,
    })!;
  }

  private async read(path: string): Promise<string | null> {
    try { return await readFile(join(this.s.root, path), "utf8"); } catch { return null; }
  }

  private cpuPercent(): number | null {
    const now = { idle: 0, total: 0 };
    for (const { times } of this.s.cpus()) { now.idle += times.idle; now.total += times.user + times.nice + times.sys + times.idle + times.irq; }
    const before = this.previous;
    this.previous = now;
    if (!before || now.total <= before.total) return null;
    return round1(100 * (1 - (now.idle - before.idle) / (now.total - before.total)));
  }

  /** Thermal zones by type, in degrees C. */
  private async temperatures(): Promise<Record<string, number>> {
    const dir = "sys/class/thermal";
    const zones = (await readdir(join(this.s.root, dir)).catch(() => [])).filter((z) => z.startsWith("thermal_zone"));
    const out: Record<string, number> = {};
    await Promise.all(zones.map(async (z) => {
      const type = (await this.read(`${dir}/${z}/type`))?.trim();
      const milli = number(await this.read(`${dir}/${z}/temp`));
      if (type && milli !== null) out[type] = round1(milli / 1000);
    }));
    return out;
  }

  private async disk(workspaceRoot: string): Promise<Health["disk"]> {
    try {
      const s = await statfs(workspaceRoot);
      return { totalGb: round1((s.blocks * s.bsize) / 1e9), freeGb: round1((s.bavail * s.bsize) / 1e9) };
    } catch { return { totalGb: null, freeGb: null }; }
  }

  private async gpu(caps: Capabilities | null, thermal: number | null): Promise<Health["gpu"]> {
    if (caps && !caps.gpu.present) return null;
    const kind = caps?.gpu.kind;
    const g = parseNvidiaSmi(kind === "jetson" || kind === "nvidia" ? await this.s.exec("nvidia-smi", ["--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"]) : null);
    if (kind !== "jetson") return g;
    for (const p of JETSON_GPU_LOAD) {
      if (g.pct !== null) break;
      const load = number(await this.read(`sys/devices/platform/${p}`));
      if (load !== null) g.pct = round1(load / 10);
    }
    return { ...g, tempC: g.tempC ?? thermal };
  }

  private async unit(name: string): Promise<ServiceState | null> {
    return parseUnit(await this.s.exec("systemctl", ["show", `${name}.service`, "--property=LoadState,ActiveState"]));
  }

  /** Only asks what Ollama is doing: these requests never load a model and do not pass the inference gate. */
  private async ollama(t: HealthTarget): Promise<Health["ollama"]> {
    const ts = t.caps?.networks.find((n) => n.provider === "tailscale")?.address ?? null;
    const up = await probeOllama([...new Set([...(t.caps?.inference ? [t.caps.inference.url] : []), ...ollamaAddresses(t.ollamaUrl, ts)])], this.s.fetchFn);
    if (!up) return { answering: false, version: null, loaded: null };
    const get = async (path: string): Promise<Record<string, unknown> | null> => {
      try {
        const r = await this.s.fetchFn(`${up.url.replace(/\/+$/, "")}${path}`, { signal: AbortSignal.timeout(3000) });
        return r.ok ? await r.json() as Record<string, unknown> : null;
      } catch { return null; }
    };
    const [version, ps] = await Promise.all([get("/api/version"), get("/api/ps")]);
    const loaded = Array.isArray(ps?.models) ? (ps.models as { name?: unknown; size?: unknown }[]).map((m) => ({ name: m?.name, sizeMb: typeof m?.size === "number" ? Math.round(m.size / 1048576) : null })) : null;
    return { answering: true, version: version?.version, loaded } as Health["ollama"];
  }
}
