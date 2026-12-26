import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { afterEach, describe, expect, it } from "vitest";
import { Gate } from "../src/gate.ts";

const closers: (() => void)[] = [];
afterEach(() => closers.splice(0).forEach((c) => c()));

async function until(fn: () => boolean, ms = 5000, what = "condition") {
  const t0 = Date.now();
  for (;;) {
    if (fn()) return;
    if (Date.now() - t0 > ms) throw new Error(`timed out waiting for ${what}`);
    await new Promise((r) => setTimeout(r, 10));
  }
}

async function fakeOllama(delayMs: number) {
  const seen = { concurrent: 0, max: 0, bodies: [] as unknown[] };
  const s = createServer((req, res) => {
    const chunks: Buffer[] = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      if (req.url === "/api/tags") return void res.end(JSON.stringify({ models: [{ name: "qwen2.5-coder:3b" }] }));
      seen.bodies.push(JSON.parse(Buffer.concat(chunks).toString() || "{}"));
      seen.concurrent++;
      seen.max = Math.max(seen.max, seen.concurrent);
      setTimeout(() => { seen.concurrent--; res.end(JSON.stringify({ response: "ok" })); }, delayMs);
    });
  });
  await new Promise<void>((r) => s.listen(0, "127.0.0.1", r));
  closers.push(() => { s.closeAllConnections(); s.close(); });
  return { url: `http://127.0.0.1:${(s.address() as AddressInfo).port}`, seen };
}
async function gateFor(url: string, slots: number, maxContext: number | null) {
  const g = new Gate(slots);
  const s = g.server(url, maxContext);
  await new Promise<void>((r) => s.listen(0, "127.0.0.1", r));
  closers.push(() => { s.closeAllConnections(); s.close(); });
  return { g, base: `http://127.0.0.1:${(s.address() as AddressInfo).port}` };
}

