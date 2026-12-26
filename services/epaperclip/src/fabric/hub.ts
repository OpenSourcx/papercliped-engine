import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
import { LIMITS, ServerHandshake, fingerprint, generateIdentity, select, sha256hex, verificationString, newPairingSecret, encodePairing, recommendModels, usableMemory, type Candidate, type Capabilities, type Health, type Heartbeat, type Identity, type Requirements, type Transport, endpointsFor, type SchedRequest } from "@papercliped-engine/worker-fabric";
import type { StateStore } from "../state.ts";
import { HttpError } from "../http.ts";
import { DISRUPTIVE_ACTIONS, MODEL_CATALOG, installedModel, isManageAction, manageText, pullRefusal, signWith, validManageArg, type ManageAction } from "@papercliped-engine/worker-fabric";
import { redactLog } from "./redact.ts";
import { cleanHealth, modelErrors, reservationMb, requirementErrors, validCapabilities, validLoadedModels, workerLimits } from "@papercliped-engine/worker-fabric";

/**
 * The Worker Fabric hub: the durable registry of adopted workers and everything the host decides about them. It owns
 * identity, pairing, sessions, leases, scheduling and the audit trail (docs/WORKER-FABRIC.md). Sockets are handed in
 * through `accept`, so the same code runs behind the real listener and in tests.
 *
 * State that must survive a restart (workers, public keys, deny list, pairings by hash, leases, control tokens, audit)
 * is in `state.json` under the `fabric` setting; live connections and heartbeats are memory only.
 */

export interface WorkerRec {
  id: string;
  name: string;
  publicKey: string;
  fingerprint: string;
  state: "adopted" | "revoked";
  companies: string[] | null;
  shellSlots: number;
  inferenceSlots: number;
  draining: boolean;
  disabled: boolean;
  createdAt: number;
  adoptedBy: string;
  lastSeen: number | null;
  version: string | null;
  capabilities: Capabilities | null;
  transport: { provider: string; address: string } | null;
  /** Workspace paths of destroyed leases whose files are still to be removed. No new lease may use them until then. */
  cleanup: string[];
  /** Time of the last management request signed for this worker. Each new one is later, whatever the clock does. */
  managedAt?: number;
}
interface PairingRec { id: string; name: string; hash: string; createdAt: number; expiresAt: number; companies: string[] | null; by: string; state?: "used" | "cancelled"; endedAt?: number; workerId?: string }
/** What a lease reserves. Leases from before reservations were stored are charged by the same rule as new ones. */
const leaseMemoryMb = (l: LeaseRec) => l.memoryMb ?? reservationMb({ companyId: l.companyId, requirements: l.requirements, needsInference: l.needsInference });

/** A worker's hardware report, or null when an earlier version saved one the host can't rely on. Only that worker is then passed over. */
const reported = (w: WorkerRec) => (validCapabilities(w.capabilities) ? w.capabilities : null);

export interface LeaseRec {
  id: string;
  workerId: string;
  companyId: string;
  agentId: string;
  runId: string;
  environmentId: string;
  workspace: string;
  state: "active" | "released" | "stopped" | "destroyed";
  needsInference: boolean;
  memoryMb?: number;
  requirements?: Requirements;
  /** Keep capacity charged until cancellation is acknowledged, including while offline. */
  releasing?: boolean;
  createdAt: number;
  releasedAt?: number;
}
export interface AuditRec { n: number; at: number; actor: string; action: string; workerId?: string; detail?: string }
interface Stored {
  hostPublic?: string;
  workers: Record<string, WorkerRec>;
  pairings: Record<string, PairingRec>;
  denied: string[];
  leases: Record<string, LeaseRec>;
  tokens: Record<string, string | string[]>;
  audit: AuditRec[];
  seq: number;
}
export interface PendingRec { id: string; publicKey: string; fingerprint: string; verification: string; name: string; capabilities: Capabilities | null; requestedAt: number; expiresAt: number; remote: string }

/** What the hub needs from a socket: the `ws` WebSocket fits. */
export interface Sock {
  send(data: string): void;
  close(code?: number, reason?: string): void;
  terminate(): void;
  on(event: "message", cb: (data: Buffer | string) => void): unknown;
  on(event: "close", cb: () => void): unknown;
  on(event: "error", cb: (e: Error) => void): unknown;
}
type Session = { seal(v: unknown): string; open<T = unknown>(f: string): T };
interface Conn { connectedAt: number; sock: Sock; session: Session; workerId: string; lastFrame: number; hb: Heartbeat | null; health: (Health & { at: number }) | null; calls: Map<string, { resolve: (v: unknown) => void; reject: (e: Error) => void; timer: NodeJS.Timeout }>; execs: Map<string, Exec> }
interface Exec { onOut: (stream: "stdout" | "stderr", data: string) => void; resolve: (r: ExecResult) => void; leaseId: string; secrets: string[] }
export interface ExecResult { exitCode: number | null; signal: string | null; timedOut: boolean }
interface PendingConn { rec: PendingRec; conn: { sock: Sock; session: Session }; settle: (r: { approved: true; name: string; companies: string[] | null; by: string } | { approved: false }) => void }

export interface HubOptions {
  state: StateStore;
  now?: () => number;
  /** Where workers should connect: provider URLs for pairing codes. */
  transports?: () => Transport[];
  /** Shell slots for a worker that reports `cores` and has no limit set. */
  heartbeatMs?: number;
}

const SETTING = "fabric";
const AUDIT_MAX = 600;
/** Management records that nothing else in the list may push out, and how many refused outsiders are kept beside them. */
const MANAGE = "manage.";
const MANAGE_KEEP = 200;
const OUTSIDER = "management.refused";
const OUTSIDER_KEEP = 50;
/** How long a restart or update may keep "Stop draining" closed when the worker doesn't come back. */
const HOLD_MS = 5 * 60_000;
/** How long the host waits for each answer. */
const MANAGE_WAIT_MS: Record<ManageAction, number> = { "restart-worker": 15_000, "restart-ollama": 130_000, "model-pull": 12 * 3600_000, "model-remove": 60_000, logs: 40_000, update: 330_000 };
/** The most log text a browser gets, in bytes. */
const MAX_LOG = 64 * 1024;
const NO_MANAGEMENT: Record<string, string> = {
  no_helper: "Management isn't available on this worker: its root helper isn't installed.",
  user_install: "A worker installed with --user can't be managed: root can't trust a program that the worker's own user can change.",
  unsupported: "Only Linux workers can be managed.",
};
/** What a person reads while a disruptive action is under way. */
const UNDER_WAY: Partial<Record<ManageAction, string>> = { "restart-worker": "A worker restart", "restart-ollama": "An Ollama restart", "model-remove": "A model removal", update: "A worker update" };
/** A disruptive action that isn't over yet. `until` is null while its answer is awaited. */
interface Hold { action: ManageAction; conn: Conn; until: number | null }
const ID = /^[A-Za-z0-9_-]{1,64}$/;
const sanitizeKey = (s: string) => s.replace(/[^A-Za-z0-9_.-]+/g, "-").replace(/^[.-]+/, "").slice(0, 64) || "x";
const eq = (a: string, b: string) => {
  const x = Buffer.from(a);
  const y = Buffer.from(b);
  return x.length === y.length && timingSafeEqual(x, y);
};

export class FabricHub {
  readonly state: StateStore;
  private readonly now: () => number;
  private readonly host: Identity;
  private readonly conns = new Map<string, Conn>();
  private readonly pending = new Map<string, PendingConn>();
  private readonly listeners = new Set<(event: string, data: unknown) => void>();
  private readonly hbMs: number;
  /** Leases whose cancellation is in flight; a second request waits for the same answer. */
  private readonly stopping = new Map<string, Promise<boolean>>();
  /** Workspace removals in flight, by worker and path. */
  private readonly removing = new Map<string, Promise<void>>();
  private readonly resuming = new Map<string, Promise<LeaseRec>>();
  private readonly holds = new Map<string, Hold>();
  /** Workers with a model download running. */
  private readonly pulls = new Set<string>();
  private readonly transports: () => Transport[];
  private sweepTimer: NodeJS.Timeout | null = null;
  private readonly unauthed = new Map<string, number>();

