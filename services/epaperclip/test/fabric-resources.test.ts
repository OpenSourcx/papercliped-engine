import { afterEach, describe, expect, it, vi } from "vitest";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { adoptOnline, control, newWorker, startHost, until, type Host, type Worker } from "./fabric-harness.ts";
const hs: Host[] = [], ws: Worker[] = [];
afterEach(async () => { for (const w of ws.splice(0)) w.client.stop(); for (const h of hs.splice(0)) await h.close(); });
async function setup(memMb = 16384, hbMs = 3000, now?: () => number) {
  const h = await startHost({ hbMs, now }); hs.push(h);
  const w = newWorker({ caps: { memMb } }); ws.push(w);
  const id = await adoptOnline(h, w);
  return { h, w, id };
}
/** Makes the connected worker answer `cancel` the way older versions do: at once, with what is still running. */
const olderWorker = (w: Worker) => {
  const state = { left: 1 };
  (w.client as unknown as { runner: { cancelAndWait: () => Promise<number> } }).runner.cancelAndWait = async () => state.left;
  return state;
};
/** Fails the next `times` calls of one operation; the rest reach the worker. */
const failing = (h: Host, op: string, times = 1) => {
  const call = h.hub.call.bind(h.hub);
  return vi.spyOn(h.hub, "call").mockImplementation((async (...a: Parameters<typeof call>) => {
    if (a[1] === op && times-- > 0) throw new Error(`${op} failed`);
    return call(...a);
  }) as typeof call);
};
const request = (agentId: string, memoryMb = 512) => ({ agentId, runId: agentId, environmentId: "env", requirements: { memoryMb } });

