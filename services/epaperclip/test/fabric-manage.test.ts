import { mkdtempSync, writeFileSync } from "node:fs";
import type { AddressInfo } from "node:net";
import { createServer, type Server } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { Capabilities } from "@papercliped-engine/worker-fabric";
import { MANAGE_ACTIONS, modelErrors } from "@papercliped-engine/worker-fabric";
import { redactLog } from "../src/fabric/redact.ts";
import { startAccessApp } from "./access-harness.ts";
import { adoptOnline, control, newWorker, sleep, startHost, until, type Host, type Worker } from "./fabric-harness.ts";

/** Signed management requests, host side (docs/WORKER-FABRIC.md section 3), against the real daemon with a stand-in for the root helper. */

const REL = "v9.9.9";
const hosts: Host[] = [];
const workers: Worker[] = [];
const servers: Server[] = [];
afterEach(async () => {
  for (const w of workers.splice(0)) w.client.stop();
  for (const h of hosts.splice(0)) await h.close();
  for (const s of servers.splice(0)) { s.closeAllConnections(); s.close(); }
});

const inference = (url: string, ...models: string[]): Capabilities["inference"] => ({ runtime: "ollama", url, models: models.map((name) => ({ name, digest: `sha-${name}` })) });
/** An Ollama whose downloads end when the test says so. */
async function fakeOllama() {
  const o = { url: "", seen: [] as string[], finish: [] as ((line: string) => void)[] };
  const s = createServer((req, res) => {
    let body = "";
    req.on("data", (d) => { body += d; }).on("end", () => {
      if (req.url === "/api/pull" || req.url === "/api/delete") o.seen.push(`${req.url} ${JSON.parse(body).model}`);
      if (req.url === "/api/pull") return void o.finish.push((line) => res.end(`${line}\n`));
      res.writeHead(req.url === "/api/delete" ? 200 : 404).end();
    });
  });
  servers.push(s);
  await new Promise<void>((r) => s.listen(0, "127.0.0.1", r));
  o.url = `http://127.0.0.1:${(s.address() as AddressInfo).port}`;
  return o;
}

interface Setup { h: Host; w: Worker; id: string; helper: string[]; exits: number[]; answer: { with: () => Promise<string> }; clock: { skew: number }; caps: Partial<Capabilities> }
async function setup(over: Partial<Capabilities> = {}, companies: string[] | null = null): Promise<Setup> {
  const clock = { skew: 0 };
  const h = await startHost({ now: () => Date.now() + clock.skew });
  hosts.push(h);
  const helper: string[] = [];
  const exits: number[] = [];
  const answer = { with: async () => "a line\n" };
  const caps: Partial<Capabilities> = { management: "available", storage: [{ path: "/", totalGb: 200, freeGb: 100 }], ...over };
  const w = newWorker({ caps, now: () => Date.now() + clock.skew, helper: async (r) => { helper.push(r.split("\n").slice(3, 5).join(" ")); return answer.with(); }, exit: () => void exits.push(Date.now()) });
  workers.push(w);
  const id = await adoptOnline(h, w, "w", companies);
  await until(() => w.files.config().workerId === id, 5000, "worker saved its id");
  return { h, w, id, helper, exits, answer, clock, caps };
}
const drain = (s: Setup) => s.h.hub.updateWorker("root@pam", s.id, { drain: true });
const manage = (s: Setup, action: unknown, arg?: unknown, release: string | null = REL) => s.h.hub.manage("root@pam", s.id, action, arg, release);
const records = (s: Setup) => s.h.hub.auditList({ workerId: s.id, management: true, limit: 500 }).events;
const last = (s: Setup) => records(s).at(-1)!;
const lease = (s: Setup, company = "co1") => s.h.hub.acquire(company, { agentId: "a1", runId: "r1", environmentId: "e1" });
const DISRUPTIVE = [["restart-worker"], ["restart-ollama"], ["model-remove", "llama3.2:1b"], ["update"]] as [string, string?][];