  constructor(o: HubOptions) {
    this.state = o.state;
    this.now = o.now ?? Date.now;
    this.hbMs = o.heartbeatMs ?? LIMITS.heartbeatMs;
    this.transports = o.transports ?? (() => []);
    let priv = this.state.getSecret("fabric.hostKey");
    let pub = this.read().hostPublic;
    if (!priv || !pub) {
      const id = generateIdentity();
      priv = id.privatePem;
      pub = id.publicKey;
      this.state.setSecret("fabric.hostKey", priv);
      this.write({ ...this.read(), hostPublic: pub });
    }
    this.host = { privatePem: priv, publicKey: pub };
  }

  // ---- state

  private read(): Stored {
    const s = this.state.getSetting<Stored>(SETTING);
    return { workers: {}, pairings: {}, denied: [], leases: {}, tokens: {}, audit: [], seq: 0, ...s };
  }
  private write(s: Stored) {
    this.state.setSetting(SETTING, s);
  }
  private mutate<T>(fn: (s: Stored) => T): T {
    const s = this.read();
    const r = fn(s);
    this.write(s);
    return r;
  }

  hostKey(): { publicKey: string; fingerprint: string } {
    return { publicKey: this.host.publicKey, fingerprint: fingerprint(this.host.publicKey) };
  }

  // ---- audit and events

  audit(actor: string, action: string, workerId?: string, detail?: string): number {
    const n = this.mutate((s) => {
      s.seq += 1;
      s.audit.push({ n: s.seq, at: this.now(), actor, action, ...(workerId ? { workerId } : {}), ...(detail ? { detail: detail.slice(0, 300) } : {}) });
      let extra = s.audit.length - AUDIT_MAX;
      if (extra > 0) {
        const kept = new Set(s.audit.filter((e) => e.action.startsWith(MANAGE)).slice(-MANAGE_KEEP));
        s.audit = s.audit.filter((e) => extra <= 0 || kept.has(e) || extra-- <= 0);
      }
      return s.seq;
    });
    this.emit("audit", { action, workerId });
    return n;
  }
  /** Someone who may not manage workers asked to. Only the newest are kept, so asking often can't wash other records away. */
  refusedOutsider(actor: string, workerId: string, why: string) {
    this.mutate((s) => {
      const old = new Set(s.audit.filter((e) => e.action === OUTSIDER).slice(0, -(OUTSIDER_KEEP - 1)));
      if (old.size) s.audit = s.audit.filter((e) => !old.has(e));
    });
    this.audit(actor, OUTSIDER, workerId, why);
  }
  auditList(o: { after?: number; limit?: number; workerId?: string; management?: boolean } = {}): { events: AuditRec[]; latest: number } {
    const s = this.read();
    let ev = s.audit.filter((e) => e.n > (o.after ?? 0) && (!o.workerId || e.workerId === o.workerId) && (!o.management || e.action.startsWith(MANAGE)));
    ev = ev.slice(-(Math.min(Math.max(o.limit ?? 200, 1), 500)));
    return { events: ev, latest: s.seq };
  }
  subscribe(cb: (event: string, data: unknown) => void): () => void {
    this.listeners.add(cb);
    return () => void this.listeners.delete(cb);
  }
  private emit(event: string, data: unknown) {
    for (const l of this.listeners) {
      try {
        l(event, data);
      } catch {
        /* a slow or broken subscriber must not break the hub */
      }
    }
  }

  // ---- views

