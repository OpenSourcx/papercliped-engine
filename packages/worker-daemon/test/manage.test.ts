import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MANAGE_ACTIONS, generateIdentity, manageText, signWith, type Capabilities, type ManageAction } from "@papercliped-engine/worker-fabric";
import { WorkerFiles } from "../src/config.ts";
import { Manager, management } from "../src/manage.ts";

const host = generateIdentity();
const ID = "wrk_0123456789ab";
const NOW = 1_800_000_000_000;
const ARG: Record<ManageAction, string> = { "restart-worker": "-", "restart-ollama": "-", "model-pull": "llama3.2:1b", "model-remove": "llama3.2:1b", logs: "worker", update: "v1.2.3" };
const caps = { inference: { runtime: "ollama", url: "http://ollama.test/", models: [] } } as unknown as Capabilities;

let dir: string;
let ran: string[];
let busy: { commands: number; inference: number };
beforeEach(() => { dir = mkdtempSync(join(tmpdir(), "epw-manage-")); ran = []; busy = { commands: 0, inference: 0 }; vi.useFakeTimers(); adopt(); });
afterEach(() => { vi.useRealTimers(); rmSync(dir, { recursive: true, force: true }); });

function adopt() {
  const files = new WorkerFiles(dir);
  files.saveConfig({ ...files.config(), hostKey: host.publicKey, workerId: ID });
}
/** A daemon started on the same folder. Everything it would do is written to `ran`. */
const daemon = (fetchFn?: typeof fetch) => new Manager({
  files: new WorkerFiles(dir), now: () => NOW, busy: () => busy, caps: () => caps,
  helper: async (request) => { ran.push(`helper ${request.split("\n")[3]}`); return "a line\n"; },
  exit: () => void ran.push("exit"), modelsChanged: async () => void ran.push("report"),
  fetchFn: fetchFn ?? ((async (u: string, init: RequestInit) => { ran.push(`${init.method} ${new URL(u).pathname} ${init.body}`); return new Response('{"status":"pulling"}\n{"status":"success"}\n'); }) as typeof fetch),
});
const request = (action: string, over: { arg?: string; at?: number; workerId?: string; key?: typeof host } = {}) => {
  const text = manageText({ workerId: over.workerId ?? ID, at: over.at ?? NOW, action, arg: over.arg ?? ARG[action as ManageAction] ?? "-" });
  return { text, sig: signWith(over.key ?? host, Buffer.from(text)) };
};

