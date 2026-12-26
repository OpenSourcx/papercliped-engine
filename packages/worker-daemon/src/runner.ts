import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { readdirSync, readFileSync } from "node:fs";
import { LIMITS } from "@papercliped-engine/worker-fabric";
import { pidsWithEnvTag } from "./platform.ts";
import { commandEnvironment } from "./environment.ts";

/** Runs commands for the host: streamed output, a timeout, and cancellation of the whole process group. */

export interface RunSpec { id: string; command: string; args: string[]; cwd: string; env: Record<string, string>; stdin?: string; timeoutMs?: number; owner: string }
export interface RunEvents { out(id: string, stream: "stdout" | "stderr", data: string): void; exit(id: string, r: { exitCode: number | null; signal: string | null; timedOut: boolean }): void }

export class Runner {
  private readonly procs = new Map<string, { child: ChildProcess; owner: string; killed: boolean }>();
  private readonly ev: RunEvents;
  private readonly baseEnv: () => Record<string, string>;
  constructor(ev: RunEvents, baseEnv: () => Record<string, string> = () => ({})) {
    this.ev = ev;
    this.baseEnv = baseEnv;
  }
  count() {
    return this.procs.size;
  }
  start(s: RunSpec) {
    if (this.procs.has(s.id)) throw new Error("duplicate run id");
    const child = spawn(s.command, s.args, { cwd: s.cwd, env: { ...commandEnvironment(this.baseEnv(), s.env), EPAPERCLIP_LEASE_OWNER: s.owner }, detached: true, stdio: ["pipe", "pipe", "pipe"] });
    const rec = { child, owner: s.owner, killed: false };
    this.procs.set(s.id, rec);
    let timedOut = false;
    let done = false;
    const finish = (exitCode: number | null, signal: string | null) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      this.procs.delete(s.id);
      this.ev.exit(s.id, { exitCode, signal, timedOut });
    };
    const timer = s.timeoutMs && s.timeoutMs > 0 ? setTimeout(() => { timedOut = true; this.kill(s.id); }, s.timeoutMs) : undefined;
    const pipe = (stream: "stdout" | "stderr") => {
      child[stream].setEncoding("utf8");
      child[stream].on("data", (d: string) => {
        for (let i = 0; i < d.length; i += LIMITS.chunkBytes) this.ev.out(s.id, stream, d.slice(i, i + LIMITS.chunkBytes));
      });
    };
    pipe("stdout");
    pipe("stderr");
    child.on("error", (e) => {
      this.ev.out(s.id, "stderr", `${e.message}\n`);
      finish(127, null);
    });
    child.on("close", (code, signal) => finish(code, signal));
    child.stdin.on("error", () => {});
    child.stdin.end(s.stdin ?? "");
  }
  kill(id: string) {
    const r = this.procs.get(id);
    if (!r || r.killed) return;
    r.killed = true;
    const pid = r.child.pid;
    const sig = (g: NodeJS.Signals) => { try { if (pid) process.kill(-pid, g); } catch { /* already gone */ } };
    sig("SIGTERM");
    setTimeout(() => sig("SIGKILL"), 2000).unref();
  }
  /**
   * Kills processes an adapter detached from the run's group (e.g. a bridge server), found by the owner tag in their
   * environment: through /proc on Linux, through `ps eww` on macOS (which only shows the person's own processes,
   * which is all a worker starts). Elsewhere it does nothing.
   */
  sweep(owner: string): number {
    const tag = `EPAPERCLIP_LEASE_OWNER=${owner}`;
    let pids: number[] = [];
    try {
      if (process.platform === "linux") {
        pids = readdirSync("/proc").filter((d) => /^\d+$/.test(d)).map(Number).filter((pid) => {
          if (pid === process.pid) return false;
          try { return readFileSync(`/proc/${pid}/environ`, "utf8").split("\0").includes(tag); } catch { return false; }
        });
      } else if (process.platform === "darwin") {
        pids = pidsWithEnvTag(execFileSync("ps", ["eww", "-ax", "-o", "pid=,command="], { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 }), tag);
      }
    } catch { return 0; }
    let n = 0;
    for (const pid of pids) {
      try {
        process.kill(pid, "SIGTERM");
        setTimeout(() => { try { process.kill(pid, "SIGKILL"); } catch { /* gone */ } }, 2000).unref();
        n++;
      } catch { /* not ours or already gone */ }
    }
    return n;
  }
  cancel(owner?: string, id?: string): number {
    let n = 0;
    if (owner && (!id || id === "*")) n += this.sweep(owner);
    for (const [rid, r] of this.procs) if ((!owner || r.owner === owner) && (!id || id === "*" || id === rid)) { this.kill(rid); n++; }
    return n;
  }
  async cancelAndWait(owner?: string, id?: string): Promise<number> {
    const n = this.cancel(owner, id);
    // Include the grace period for detached descendants found by sweep(), not only direct children.
    if (n) await new Promise((resolve) => setTimeout(resolve, 2100));
    // A busy small device can take longer to close a killed command. The host waits 15 s for this answer.
    const left = () => [...this.procs].some(([rid, r]) => (!owner || r.owner === owner) && (!id || id === "*" || id === rid));
    // Look for tagged processes again too: one may have detached after the first sweep.
    const tagged = () => (owner && (!id || id === "*") ? this.sweep(owner) : 0) > 0;
    const until = Date.now() + 8000;
    let busy = left() || tagged();
    while (busy && Date.now() < until) {
      await new Promise((resolve) => setTimeout(resolve, 200));
      busy = left() || tagged();
    }
    if (busy) throw new Error("Commands have not stopped yet; keep the lease reservation.");
    return n;
  }
}
