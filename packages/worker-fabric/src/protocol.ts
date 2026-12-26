import type { SignedManageRequest } from "./manage.ts";

/** Messages inside the encrypted channel, and the capability report. */

export interface Capabilities {
  os: { name: string; version: string };
  arch: string;
  hostname: string;
  cpu: { model: string; cores: number };
  memMb: number;
  /** Snapshot for setup only; scheduling uses the latest heartbeat. Never add swap to memMb. */
  memory?: { availableMb: number | null; swapTotalMb: number; swapUsedMb: number };
  execution?: { user: string; uid: number | null; shellSlots: number; reserveMemoryMb: number };
  gpu: { present: boolean; name?: string; kind?: "jetson" | "nvidia" | "apple" | "other"; vramMb?: number };
  storage: { path: string; totalGb: number; freeGb: number }[];
  tools: Record<string, string>;
  inference: { runtime: "ollama"; url: string; models: { name: string; sizeMb?: number; digest?: string }[]; maxContext?: number; qualifications?: CodingQualification[] } | null;
  networks: { provider: "tailscale" | "lan" | "other"; address: string }[];
  workspaceRoot: string;
  /** Who the person chose to execute setup steps: Pin through the helper, or themselves with Pin guiding. */
  setupMode?: "pin" | "self";
  /** Whether the host can manage this machine (manage.ts), or why not. Workers from before management don't send it. */
  management?: "available" | "no_helper" | "user_install" | "unsupported";
}

/** Evidence for one bounded coding fixture, not a claim of general coding competence. */
export interface CodingQualification {
  suite: "slug-v1";
  model: string;
  digest: string;
  aiderVersion: string;
  executedAs: string;
  maxContext: number;
  passed: boolean;
  testedAt: number;
}

export interface Heartbeat {
  at: number;
  loadAvg: number | null;
  freeMemMb: number | null;
  swapUsedMb?: number;
  loadedModels?: { name: string; digest: string; ramMb: number; context: number }[];
  running: number;
  inferenceRunning: number;
  inferenceQueued: number;
}

export type ServiceState = "running" | "stopped" | "failed";

/** A worker's current readings, for display only: nothing schedules on them. `null` is always "could not be read", never zero. */
export interface Health {
  /** `pct` covers the time since the previous reading, so the first one has none. */
  cpu: { pct: number | null; tempC: number | null };
  memory: { totalMb: number | null; usedMb: number | null };
  /** The file system that holds the workspace root. */
  disk: { totalGb: number | null; freeGb: number | null };
  /** `null` when the machine has no GPU. */
  gpu: { pct: number | null; tempC: number | null; memUsedMb: number | null; memTotalMb: number | null } | null;
  services: { ollama: ServiceState | null; tailscaled: ServiceState | null };
  ollama: { answering: boolean | null; version: string | null; loaded: { name: string; sizeMb: number | null }[] | null };
}

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const isStr = (v: unknown): v is string => typeof v === "string";
const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const isList = (v: unknown, each: (x: Record<string, unknown>) => boolean) => Array.isArray(v) && v.every((x) => isObj(x) && each(x));
const opt = (v: unknown, ok: (v: unknown) => boolean) => v == null || ok(v);

/**
 * Whether a worker's report has the types `Capabilities` promises, field by field. A worker is not trusted to send a
 * sound one, and the scheduler and the console read every worker's report, so a malformed one must never get that far.
 */
export function validCapabilities(v: unknown): v is Capabilities {
  if (!isObj(v) || !isStr(v.arch) || !isStr(v.hostname) || !isStr(v.workspaceRoot) || !opt(v.setupMode, isStr) || !opt(v.management, isStr)) return false;
  if (!isObj(v.os) || !isStr(v.os.name) || !isStr(v.os.version)) return false;
  if (!isObj(v.cpu) || !isStr(v.cpu.model) || !isNum(v.cpu.cores) || v.cpu.cores < 0) return false;
  if (!isNum(v.memMb) || v.memMb <= 0) return false;
  if (!opt(v.memory, (m) => isObj(m) && (m.availableMb === null || isNum(m.availableMb)) && isNum(m.swapTotalMb) && isNum(m.swapUsedMb))) return false;
  if (!opt(v.execution, (e) => isObj(e) && isStr(e.user) && opt(e.uid, isNum) && isNum(e.shellSlots) && isNum(e.reserveMemoryMb))) return false;
  if (!isObj(v.gpu) || typeof v.gpu.present !== "boolean" || !opt(v.gpu.name, isStr) || !opt(v.gpu.kind, isStr) || !opt(v.gpu.vramMb, isNum)) return false;
  if (!isObj(v.tools) || !Object.values(v.tools).every(isStr)) return false;
  if (!isList(v.storage, (s) => isStr(s.path) && isNum(s.totalGb) && isNum(s.freeGb)) || !isList(v.networks, (n) => isStr(n.provider) && isStr(n.address))) return false;
  return opt(v.inference, (i) => isObj(i) && isStr(i.runtime) && isStr(i.url) && opt(i.maxContext, isNum)
    && isList(i.models, (m) => isStr(m.name) && opt(m.sizeMb, isNum) && opt(m.digest, isStr))
    && opt(i.qualifications, (l) => isList(l, (q) => [q.suite, q.model, q.digest, q.aiderVersion, q.executedAs].every(isStr) && isNum(q.maxContext) && isNum(q.testedAt) && typeof q.passed === "boolean")));
}