describe("worker resource admission", () => {
  it("defaults Orion to one run and preserves thread workspace after release", async () => {
    const { h } = await setup(7475);
    expect(h.hub.workers()[0]!.shellSlots).toBe(1);
    const first = await h.hub.acquire("co", { ...request("a"), workspaceKey: "thread-1", reuse: true });
    await expect(h.hub.acquire("co", request("b"))).rejects.toMatchObject({ code: "no_capacity" });
    await h.hub.release("co", first.id);
    const resumed = await h.hub.acquire("co", { ...request("a"), runId: "a2", workspaceKey: "thread-1", reuse: true });
    expect(resumed.workspace).toBe(first.workspace);
    expect(h.hub.workers()[0]!.usage.reservedMemoryMb).toBe(512);
  });
  it("atomically reserves memory before asynchronous workspace preparation", async () => {
    const { h } = await setup();
    const results = await Promise.allSettled([h.hub.acquire("co", request("a", 9000)), h.hub.acquire("co", request("b", 9000))]);
    expect(results.filter((r) => r.status === "fulfilled")).toHaveLength(1);
    expect(h.hub.workers()[0]!.usage.reservedMemoryMb).toBe(9000);
    const lease = h.hub.leases()[0]!;
    await h.hub.release("co", lease.id);
    await h.hub.acquire("co", request("c", 9000));
    await expect(h.hub.resume("co", lease.id)).rejects.toMatchObject({ code: "no_capacity" });
  });
  it("preserves a memory reservation through the real control API", async () => {
    const { h } = await setup();
    const token = h.hub.issueControlToken("co");
    const result = await control(h, token, "/control/v1/leases", request("api", 9000));
    expect(result.status).toBe(201);
    expect(h.hub.leases()[0]!.memoryMb).toBe(9000);
    expect((await control(h, token, "/control/v1/leases", request("api2", 9000))).status).toBe(409);
  });
  it("reclaims a failed acquire and failed resume reservation", async () => {
    const { h } = await setup();
    const call = h.hub.call.bind(h.hub);
    const spy = vi.spyOn(h.hub, "call").mockImplementationOnce(async () => { throw new Error("workspace failed"); });
    await expect(h.hub.acquire("co", request("a", 9000))).rejects.toThrow(/workspace failed/);
    expect(h.hub.workers()[0]!.usage.reservedMemoryMb).toBe(0);
    spy.mockRestore();
    const lease = await h.hub.acquire("co", request("b", 9000));
    await h.hub.release("co", lease.id);
    vi.spyOn(h.hub, "call").mockImplementationOnce(async () => { throw new Error("resume failed"); });
    await expect(h.hub.resume("co", lease.id)).rejects.toThrow(/resume failed/);
    expect(h.hub.workers()[0]!.usage.reservedMemoryMb).toBe(0);
    vi.spyOn(h.hub, "call").mockImplementation(call);
  });
  it("keeps reservations through an offline release, clearing them on reconnect", async () => {
    const { h, w } = await setup();
    const lease = await h.hub.acquire("co", request("a", 9000));
    w.client.stop();
    await until(() => !h.hub.workers()[0]!.online);
    await h.hub.release("co", lease.id);
    expect(h.hub.workers()[0]!.usage.reservedMemoryMb).toBe(9000);
    const back = newWorker({ dir: w.dir }); ws.push(back); await back.client.start();
    await until(() => h.hub.workers()[0]!.online && h.hub.workers()[0]!.usage.reservedMemoryMb === 0);
  });
  it("retries a release the connected worker could not finish, without a reconnect", async () => {
    const { h } = await setup(7475, 300);
    const lease = await h.hub.acquire("co", request("a"));
    const call = h.hub.call.bind(h.hub);
    let refused = 0;
    const spy = vi.spyOn(h.hub, "call").mockImplementation((async (...a: Parameters<typeof call>) => {
      if (a[1] === "cancel" && refused++ === 0) throw new Error("Commands have not stopped yet");
      return call(...a);
    }) as typeof call);
    await h.hub.release("co", lease.id);
    expect(h.hub.workers()[0]!.usage.shellLeases).toBe(1);
    await until(() => h.hub.workers()[0]!.usage.shellLeases === 0, 5000, "the slot to be freed");
    expect(h.hub.workers()[0]!.online).toBe(true);
    spy.mockRestore();
    await h.hub.acquire("co", request("b"));
  });
  it("keeps a workspace closed until the commands of its last lease have stopped", async () => {
    const { h } = await setup(16384, 100_000);
    const again = { ...request("a"), workspaceKey: "t", reuse: true };
    await h.hub.acquire("co", again);
    const call = h.hub.call.bind(h.hub);
    const spy = vi.spyOn(h.hub, "call").mockImplementation((async (...a: Parameters<typeof call>) => { if (a[1] === "cancel") throw new Error("busy"); return call(...a); }) as typeof call);
    await expect(h.hub.acquire("co", { ...again, runId: "a2" })).rejects.toMatchObject({ code: "no_capacity" });
    spy.mockRestore();
    await h.hub.release("co", h.hub.leases()[0]!.id);
    await h.hub.acquire("co", { ...again, runId: "a3" });
  });
  it("finishes a pending destroy when the lease is released afterwards", async () => {
    const { h } = await setup(16384, 100_000);
    const lease = await h.hub.acquire("co", request("a"));
    const spy = vi.spyOn(h.hub, "call").mockImplementationOnce(async () => { throw new Error("busy"); });
    await h.hub.destroy("co", lease.id);
    expect(h.hub.leases()).toHaveLength(1);
    await h.hub.release("co", lease.id);
    expect(h.hub.leases()).toHaveLength(0);
    expect(spy.mock.calls.map((c) => c[1])).toEqual(["cancel", "cancel", "ws.remove"]);
    spy.mockRestore();
  });
  it("does not bring back a lease destroyed while it was resuming", async () => {
    const { h } = await setup(16384, 100_000);
    const lease = await h.hub.acquire("co", request("a"));
    await h.hub.release("co", lease.id);
    let fail = (_: Error) => {};
    const spy = vi.spyOn(h.hub, "call").mockImplementationOnce((() => new Promise((_, no) => { fail = no; })) as typeof h.hub.call).mockImplementationOnce(async () => { throw new Error("gone"); });
    const resuming = h.hub.resume("co", lease.id);
    await h.hub.destroy("co", lease.id);
    fail(new Error("gone"));
    await expect(resuming).rejects.toThrow(/gone/);
    expect(h.hub.leases()[0]!.state).toBe("destroyed");
    spy.mockRestore();
  });
  it("tells the provider to move on when the worker is draining", async () => {
    const { h, id } = await setup();
    const lease = await h.hub.acquire("co", request("a"));
    await h.hub.release("co", lease.id);
    h.hub.updateWorker("tester", id, { drain: true });
    await expect(h.hub.resume("co", lease.id)).rejects.toMatchObject({ status: 410 });
  });
  it("charges an inference lease from before stored reservations its real minimum", async () => {
    const { h } = await setup();
    const lease = await h.hub.acquire("co", request("a"));
    const stored = h.state.getSetting<any>("fabric");
    Object.assign(stored.leases[lease.id], { memoryMb: undefined, requirements: undefined, needsInference: true });
    h.state.setSetting("fabric", stored);
    expect(h.hub.workers()[0]!.usage.reservedMemoryMb).toBe(2048);
  });
  it("refuses a memory budget of the wrong type through the control API", async () => {
    const { h } = await setup();
    const r = await control(h, h.hub.issueControlToken("co"), "/control/v1/leases", { ...request("a"), requirements: { memoryMb: "9000" } });
    expect(r.status).toBe(400);
  });
  it("does not treat streamed output as fresh memory telemetry", async () => {
    let now = 1_000_000;
    const { h } = await setup(16384, 100_000, () => now);
    const lease = await h.hub.acquire("co", request("a"));
    now += 300_001;
    await h.hub.exec("co", lease.id, { command: "echo", args: ["alive"] }, () => {} ).catch(() => {});
    // exec cannot start while offline; a capabilities reply is a live channel frame, but not a heartbeat.
    await h.hub.call(lease.workerId, "ws.ensure", { path: lease.workspace });
    const probe = h.hub.probe("co", {});
    expect(probe.sel).toMatchObject({ ok: false, reasons: [{ reasons: ["fresh available-memory telemetry is required"] }] });
  });
  it("keeps the slot and the files until an older worker reports nothing left running", async () => {
    const { h, w } = await setup(16384, 100_000);
    const lease = await h.hub.acquire("co", request("a", 9000));
    const worker = olderWorker(w);
    const calls = vi.spyOn(h.hub, "call");
    const destroying = h.hub.destroy("co", lease.id);
    await until(() => calls.mock.calls.filter((c) => c[1] === "cancel").length >= 3, 5000, "repeated cancels");
    expect(h.hub.workers()[0]!.usage).toMatchObject({ shellLeases: 1, reservedMemoryMb: 9000 });
    expect(calls.mock.calls.some((c) => c[1] === "ws.remove")).toBe(false);
    worker.left = 0;
    expect(await destroying).toMatchObject({ state: "destroyed", releasing: false });
    expect(calls.mock.calls.some((c) => c[1] === "ws.remove")).toBe(true);
    expect(h.hub.workers()[0]!.usage).toMatchObject({ shellLeases: 0, reservedMemoryMb: 0 });
  });
  it("keeps the reservation when an older worker never reports that the commands ended", async () => {
    const { h, w } = await setup(16384, 100_000);
    const lease = await h.hub.acquire("co", request("a", 9000));
    olderWorker(w);
    const real = Date.now;
    const calls = vi.spyOn(h.hub, "call");
    const releasing = h.hub.release("co", lease.id);
    await until(() => calls.mock.calls.length >= 2, 5000, "repeated cancels");
    const clock = vi.spyOn(Date, "now").mockImplementation(() => real() + 16_000);
    try { expect(await releasing).toMatchObject({ state: "released", releasing: true }); } finally { clock.mockRestore(); }
    expect(h.hub.workers()[0]!.usage).toMatchObject({ shellLeases: 1, reservedMemoryMb: 9000 });
  });
  it("does not report an unconfirmed stop or destroy as done, and finishes the destroy by itself", async () => {
    const { h } = await setup(16384, 300);
    const token = h.hub.issueControlToken("co");
    const lease = await h.hub.acquire("co", request("a"));
    const act = (action: string) => control(h, token, `/control/v1/leases/${lease.id}/${action}`, {});
    const spy = failing(h, "cancel", Infinity);
    expect(await act("stop")).toMatchObject({ status: 409, json: { code: "still_stopping" } });
    expect(await act("destroy")).toMatchObject({ status: 409, json: { code: "still_stopping" } });
    expect(await act("stop")).toMatchObject({ status: 409, json: { code: "still_stopping" } });
    expect(h.hub.workers()[0]!.usage.shellLeases).toBe(1);
    spy.mockRestore();
    await until(() => h.hub.leases().length === 0, 5000, "the sweep to finish the destroy");
    expect(existsSync(lease.workspace)).toBe(false);
    expect(await act("destroy")).toMatchObject({ status: 200, json: { state: "destroyed" } });
  });
  it("does not report a lease as destroyed while its files are still being removed", async () => {
    const { h } = await setup(16384, 100_000);
    const token = h.hub.issueControlToken("co");
    const lease = await h.hub.acquire("co", request("a"));
    const destroy = () => control(h, token, `/control/v1/leases/${lease.id}/destroy`, {}).then((r) => ({ ...r, files: existsSync(lease.workspace) }));
    const call = h.hub.call.bind(h.hub);
    let go = () => {};
    const held = new Promise<void>((resolve) => { go = resolve; });
    const spy = vi.spyOn(h.hub, "call").mockImplementation((async (...a: Parameters<typeof call>) => { if (a[1] === "ws.remove") await held; return call(...a); }) as typeof call);
    const first = destroy();
    await until(() => spy.mock.calls.some((c) => c[1] === "ws.remove"), 5000, "the removal to start");
    expect(existsSync(lease.workspace)).toBe(true);
    expect(h.hub.leases()).toMatchObject([{ id: lease.id, state: "destroyed", releasing: true }]);
    // Asking again waits for the same removal instead of finding no lease.
    const again = destroy();
    expect(await Promise.race([again, new Promise((r) => setTimeout(() => r("waiting"), 500))])).toBe("waiting");
    go();
    for (const r of [await first, await again]) expect(r).toMatchObject({ status: 200, json: { state: "destroyed" }, files: false });
    expect(h.hub.leases()).toHaveLength(0);
    expect(h.hub.worker(lease.workerId)!.cleanup).toEqual([]);
  });
  it.each(["stop", "release"] as const)("keeps a confirmed %s confirmed when the worker goes offline", async (first) => {
    const { h, w } = await setup(16384, 100_000);
    const lease = await h.hub.acquire("co", request("a", 9000));
    expect(await h.hub[first]("co", lease.id)).toMatchObject({ releasing: false });
    w.client.stop();
    await until(() => !h.hub.workers()[0]!.online);
    expect(await h.hub.stop("co", lease.id)).toMatchObject({ state: "stopped", releasing: false });
    expect(h.hub.workers()[0]!.usage).toMatchObject({ shellLeases: 0, reservedMemoryMb: 0 });
    expect(await h.hub.destroy("co", lease.id)).toMatchObject({ state: "destroyed", releasing: false });
    expect(h.hub.leases()).toHaveLength(0);
    // The files are still owed, so nobody else gets the path.
    expect(Object.values(h.state.getSetting<any>("fabric").workers as Record<string, { cleanup: string[] }>)[0]!.cleanup).toEqual([lease.workspace]);
  });
  it("still asks the worker when a stopped lease was never confirmed", async () => {
    const { h, w } = await setup(16384, 100_000);
    const lease = await h.hub.acquire("co", request("a"));
    await h.hub.stop("co", lease.id);
    const stored = h.state.getSetting<any>("fabric");
    delete stored.leases[lease.id].releasing;
    h.state.setSetting("fabric", stored);
    w.client.stop();
    await until(() => !h.hub.workers()[0]!.online);
    expect(await h.hub.stop("co", lease.id)).toMatchObject({ releasing: true });
  });
  it("gives overlapping resumes one outcome, never a lease that is no longer active", async () => {
    const { h } = await setup(16384, 100_000);
    const lease = await h.hub.acquire("co", request("a"));
    await h.hub.release("co", lease.id);
    failing(h, "ws.ensure");
    const results = await Promise.allSettled([h.hub.resume("co", lease.id), h.hub.resume("co", lease.id)]);
    expect(results.map((r) => r.status)).toEqual(["rejected", "rejected"]);
    // A command may have started before the resume failed: a stop asks the worker again.
    const asked = failing(h, "cancel");
    expect(await h.hub.stop("co", lease.id)).toMatchObject({ releasing: true });
    asked.mockRestore();
    expect(await h.hub.stop("co", lease.id)).toMatchObject({ releasing: false });
    expect(await h.hub.resume("co", lease.id)).toMatchObject({ state: "active" });
  });
  describe("taking a kept lease back for a local model", () => {
    const model = "qwen2.5-coder:3b";
    const local = async (passed: boolean) => {
      const h = await startHost({ hbMs: 100_000 }); hs.push(h);
      const w = newWorker({ caps: { tools: { git: "2", aider: "1" }, execution: { user: "w", uid: 1, shellSlots: 1, reserveMemoryMb: 1024 }, inference: { runtime: "ollama", url: "http://127.0.0.1:1", maxContext: 4096, models: [{ name: model, digest: "d" }], qualifications: [{ suite: "slug-v1", model, digest: "d", aiderVersion: "1", executedAs: "1:w", maxContext: 4096, passed, testedAt: 1 }] } } }); ws.push(w);
      const c = w.files.config(); c.inference.gatePort = 0; w.files.saveConfig(c);
      const id = await adoptOnline(h, w);
      const resume = (lease: string, requirements?: object) => control(h, h.hub.issueControlToken("co"), `/control/v1/leases/${lease}/resume`, { requirements });
      const change = (fn: (s: any) => void) => { const s = h.state.getSetting<any>("fabric"); fn(s); h.state.setSetting("fabric", s); };
      return { h, id, resume, change };
    };
    it.each(["active", "released"])("applies the environment's requirements to an %s lease saved without any", async (state) => {
      const { h, resume, change } = await local(false);
      const lease = await h.hub.acquire("co", { ...request("a"), requirements: {} });
      if (state === "released") await h.hub.release("co", lease.id);
      change((s) => { delete s.leases[lease.id].requirements; delete s.leases[lease.id].memoryMb; });
      expect(await resume(lease.id, { localModel: model })).toMatchObject({ status: 409, json: { error: expect.stringContaining("no passing coding qualification") } });
      expect(h.hub.leases()[0]!.state).toBe(state);
      change((s) => { for (const w of Object.values<any>(s.workers)) w.capabilities.inference.qualifications[0].passed = true; });
      expect(await resume(lease.id, { localModel: model })).toMatchObject({ status: 200 });
      expect(h.hub.workers()[0]!.usage.reservedMemoryMb).toBe(3072);
      expect(existsSync(lease.workspace)).toBe(true);
    });
    it("refuses an active lease whose model no longer has a pass, until the environment is changed", async () => {
      const { h, id, resume, change } = await local(true);
      const lease = await h.hub.acquire("co", { ...request("a"), requirements: { localModel: model } });
      expect(await resume(lease.id)).toMatchObject({ status: 200 });
      change((s) => { s.workers[id].capabilities.inference.models[0].digest = "new"; });
      expect(await resume(lease.id)).toMatchObject({ status: 409 });
      expect(await resume(lease.id, { localModel: "llama3.1:8b" })).toMatchObject({ status: 409, json: { error: expect.stringMatching(/choose qwen.* or clear the local model in the environment/) } });
      expect(await resume(lease.id, {})).toMatchObject({ status: 200 });
    });
  });
  it("completes a destroy on a worker that was revoked", async () => {
    const { h, w, id } = await setup();
    const token = h.hub.issueControlToken("co");
    const [a, b] = [await h.hub.acquire("co", request("a")), await h.hub.acquire("co", request("b"))];
    olderWorker(w);
    const pending = control(h, token, `/control/v1/leases/${a.id}/destroy`, {});
    await until(() => h.hub.leases().some((l) => l.releasing), 5000, "a destroy in flight");
    h.hub.revoke("tester", id);
    expect(await pending).toMatchObject({ status: 200, json: { state: "destroyed" } });
    expect(await control(h, token, `/control/v1/leases/${b.id}/destroy`, {})).toMatchObject({ status: 200, json: { state: "destroyed" } });
    expect(h.hub.leases()).toHaveLength(0);
  });
  it("never lets a queued removal delete the files of a newer job", async () => {
    const { h, w } = await setup(16384, 300);
    const again = { ...request("a"), workspaceKey: "thread", reuse: true };
    const first = await h.hub.acquire("co", again);
    writeFileSync(join(first.workspace, "old.txt"), "old");
    const spy = failing(h, "ws.remove");
    // The commands have ended, so the lease is gone although its files are still to be removed.
    expect(await h.hub.destroy("co", first.id)).toMatchObject({ state: "destroyed", releasing: false });
    expect(h.hub.leases()).toHaveLength(0);
    // While the worker stays connected the removal is tried again, and then the path is free.
    const next = await until(() => h.hub.acquire("co", { ...again, runId: "a2" }).catch(() => null), 5000, "the workspace");
    expect(next.workspace).toBe(first.workspace);
    spy.mockRestore();
    const file = join(next.workspace, "new.txt");
    writeFileSync(file, "new");
    w.client.stop();
    await until(() => !h.hub.workers()[0]!.online);
    const back = newWorker({ dir: w.dir }); ws.push(back); await back.client.start();
    await until(() => h.hub.workers()[0]!.online);
    await h.hub.call(next.workerId, "ws.ensure", { path: next.workspace, mode: "directory" });
    expect(readFileSync(file, "utf8")).toBe("new");
    expect(existsSync(join(next.workspace, "old.txt"))).toBe(false);
  }, 15_000);
  it("refuses a workspace, new or resumed, while its removal is owed", async () => {
    const { h } = await setup(16384, 100_000);
    const again = { ...request("a"), workspaceKey: "thread", reuse: true };
    const older = await h.hub.acquire("co", again);
    const newer = await h.hub.acquire("co", { ...again, runId: "a2" });
    const spy = failing(h, "ws.remove");
    await h.hub.destroy("co", newer.id);
    spy.mockRestore();
    await expect(h.hub.acquire("co", { ...again, runId: "a3" })).rejects.toMatchObject({ code: "no_capacity" });
    await expect(h.hub.resume("co", older.id)).rejects.toMatchObject({ code: "no_capacity" });
  });
  it("keeps the files of a newer lease when an older one on the same workspace is destroyed", async () => {
    const { h } = await setup();
    const again = { ...request("a"), workspaceKey: "thread", reuse: true };
    const older = await h.hub.acquire("co", again);
    const newer = await h.hub.acquire("co", { ...again, runId: "a2" });
    writeFileSync(join(newer.workspace, "new.txt"), "new");
    await h.hub.destroy("co", older.id);
    expect(existsSync(join(newer.workspace, "new.txt"))).toBe(true);
    await h.hub.destroy("co", newer.id);
    expect(existsSync(newer.workspace)).toBe(false);
  });
  it.each(["newer", "older"])("removes nothing while the %s of two leases on a workspace may still run commands", async (which) => {
    const { h } = await setup(16384, 100_000);
    const again = { ...request("a"), workspaceKey: "thread", reuse: true };
    const older = await h.hub.acquire("co", again);
    const newer = await h.hub.acquire("co", { ...again, runId: "a2" });
    const [busy, other] = which === "newer" ? [newer, older] : [older, newer];
    writeFileSync(join(newer.workspace, "new.txt"), "new");
    const spy = failing(h, "cancel");
    expect(await h.hub.destroy("co", busy.id)).toMatchObject({ releasing: true });
    spy.mockRestore();
    await h.hub.destroy("co", other.id);
    expect(existsSync(join(newer.workspace, "new.txt"))).toBe(true);
    await h.hub.destroy("co", busy.id);
    expect(existsSync(newer.workspace)).toBe(false);
  });
  describe("a malformed report from one organization's worker", () => {
    const model = "qwen2.5-coder:3b";
    const two = async () => {
      const h = await startHost({ hbMs: 100_000 }); hs.push(h);
      const inference = { runtime: "ollama" as const, url: "http://127.0.0.1:1", maxContext: 4096, models: [{ name: model, digest: "d" }], qualifications: [{ suite: "slug-v1" as const, model, digest: "d", aiderVersion: "1", executedAs: "1:w", maxContext: 4096, passed: true, testedAt: 1 }] };
      const good = { inference, tools: { git: "2", aider: "1" }, execution: { user: "w", uid: 1, shellSlots: 1, reserveMemoryMb: 1024 } };
      const [a, b] = [newWorker({ caps: good }), newWorker({ caps: good })]; ws.push(a, b);
      // Each worker runs an inference gate: give each a free port.
      for (const w of [a, b]) { const c = w.files.config(); c.inference.gatePort = 0; w.files.saveConfig(c); }
      const bad = await adoptOnline(h, a, "a", ["orgA"]);
      const fine = await adoptOnline(h, b, "b", ["orgB"]);
      const say = (v: unknown) => (a.client as unknown as { send: (v: unknown) => void }).send(v);
      const place = async (runId: string, requirements = {}) => expect(await control(h, h.hub.issueControlToken("orgB"), "/control/v1/leases", { ...request("x"), runId, requirements })).toMatchObject({ status: 201, json: { workerId: fine } });
      return { h, a, bad, say, place };
    };
    it("is refused, and never stops another organization's placement", async () => {
      const { h, a, bad, say, place } = await two();
      const before = h.hub.worker(bad)!.capabilities!;
      const reports = [{ arch: "arm64" }, { ...before, cpu: null }, { ...before, memMb: 0 }, { ...before, tools: null }, { ...before, inference: {} }, { ...before, inference: { ...before.inference, models: [null] } }, { ...before, inference: { ...before.inference, qualifications: [null] } }, { ...before, execution: { ...before.execution, uid: { toString: null, valueOf: null } } }];
      for (const caps of reports) say({ ev: "caps", caps });
      await until(() => h.hub.auditList().events.filter((e) => e.action === "caps.rejected").length === reports.length, 5000, "the reports to be refused");
      expect(h.hub.worker(bad)!.capabilities).toEqual(before);
      await place("r1", { tools: ["git"] });
      a.client.stop();
      await until(() => !h.hub.online(bad));
      await place("r2");
      await h.hub.release("orgB", h.hub.leases().find((l) => l.runId === "r2")!.id);
      await place("r3", { localModel: model });
    });
    it("only passes over its own worker when it is already saved", async () => {
      const { h, bad, place } = await two();
      const sound = h.hub.worker(bad)!.capabilities!;
      const stored = h.state.getSetting<any>("fabric");
      // No organization limit, so only the report itself can rule the worker out.
      Object.assign(stored.workers[bad], { companies: null, capabilities: { ...sound, execution: { ...sound.execution, uid: { toString: null, valueOf: null } } } });
      h.state.setSetting("fabric", stored);
      await place("r1", { localModel: model });
      expect(h.hub.workers().find((x) => x.id === bad)!.capabilities).toBeNull();
      await expect(h.hub.acquire("orgA", request("y"))).rejects.toMatchObject({ code: "no_capacity" });
    });
    it("keeps malformed loaded models out of the scheduler", async () => {
      const { h, bad, say, place } = await two();
      const entry = { name: model, digest: "d", ramMb: 9, context: 4096 };
      say({ ev: "hb", hb: { freeMemMb: 13_000, loadedModels: [null, { name: model }, { ...entry, ramMb: "9" }, ...Array(100).fill(entry)] } });
      await h.hub.call(bad, "cancel", { target: "*", owner: "none" });
      await place("r1", { localModel: model });
    });
  });
  it("drops a removal saved by an earlier version when a running lease already uses the path", async () => {
    const { h, id } = await setup(16384, 300);
    const lease = await h.hub.acquire("co", request("a"));
    const stored = h.state.getSetting<any>("fabric");
    stored.workers[id].cleanup = [lease.workspace];
    h.state.setSetting("fabric", stored);
    await until(() => h.hub.worker(id)!.cleanup.length === 0, 5000, "the owed removal to be dropped");
    expect(existsSync(lease.workspace)).toBe(true);
  });
  it("releases and resumes a lease saved before reservations existed", async () => {
    const { h } = await setup();
    const lease = await h.hub.acquire("co", request("a"));
    const stored = h.state.getSetting<any>("fabric");
    delete stored.leases[lease.id].memoryMb;
    delete stored.leases[lease.id].releasing;
    h.state.setSetting("fabric", stored);
    expect(await h.hub.release("co", lease.id)).toMatchObject({ state: "released", releasing: false });
    expect(await h.hub.resume("co", lease.id)).toMatchObject({ state: "active", memoryMb: 512 });
    expect(h.hub.workers()[0]!.usage).toMatchObject({ shellLeases: 1, reservedMemoryMb: 512 });
  });
  it("keeps an adopted worker's slots when it reports its hardware again", async () => {
    const { h, id } = await setup(7475);
    h.hub.updateWorker("tester", id, { shellSlots: 3 });
    const seen = h.hub.auditList().events.filter((e) => e.action === "caps.update").length;
    await h.hub.refresh(id);
    await until(() => h.hub.auditList().events.filter((e) => e.action === "caps.update").length > seen);
    expect(h.hub.worker(id)!.shellSlots).toBe(3);
  });
});
