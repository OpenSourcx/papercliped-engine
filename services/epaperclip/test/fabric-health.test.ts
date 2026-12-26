import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanHealth, type Health } from "@papercliped-engine/worker-fabric";
import { adoptOnline, control, fakeHealth, newWorker, noHealth, sleep, startHost, until, type Host, type Worker } from "./fabric-harness.ts";

/** Worker health over the real channel: display only, untrusted, and never in the way of the worker's real job. */

const hs: Host[] = [], ws: Worker[] = [];
afterEach(async () => { for (const w of ws.splice(0)) w.client.stop(); for (const h of hs.splice(0)) await h.close(); });
async function setup(o: { health?: () => Promise<Health>; healthMs?: number; hbMs?: number; now?: () => number } = {}) {
  const h = await startHost({ hbMs: o.hbMs, now: o.now }); hs.push(h);
  const w = newWorker({ health: o.health, healthMs: o.healthMs }); ws.push(w);
  const id = await adoptOnline(h, w);
  return { h, w, id, view: () => h.hub.workers().find((x) => x.id === id)! };
}
/** Sends any frame the way a broken or hostile worker could. */
const send = (w: Worker, v: unknown) => (w.client as unknown as { send(v: unknown): void }).send(v);
const beat = (w: Worker) => (w.client as unknown as { beat(): Promise<void> }).beat();
const heartbeatAt = (h: Host, id: string) => (h.hub as unknown as { conns: Map<string, { hb: { at: number } | null }> }).conns.get(id)?.hb?.at;

describe("worker health on the host", () => {
  it("shows a reading, calls it stale after 45 s without a new one, and drops it on disconnect", async () => {
    let t = 1_900_000_000_000;
    const { h, w, id, view } = await setup({ now: () => t, hbMs: 10_000 });
    const first = await until(() => view().health);
    expect(first).toEqual({ ...fakeHealth(), at: t, stale: false });
    // Heartbeats go on (three missed ones would already mean offline), readings do not.
    const pass = async (ms: number) => { t += ms; await beat(w); await until(() => heartbeatAt(h, id) === t); };
    await pass(25_000);
    await pass(20_000);
    expect(view()).toMatchObject({ online: true, health: { stale: false } });
    await pass(1);
    expect(view()).toMatchObject({ online: true, health: { stale: true, at: first.at } });
    send(w, { ev: "health", health: fakeHealth() });
    await until(() => view().health?.stale === false);
    w.client.stop();
    await until(() => !view().online);
    expect(view().health).toBeNull();
  });

  it("replaces every wrong or impossible value and drops what it does not know", () => {
    expect(cleanHealth({
      cpu: { pct: 900, tempC: NaN, model: "x" }, memory: { totalMb: 100, usedMb: 101 }, disk: { totalGb: -5, freeGb: "9" }, gpu: { pct: -1, tempC: 201, memUsedMb: Infinity, memTotalMb: 0 },
      services: { ollama: "active", tailscaled: { a: 1 }, sshd: "running" }, ollama: { answering: "yes", version: 3, loaded: "many", url: "http://x" }, at: 5, stale: true, html: "<b>",
    })).toEqual({
      cpu: { pct: null, tempC: null }, memory: { totalMb: 100, usedMb: null }, disk: { totalGb: null, freeGb: null }, gpu: { pct: null, tempC: null, memUsedMb: null, memTotalMb: null },
      services: { ollama: null, tailscaled: null }, ollama: { answering: null, version: null, loaded: null },
    });
    // Free larger than the total; a malformed or absent GPU group is unreadable, not "no GPU".
    expect(cleanHealth({ disk: { totalGb: 10, freeGb: 11 }, gpu: "none" })).toMatchObject({ disk: { totalGb: 10, freeGb: null }, gpu: { pct: null } });
    expect(cleanHealth({ ...fakeHealth(), gpu: null })!.gpu).toBeNull();
    const many = cleanHealth({ ollama: { answering: true, version: "v".repeat(99), loaded: [null, { name: 4 }, ...Array.from({ length: 1000 }, () => ({ name: "m".repeat(5000), sizeMb: -1, digest: "d" }))] } })!.ollama;
    expect(many.version).toHaveLength(40);
    expect(many.loaded).toEqual(Array.from({ length: 8 }, () => ({ name: "m".repeat(100), sizeMb: null })));
    for (const v of ["text", null, undefined, 7, [], [fakeHealth()]]) expect(cleanHealth(v)).toBeNull();
  });

  it("keeps a worker connected whatever it sends as a reading", async () => {
    const { w, view } = await setup();
    const good = await until(() => view().health);
    const since = view().connectedSince;
    for (const health of ["text", null, [1], 7]) send(w, { ev: "health", health });
    send(w, { ev: "health" });
    send(w, { ev: "health", health: { cpu: { pct: 900 }, memory: [], ollama: { loaded: Array.from({ length: 1000 }, (_, i) => ({ name: `m${i}` })) }, extra: "x" } });
    const v = await until(() => (view().health?.cpu.pct === null ? view().health : null));
    expect(good.cpu.pct).toBe(12);
    expect(v.ollama.loaded).toHaveLength(8);
    expect(v).not.toHaveProperty("extra");
    expect(view()).toMatchObject({ online: true, connectedSince: since });
  });

  it("ignores a reading that is no object and keeps the last good one", async () => {
    const { w, view } = await setup();
    await until(() => view().health);
    for (const health of ["text", null, [1]]) send(w, { ev: "health", health });
    // Frames arrive in order, so once this marker heartbeat is in, the three above were handled.
    send(w, { ev: "hb", hb: { freeMemMb: 4321 } });
    await until(() => view().usage.freeMemMb === 4321);
    expect(view().health).toMatchObject(fakeHealth());
  });

  it("saves nothing, audits nothing and announces nothing for a reading", async () => {
    const { h, w, view } = await setup();
    await until(() => view().health);
    await sleep(100);
    const events: string[] = [];
    h.hub.subscribe((e) => events.push(e));
    const before = JSON.stringify(h.state.getSetting("fabric"));
    const audits = h.hub.auditList({ limit: 500 }).events.length;
    for (const pct of [1, 2, 3]) send(w, { ev: "health", health: fakeHealth({ cpu: { pct, tempC: null } }) });
    await until(() => view().health?.cpu.pct === 3);
    expect(JSON.stringify(h.state.getSetting("fabric"))).toBe(before);
    expect(h.hub.auditList({ limit: 500 }).events).toHaveLength(audits);
    expect(events).toEqual([]);
  });

  it("lets a worker that never sends health join and run a job", async () => {
    const { h, view } = await setup({ health: noHealth });
    expect(view()).toMatchObject({ online: true, health: null });
    const token = h.hub.issueControlToken("co");
    const lease = await control(h, token, "/control/v1/leases", { agentId: "a", runId: "r", environmentId: "e" });
    expect(lease.status).toBe(201);
    let out = "";
    const done = await h.hub.exec("co", h.hub.leases()[0]!.id, { command: "echo", args: ["ran"] }, (_s, d) => { out += d; });
    expect(done.exitCode).toBe(0);
    expect(out).toContain("ran");
    expect(view().health).toBeNull();
    expect(JSON.stringify(lease.json)).not.toContain("health");
  });

  it("schedules the same whether health is missing, fine, stale or alarming", async () => {
    let t = 1_900_000_000_000;
    const h = await startHost({ hbMs: 3_600_000, now: () => t }); hs.push(h);
    const w = newWorker({ health: noHealth }), other = newWorker({ health: noHealth }); ws.push(w, other);
    const id = await adoptOnline(h, w, "a");
    await adoptOnline(h, other, "b");
    const pick = () => h.hub.probe("co", { requirements: { minFreeMemMb: 100 } });
    const missing = pick();
    expect(missing.sel).toMatchObject({ ok: true });
    const health = () => h.hub.workers().find((x) => x.id === id)!.health;
    send(w, { ev: "health", health: fakeHealth() });
    await until(health);
    expect(pick()).toEqual(missing);
    t += 60_000;
    expect(health()!.stale).toBe(true);
    expect(pick()).toEqual(missing);
    send(w, { ev: "health", health: fakeHealth({ cpu: { pct: 100, tempC: 150 }, services: { ollama: "failed", tailscaled: "failed" }, ollama: { answering: false, version: null, loaded: null } }) });
    await until(() => health()!.cpu.tempC === 150);
    expect(pick()).toEqual(missing);
  });
});