describe("who may manage a worker", () => {
  let h: Awaited<ReturnType<typeof startAccessApp>>;
  let wl: Server;
  let w: Worker;
  let id: string;
  let hub: import("../src/fabric/hub.ts").FabricHub;
  let admin: string;
  const helper: string[] = [];
  beforeEach(async () => {
    helper.length = 0;
    h = await startAccessApp({ fabric: { port: 7843, controlUrl: "http://127.0.0.1:3130", pluginDir: "/nonexistent", heartbeatMs: 300, netInfo: () => ({ tailscaleStatus: null, tailscaleIp: null, interfaces: [], customUrl: null }) as never } });
    admin = await h.signIn("root@pam");
    const { workerListener } = await import("../src/fabric/listener.ts");
    hub = (await import("../src/features/fabric.ts")).__hubFor(h.state);
    wl = workerListener(hub);
    await new Promise<void>((r) => wl.listen(0, "127.0.0.1", r));
    w = newWorker({ name: "one", caps: { management: "available" }, now: () => h.clock.t, helper: async (r) => { helper.push(r); return "hello from the log\n"; } });
    w.client.requestAdoption(hub.hostKey().publicKey, [{ provider: "custom", url: `ws://127.0.0.1:${(wl.address() as AddressInfo).port}/fabric/v1/connect` }]);
    await w.client.start();
    const p = await until(() => hub.pendingList()[0], 8000, "pending");
    hub.approvePending("root@pam", p.id, { name: "one" });
    id = (await until(() => hub.workers().find((x) => x.online && x.capabilities && w.files.config().workerId === x.id), 8000, "online")).id;
  });
  afterEach(async () => { w.client.stop(); wl.closeAllConnections(); wl.close(); await h.close(); });
  const refused = () => hub.auditList({ workerId: id }).events.filter((e) => e.action === "management.refused");

  it("lets a signed-in administrator send a request, and shows the record", async () => {
    const r = await h.call("POST", `/api/fabric/workers/${id}/manage`, { cookie: admin }, { action: "logs", arg: "worker" });
    expect([r.status, await r.json()]).toEqual([200, { text: "hello from the log\n" }]);
    expect(helper).toHaveLength(1);
    const view = (await (await h.call("GET", `/api/fabric/workers/${id}`, { cookie: admin })).json()).management;
    expect(view).toMatchObject({ hostKey: hub.hostKey().fingerprint, release: null, occupied: null, records: [{ actor: expect.stringContaining("root"), action: "manage.logs", detail: "worker: done" }] });
  });

  it("refuses everyone else, sends nothing, and records who asked", async () => {
    const path = `/api/fabric/workers/${id}/manage`;
    const body = { action: "logs", arg: "worker" };
    const kim = await h.signIn("kim");
    expect((await h.call("POST", path, { cookie: kim }, body)).status).toBe(403);
    expect(refused()).toMatchObject([{ actor: expect.stringContaining("kim"), detail: expect.stringContaining("Only Proxmox administrators") }]);

    const made = await h.call("POST", "/api/access/epc-tokens", { cookie: admin }, { name: "ci" });
    expect(made.status).toBe(201);
    const token = (await made.json()).token as string;
    expect(token).toMatch(/^epc_/);
    expect((await h.call("POST", path, { bearer: token }, body)).status).toBe(403);
    expect(refused().at(-1)).toMatchObject({ actor: expect.stringContaining("root"), detail: expect.stringContaining("API token") });

    expect((await h.call("POST", path, { bearer: hub.issueControlToken("co1"), headers: { "X-EPC-Request": "1" } }, body)).status).toBe(401);
    expect((await fetch(h.base + path, { method: "POST", headers: { Cookie: admin, "Content-Type": "application/json" }, body: JSON.stringify(body) })).status).toBe(403);
    expect((await h.call("POST", path, { headers: { "X-EPC-Request": "1" } }, body)).status).toBe(401);
    expect(helper).toEqual([]);
    expect(hub.auditList({ management: true }).events).toEqual([]);
  });

  it("signs the host's own release tag for an update, and takes neither a tag nor an address", async () => {
    const { startPinRuntime } = await import("../src/features/pin-automations.ts");
    const file = join(mkdtempSync(join(tmpdir(), "epc-ver-")), "VERSION");
    const post = (body: unknown) => h.call("POST", `/api/fabric/workers/${id}/manage`, { cookie: admin }, body);
    writeFileSync(file, "wsl-abc123\n");
    startPinRuntime(h.state, { pve: { baseUrl: "https://127.0.0.1:8006", node: "pve" }, update: { versionFile: file } }, { run: false });
    hub.updateWorker("root@pam", id, { drain: true });
    const dev = await post({ action: "update" });
    expect([dev.status, (await dev.json()).code]).toEqual([409, "no_release"]);
    writeFileSync(file, "1.4.0-rc2\n");
    expect((await post({ action: "update", arg: "v0.0.1" })).status).toBe(400);
    expect(helper).toEqual([]);
    expect((await post({ action: "update", tag: "v0.0.1", url: "https://evil.example/x" })).status).toBe(200);
    expect(helper).toHaveLength(1);
    expect(helper[0]!.split("\n").slice(3, 5)).toEqual(["update", "v1.4.0-rc2"]);
    expect(helper[0]).not.toContain("evil");
  });
});