  private candidate(w: WorkerRec, leases: LeaseRec[]): Candidate {
    const mine = leases.filter((l) => l.workerId === w.id && (l.state === "active" || l.releasing));
    const hb = this.conns.get(w.id)?.hb;
    return {
      id: w.id, name: w.name, state: w.state, online: this.online(w.id), draining: w.draining, disabled: w.disabled, companies: w.companies,
      shellSlots: w.shellSlots, inferenceSlots: w.inferenceSlots, shellLeases: mine.length, inferenceLeases: mine.filter((l) => l.needsInference).length,
      freeMemMb: hb && this.now() - hb.at < this.hbMs * 3 ? hb.freeMemMb : null,
      loadedModels: hb?.loadedModels,
      reservedMemoryMb: mine.reduce((sum, l) => sum + (leaseMemoryMb(l)), 0), capabilities: reported(w),
    };
  }
  online(workerId: string): boolean {
    const c = this.conns.get(workerId);
    return !!c && this.now() - c.lastFrame < this.hbMs * 3;
  }
  workerView(w: WorkerRec) {
    const c = this.conns.get(w.id);
    const leases = Object.values(this.read().leases).filter((l) => l.workerId === w.id && (l.state === "active" || l.releasing));
    return {
      id: w.id, name: w.name, state: w.state, online: this.online(w.id), draining: w.draining, disabled: w.disabled, fingerprint: w.fingerprint, version: w.version,
      lastSeen: c ? this.now() : w.lastSeen, connectedSince: c ? c.connectedAt : null, transport: w.transport, companies: w.companies, shellSlots: w.shellSlots, inferenceSlots: w.inferenceSlots,
      usage: { shellLeases: leases.length, reservedMemoryMb: leases.reduce((n, l) => n + (leaseMemoryMb(l)), 0), inferenceRunning: c?.hb?.inferenceRunning ?? 0, inferenceQueued: c?.hb?.inferenceQueued ?? 0, loadAvg: c?.hb?.loadAvg ?? null, freeMemMb: c?.hb?.freeMemMb ?? null, swapUsedMb: c?.hb?.swapUsedMb ?? null },
      capabilities: reported(w),
      // Display only: `candidate` must never read it.
      health: c?.health && this.online(w.id) ? { ...c.health, stale: this.now() - c.health.at > LIMITS.healthMs * 3 } : null,
    };
  }
  workers() {
    return Object.values(this.read().workers).sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id)).map((w) => this.workerView(w));
  }
  worker(id: string): WorkerRec | undefined {
    return this.read().workers[id];
  }
  leases(workerId?: string): LeaseRec[] {
    return Object.values(this.read().leases).filter((l) => !workerId || l.workerId === workerId).sort((a, b) => b.createdAt - a.createdAt);
  }
  /** The key fingerprint of a request that was just approved (it leaves the pending list when it settles). */
  pendingFingerprint(id: string): string | null {
    return this.pending.get(id)?.rec.fingerprint ?? this.lastApproved.get(id) ?? null;
  }
  private readonly lastApproved = new Map<string, string>();
  pendingList() {
    this.expirePending();
    return [...this.pending.values()].map((p) => p.rec);
  }

  // ---- pairing

  /** Issues a single-use pairing code. The secret is returned once; only its hash is kept. */
  createPairing(by: string, o: { name?: string; companies?: string[] | null; transport?: string | null } = {}): { id: string; code: string; expiresAt: number } {
    const id = randomBytes(8).toString("hex");
    const secret = newPairingSecret();
    const rec: PairingRec = { id, name: (o.name ?? "").slice(0, 80), hash: sha256hex(secret), createdAt: this.now(), expiresAt: this.now() + LIMITS.pairingTtlMs, companies: o.companies ?? null, by };
    const urls = endpointsFor(this.transports(), o.transport);
    if (!urls.length) throw new HttpError(409, "no_transport", "No network address is available for workers to reach this host. Join a tailnet, or set EPC_FABRIC_PUBLIC_URL.");
    this.mutate((s) => {
      // Spent and expired codes stay visible for 15 minutes so the console can say what happened to them.
      for (const [k, p] of Object.entries(s.pairings)) if ((p.endedAt ?? p.expiresAt) + LIMITS.pairingTtlMs < this.now()) delete s.pairings[k];
      if (Object.values(s.pairings).filter((p) => !p.state && p.expiresAt > this.now()).length >= 50) throw new HttpError(429, "too_many_pairings", "Too many unused pairing codes. Cancel some first.");
      s.pairings[id] = rec;
    });
    this.audit(by, "pairing.create", undefined, rec.name || id);
    return { id, code: encodePairing({ urls, hostKey: this.host.publicKey, id, secret }), expiresAt: rec.expiresAt };
  }
  pairings() {
    const t = this.now();
    return Object.values(this.read().pairings)
      .filter((p) => (p.endedAt ?? p.expiresAt) + LIMITS.pairingTtlMs > t)
      .map((p) => ({ id: p.id, name: p.name, createdAt: p.createdAt, expiresAt: p.expiresAt, state: p.state ?? (p.expiresAt > t ? "pending" : "expired"), ...(p.workerId ? { workerId: p.workerId } : {}) }));
  }
  cancelPairing(by: string, id: string) {
    const had = this.mutate((s) => {
      const p = s.pairings[id];
      if (!p || p.state) return false;
      p.state = "cancelled";
      p.endedAt = this.now();
      return true;
    });
    if (had) this.audit(by, "pairing.cancel", undefined, id);
    return had;
  }
  /** Consumes a pairing atomically: the second use of one code always fails. */
  private consumePairing(p: { id: string; secret: string }): PairingRec | null {
    if (typeof p.id !== "string" || typeof p.secret !== "string") return null;
    return this.mutate((s) => {
      const rec = s.pairings[p.id];
      if (!rec || rec.state) return null;
      // Spent whether or not this attempt is right: guessing burns the code.
      rec.state = "used";
      rec.endedAt = this.now();
      if (rec.expiresAt < this.now() || !eq(rec.hash, sha256hex(p.secret))) {
        rec.state = undefined;
        delete s.pairings[p.id];
        return null;
      }
      return rec;
    });
  }

  private expirePending() {
    for (const [id, p] of this.pending) if (p.rec.expiresAt < this.now()) p.settle({ approved: false });
  }
  approvePending(by: string, id: string, o: { name?: string; companies?: string[] | null } = {}) {
    const p = this.pending.get(id);
    if (!p || p.rec.expiresAt < this.now()) throw new HttpError(404, "not_found", "That adoption request is gone or expired.");
    this.lastApproved.set(id, p.rec.fingerprint);
    if (this.lastApproved.size > 50) this.lastApproved.delete(this.lastApproved.keys().next().value as string);
    p.settle({ approved: true, name: (o.name ?? p.rec.name).slice(0, 80), companies: o.companies ?? null, by });
  }
  denyPending(by: string, id: string) {
    const p = this.pending.get(id);
    if (!p) throw new HttpError(404, "not_found", "That adoption request is gone.");
    this.audit(by, "adopt.deny", undefined, p.rec.verification);
    p.settle({ approved: false });
  }

  private adopt(publicKey: string, name: string, companies: string[] | null, by: string, caps: Capabilities | null, remote: string): WorkerRec {
    const fp = fingerprint(publicKey);
    return this.mutate((s) => {
      if (s.denied.includes(fp)) throw new Error("denied");
      const id = `wrk_${randomBytes(6).toString("hex")}`;
      const rec: WorkerRec = {
        id, name: name.trim() || caps?.hostname || id, publicKey, fingerprint: fp, state: "adopted", companies, shellSlots: caps ? workerLimits(caps).shellSlots : 1,
        inferenceSlots: caps?.inference ? 1 : 0, draining: false, disabled: false, createdAt: this.now(), adoptedBy: by, lastSeen: null, version: null, capabilities: caps, transport: { provider: "unknown", address: remote }, cleanup: [],
      };
      s.workers[id] = rec;
      return rec;
    });
  }

  // ---- connections

  /**
   * Takes a freshly accepted socket through the handshake. A worker never sees why it was refused: an unknown,
   * revoked or mismatched identity all end in the same close.
   */
  accept(sock: Sock, remote: string) {
    const hs = new ServerHandshake(this.host);
    let stage: "hello" | "auth" | "run" = "hello";
    let helloMode: "auth" | "adopt" = "auth";
    let helloWorker: string | undefined;
    let conn: Conn | null = null;
    const slot = this.unauthed.get(remote) ?? 0;
    if (slot >= 8) return void sock.terminate();
    this.unauthed.set(remote, slot + 1);
    let released = false;
    const freeSlot = () => {
      if (released) return;
      released = true;
      const n = (this.unauthed.get(remote) ?? 1) - 1;
      if (n <= 0) this.unauthed.delete(remote);
      else this.unauthed.set(remote, n);
    };
    const deadline = setTimeout(() => { if (stage !== "run") sock.terminate(); }, 15_000);
    deadline.unref();
    const reject = (action: string, detail?: string) => {
      this.audit("worker", action, helloWorker, `${remote}${detail ? ` ${detail}` : ""}`);
      sock.close(4403, "refused");
    };
    sock.on("error", () => {});
    sock.on("close", () => {
      clearTimeout(deadline);
      freeSlot();
      if (conn) this.dropConn(conn);
    });
    sock.on("message", (data) => {
      const text = typeof data === "string" ? data : data.toString("utf8");
      void (async () => {
        try {
          if (stage === "hello") {
            const { hello, challenge } = hs.onHello(text);
            helloMode = hello.mode;
            helloWorker = hello.workerId;
            stage = "auth";
            sock.send(challenge);
            return;
          }
          if (stage === "auth") {
            stage = "run";
            const { session, auth } = hs.onAuth(text);
            freeSlot();
            conn = await this.authenticate(sock, session, helloMode, helloWorker, auth, remote);
            if (!conn) return sock.close(4403, "refused");
            clearTimeout(deadline);
            return;
          }
          if (conn) this.onFrame(conn, text);
        } catch (e) {
          if (stage === "run" && conn) {
            this.audit("worker", "channel.error", conn.workerId, (e as Error).message);
            sock.close(4400, "bad frame");
          } else reject("handshake.failed", (e as Error).message);
        }
      })();
    });
  }

  private async authenticate(sock: Sock, session: Session, mode: "auth" | "adopt", wantId: string | undefined, auth: { pub: string; pairing?: { id: string; secret: string }; name?: string; caps?: Capabilities }, remote: string): Promise<Conn | null> {
    const s = this.read();
    const fp = fingerprint(auth.pub);
    if (s.denied.includes(fp)) return void this.audit("worker", "connect.revoked", wantId, `${remote} ${fp}`), null;
    const known = Object.values(s.workers).find((w) => w.publicKey === auth.pub);
    let rec: WorkerRec | null = null;
    if (known) {
      if (known.state !== "adopted") return void this.audit("worker", "connect.revoked", known.id, remote), null;
      if (mode === "auth" && wantId !== known.id) return void this.audit("worker", "connect.identity_mismatch", wantId, remote), null;
      rec = known;
    } else if (mode === "auth") {
      return void this.audit("worker", "connect.unknown", wantId, `${remote} ${fp}`), null;
    } else {
      const caps = validCapabilities(auth.caps) ? auth.caps : null;
      if (auth.pairing) {
        const p = this.consumePairing(auth.pairing);
        if (!p) return void this.audit("worker", "pairing.rejected", undefined, `${remote} ${fp} (code unknown, used, cancelled, expired or wrong)`), null;
        rec = this.adopt(auth.pub, (auth.name || p.name), p.companies, p.by, caps, remote);
        this.mutate((s) => { const pr = s.pairings[p.id]; if (pr) pr.workerId = rec!.id; });
        this.audit(p.by, "worker.adopt", rec.id, `pairing ${p.id}`);
      } else {
        const decision = await this.waitForApproval(sock, session, auth, caps, remote);
        if (!decision.approved) return void this.audit("worker", "adopt.denied", undefined, `${remote} ${fp}`), null;
        rec = this.adopt(auth.pub, decision.name, decision.companies, decision.by, caps, remote);
        this.audit(decision.by, "worker.adopt", rec.id, "approved request");
      }
    }
    return this.attach(sock, session, rec, remote);
  }

  private waitForApproval(sock: Sock, session: Session, auth: { pub: string; name?: string }, caps: Capabilities | null, remote: string) {
    this.expirePending();
    if (this.pending.size >= LIMITS.maxPending) return Promise.resolve({ approved: false as const });
    const id = randomBytes(6).toString("hex");
    const rec: PendingRec = { id, publicKey: auth.pub, fingerprint: fingerprint(auth.pub), verification: verificationString(auth.pub), name: (auth.name || caps?.hostname || "").slice(0, 80), capabilities: caps, requestedAt: this.now(), expiresAt: this.now() + LIMITS.pairingTtlMs, remote };
    return new Promise<{ approved: true; name: string; companies: string[] | null; by: string } | { approved: false }>((resolve) => {
      const done = (r: { approved: true; name: string; companies: string[] | null; by: string } | { approved: false }) => {
        if (!this.pending.delete(id)) return;
        this.emit("pending", { id });
        resolve(r);
      };
      this.pending.set(id, { rec, conn: { sock, session }, settle: done });
      sock.on("close", () => done({ approved: false }));
      try {
        sock.send(session.seal({ ev: "pending", id, verification: rec.verification, expiresAt: rec.expiresAt }));
      } catch {
        done({ approved: false });
      }
      this.audit("worker", "adopt.request", undefined, `${rec.verification} ${remote}`);
      this.emit("pending", { id });
    });
  }

  private attach(sock: Sock, session: Session, rec: WorkerRec, remote: string): Conn {
    const old = this.conns.get(rec.id);
    if (old) {
      old.sock.close(4409, "replaced");
      this.dropConn(old);
    }
    const conn: Conn = { connectedAt: this.now(), sock, session, workerId: rec.id, lastFrame: this.now(), hb: null, health: null, calls: new Map(), execs: new Map() };
    this.conns.set(rec.id, conn);
    this.mutate((s) => {
      const w = s.workers[rec.id]!;
      w.lastSeen = this.now();
      w.transport = { provider: w.transport?.provider ?? "unknown", address: remote };
    });
    this.send(conn, { ev: "ready", workerId: rec.id, name: rec.name, hbMs: this.hbMs });
    this.audit("worker", "worker.connect", rec.id, remote);
    this.emit("worker", { id: rec.id });
    // Anything owed from while it was away.
    this.retryRemovals(rec.id);
    this.retryReleases(rec.id);
    return conn;
  }

  private dropConn(conn: Conn) {
    if (this.conns.get(conn.workerId) === conn) {
      this.conns.delete(conn.workerId);
      this.mutate((s) => { const w = s.workers[conn.workerId]; if (w) w.lastSeen = this.now(); });
      this.audit("worker", "worker.disconnect", conn.workerId);
      this.emit("worker", { id: conn.workerId });
    }
    for (const c of conn.calls.values()) { clearTimeout(c.timer); c.reject(new Error("The worker disconnected.")); }
    conn.calls.clear();
    for (const [id, e] of conn.execs) e.resolve({ exitCode: null, signal: "DISCONNECT", timedOut: false }), conn.execs.delete(id);
  }

  private send(conn: Conn, msg: unknown) {
    conn.sock.send(conn.session.seal(msg));
  }

  private onFrame(conn: Conn, text: string) {
    const m = conn.session.open<Record<string, unknown>>(text);
    conn.lastFrame = this.now();
    if (typeof m.id === "string" && "ok" in m) {
      const c = conn.calls.get(m.id);
      if (!c) return;
      conn.calls.delete(m.id);
      clearTimeout(c.timer);
      if (m.ok) c.resolve(m.result);
      else c.reject(new HttpError(502, "worker_error", typeof m.error === "string" ? m.error.slice(0, 500) : "The worker refused."));
      return;
    }
    switch (m.ev) {
      case "hb": {
        const hb = m.hb as Heartbeat;
        if (hb && typeof hb === "object") conn.hb = { at: this.now(), loadAvg: num(hb.loadAvg), freeMemMb: num(hb.freeMemMb), swapUsedMb: num(hb.swapUsedMb) ?? 0, loadedModels: validLoadedModels(hb.loadedModels), running: num(hb.running) ?? 0, inferenceRunning: num(hb.inferenceRunning) ?? 0, inferenceQueued: num(hb.inferenceQueued) ?? 0 };
        break;
      }
      case "health": {
        const health = cleanHealth(m.health);
        if (health) conn.health = { ...health, at: this.now() };
        break;
      }
      case "caps": {
        const caps = m.caps;
        if (!validCapabilities(caps)) { this.audit("worker", "caps.rejected", conn.workerId, "malformed capability report"); break; }
        const before = this.worker(conn.workerId)?.version;
        this.mutate((s) => {
          const w = s.workers[conn.workerId];
          if (!w) return;
          const had = w.capabilities;
          w.capabilities = caps;
          w.version = typeof m.version === "string" ? m.version.slice(0, 40) : w.version;
          w.lastSeen = this.now();
          // The first report decides the default inference lane count; an operator's later setting is kept.
          if (!had) w.inferenceSlots = caps.inference ? 1 : 0;
          if (!had) w.shellSlots = workerLimits(caps).shellSlots;
          const prov = (caps.networks ?? []).find((n) => n.address && w.transport?.address.includes(n.address));
          if (prov && w.transport) w.transport.provider = prov.provider;
        });
        const after = this.worker(conn.workerId)?.version;
        if (before && after && before !== after) this.audit("worker", "worker.version", conn.workerId, `${before} to ${after}`);
        this.audit("worker", "caps.update", conn.workerId, `${caps.arch} ${caps.cpu.cores} cores ${caps.inference?.models.length ?? 0} models`);
        this.emit("worker", { id: conn.workerId });
        break;
      }
      case "out": {
        const e = typeof m.id === "string" ? conn.execs.get(m.id) : undefined;
        if (e && (m.stream === "stdout" || m.stream === "stderr") && typeof m.data === "string") e.onOut(m.stream, scrub(m.data, e.secrets));
        break;
      }
      case "exit": {
        const e = typeof m.id === "string" ? conn.execs.get(m.id) : undefined;
        if (e && typeof m.id === "string") {
          conn.execs.delete(m.id);
          e.resolve({ exitCode: typeof m.exitCode === "number" ? m.exitCode : null, signal: typeof m.signal === "string" ? m.signal : null, timedOut: m.timedOut === true });
        }
        break;
      }
    }
  }

  /** A request to a connected worker; rejects if it is offline or does not answer. */
  call<T = unknown>(workerId: string, op: string, args: unknown, timeoutMs = 30_000): Promise<T> {
    const conn = this.conns.get(workerId);
    if (!conn) return Promise.reject(new HttpError(409, "offline", "The worker is offline."));
    const id = randomBytes(6).toString("hex");
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => { conn.calls.delete(id); reject(new HttpError(504, "worker_timeout", `The worker did not answer ${op}.`)); }, timeoutMs);
      conn.calls.set(id, { resolve: resolve as (v: unknown) => void, reject, timer });
      try {
        this.send(conn, { id, op, args });
      } catch (e) {
        conn.calls.delete(id);
        clearTimeout(timer);
        reject(e as Error);
      }
    });
  }

  // ---- console actions

  updateWorker(by: string, id: string, patch: { name?: unknown; companies?: unknown; shellSlots?: unknown; inferenceSlots?: unknown; drain?: unknown; disabled?: unknown }) {
    const w = this.worker(id);
    if (!w || w.state !== "adopted") throw new HttpError(404, "not_found", "No such worker.");
    const hold = patch.drain === false && this.held(id);
    if (hold) throw new HttpError(409, "under_way", `${UNDER_WAY[hold.action]} is still under way. Stop draining when it is done.`);
    const changes: string[] = [];
    this.mutate((s) => {
      const r = s.workers[id]!;
      if (typeof patch.name === "string" && patch.name.trim()) { r.name = patch.name.trim().slice(0, 80); changes.push("name"); }
      if (patch.companies === null || (Array.isArray(patch.companies) && patch.companies.every((c) => typeof c === "string" && ID.test(c)))) { r.companies = patch.companies as string[] | null; changes.push("scope"); }
      if (typeof patch.shellSlots === "number" && Number.isInteger(patch.shellSlots) && patch.shellSlots >= 0 && patch.shellSlots <= 64) { r.shellSlots = patch.shellSlots; changes.push("shellSlots"); }
      if (typeof patch.inferenceSlots === "number" && Number.isInteger(patch.inferenceSlots) && patch.inferenceSlots >= 0 && patch.inferenceSlots <= 8) { r.inferenceSlots = patch.inferenceSlots; changes.push("inferenceSlots"); }
      if (typeof patch.drain === "boolean") { r.draining = patch.drain; changes.push(patch.drain ? "drain" : "undrain"); }
      if (typeof patch.disabled === "boolean") { r.disabled = patch.disabled; changes.push(patch.disabled ? "disable" : "enable"); }
    });
    if (!changes.length) throw new HttpError(400, "bad_request", "Nothing to change.");
    this.audit(by, "worker.update", id, changes.join(","));
    this.emit("worker", { id });
    // A disabled worker takes no more work and stops what it is running.
    if (patch.disabled === true) void this.killAll(id);
    return this.workerView(this.worker(id)!);
  }

  /** Durable: the record stays with its state and the key goes on the deny list. */
  revoke(by: string, id: string) {
    const w = this.worker(id);
    if (!w) throw new HttpError(404, "not_found", "No such worker.");
    this.mutate((s) => {
      const r = s.workers[id]!;
      r.state = "revoked";
      if (!s.denied.includes(r.fingerprint)) s.denied.push(r.fingerprint);
      for (const l of Object.values(s.leases)) if (l.workerId === id && l.state !== "destroyed") l.state = "destroyed";
    });
    const conn = this.conns.get(id);
    if (conn) {
      try { this.send(conn, { id: "rv", op: "revoked", args: {} }); } catch { /* closing anyway */ }
      conn.sock.close(4403, "revoked");
      this.dropConn(conn);
    }
    this.audit(by, "worker.revoke", id);
    this.emit("worker", { id });
  }

  forget(by: string, id: string) {
    const w = this.worker(id);
    if (!w) throw new HttpError(404, "not_found", "No such worker.");
    if (w.state !== "revoked") throw new HttpError(409, "not_revoked", "Revoke the worker before removing its record.");
    // The key stays on the deny list.
    this.mutate((s) => { delete s.workers[id]; for (const [k, l] of Object.entries(s.leases)) if (l.workerId === id) delete s.leases[k]; });
    this.audit(by, "worker.forget", id);
  }

  refresh(id: string) {
    return this.call(id, "caps.refresh", {});
  }

  /**
   * What Pin would do on this worker: the authority the person chose, the real specs, and models that fit.
   * The host computes it from the worker's report; the worker does not get to invent a recommendation.
   */
  setup(id: string) {
    const w = this.worker(id);
    if (!w || w.state !== "adopted") throw new HttpError(404, "not_found", "No such worker.");
    const caps = reported(w);
    if (!caps) throw new HttpError(409, "no_capabilities", "This worker hasn't reported its hardware yet.");
    return {
      workerId: id,
      name: w.name,
      online: this.workers().find((x) => x.id === id)?.online === true,
      setupMode: caps.setupMode ?? null,
      usable: usableMemory(caps),
      recommendations: recommendModels(caps),
    };
  }

  /** A Pin-managed setup action. The worker decides whether the privileged helper is available. */
  async inference(by: string, id: string, action: string, model: string | undefined) {
    if (action !== "ollama" && action !== "pull") throw new HttpError(400, "bad_request", "action must be ollama or pull");
    if (action === "pull" && (!model || !/^[A-Za-z0-9._:-]{1,80}$/.test(model))) throw new HttpError(400, "bad_request", "A model id is required for pull.");
    const w = this.worker(id);
    if (!w || w.state !== "adopted") throw new HttpError(404, "not_found", "No such worker.");
    const result = await this.call(id, "inference.install", { action, ...(model ? { model } : {}) }, 15 * 60_000);
    this.audit("worker", "inference.install", id, `${action}${model ? ` ${model}` : ""}`);
    return result;
  }

  // ---- management (docs/WORKER-FABRIC.md section 3)

  /** The disruptive action still under way on a worker: until its answer, and for a restart until the worker connects again. */
  private held(id: string): Hold | undefined {
    const hold = this.holds.get(id);
    if (!hold || hold.until === null) return hold;
    const conn = this.conns.get(id);
    if (this.now() < hold.until && (!conn || conn === hold.conn)) return hold;
    this.holds.delete(id);
    return undefined;
  }

  /** What keeps every management action except reading logs from starting now, or null. */
  private occupied(id: string): string | null {
    const hold = this.held(id);
    if (hold) return `${UNDER_WAY[hold.action]} is still under way.`;
    return this.pulls.has(id) ? "A model download is still running on this worker." : null;
  }

  /** Why a restart, update or model removal would interrupt something, or null when the worker is drained and idle. */
  private notIdle(w: WorkerRec): string | null {
    const leases = this.leases(w.id).filter((l) => l.state === "active" || l.releasing).length;
    const hb = this.conns.get(w.id)?.hb;
    const why = [
      ...(leases ? [`${leases} ${leases === 1 ? "lease is" : "leases are"} still active or stopping`] : []),
      ...(!hb ? ["the worker hasn't said yet whether a model is answering"] : hb.inferenceRunning + hb.inferenceQueued > 0 ? ["a model is still answering"] : []),
    ].join(", and ");
    if (!w.draining) return `Drain this worker first${why ? `: ${why}` : ""}.`;
    return why ? `Wait until this worker is idle: ${why}.` : null;
  }

  /** What the Manage tab shows. The host refuses by the same rules when a request arrives. */
  management(id: string, release: string | null) {
    const w = this.worker(id)!;
    const caps = reported(w);
    return {
      hostKey: this.hostKey().fingerprint, release, occupied: this.occupied(id), notIdle: this.notIdle(w),
      pullable: caps ? MODEL_CATALOG.filter((m) => !pullRefusal(caps, m.id)).map((m) => ({ id: m.id, label: m.label, sizeGb: m.sizeGb })) : [],
      records: this.auditList({ workerId: id, management: true, limit: 20 }).events,
    };
  }

  /** Checks one request against everything the host knows, and gives back the argument to sign. */
  private admitManage(id: string, action: unknown, given: unknown, release: string | null): { action: ManageAction; arg: string } {
    const no = (status: number, code: string, why: string) => new HttpError(status, code, why);
    if (!isManageAction(action)) throw no(400, "unknown_action", "Unknown action.");
    if (action === "update" && !release) throw no(409, "no_release", "This host doesn't run a released version, so it can't tell which worker release belongs to it.");
    if (given !== undefined && !["model-pull", "model-remove", "logs"].includes(action)) throw no(400, "bad_argument", `${action} takes no argument.`);
    const arg = action === "update" ? release! : given === undefined ? "-" : given;
    if (typeof arg !== "string" || !validManageArg(action, arg)) throw no(400, "bad_argument", "Bad argument for this action.");
    const w = this.worker(id);
    if (!w) throw no(404, "not_found", "No such worker.");
    if (w.state !== "adopted") throw no(409, "revoked", "This worker was revoked.");
    if (!this.online(id)) throw no(409, "offline", "The worker is offline.");
    const caps = reported(w);
    if (caps?.management !== "available") throw no(409, "management_unavailable", NO_MANAGEMENT[caps?.management ?? ""] ?? "This worker's version can't be managed yet. Install a newer one on it first.");
    const busy = action === "logs" ? null : this.occupied(id);
    if (busy) throw no(409, "under_way", busy);
    const working = DISRUPTIVE_ACTIONS.includes(action) ? this.notIdle(w) : null;
    if (working) throw no(409, "not_idle", working);
    const unfit = action === "model-pull" ? pullRefusal(caps, arg) : null;
    if (unfit) throw no(409, "model_refused", unfit);
    if (action === "model-remove" && !installedModel(caps, arg)) throw no(409, "model_refused", `${arg} isn't installed on this worker.`);
    return { action, arg };
  }

  /**
   * One management request, signed for one worker and good for one use. It leaves exactly one record, which says "result
   * unknown" from the moment it is sent until the worker answers, so a lost answer or a stopped host never reads as success.
   */
  async manage(by: string, id: string, asked: unknown, given: unknown, release: string | null): Promise<{ started?: true; text?: string }> {
    const record = `${MANAGE}${isManageAction(asked) ? asked : "unknown"}`;
    let admitted: { action: ManageAction; arg: string };
    try {
      admitted = this.admitManage(id, asked, given, release);
    } catch (e) {
      const about = isManageAction(asked) && typeof given === "string" && validManageArg(asked, given) ? `${given}: ` : "";
      this.audit(by, record, id, `${about}refused. ${(e as Error).message}`);
      throw e;
    }
    const { action, arg } = admitted;
    const about = arg === "-" ? "" : `${arg}: `;
    const conn = this.conns.get(id)!;
    const at = this.mutate((s) => { const w = s.workers[id]!; return (w.managedAt = Math.max(this.now(), (w.managedAt ?? 0) + 1)); });
    const n = this.audit(by, record, id, `${about}result unknown`);
    const result = (detail: string) => {
      this.mutate((s) => { const e = s.audit.find((x) => x.n === n); if (e) e.detail = `${about}${detail}`.slice(0, 300); });
      this.emit("audit", { action: record, workerId: id });
    };
    const hold: Hold | null = DISRUPTIVE_ACTIONS.includes(action) ? { action, conn, until: null } : null;
    if (hold) this.holds.set(id, hold);
    if (action === "model-pull") this.pulls.add(id);
    const text = manageText({ workerId: id, at, action, arg });
    const answer = this.call<{ text?: unknown } | null>(id, "manage", { text, sig: signWith(this.host, Buffer.from(text)) }, MANAGE_WAIT_MS[action]).then((r) => {
      this.pulls.delete(id);
      // A restart or update has only started when the worker answers.
      if (hold && (action === "restart-worker" || action === "update")) hold.until = this.now() + HOLD_MS;
      else if (hold) this.holds.delete(id);
      result(action === "update" ? "started" : "done");
      return action === "logs" ? { text: Buffer.from(redactLog(typeof r?.text === "string" ? r.text : "")).subarray(-MAX_LOG).toString("utf8") } : {};
    }, (e: Error) => {
      this.pulls.delete(id);
      const answered = e instanceof HttpError && e.code === "worker_error";
      if (hold && answered) this.holds.delete(id);
      else if (hold) hold.until = this.now() + HOLD_MS;
      const why = redactLog(e.message);
      // A log request's error could quote the log.
      result(!answered ? `result unknown. ${why}` : action === "logs" ? "failed" : `failed. ${why}`);
      throw answered ? new HttpError(502, "worker_error", why) : new HttpError(504, "result_unknown", `The result is unknown. ${why}`);
    });
    if (action !== "model-pull") return answer;
    answer.catch(() => {}); // its result is in the record
    return { started: true };
  }

  // ---- control tokens (per organization)

  issueControlToken(companyId: string): string {
    if (!ID.test(companyId)) throw new HttpError(400, "bad_request", "Bad organization id.");
    const token = `fct_${randomBytes(24).toString("base64url")}`;
    this.mutate((s) => {
      // Every environment keeps its own token; an organization may have several.
      const cur = s.tokens[companyId];
      const list = Array.isArray(cur) ? cur : cur ? [cur] : [];
      s.tokens[companyId] = [...list, sha256hex(token)].slice(-50);
    });
    this.audit("host", "token.issue", undefined, companyId);
    return token;
  }
  /** The organization a control token belongs to, or null. */
  companyForToken(token: string | undefined): string | null {
    if (!token || !token.startsWith("fct_")) return null;
    const h = sha256hex(token);
    for (const [c, hashes] of Object.entries(this.read().tokens)) for (const hash of Array.isArray(hashes) ? hashes : [hashes]) if (eq(hash, h)) return c;
    return null;
  }

  // ---- leases

  probe(companyId: string, o: { workerId?: string | null; requirements?: Requirements; needsInference?: boolean }) {
    const s = this.read();
    const all = Object.values(s.workers).filter((w) => w.state === "adopted").map((w) => this.candidate(w, Object.values(s.leases)));
    const sel = select(all, { companyId, workerId: o.workerId ?? null, requirements: o.requirements, needsInference: o.needsInference });
    return { sel, candidates: all.map((c) => ({ workerId: c.id, name: c.name, online: c.online, reasons: sel.ok ? [] : sel.reasons.find((r) => r.workerId === c.id)?.reasons ?? [] })) };
  }

  /** Reserves capacity on a compatible worker and prepares the run's workspace. Selection and reservation are one synchronous step. */
  async acquire(companyId: string, a: { agentId: string; runId: string; environmentId: string; workerId?: string | null; requirements?: Requirements; needsInference?: boolean; workspaceKey?: string; reuse?: boolean }, handedOver = false): Promise<LeaseRec> {
    if (!ID.test(a.agentId) || !ID.test(a.runId) || !ID.test(a.environmentId)) throw new HttpError(400, "bad_request", "Bad agent, run or environment id.");
    const invalid = requirementErrors(a.requirements);
    if (invalid.length) throw new HttpError(400, "bad_request", invalid.join(", "));
    const wsKey = sanitizeKey(a.workspaceKey || a.runId);
    let created: LeaseRec;
    {
      const s = this.read();
      const dup = Object.values(s.leases).find((l) => l.state === "active" && l.companyId === companyId && l.agentId === a.agentId && l.workspace.endsWith(`/${wsKey}`));
      // A kept (reusable) lease the engine has not released is the same agent coming back to its own workspace: hand it back.
      // It gets a new lease on the same workspace; the old one is released so two runs never share one lease.
      if (dup && !handedOver && a.reuse && dup.environmentId === a.environmentId) {
        if ([...(this.conns.get(dup.workerId)?.execs.values() ?? [])].some((e) => e.leaseId === dup.id)) throw new HttpError(409, "lease_conflict", "That thread still has a running command.");
        await this.release(companyId, dup.id);
        this.audit("provider", "lease.supersede", dup.workerId, dup.id);
        return this.acquire(companyId, a, true);
      }
      if (dup) throw new HttpError(409, "lease_conflict", "That agent already holds a lease on this workspace.");
      const all = Object.values(s.workers).filter((w) => w.state === "adopted").map((w) => this.candidate(w, Object.values(s.leases)));
      // A reusable workspace comes back to the worker that has it.
      const prior = a.reuse ? Object.values(s.leases).find((l) => l.state !== "active" && l.state !== "destroyed" && l.companyId === companyId && l.agentId === a.agentId && l.environmentId === a.environmentId && l.workspace.endsWith(`/${wsKey}`)) : undefined;
      const sel = select(all, { companyId, workerId: prior?.workerId ?? a.workerId ?? null, requirements: a.requirements, needsInference: a.needsInference });
      if (!sel.ok) throw new HttpError(409, sel.code, `No worker can take this run: ${sel.reasons.map((r) => `${r.name}: ${r.reasons.join(", ")}`).join("; ") || "no workers are adopted"}`);
      const root = sel.worker.capabilities?.workspaceRoot ?? "/workspaces";
      const workspace = `${root.replace(/\/+$/, "")}/${sanitizeKey(companyId)}/${sanitizeKey(a.agentId)}/${wsKey}`;
      this.requireFreeWorkspace(sel.worker.id, workspace);
      created = { id: `wl_${randomBytes(8).toString("hex")}`, workerId: sel.worker.id, companyId, agentId: a.agentId, runId: a.runId, environmentId: a.environmentId, workspace, state: "active", needsInference: !!a.needsInference || !!a.requirements?.localModel, memoryMb: reservationMb({ companyId, ...a }), requirements: a.requirements ?? {}, createdAt: this.now() };
      this.mutate((st) => { st.leases[created.id] = created; });
    }
    try {
      await this.call(created.workerId, "ws.ensure", { path: created.workspace, mode: "directory" });
    } catch (e) {
      this.mutate((st) => { delete st.leases[created.id]; });
      throw e;
    }
    this.audit("provider", "lease.acquire", created.workerId, `${created.id} ${created.agentId}`);
    this.emit("lease", { id: created.id });
    return created;
  }

  lease(companyId: string, id: string): LeaseRec {
    const l = this.read().leases[id];
    if (!l || l.companyId !== companyId) throw new HttpError(404, "not_found", "No such lease.");
    return l;
  }
  /** An earlier lease may still be stopping commands in a workspace, or its files may be about to be deleted. */
  private requireFreeWorkspace(workerId: string, workspace: string) {
    const s = this.read();
    if (Object.values(s.leases).some((l) => l.releasing && l.workerId === workerId && l.workspace === workspace)) throw new HttpError(409, "no_capacity", "The previous commands in that workspace are still stopping.");
    if (s.workers[workerId]?.cleanup.includes(workspace)) throw new HttpError(409, "no_capacity", "The previous files in that workspace are still being removed.");
  }
  private setLease(id: string, patch: Partial<LeaseRec>) {
    this.mutate((s) => { if (s.leases[id]) Object.assign(s.leases[id]!, patch); });
  }

  /** Takes a kept lease back. Requests that overlap share one outcome, so a failed one can't deactivate a lease another was given. */
  async resume(companyId: string, id: string, o: { requirements?: Requirements; needsInference?: boolean } = {}): Promise<LeaseRec> {
    this.lease(companyId, id);
    const busy = this.resuming.get(id);
    if (busy) return busy;
    const run = this.reactivate(companyId, id, o).finally(() => this.resuming.delete(id));
    this.resuming.set(id, run);
    return run;
  }
  private async reactivate(companyId: string, id: string, o: { requirements?: Requirements; needsInference?: boolean }): Promise<LeaseRec> {
    const saved = this.lease(companyId, id);
    const invalid = requirementErrors(o.requirements);
    if (invalid.length) throw new HttpError(400, "bad_request", invalid.join(", "));
    // The environment as it is now decides. Leases from before requirements were saved have no other source for them.
    const l: LeaseRec = o.requirements ? { ...saved, requirements: o.requirements, needsInference: !!o.needsInference || !!o.requirements.localModel, memoryMb: reservationMb({ companyId, ...o }) } : saved;
    const previous = l.state;
    const w = this.worker(l.workerId);
    if (l.state === "destroyed" || !w || w.state !== "adopted") throw new HttpError(410, "expired", "That lease is gone.");
    if (l.state !== "active") {
      // "Gone" lets the provider start a fresh lease on another worker.
      if (w.disabled || w.draining) throw new HttpError(410, "expired", "The worker is not taking work.");
      this.requireFreeWorkspace(l.workerId, l.workspace);
      const s = this.read();
      const c = this.candidate(w, Object.values(s.leases));
      const sel = select([c], { companyId, requirements: { ...l.requirements, memoryMb: leaseMemoryMb(l) }, needsInference: l.needsInference });
      if (!sel.ok) throw new HttpError(409, sel.code, sel.reasons.flatMap((r) => r.reasons).join(", "));
      // Commands may start from here on, so an earlier confirmed stop no longer counts, even if this resume fails.
      this.setLease(id, { state: "active", releasing: undefined, memoryMb: leaseMemoryMb(l), requirements: l.requirements, needsInference: l.needsInference });
    } else if (l.requirements?.localModel) {
      // It already holds its slot and memory, but the model may have changed since it was admitted.
      const caps = reported(w);
      const why = caps ? modelErrors(caps, l.requirements.localModel) : ["capabilities not reported yet"];
      if (why.length) throw new HttpError(409, "no_match", why.join(", "));
      // Charge a lease saved without its requirements what the model really needs.
      if (!saved.requirements) this.setLease(id, { requirements: l.requirements, needsInference: true });
    }
    try { await this.call(l.workerId, "ws.ensure", { path: l.workspace, mode: "directory" }); }
    catch (e) { if (previous !== "active" && this.read().leases[id]?.state === "active") this.setLease(id, { state: previous }); throw e; }
    this.audit("provider", "lease.resume", l.workerId, id);
    return this.lease(companyId, id);
  }

  async realize(companyId: string, id: string, o: { mode?: "directory" | "worktree"; repo?: string; ref?: string }): Promise<string> {
    const l = this.lease(companyId, id);
    if (l.state !== "active") throw new HttpError(409, "lease_inactive", "The lease is not active.");
    await this.call(l.workerId, "ws.ensure", { path: l.workspace, mode: o.mode ?? "directory", repo: o.repo, ref: o.ref });
    return l.workspace;
  }

  /** Runs a command in the lease's workspace; output is delivered as it arrives. */
  async exec(companyId: string, id: string, p: { command: string; args?: string[]; cwd?: string; env?: Record<string, string>; stdin?: string; timeoutMs?: number }, onOut: (stream: "stdout" | "stderr", data: string) => void, onStart?: (execId: string) => void): Promise<ExecResult> {
    const l = this.lease(companyId, id);
    if (l.state !== "active") throw new HttpError(409, "lease_inactive", "The lease is not active.");
    const w = this.worker(l.workerId);
    if (!w || w.state !== "adopted") throw new HttpError(410, "expired", "The worker is gone.");
    if (w.disabled || (w.companies && !w.companies.includes(companyId))) throw new HttpError(403, "worker_unavailable", "The worker is disabled or no longer allows this organization.");
    const conn = this.conns.get(l.workerId);
    if (!conn || !this.online(l.workerId)) throw new HttpError(409, "offline", "The worker is offline.");
    if (typeof p.command !== "string" || !p.command || p.command.length > 4096 || (p.args ?? []).some((x) => typeof x !== "string")) throw new HttpError(400, "bad_request", "Bad command.");
    const cwd = (p.cwd || l.workspace).replace(/(?<=.)\/+$/, "");
    if (!cwd.startsWith("/") || cwd.includes("\0")) throw new HttpError(400, "bad_request", "cwd must be an absolute path.");
    // The shell on a worker is deliberately not sandboxed (docs/WORKER-FABRIC-GUIDE.md), but one agent's run is not pointed at another's
    // files by mistake: inside this organization's workspace folder only this agent's own folder is allowed.
    const own = l.workspace.slice(0, l.workspace.lastIndexOf("/"));
    const orgDir = own.slice(0, own.lastIndexOf("/"));
    if ((cwd === orgDir || cwd.startsWith(`${orgDir}/`)) && cwd !== own && !cwd.startsWith(`${own}/`)) throw new HttpError(403, "outside_workspace", `This agent's commands run in its own workspace folder (not ${cwd}).`);
    const secrets = Object.entries(p.env ?? {}).filter(([k, v]) => /KEY|TOKEN|SECRET|PASSWORD|AUTH|CREDENTIAL/i.test(k) && typeof v === "string" && v.length >= 8).map(([, v]) => v);
    const execId = `x_${randomBytes(6).toString("hex")}`;
    const debug = process.env.EPC_FABRIC_DEBUG === "1";
    const seen: string[] = [];
    const out = debug ? (st: "stdout" | "stderr", d: string) => { if (seen.join("").length < 600) seen.push(`[${st}] ${d}`); onOut(st, d); } : onOut;
    const done = (r: ExecResult) => { this.audit("provider", "exec.end", l.workerId, `${execId} exit=${r.exitCode ?? r.signal}${r.timedOut ? " timeout" : ""}`); if (debug) console.log("exec", execId, p.command, JSON.stringify(p.args ?? []).slice(0, 300), "cwd", cwd, "->", r.exitCode, seen.join("").slice(0, 600)); return r; };
    return await new Promise<ExecResult>((resolve, reject) => {
      conn.execs.set(execId, { onOut: out, resolve: (r) => resolve(done(r)), leaseId: id, secrets });
      onStart?.(execId);
      this.audit("provider", "exec.start", l.workerId, `${id} ${execId} ${p.command.split(/\s+/)[0]!.slice(0, 60)}`);
      this.call(l.workerId, "exec", { id: execId, command: p.command, args: p.args ?? [], cwd, env: p.env ?? {}, stdin: p.stdin, timeoutMs: p.timeoutMs, owner: id }, 5_000).catch((e) => {
        if (conn.execs.delete(execId)) reject(e);
      });
    });
  }

  private async killAll(workerId: string) {
    if (this.conns.has(workerId)) await this.call(workerId, "cancel", { target: "*" }, 15_000).catch(() => {});
  }

  /** Stops a lease's commands. True only once the worker reports that nothing is left running for it. */
  private stopCommands(l: LeaseRec): Promise<boolean> {
    const busy = this.stopping.get(l.id);
    if (busy) return busy;
    const run = this.cancelUntilNone(l).finally(() => this.stopping.delete(l.id));
    this.stopping.set(l.id, run);
    return run;
  }
  private async cancelUntilNone(l: LeaseRec): Promise<boolean> {
    // `cancelled` counts what was still running when the worker was asked, and older workers answer at once: only 0 is proof.
    const until = Date.now() + 15_000;
    try {
      for (let left = 15_000; left > 0; left = until - Date.now()) {
        const r = await this.call<{ cancelled?: unknown }>(l.workerId, "cancel", { target: "*", owner: l.id }, left);
        if (r?.cancelled === 0) return true;
        await new Promise((resolve) => setTimeout(resolve, 250));
      }
    } catch { /* offline, or its commands have not stopped: retryReleases asks again */ }
    return false;
  }

  /** Asks again to stop what a released lease left running, so one failed cancel can't hold a slot until a reconnect. */
  private retryReleases(workerId: string) {
    for (const l of this.leases(workerId).filter((l) => l.releasing && !this.stopping.has(l.id))) {
      void (l.state === "destroyed" ? this.destroy(l.companyId, l.id) : this.finishRelease(l)).catch(() => {});
    }
  }

  /** Asks again for every workspace removal still owed. */
  private retryRemovals(workerId: string) {
    for (const path of this.worker(workerId)?.cleanup ?? []) void this.removeOwed(workerId, path);
  }

  private removeOwed(workerId: string, path: string): Promise<void> {
    const key = `${workerId} ${path}`;
    const busy = this.removing.get(key);
    if (busy) return busy;
    const paid = () => this.mutate((s) => { const w = s.workers[workerId]; if (w) w.cleanup = w.cleanup.filter((p) => p !== path); });
    // State saved by an earlier version can owe a path that a newer lease already uses. Its files are that lease's now.
    if (this.leases(workerId).some((l) => l.state === "active" && l.workspace === path)) return Promise.resolve(paid());
    const run = this.call(workerId, "ws.remove", { path }).then(paid, () => { /* still owed: the sweep or a reconnect asks again */ }).finally(() => this.removing.delete(key));
    this.removing.set(key, run);
    return run;
  }

  private async finishRelease(l: LeaseRec) {
    if (await this.stopCommands(l) && this.read().leases[l.id]?.state !== "destroyed") this.setLease(l.id, { releasing: false });
  }

  async release(companyId: string, id: string): Promise<LeaseRec> {
    const l = this.lease(companyId, id);
    if (l.state === "destroyed") return this.destroy(companyId, id);
    if (l.state === "active") {
      // State first: while the cancel is in flight no new command may be admitted on this lease.
      this.setLease(id, { state: "released", releasing: true, releasedAt: this.now() });
      await this.finishRelease(l);
      this.audit("provider", "lease.release", l.workerId, id);
      this.emit("lease", { id });
    } else if (l.releasing) await this.finishRelease(l);
    return this.lease(companyId, id);
  }
  async stop(companyId: string, id: string): Promise<LeaseRec> {
    const l = this.lease(companyId, id);
    if (l.state === "destroyed") return this.destroy(companyId, id);
    // Once confirmed it stays confirmed: such a lease admits no command, so an offline worker must not reopen the question.
    const confirmed = l.state !== "active" && l.releasing === false;
    this.setLease(id, { state: "stopped", releasing: !confirmed, releasedAt: this.now() });
    if (!confirmed) await this.finishRelease(l);
    this.audit("provider", "lease.stop", l.workerId, id);
    this.emit("lease", { id });
    return this.lease(companyId, id);
  }
  /**
   * Destroys the run: its processes, its workspace and its lease. The worker itself is never touched. While the
   * commands are not confirmed stopped the lease comes back still `releasing`, and `retryReleases` finishes the job.
   */
  async destroy(companyId: string, id: string): Promise<LeaseRec> {
    const l = this.read().leases[id];
    if (!l || l.companyId !== companyId) return { id, workerId: "", companyId, agentId: "", runId: "", environmentId: "", workspace: "", state: "destroyed", needsInference: false, createdAt: 0 };
    // An offline worker can't take back an earlier confirmation; one that is online is asked again.
    const settled = () => l.state !== "active" && l.releasing === false && !this.online(l.workerId);
    this.setLease(id, { state: "destroyed", releasing: true });
    const done: LeaseRec = { ...l, state: "destroyed", releasing: false };
    // Do not free a slot or remove live files until the worker reports nothing left. A revoked worker never can: it cannot reconnect.
    const adopted = () => this.worker(l.workerId)?.state === "adopted";
    if (!await this.stopCommands(l) && adopted() && !settled()) return { ...done, releasing: true };
    this.mutate((s) => {
      if (!s.leases[id]) return;
      // A later lease on the same kept workspace owns the files now, and nothing is removed under commands that may still run.
      // Whichever of those leases is destroyed last removes the files.
      const taken = Object.values(s.leases).some((x) => x.id !== id && x.workerId === l.workerId && x.workspace === l.workspace && (x.state === "active" || x.releasing || x.createdAt > l.createdAt));
      const w = s.workers[l.workerId];
      // Owed before it is tried, so a failure or a restart can't lose the removal or hand the path to a new lease.
      if (!taken && w?.state === "adopted" && !w.cleanup.includes(l.workspace)) w.cleanup.push(l.workspace);
    });
    // The lease stays listed until the removal was tried, so nobody sees it gone, or is told so, while its files are being deleted.
    if (this.worker(l.workerId)?.cleanup.includes(l.workspace)) await this.removeOwed(l.workerId, l.workspace);
    if (!this.mutate((s) => !!s.leases[id] && delete s.leases[id])) return done;
    this.audit("provider", "lease.destroy", l.workerId, id);
    this.emit("lease", { id });
    return done;
  }

  // ---- lifecycle

  /** Closes sessions that stopped talking. Call once; it keeps running until `close`. */
  start() {
    if (this.sweepTimer) return;
    this.sweepTimer = setInterval(() => {
      for (const c of [...this.conns.values()]) if (this.now() - c.lastFrame > this.hbMs * 3) { c.sock.terminate(); this.dropConn(c); }
      for (const id of this.conns.keys()) { this.retryRemovals(id); this.retryReleases(id); }
      this.expirePending();
    }, Math.max(1000, this.hbMs));
    this.sweepTimer.unref();
  }
  close() {
    if (this.sweepTimer) clearInterval(this.sweepTimer);
    this.sweepTimer = null;
    for (const c of this.conns.values()) c.sock.close(1001, "host stopping");
  }
  connectedIds(): string[] {
    return [...this.conns.keys()];
  }
}

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
function scrub(text: string, secrets: string[]): string {
  let t = text;
  for (const s of secrets) if (t.includes(s)) t = t.split(s).join("[redacted]");
  return t;
}
export { createHash };