describe("signed management requests", () => {
  it.each([
    ["restart-worker", ["exit"]], ["restart-ollama", ["helper restart-ollama"]], ["logs", ["helper logs"]], ["update", ["helper update"]],
    ["model-pull", ['POST /api/pull {"model":"llama3.2:1b","stream":true}', "report"]], ["model-remove", ['DELETE /api/delete {"model":"llama3.2:1b"}', "report"]],
  ] as [ManageAction, string[]][])("runs a valid %s once", async (action, expected) => {
    const answer = await daemon().run(request(action));
    vi.runAllTimers();
    expect(ran).toEqual(expected);
    expect(answer).toEqual(action === "logs" ? { text: "a line\n" } : {});
  });

  it("answers a restart before it stops the worker", async () => {
    await daemon().run(request("restart-worker"));
    expect(ran).toEqual([]);
  });

  const cases: [string, () => { text: string; sig: string }, RegExp][] = MANAGE_ACTIONS.flatMap((a) => [
    [`${a} for another worker`, () => request(a, { workerId: "wrk_ffffffffffff" }), /for another worker/],
    [`${a}, 2 minutes and 1 second old`, () => request(a, { at: NOW - 121_000 }), /older than 2 minutes/],
    [`${a}, 31 seconds ahead`, () => request(a, { at: NOW + 31_000 }), /in the future/],
    [`${a} signed by another key`, () => request(a, { key: generateIdentity() }), /isn't signed by the host/],
    [`${a} changed to another action`, () => { const r = request(a); return { ...r, text: r.text.replace(`\n${a}\n`, a === "logs" ? "\nupdate\n" : "\nlogs\n") }; }, /isn't signed by the host/],
    [`${a} with its argument changed`, () => { const r = request(a); return { ...r, text: r.text.replace(/[^\n]+\n$/, "ollama\n") }; }, /isn't signed by the host/],
    [`${a} with a bad argument`, () => request(a, { arg: "--now; reboot" }), /Bad argument/],
  ] as [string, () => { text: string; sig: string }, RegExp][]);
  it.each([
    ...cases,
    ["an unknown action", () => request("shell"), /Unknown action/],
    ["a request with an extra line", () => { const text = `${request("logs").text}more\n`; return { text, sig: signWith(host, Buffer.from(text)) }; }, /malformed/],
    ["no request at all", () => ({}) as never, /malformed/],
  ] as typeof cases)("refuses %s, and runs nothing", async (_, make, reason) => {
    await expect(daemon().run(make())).rejects.toThrow(reason);
    vi.runAllTimers();
    expect(ran).toEqual([]);
  });

  it("accepts the edges: exactly 2 minutes old and exactly 30 seconds ahead", async () => {
    await daemon().run(request("logs", { at: NOW - 120_000 }));
    await daemon().run(request("logs", { at: NOW + 30_000 }));
    expect(ran).toHaveLength(2);
  });

  it("refuses the same request the second time, also in a new daemon on the same folder, and any older one", async () => {
    const first = daemon();
    await first.run(request("logs"));
    await expect(first.run(request("logs"))).rejects.toThrow(/already used/);
    await expect(daemon().run(request("logs"))).rejects.toThrow(/already used/);
    await expect(daemon().run(request("restart-ollama", { at: NOW - 1 }))).rejects.toThrow(/already used/);
    expect(ran).toEqual(["helper logs"]);
  });

  it("refuses when its record of used requests can't be read or saved", async () => {
    writeFileSync(join(dir, "manage-last"), "garbage\n");
    await expect(daemon().run(request("logs"))).rejects.toThrow(/can't read its record/);
    rmSync(join(dir, "manage-last"));
    mkdirSync(join(dir, "manage-last"));
    await expect(daemon().run(request("logs"))).rejects.toThrow(/can't read its record/);
    rmSync(join(dir, "manage-last"), { recursive: true });
    if (process.getuid?.() !== 0) { // root can write anywhere
      chmodSync(dir, 0o500);
      await expect(daemon().run(request("logs"))).rejects.toThrow(/can't save its record/);
      chmodSync(dir, 0o700);
    }
    expect(ran).toEqual([]);
  });

  it("refuses to interrupt a running command or a model that is answering, whatever the host thinks", async () => {
    let at = NOW;
    for (const [state, reason] of [[{ commands: 1, inference: 0 }, /command is still running/], [{ commands: 0, inference: 1 }, /model is still answering/]] as const) {
      busy = state;
      for (const a of ["restart-worker", "restart-ollama", "model-remove", "update"]) await expect(daemon().run(request(a, { at: ++at }))).rejects.toThrow(reason);
    }
    vi.runAllTimers();
    expect(ran).toEqual([]);
    await daemon().run(request("logs", { at: ++at }));
    expect(ran).toEqual(["helper logs"]);
  });

  it("downloads one model at a time, and restarts nothing under a download", async () => {
    let finish!: (r: Response) => void;
    const d = daemon((() => new Promise<Response>((r) => { finish = r; })) as typeof fetch);
    const first = d.run(request("model-pull"));
    await expect(d.run(request("model-pull", { at: NOW + 1 }))).rejects.toThrow(/download is still running/);
    await expect(d.run(request("restart-ollama", { at: NOW + 2 }))).rejects.toThrow(/download is still running/);
    finish(new Response('{"error":"no space left"}\n'));
    await expect(first).rejects.toThrow("no space left");
    expect(ran).toEqual([]);
  });

  it("reports a download that ends early as failed", async () => {
    await expect(daemon((async () => new Response('{"status":"pulling"}\n')) as typeof fetch).run(request("model-pull"))).rejects.toThrow(/stopped before it finished/);
  });
});

describe("whether a worker can be managed", () => {
  it("needs Linux, a program that root owns, and the helper", () => {
    const own = join(dir, "worker.mjs");
    writeFileSync(own, "");
    expect(management("darwin", "/bin/sh", "/bin/sh")).toBe("unsupported");
    if (process.getuid?.() !== 0) expect(management("linux", own, "/bin/sh")).toBe("user_install");
    expect(management("linux", "/nonexistent", "/bin/sh")).toBe("user_install");
    expect(management("linux", "/bin/sh", join(dir, "none"))).toBe("no_helper");
    expect(management("linux", "/bin/sh", "/bin/sh")).toBe("available");
  });
});