describe("other ways in", () => {
  it("has no manage path in the Control API, and no Pin tool that manages a worker", async () => {
    const s = await setup();
    const token = s.h.hub.issueControlToken("co1");
    for (const p of [`/control/v1/workers/${s.id}/manage`, "/control/v1/manage", `/control/v1/leases/wl_0123456789abcdef/manage`]) expect((await control(s.h, token, p, { action: "logs", arg: "worker" })).status).toBe(404);
    expect(s.helper).toEqual([]);
    const { TOOLS, MEMORY_TOOLS } = await import("../src/pin.ts");
    const { ACT_TOOLS, READ_TOOLS } = await import("../src/features/pin-act.ts");
    const { AGENT_TOOLS } = await import("../src/features/pin-agent.ts");
    const { MCP_TOOLS } = await import("../src/features/connect-tools.ts");
    const offered = JSON.stringify([TOOLS, MEMORY_TOOLS, ACT_TOOLS, READ_TOOLS, AGENT_TOOLS, MCP_TOOLS]);
    expect(offered.length).toBeGreaterThan(1000);
    for (const a of MANAGE_ACTIONS.filter((a) => a.includes("-"))) expect(offered).not.toMatch(new RegExp(a.replace("-", "[-_ ]"), "i"));
    expect(offered).not.toMatch(/fabric\/workers|manage[_ ]worker|worker[_ ](logs|update)/i);
  });

  it("changes nothing about which organizations may use the worker", async () => {
    const s = await setup({}, ["co1"]);
    await manage(s, "logs", "worker");
    drain(s);
    await manage(s, "restart-ollama");
    s.h.hub.updateWorker("root@pam", s.id, { drain: false });
    expect(s.h.hub.worker(s.id)!.companies).toEqual(["co1"]);
    await expect(lease(s, "co2")).rejects.toThrow(/not allowed for this organization/);
    expect((await lease(s)).workerId).toBe(s.id);
  });
});

