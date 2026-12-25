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

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const isStr = (v: unknown): v is string => typeof v === "string";
const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const isList = (v: unknown, each: (x: Record<string, unknown>) => boolean) => Array.isArray(v) && v.every((x) => isObj(x) && each(x));

/**
 * Whether a worker's report has the shape the host relies on. A worker is not trusted to send a sound one, and the
 * scheduler reads every worker's report for every request, so a malformed one must never get that far.
 */
export function validCapabilities(v: unknown): v is Capabilities {
  if (!isObj(v) || !isStr(v.arch) || !isStr(v.hostname)) return false;
  if (!isObj(v.os) || !isStr(v.os.name) || !isStr(v.os.version)) return false;
  if (!isObj(v.cpu) || !isStr(v.cpu.model) || !isNum(v.cpu.cores) || v.cpu.cores < 0) return false;
  if (!isNum(v.memMb) || v.memMb <= 0) return false;
  if (v.memory != null && (!isObj(v.memory) || (v.memory.availableMb !== null && !isNum(v.memory.availableMb)))) return false;
  if (v.execution != null && (!isObj(v.execution) || !isStr(v.execution.user))) return false;
  if (!isObj(v.gpu) || typeof v.gpu.present !== "boolean" || (v.gpu.vramMb != null && !isNum(v.gpu.vramMb))) return false;
  if (!isObj(v.tools) || !Object.values(v.tools).every(isStr) || !isStr(v.workspaceRoot)) return false;
  if (!isList(v.storage, (s) => isStr(s.path) && isNum(s.totalGb) && isNum(s.freeGb)) || !isList(v.networks, (n) => isStr(n.provider) && isStr(n.address))) return false;
  const i = v.inference;
  return i == null || (isObj(i) && isStr(i.url) && isList(i.models, (m) => isStr(m.name)) && (i.maxContext == null || isNum(i.maxContext))
    && (i.qualifications == null || isList(i.qualifications, (q) => isStr(q.model) && typeof q.passed === "boolean")));
}

/** The well-formed entries of a heartbeat's loaded models, at most 64. */
export function validLoadedModels(v: unknown): NonNullable<Heartbeat["loadedModels"]> {
  return Array.isArray(v) ? v.filter((m) => isObj(m) && isStr(m.name) && isStr(m.digest) && isNum(m.ramMb) && isNum(m.context)).slice(0, 64) : [];
}

/** worker -> host, unsolicited. */
export type WorkerEvent =
  | { ev: "caps"; caps: Capabilities; version: string }
  | { ev: "hb"; hb: Heartbeat }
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
  /** How long a pairing code or pending request lives. */
  pairingTtlMs: 15 * 60_000,
  maxPending: 20,
} as const;