describe("inference gate", () => {
  it("runs one generation at a time and queues the rest in order", async () => {
    // Long enough that all four requests reach the gate before the first upstream run finishes, even on a loaded machine.
    const up = await fakeOllama(800);
    const { g, base } = await gateFor(up.url, 1, 4096);
    const order: number[] = [];
    const calls = [1, 2, 3, 4].map((n) => fetch(`${base}/api/generate`, { method: "POST", body: JSON.stringify({ model: "m", prompt: String(n) }) }).then(() => order.push(n)));
    await until(() => g.stats().running === 1 && g.stats().queued === 3, 5000, "one generation running and three queued");
    expect(g.stats()).toEqual({ running: 1, queued: 3 });
    await Promise.all(calls);
    expect(up.seen.max).toBe(1);
    expect(order).toEqual([1, 2, 3, 4]);
    expect(g.stats()).toEqual({ running: 0, queued: 0 });
  });

  it("clamps the context window and lets other paths through without a slot", async () => {
    const up = await fakeOllama(10);
    const { base } = await gateFor(up.url, 1, 4096);
    await fetch(`${base}/api/chat`, { method: "POST", body: JSON.stringify({ model: "m", options: { num_ctx: 32768 } }) });
    await fetch(`${base}/api/generate`, { method: "POST", body: JSON.stringify({ model: "m" }) });
    expect((up.seen.bodies[0] as { options: { num_ctx: number } }).options.num_ctx).toBe(4096);
    expect((up.seen.bodies[1] as { options: { num_ctx: number } }).options.num_ctx).toBe(4096);
    const tags = (await (await fetch(`${base}/api/tags`)).json()) as { models: { name: string }[] };
    expect(tags.models[0].name).toBe("qwen2.5-coder:3b");
  });

  it("without a cap leaves the context to Ollama, except for a known coding profile", async () => {
    const up = await fakeOllama(1);
    const { base } = await gateFor(up.url, 1, null);
    const ctx = async (body: unknown) => { await fetch(`${base}/api/chat`, { method: "POST", body: JSON.stringify(body) }); return (up.seen.bodies.at(-1) as { options?: { num_ctx?: number } }).options?.num_ctx; };
    expect(await ctx({ model: "m" })).toBeUndefined();
    expect(await ctx({ model: "m", options: { num_ctx: 65536 } })).toBe(65536);
    expect(await ctx({ model: "qwen2.5-coder:3b", options: { num_ctx: 65536 } })).toBe(4096);
  });

  it("releases the slot when a client gives up", async () => {
    const up = await fakeOllama(200);
    const { g, base } = await gateFor(up.url, 1, null);
    const ac = new AbortController();
    const first = fetch(`${base}/api/generate`, { method: "POST", body: "{}", signal: ac.signal }).catch(() => {});
    await new Promise((r) => setTimeout(r, 50));
    ac.abort();
    await first;
    await new Promise((r) => setTimeout(r, 100));
    const r = await fetch(`${base}/api/generate`, { method: "POST", body: "{}" });
    expect(r.status).toBe(200);
    expect(g.stats().running).toBe(0);
  });

  it("allows more lanes when configured", async () => {
    const up = await fakeOllama(100);
    const { base } = await gateFor(up.url, 2, null);
    await Promise.all([1, 2, 3, 4].map(() => fetch(`${base}/api/generate`, { method: "POST", body: "{}" })));
    expect(up.seen.max).toBe(2);
  });
  it("removes cancelled waiters immediately and bounds the queue", async () => {
    const gate = new Gate(1, 1);
    const release = await gate.acquire();
    const controller = new AbortController();
    const pending = gate.acquire(controller.signal);
    await expect(gate.acquire()).rejects.toThrow(/full/);
    controller.abort();
    await expect(pending).rejects.toThrow(/cancelled/);
    expect(gate.stats()).toEqual({ running: 1, queued: 0 });
    release();
    expect(gate.stats()).toEqual({ running: 0, queued: 0 });
  });
  it("queues OpenAI-compatible and native requests through the same slot", async () => {
    const up = await fakeOllama(100);
    const { base } = await gateFor(up.url, 1, 4096);
    await Promise.all(["/api/chat", "/v1/chat/completions"].map((p) => fetch(base + p, { method: "POST", body: JSON.stringify({ model: "m" }) })));
    expect(up.seen.max).toBe(1);
    expect(await (await fetch(base + "/epaperclip/health")).json()).toMatchObject({ gate: true, maxContext: 4096, running: 0 });
  });
  it.each(["/v1/messages", "/v1/systemone", "/v1/audio/speech"])("queues %s with native requests", async (path) => {
    const up = await fakeOllama(100);
    const { base } = await gateFor(up.url, 1, 4096);
    await Promise.all([path, "/api/chat"].map((p) => fetch(base + p, { method: "POST", body: JSON.stringify({ model: "m" }) })));
    expect(up.seen.max).toBe(1);
  });
  it.each(["/v1/audio/transcriptions", "/v1/audio/translations"])("gives an upload to %s a slot and forwards it byte for byte", async (path) => {
    let g: Gate;
    const got: { body?: Buffer; type?: string; running?: number } = {};
    const s = createServer(async (req, res) => {
      const chunks: Buffer[] = [];
      for await (const c of req) chunks.push(c as Buffer);
      Object.assign(got, { body: Buffer.concat(chunks), type: req.headers["content-type"], running: g.stats().running });
      res.end("{}");
    });
    await new Promise<void>((r) => s.listen(0, "127.0.0.1", r));
    closers.push(() => { s.closeAllConnections(); s.close(); });
    const made = await gateFor(`http://127.0.0.1:${(s.address() as AddressInfo).port}`, 1, 4096);
    g = made.g;
    const body = Buffer.from([0, 255, 13, 10, 123, 128, 0, 45, 45]);
    const r = await fetch(made.base + path, { method: "POST", headers: { "content-type": "multipart/form-data; boundary=x" }, body });
    expect(r.status).toBe(200);
    expect(got).toEqual({ body, type: "multipart/form-data; boundary=x", running: 1 });
    expect(g.stats().running).toBe(0);
  });
  it("rejects unsafe contexts and failed memory admission without leaking a slot", async () => {
    const up = await fakeOllama(1);
    const g = new Gate(1);
    const srv = g.server(up.url, 4096, () => "memory pressure");
    await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
    closers.push(() => { srv.closeAllConnections(); srv.close(); });
    const base = `http://127.0.0.1:${(srv.address() as AddressInfo).port}`;
    expect((await fetch(base + "/api/chat", { method: "POST", body: '{"options":{"num_ctx":-1}}' })).status).toBe(400);
    expect((await fetch(base + "/api/chat", { method: "POST", body: '{}' })).status).toBe(503);
    expect(g.stats()).toEqual({ running: 0, queued: 0 });
    expect(up.seen.bodies).toHaveLength(0);
  });
});