describe("running work", () => {
  it("refuses every disruptive action until the worker is drained and idle, and the job keeps running", async () => {
    const ollama = await fakeOllama();
    const s = await setup({ inference: inference(ollama.url, "llama3.2:1b") });
    const refuse = async (why: RegExp) => { for (const [a, arg] of DISRUPTIVE) await expect(manage(s, a, arg)).rejects.toThrow(why); };
    await refuse(/^Drain this worker first\.$/);
    const l = await lease(s);
    const done = s.h.hub.exec("co1", l.id, { command: "sh", args: ["-c", "sleep 1.5; echo finished"] }, (_, d) => out.push(d));
    const out: string[] = [];
    await refuse(/^Drain this worker first: 1 lease is still active or stopping\.$/);
    drain(s);
    await refuse(/Wait until this worker is idle: 1 lease/);
    expect((await done).exitCode).toBe(0);
    expect(out.join("")).toContain("finished");
    // Released, but the worker hasn't confirmed that its commands ended.
    s.h.state.setSetting("fabric", { ...s.h.state.getSetting<any>("fabric"), leases: { [l.id]: { ...l, state: "released", releasing: true } } });
    s.w.client.stop();
    expect(s.h.hub.management(s.id, REL).notIdle).toMatch(/1 lease is still active or stopping/);
    expect(s.helper).toEqual([]);
    expect(s.exits).toEqual([]);
  });

  it("refuses while a model is answering", async () => {
    const s = await setup();
    drain(s);
    const conn = (s.h.hub as any).conns.get(s.id);
    const seen = { ...conn.hb, inferenceQueued: 1 };
    Object.defineProperty(conn, "hb", { get: () => seen, set: () => {} });
    for (const [a] of DISRUPTIVE.filter(([a]) => a !== "model-remove")) await expect(manage(s, a)).rejects.toThrow(/a model is still answering/);
    expect(s.helper).toEqual([]);
  });

  it("is refused by the worker itself when a command runs that the host doesn't know of", async () => {
    const s = await setup();
    drain(s);
    void s.h.hub.call(s.id, "exec", { id: "x1", command: "sleep", args: ["2"], cwd: s.w.root, env: {}, owner: "nobody" });
    await sleep(100);
    await expect(manage(s, "restart-ollama")).rejects.toThrow(/command is still running/);
    expect(last(s).detail).toBe("failed. A command is still running on this worker.");
    expect(s.helper).toEqual([]);
    // It answered no, so nothing is under way.
    expect(s.h.hub.updateWorker("root@pam", s.id, { drain: false }).draining).toBe(false);
  });

  it("works once drained and idle", async () => {
    const ollama = await fakeOllama();
    const s = await setup({ inference: inference(ollama.url, "llama3.2:1b") });
    drain(s);
    await manage(s, "restart-ollama");
    await manage(s, "model-remove", "llama3.2:1b");
    await manage(s, "update");
    expect(s.helper).toEqual(["restart-ollama -", `update ${REL}`]);
    expect(ollama.seen).toEqual(["/api/delete llama3.2:1b"]);
    expect(records(s).slice(-3).map((e) => [e.action, e.detail])).toEqual([["manage.restart-ollama", "done"], ["manage.model-remove", "llama3.2:1b: done"], ["manage.update", `${REL}: started`]]);
  });

  it("keeps the worker draining during a disruptive action, and after a restart until it is back", async () => {
    const s = await setup();
    drain(s);
    const undrain = () => s.h.hub.updateWorker("root@pam", s.id, { drain: false });
    let finish!: (v: string) => void;
    s.answer.with = () => new Promise((r) => { finish = r; });
    const running = manage(s, "restart-ollama");
    await until(() => s.helper.length, 3000, "helper called");
    expect(undrain).toThrow(/^An Ollama restart is still under way\. Stop draining when it is done\.$/);
    await expect(manage(s, "restart-worker")).rejects.toThrow(/^An Ollama restart is still under way\.$/);
    finish("");
    await running;
    expect(undrain().draining).toBe(false);

    drain(s);
    await manage(s, "restart-worker");
    expect(undrain).toThrow(/^A worker restart is still under way\./);
    await until(() => s.exits.length, 3000, "worker exits");
    s.w.client.stop();
    await until(() => !s.h.hub.online(s.id), 3000, "offline");
    expect(undrain).toThrow(/^A worker restart is still under way\./);
    await s.w.client.start();
    await until(() => s.h.hub.online(s.id), 5000, "back");
    expect(undrain().draining).toBe(false);
  });

  it("stops waiting for a worker that doesn't come back after 5 minutes", async () => {
    const s = await setup();
    drain(s);
    await manage(s, "restart-worker");
    const undrain = () => s.h.hub.updateWorker("root@pam", s.id, { drain: false });
    s.clock.skew += 4 * 60_000 + 50_000;
    expect(undrain).toThrow(/under way/);
    s.clock.skew += 11_000;
    expect(undrain().draining).toBe(false);
  });
});

