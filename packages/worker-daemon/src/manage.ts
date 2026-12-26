import { execFile } from "node:child_process";
import { existsSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { DISRUPTIVE_ACTIONS, checkManageRequest, type Capabilities, type SignedManageRequest } from "@papercliped-engine/worker-fabric";
import { writeAtomic, type WorkerFiles } from "./config.ts";

/**
 * Carries out the host's signed management requests (docs/WORKER-FABRIC.md section 3). Restarting this daemon and changing models
 * need no more than its own user. The rest goes to the root helper, which gets the signed request itself and checks it again:
 * agent commands run as this same user, so nothing this process says is a reason for root to act.
 */

export const HELPER = "/opt/epaperclip-worker-admin/epw-admin";

/** Whether this machine can be managed. A program file that isn't root's is a `--user` install, which root must not trust. */
export function management(platform: NodeJS.Platform = process.platform, program = process.argv[1], helper = HELPER): NonNullable<Capabilities["management"]> {
  if (platform !== "linux") return "unsupported";
  try { if (!program || statSync(program).uid !== 0) return "user_install"; } catch { return "user_install"; }
  return existsSync(helper) ? "available" : "no_helper";
}

/** Hands one signed request to the root helper and gives back what it printed. */
export const runHelper = (request: string): Promise<string> =>
  new Promise((resolve, reject) => {
    const child = execFile("sudo", ["-n", HELPER], { timeout: 320_000, maxBuffer: 1 << 20 }, (e, out, err) =>
      e ? reject(new Error(err.trim().split("\n").at(-1)?.slice(0, 300) || "The root helper failed.")) : resolve(out));
    child.stdin?.on("error", () => {}); // it may refuse before it has read everything
    child.stdin?.end(request);
  });

export interface ManagerDeps {
  files: WorkerFiles;
  now: () => number;
  helper: (request: string) => Promise<string>;
  exit: () => void;
  caps: () => Capabilities | null;
  busy: () => { commands: number; inference: number };
  /** Reports the capabilities again. */
  modelsChanged: () => Promise<unknown>;
  fetchFn?: typeof fetch;
}

export class Manager {
  private pulling = false;
  private readonly d: ManagerDeps;
  constructor(d: ManagerDeps) { this.d = d; }

  async run(v: SignedManageRequest): Promise<{ text?: string }> {
    const c = this.d.files.config();
    const r = checkManageRequest(v, { hostKey: c.hostKey, workerId: c.workerId, now: this.d.now(), last: this.last() });
    if (typeof r === "string") throw new Error(r);
    // Saved before anything happens, so a crash can't make the request usable again.
    try { writeAtomic(this.record, `${r.at}\n`, 0o600); } catch { throw new Error("This worker can't save its record of used requests, so it refuses them."); }
    if (DISRUPTIVE_ACTIONS.includes(r.action)) {
      const { commands, inference } = this.d.busy();
      if (commands) throw new Error("A command is still running on this worker.");
      if (inference) throw new Error("A model is still answering on this worker.");
    }
    if (this.pulling && r.action !== "logs") throw new Error("A model download is still running on this worker.");
    switch (r.action) {
      case "restart-worker":
        // The answer goes out first.
        setTimeout(this.d.exit, 500);
        return {};
      case "model-pull":
        this.pulling = true;
        try { await this.pull(r.arg); } finally { this.pulling = false; }
        await this.d.modelsChanged();
        return {};
      case "model-remove": {
        const res = await this.ollama("/api/delete", "DELETE", { model: r.arg }, AbortSignal.timeout(30_000));
        if (!res.ok) throw new Error(res.status === 404 ? "That model isn't installed." : `Ollama answered ${res.status}.`);
        await this.d.modelsChanged();
        return {};
      }
      default: {
        const text = await this.d.helper(`${v.text}${v.sig}\n`);
        return r.action === "logs" ? { text } : {};
      }
    }
  }

  private get record() { return join(this.d.files.dir, "manage-last"); }
  /** The newest request time accepted so far. */
  private last(): number {
    let saved: string;
    try { saved = readFileSync(this.record, "utf8"); } catch (e) {
      if ((e as NodeJS.ErrnoException).code === "ENOENT") return 0;
      saved = "";
    }
    if (!/^[0-9]{1,15}\n$/.test(saved)) throw new Error("This worker can't read its record of used requests, so it refuses them.");
    return Number(saved);
  }

  private ollama(path: string, method: string, body: unknown, signal?: AbortSignal) {
    const url = this.d.caps()?.inference?.url;
    if (!url) throw new Error("This worker has no Ollama.");
    return (this.d.fetchFn ?? fetch)(`${url.replace(/\/+$/, "")}${path}`, { method, headers: { "content-type": "application/json" }, body: JSON.stringify(body), signal });
  }

  /** Streamed, because an answer that only comes at the end of a long download runs into fetch's header timeout. */
  private async pull(model: string) {
    const res = await this.ollama("/api/pull", "POST", { model, stream: true });
    if (!res.ok || !res.body) throw new Error(`Ollama answered ${res.status}.`);
    const text = new TextDecoder();
    let rest = "";
    let last: { status?: string; error?: string } = {};
    for await (const chunk of res.body as unknown as AsyncIterable<Uint8Array>) {
      const lines = (rest + text.decode(chunk, { stream: true })).split("\n");
      rest = lines.pop()!;
      for (const l of lines) if (l.trim()) last = JSON.parse(l) as typeof last;
      if (last.error) break;
    }
    if (!last.error && rest.trim()) last = JSON.parse(rest) as typeof last;
    if (last.status !== "success") throw new Error(last.error?.slice(0, 200) || "The download stopped before it finished.");
  }
}