describe("worker health on the worker", () => {
  it("runs one collection at a time, and a hanging one does not hold up heartbeats", async () => {
    const health = vi.fn(noHealth);
    const { h, id, view } = await setup({ health, healthMs: 20, hbMs: 300 });
    const at = heartbeatAt(h, id)!;
    await until(() => heartbeatAt(h, id)! >= at + 600, 5000, "more heartbeats");
    expect(health).toHaveBeenCalledTimes(1);
    expect(view()).toMatchObject({ online: true, health: null });
  });

  it("stays connected when a collection throws, and reports again when one works", async () => {
    let fail = true;
    const health = vi.fn(async () => { if (fail) throw new Error("sensor on fire"); return fakeHealth(); });
    const { view } = await setup({ health, healthMs: 20 });
    const since = view().connectedSince;
    await until(() => health.mock.calls.length > 3);
    expect(view()).toMatchObject({ online: true, health: null });
    fail = false;
    await until(() => view().health);
    expect(view().connectedSince).toBe(since);
  });

  it("drops a reading that finishes after its connection was replaced", async () => {
    const finish: ((h: Health) => void)[] = [];
    const { w, view } = await setup({ health: () => new Promise((r) => finish.push(r)), healthMs: 20 });
    const since = view().connectedSince!;
    (w.client as unknown as { ws: WebSocket }).ws.close();
    await until(() => view().online && view().connectedSince! > since, 8000, "a new connection");
    finish[0]!(fakeHealth({ cpu: { pct: 99, tempC: null } }));
    await until(() => finish.length === 2, 5000, "a collection for the new connection");
    expect(view().health).toBeNull();
    finish[1]!(fakeHealth());
    await until(() => view().health?.cpu.pct === 12);
  });
});