describe("models", () => {
  it("pulls only a catalogue model that fits, isn't installed, and one at a time", async () => {
    const ollama = await fakeOllama();
    // 9 GB of memory and a large graphics card: the 7B coding model fits the card, but not what the inference gate allows.
    const s = await setup({ memMb: 8700, gpu: { present: true, kind: "nvidia", vramMb: 16384 }, inference: inference(ollama.url, "llama3.2:3b", "nomic-embed-text:latest") });
    await expect(manage(s, "model-pull", "someone/model:1b")).rejects.toThrow(/isn't in the model catalogue/);
    await expect(manage(s, "model-pull", "llama3.1:70b")).rejects.toThrow(/doesn't fit this worker/);
    await expect(manage(s, "model-pull", "qwen2.5-coder:7b")).rejects.toThrow(/needs more memory than this worker may use/);
    await expect(manage(s, "model-pull", "llama3.2:3b")).rejects.toThrow(/already installed/);
    await expect(manage(s, "model-pull", "nomic-embed-text")).rejects.toThrow(/already installed/);
    expect(ollama.seen).toEqual([]);
    expect(s.h.hub.management(s.id, REL).pullable.map((m) => m.id)).toContain("llama3.2:1b");

    expect(await manage(s, "model-pull", "llama3.2:1b")).toEqual({ started: true });
    expect(last(s).detail).toBe("llama3.2:1b: result unknown");
    await expect(manage(s, "model-pull", "qwen2.5:0.5b")).rejects.toThrow(/download is still running/);
    drain(s);
    await expect(manage(s, "restart-ollama")).rejects.toThrow(/download is still running/);
    await until(() => ollama.finish.length, 3000, "pull reached Ollama");
    s.caps.inference = inference(ollama.url, "llama3.2:3b", "llama3.2:1b");
    ollama.finish[0]!('{"status":"success"}');
    await until(() => records(s).some((e) => e.detail === "llama3.2:1b: done"), 3000, "final result");
    expect(s.h.hub.worker(s.id)!.capabilities!.inference!.models.map((m) => m.name)).toContain("llama3.2:1b");
    expect(records(s).filter((e) => e.detail?.startsWith("llama3.2:1b"))).toHaveLength(1);

    await manage(s, "model-pull", "qwen2.5:0.5b");
    await until(() => ollama.finish.length === 2, 3000, "second pull reached Ollama");
    ollama.finish[1]!('{"error":"no space left on device"}');
    await until(() => last(s).detail === "qwen2.5:0.5b: failed. no space left on device", 3000, "failure recorded");
  });

  it("removes only an installed model", async () => {
    const ollama = await fakeOllama();
    const s = await setup({ inference: inference(ollama.url, "llama3.2:3b") });
    drain(s);
    await expect(manage(s, "model-remove", "llama3.2:1b")).rejects.toThrow(/isn't installed/);
    expect(ollama.seen).toEqual([]);
  });

  it("does not count an old coding check for a model whose digest changed", async () => {
    const s = await setup();
    const c: Capabilities = { ...s.h.hub.worker(s.id)!.capabilities!, tools: { aider: "1.0.0" }, execution: { user: "w", uid: 5, shellSlots: 1, reserveMemoryMb: 1 }, inference: { ...inference("http://x", "qwen2.5-coder:3b")!, maxContext: 4096 } };
    c.inference!.qualifications = [{ suite: "slug-v1", model: "qwen2.5-coder:3b", digest: "sha-qwen2.5-coder:3b", aiderVersion: "1.0.0", executedAs: "5:w", maxContext: 4096, passed: true, testedAt: 1 }];
    expect(modelErrors(c, "qwen2.5-coder:3b")).toEqual([]);
    c.inference!.models[0]!.digest = "sha-pulled-again";
    expect(modelErrors(c, "qwen2.5-coder:3b")).toHaveLength(1);
  });
});

describe("workers that can't be managed", () => {
  it.each([[undefined, /version can't be managed yet/], ["no_helper", /root helper isn't installed/], ["user_install", /--user can't be managed/], ["unsupported", /Only Linux/]] as const)("refuses for %s without sending anything, and the worker still runs jobs", async (management, why) => {
    const s = await setup({ management });
    for (const a of ["restart-worker", "logs"]) await expect(manage(s, a, a === "logs" ? "worker" : undefined)).rejects.toThrow(why);
    expect(s.helper).toEqual([]);
    expect(s.h.hub.worker(s.id)!.managedAt).toBeUndefined();
    const l = await lease(s);
    expect((await s.h.hub.exec("co1", l.id, { command: "true" }, () => {})).exitCode).toBe(0);
  });

  it("answers the AI setup as before with the helper installed", async () => {
    const s = await setup();
    expect(await s.h.hub.inference("root@pam", s.id, "pull", "llama3.2:1b")).toMatchObject({ ok: false, code: "guided_only" });
    s.w.files.saveConfig({ ...s.w.files.config(), setupMode: "pin" });
    const reconnected = (s.h.hub as any).conns.get(s.id);
    reconnected.sock.close(4000, "again");
    await until(() => s.h.hub.online(s.id) && (s.h.hub as any).conns.get(s.id) !== reconnected, 5000, "reconnected");
    expect(await s.h.hub.inference("root@pam", s.id, "pull", "llama3.2:1b")).toMatchObject({ ok: false, code: "helper_missing" });
    expect(s.helper).toEqual([]);
  });
});

describe("the record", () => {
  it("has one entry per request with who, what and what really happened", async () => {
    const s = await setup();
    const expectOne = async (n: number, detail: RegExp) => { const r = records(s); expect(r).toHaveLength(n); expect(r.at(-1)).toMatchObject({ actor: "root@pam", workerId: s.id }); expect(r.at(-1)!.detail).toMatch(detail); };
    await manage(s, "logs", "ollama");
    await expectOne(1, /^ollama: done$/);
    await expect(manage(s, "restart-worker")).rejects.toThrow();
    await expectOne(2, /^refused\. Drain this worker first\.$/);
    await expect(manage(s, "shell", "rm -rf /")).rejects.toThrow("Unknown action");
    await expectOne(3, /^refused\. Unknown action\.$/);
    expect(last(s).action).toBe("manage.unknown");
    drain(s);
    s.answer.with = async () => { throw new Error("Ollama didn't restart. token=abcdef123456"); };
    await expect(manage(s, "restart-ollama")).rejects.toThrow("Ollama didn't restart");
    await expectOne(4, /^failed\. Ollama didn't restart\. token=\[redacted\]$/);

    // No answer in time.
    const call = s.h.hub.call.bind(s.h.hub);
    s.answer.with = () => new Promise(() => {});
    s.h.hub.call = ((id: string, op: string, args: unknown) => call(id, op, args, 100)) as typeof call;
    await expect(manage(s, "logs", "worker")).rejects.toMatchObject({ code: "result_unknown", status: 504 });
    await expectOne(5, /^worker: result unknown\. The worker did not answer/);
    s.h.hub.call = call;

    // The connection goes away.
    const lost = manage(s, "restart-ollama");
    await until(() => s.helper.length === 4, 3000, "sent");
    await expectOne(6, /^result unknown$/);
    (s.h.hub as any).conns.get(s.id).sock.close(4000, "gone");
    await expect(lost).rejects.toMatchObject({ code: "result_unknown" });
    await expectOne(6, /^result unknown\. The worker disconnected\.$/);
  });

  it("signs strictly increasing times, also when the clock stands still", async () => {
    const s = await setup();
    const at: number[] = [];
    const call = s.h.hub.call.bind(s.h.hub);
    s.h.hub.call = ((id: string, op: string, args: any, ms: number) => { if (op === "manage") at.push(Number(args.text.split("\n")[2])); return call(id, op, args, ms); }) as typeof call;
    await Promise.all([1, 2, 3, 4, 5].map(() => manage(s, "logs", "worker").catch(() => {})));
    expect(at).toHaveLength(5);
    expect(at.every((t, i) => i === 0 || t > at[i - 1]!)).toBe(true);
  });

  it("notes the old and new version when a worker comes back with another one", async () => {
    const s = await setup();
    s.w.client.stop();
    const newer = newWorker({ dir: s.w.dir, version: "0.9.0" });
    workers.push(newer);
    await newer.client.start();
    await until(() => s.h.hub.auditList({ workerId: s.id }).events.some((e) => e.action === "worker.version" && e.detail === "test to 0.9.0"), 5000, "version noted");
  });

  it("is not pushed out by agent activity or by refused outsiders", async () => {
    const s = await setup();
    await manage(s, "logs", "worker");
    const { n } = last(s);
    for (let i = 0; i < 350; i++) { s.h.hub.audit("provider", "exec.start", s.id, `${i}`); s.h.hub.audit("provider", "exec.end", s.id, `${i}`); }
    s.h.hub.audit("root@pam", "worker.update", s.id, "scope");
    for (let i = 0; i < 700; i++) s.h.hub.refusedOutsider("kim@pve", s.id, "no");
    expect(records(s).map((e) => e.n)).toEqual([n]);
    const all = s.h.state.getSetting<{ audit: { action: string }[] }>("fabric")!.audit;
    expect(all.length).toBeLessThanOrEqual(600);
    // Outsiders push out nothing but each other.
    expect(all.filter((e) => e.action === "management.refused")).toHaveLength(50);
    expect(all.filter((e) => e.action === "worker.update")).toHaveLength(1);
    for (let i = 0; i < 250; i++) s.h.hub.audit("root@pam", "manage.logs", s.id, `${i}`);
    for (let i = 0; i < 700; i++) s.h.hub.audit("provider", "exec.end", s.id, `${i}`);
    expect(records(s)).toHaveLength(200);
    expect(last(s).detail).toBe("249");
  });
});

describe("logs", () => {
  const B64 = "MC4CAQAwBQYDK2VwBCIEIMadeUpForThisTestOnly0123456789abcdefghi";
  const pem = (kind: string) => [`-----BEGIN ${kind}PRIVATE KEY-----`, B64, `-----END ${kind}PRIVATE KEY-----`];
  const secrets: [string, string, string[]][] = [
    ["a private key block with a log prefix on each line", pem("OPENSSH ").map((l) => `2026-12-25T10:00:00 box worker[1]: ${l}`).join("\n"), [B64]],
    ["a private key inside JSON", `{"privatePem":"${pem("").join("\\n")}\\n","publicKey":"x"}`, [B64]],
    ["an Authorization header", "authorization: Basic bWFkZTp1cA==", ["bWFkZTp1cA"]],
    ["a bearer value", "sent Bearer made.up-value", ["made.up-value"]],
    ["a password in a URL", "fetching https://sam:hunter2@example.com/x", ["hunter2"]],
    ["a plain assignment", "API_KEY=madeup1 DB_PASSWORD=p@ss,w;rd2 client-secret: madeup3", ["madeup1", "p@ss", "w;rd2", "madeup3"]],
    ["quoted assignments", `{"token":"made up4","x":1,"password":'made up5'} \\"secret\\":\\"madeup6\\"`, ["up4", "up5", "madeup6"]],
    ["a quoted assignment cut off", `token="made up7`, ["up7"]],
    ["an option", "run --api-token madeup8 --verbose", ["madeup8"]],
    ["a control token", "using fct_Abcdefghijk012345678", ["fct_Abc"]],
    ["an API token", "using epc_abcd1234_secretpart99", ["epc_abcd", "secretpart99"]],
    ["a pairing code", "adopt epw1.eyJ1IjpbXX0abc", ["epw1.ey"]],
    ["provider keys", "a sk-proj-madeup123456 b ghp_madeup123456 c github_pat_madeup_123456", ["sk-proj", "ghp_made", "github_pat_made"]],
    ["a JWT", "cookie eyJhbGciOi.eyJzdWIiOi.c2lnbmF0", ["eyJhbGciOi", "c2lnbmF0"]],
    ["a JWT after a dash or underscore", "sb-eyJhbGciOi.eyJzdWIiOi.c2lnbmF0 x_eyJhbGciOj.eyJzdWIiOj.", ["eyJhbGciOi", "c2lnbmF0", "eyJhbGciOj", "eyJzdWIiOj"]],
  ];
  it.each(secrets)("removes %s and keeps the text around it", (_, text, gone) => {
    const out = redactLog(`first ordinary line\n${text}\nlast ordinary line`);
    for (const g of gone) expect(out).not.toContain(g);
    expect(out).toMatch(/^first ordinary line\n/);
    expect(out).toMatch(/\nlast ordinary line$/);
    expect(out).toContain("[redacted]");
  });

  it("removes a key block cut off at the start or the end", () => {
    expect(redactLog(`${B64}\n-----END PRIVATE KEY-----\nordinary`)).toBe("[redacted]\nordinary");
    expect(redactLog(`ordinary\n-----BEGIN RSA PRIVATE KEY-----\n${B64}`)).toBe("ordinary\n[redacted]");
  });

  it("leaves ordinary lines alone, and handles a large hostile log quickly", () => {
    const plain = "2026-12-25T10:00:00 box ollama[7]: loaded task-runner in 1.2s (4096 ctx), GET /api/tags 200, disk-usage-check ok";
    expect(redactLog(plain)).toBe(plain);
    const t0 = Date.now();
    for (const x of ["key", "a", "-----BEGIN PRIVATE KEY-----", "token=\"", "https://", "--key "]) redactLog(x.repeat(262_144 / x.length));
    expect(Date.now() - t0).toBeLessThan(5000);
  });

  it.each(["eyJaaaaa-", "eyJaaaaa.", "eyJaaaaa_eyJaaaaa.aaaaa-", "a", "a.", "-", " ", "key=", "authorization ", "bearer ", "-----BEGIN ", "-----END ", "a://a:"])("takes a moment at most for the largest answer a worker can send, all %j", (x) => {
    const t0 = performance.now();
    redactLog(x.repeat(Math.ceil(4_194_304 / x.length)));
    redactLog(`${x.repeat(Math.ceil(131_072 / x.length))}\n${x.repeat(Math.ceil(131_000 / x.length))}`);
    expect(performance.now() - t0).toBeLessThan(1000);
  });

  it("cuts a log that is far too long at a line, and still removes a key whose start went with it", () => {
    const out = redactLog(`token=\n${"x".repeat(300_000)}SECRETTAIL\n${B64}\n-----END PRIVATE KEY-----\nlast line\n`);
    expect(out).toBe("[redacted]\nlast line\n");
    expect(redactLog("madeup".repeat(60_000))).toBe("");
  });

  it("gives the browser redacted text of at most 64 KiB and records none of it", async () => {
    const s = await setup();
    s.answer.with = async () => `${secrets.map(([, t]) => t).join("\n")}\n${"é ordinary\n".repeat(9000)}the very last line\n`;
    const { text } = await manage(s, "logs", "worker");
    expect(Buffer.byteLength(text!)).toBeLessThanOrEqual(64 * 1024 + 3);
    expect(text).toMatch(/the very last line\n$/);
    s.answer.with = async () => secrets.map(([, t]) => t).join("\nordinary\n");
    const all = (await manage(s, "logs", "ollama")).text!;
    for (const g of secrets.flatMap(([, , gone]) => gone)) expect(all).not.toContain(g);
    s.answer.with = async () => { throw new Error("first ordinary line of a log"); };
    await expect(manage(s, "logs", "worker")).rejects.toThrow();
    expect(JSON.stringify(s.h.hub.auditList({ limit: 500 }))).not.toMatch(/ordinary|very last line/);
  });
});