/** The well-formed entries of a heartbeat's loaded models, at most 64. */
export function validLoadedModels(v: unknown): NonNullable<Heartbeat["loadedModels"]> {
  return Array.isArray(v) ? v.filter((m) => isObj(m) && isStr(m.name) && isStr(m.digest) && isNum(m.ramMb) && isNum(m.context)).slice(0, 64) : [];
}

const within = (v: unknown, min: number, max: number) => (isNum(v) && v >= min && v <= max ? v : null);
const percent = (v: unknown) => within(v, 0, 100);
const celsius = (v: unknown) => within(v, -50, 200);
/** A size and a part of it (in use, or free). A part larger than its whole is impossible, and so is an empty whole. */
const sizes = (total: unknown, part: unknown): [number | null, number | null] => {
  const t = within(total, Number.MIN_VALUE, Number.MAX_SAFE_INTEGER);
  return [t, within(part, 0, t ?? Number.MAX_SAFE_INTEGER)];
};
const text = (v: unknown, max: number) => (isStr(v) && v ? v.slice(0, max) : null);
const service = (v: unknown): ServiceState | null => (v === "running" || v === "stopped" || v === "failed" ? v : null);

/**
 * A new reading from the known fields only, with wrong and impossible values as `null` and text and lists capped, or
 * `null` when it isn't a reading at all. The worker sends its reading through this and the host does not trust that it did.
 */
export function cleanHealth(v: unknown): Health | null {
  if (!isObj(v)) return null;
  const group = (k: string) => (isObj(v[k]) ? v[k] : {});
  const cpu = group("cpu"), memory = group("memory"), disk = group("disk"), gpu = group("gpu"), services = group("services"), ollama = group("ollama");
  const [totalMb, usedMb] = sizes(memory.totalMb, memory.usedMb);
  const [totalGb, freeGb] = sizes(disk.totalGb, disk.freeGb);
  const [memTotalMb, memUsedMb] = sizes(gpu.memTotalMb, gpu.memUsedMb);
  return {
    cpu: { pct: percent(cpu.pct), tempC: celsius(cpu.tempC) },
    memory: { totalMb, usedMb },
    disk: { totalGb, freeGb },
    // Only an explicit null says there is no GPU; anything malformed is a GPU that could not be read.
    gpu: v.gpu === null ? null : { pct: percent(gpu.pct), tempC: celsius(gpu.tempC), memUsedMb, memTotalMb },
    services: { ollama: service(services.ollama), tailscaled: service(services.tailscaled) },
    ollama: {
      answering: typeof ollama.answering === "boolean" ? ollama.answering : null, version: text(ollama.version, 40),
      loaded: Array.isArray(ollama.loaded) ? ollama.loaded.filter((m) => isObj(m) && isStr(m.name) && m.name).slice(0, 8).map((m) => ({ name: m.name.slice(0, 100), sizeMb: within(m.sizeMb, 0, Number.MAX_SAFE_INTEGER) })) : null,
    },
  };
}

/** worker -> host, unsolicited. */
export type WorkerEvent =
  | { ev: "caps"; caps: Capabilities; version: string }
  | { ev: "hb"; hb: Heartbeat }
  | { ev: "health"; health: Health }
  | { ev: "out"; id: string; stream: "stdout" | "stderr"; data: string }
  | { ev: "exit"; id: string; exitCode: number | null; signal: string | null; timedOut: boolean };

/** host -> worker request; the worker answers with a Response carrying the same id. */
export type Request =
  | { id: string; op: "ws.ensure"; args: { path: string; mode?: "directory" | "worktree"; repo?: string; ref?: string } }
  | { id: string; op: "ws.remove"; args: { path: string } }
  | { id: string; op: "exec"; args: { command: string; args?: string[]; cwd: string; env?: Record<string, string>; stdin?: string; timeoutMs?: number; owner: string } }
  | { id: string; op: "cancel"; args: { target: string; owner?: string } }
  | { id: string; op: "caps.refresh"; args: Record<string, never> }
  | { id: string; op: "inference.install"; args: { action: "ollama" | "pull"; model?: string } }
  | { id: string; op: "manage"; args: SignedManageRequest }
  | { id: string; op: "hello.ok"; args: { workerId: string; name: string; hbMs: number } }
  | { id: string; op: "revoked"; args: Record<string, never> };

export interface Response {
  id: string;
  ok: boolean;
  result?: unknown;
  error?: string;
}

/** Protocol limits shared by both sides. */
export const LIMITS = {
  /** Largest single output chunk the worker sends. */
  chunkBytes: 32 * 1024,
  /** Heartbeat interval; the host marks a worker offline after three missed beats. */
  heartbeatMs: 10_000,
  /** Health reading interval; the host calls a reading stale after three missed ones. */
  healthMs: 15_000,
  /** How long a pairing code or pending request lives. */
  pairingTtlMs: 15 * 60_000,
  maxPending: 20,
} as const;
