// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { caps, health, management, overview, worker } from "./workers.fixtures.ts";

let live = true;
vi.mock("../src/data/store.tsx", () => ({ useEngine: () => ({ live, setup: { deviceName: "pve" } }) }));
vi.mock("../src/auth/session.tsx", () => ({ useSession: () => ({ session: { mode: live ? "live" : "demo" } }) }));
vi.mock("../src/data/engine/queries.ts", async () => {
  const actual = await vi.importActual<typeof import("../src/data/engine/queries.ts")>("../src/data/engine/queries.ts");
  return {
    ...actual,
    useOrgs: () => ({ data: [{ id: "c1", name: "Acme" }, { id: "c2", name: "Globex" }], isPending: false }),
    useAgents: () => ({ data: [{ id: "a1", name: "Builder" }, { id: "a2", name: "Reviewer" }], isPending: false }),
  };
});

import { WorkersPage } from "../src/pages/workers/Workers.tsx";
import { WorkerDetailPage } from "../src/pages/workers/WorkerDetail.tsx";
import { AdoptWorkerModal } from "../src/pages/workers/AdoptWorker.tsx";
import { UseWorkerModal } from "../src/pages/workers/UseWorker.tsx";
import { countdown, healthOf } from "../src/pages/workers/util.ts";

interface Call { method: string; path: string; body: any }
let calls: Call[];
let handlers: Record<string, (c: Call) => unknown>;
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });

beforeEach(() => {
  live = true;
  calls = [];
  handlers = {};
  vi.stubGlobal("fetch", async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, "http://pve.lan");
    const call: Call = { method: init.method ?? "GET", path: url.pathname, body: init.body ? JSON.parse(String(init.body)) : undefined };
    calls.push(call);
    const h = handlers[`${call.method} ${call.path}`];
    if (!h) return json({ error: "Not found" }, 404);
    const out = h(call);
    return out instanceof Response ? out : json(out);
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });
const wrap = (ui: React.ReactElement, at = "/pve/datacenter/workers") => render(<QueryClientProvider client={client()}><MemoryRouter initialEntries={[at]}>{ui}</MemoryRouter></QueryClientProvider>);
const sent = (method: string, path: string) => calls.filter((c) => c.method === method && c.path === path);

describe("honest states", () => {
  it("says so in the demo and fetches nothing", () => {
    live = false;
    wrap(<WorkersPage />);
    expect(screen.getByText("Workers need a connected device")).toBeTruthy();
    expect(calls).toHaveLength(0);
  });
  it("says the host doesn't offer the Fabric on 404", async () => {
    wrap(<WorkersPage />);
    expect(await screen.findByText("This device doesn't offer the Worker Fabric")).toBeTruthy();
  });
  it("says it is turned off when the host reports enabled: false", async () => {
    handlers["GET /api/fabric"] = () => overview({ enabled: false });
    wrap(<WorkersPage />);
    expect(await screen.findByText("The Worker Fabric is turned off")).toBeTruthy();
  });
  it("treats the host's 503 fabric_unavailable as turned off", async () => {
    handlers["GET /api/fabric"] = () => json({ error: "The Worker Fabric isn't enabled on this host.", code: "fabric_unavailable" }, 503);
    wrap(<WorkersPage />);
    expect(await screen.findByText("The Worker Fabric is turned off")).toBeTruthy();
  });
  it("explains a 403 and an unreachable device", async () => {
    handlers["GET /api/fabric"] = () => json({ error: "Forbidden", code: "forbidden" }, 403);
    wrap(<WorkersPage />);
    expect(await screen.findByText("Only Proxmox administrators can manage workers")).toBeTruthy();
    cleanup();
    vi.stubGlobal("fetch", async () => { throw new TypeError("network"); });
    wrap(<WorkersPage />);
    expect(await screen.findByText("Can't reach this device")).toBeTruthy();
  });
});

describe("workers list", () => {
  it("explains adoption when there are no workers", async () => {
    handlers["GET /api/fabric"] = () => overview();
    wrap(<WorkersPage />);
    expect(await screen.findByText("No workers yet")).toBeTruthy();
    expect(screen.getByText(/No passwords are copied to it/)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: /Add a worker/ }).length).toBeGreaterThan(0);
  });

  it("shows what a worker reports, with no invented values", async () => {
    handlers["GET /api/fabric"] = () => overview({
      workers: [
        worker(),
        worker({ id: "w2", name: "Spare", online: false, lastSeen: Date.now() - 2 * 3_600_000, usage: { shellLeases: 0, inferenceRunning: 0, inferenceQueued: 0, loadAvg: null, freeMemMb: null }, capabilities: caps({ gpu: { present: false }, inference: null, arch: "x64", os: { name: "Debian", version: "12" } }) }),
        worker({ id: "w3", name: "Old box", state: "revoked", online: false }),
      ],
    });
    wrap(<WorkersPage />);
    const orion = (await screen.findByRole("link", { name: "Orion" })).closest("div.relative")!;
    const o = within(orion as HTMLElement);
    expect(o.getByText("Online")).toBeTruthy();
    expect(o.getByText("Installed models").nextElementSibling!.textContent).toBe("qwen2.5-coder:3b (passed check), qwen2.5-coder:1.5b (not checked)");
    expect(o.getByText("Orin (nvgpu) (jetson)")).toBeTruthy();
    expect(o.getByText("100.93.29.26")).toBeTruthy();
    expect(o.getByText("2 of 3")).toBeTruthy();
    expect(o.getByRole("meter", { name: "CPU load" })).toBeTruthy();
    const spare = within(screen.getByRole("link", { name: "Spare" }).closest("div.relative") as HTMLElement);
    expect(spare.getByText("Offline")).toBeTruthy();
    expect(spare.getByText("2 h ago")).toBeTruthy();
    expect(spare.getByText("No runtime")).toBeTruthy();
    expect(spare.getByText("None")).toBeTruthy();
    expect(spare.getByText("Not reported", { selector: "dd" })).toBeTruthy();
    expect(spare.queryByRole("meter")).toBeNull();
    expect(screen.getByText("Revoked", { selector: "h2 span" })).toBeTruthy();
  });

  it("says Stale on the card of a connected worker whose readings stopped", async () => {
    handlers["GET /api/fabric"] = () => overview({ workers: [worker({ health: health({ stale: true }) })] });
    wrap(<WorkersPage />);
    const card = (await screen.findByRole("link", { name: "Orion" })).closest("div.relative")!;
    expect(within(card as HTMLElement).getByText("Stale")).toBeTruthy();
    expect(within(card as HTMLElement).queryByText("Online")).toBeNull();
  });

  it("shows a worker that has not reported hardware yet without inventing any", async () => {
    handlers["GET /api/fabric"] = () => overview({ workers: [worker({ capabilities: null, online: false, lastSeen: null })] });
    wrap(<WorkersPage />);
    expect(await screen.findByText("Hardware not reported yet")).toBeTruthy();
    expect(screen.getByText(/Waiting for the worker's first hardware report/)).toBeTruthy();
  });

  it("approves a pending worker after showing its hardware and check string", async () => {
    handlers["GET /api/fabric"] = () => overview({ pending: [{ id: "p1", name: "jetson-2", verification: "ABCD-EFGH", fingerprint: "SHA256:zzz", requestedAt: Date.now(), expiresAt: Date.now() + 600_000, capabilities: caps(), remote: "100.93.29.30" }] });
    handlers["POST /api/fabric/pending/p1/approve"] = () => ({ worker: worker({ id: "w9" }) });
    wrap(<WorkersPage />);
    expect(await screen.findByText("ABCD-EFGH")).toBeTruthy();
    expect(screen.getByText("Cortex-A78AE, 6 cores")).toBeTruthy();
    expect(sent("POST", "/api/fabric/pending/p1/approve")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: /Approve jetson-2/ }));
    await waitFor(() => expect(sent("POST", "/api/fabric/pending/p1/approve")).toHaveLength(1));
  });

  it("denies a pending worker", async () => {
    handlers["GET /api/fabric"] = () => overview({ pending: [{ id: "p1", name: "jetson-2", verification: "ABCD-EFGH", fingerprint: "SHA256:zzz", requestedAt: Date.now(), expiresAt: Date.now() + 600_000, capabilities: caps(), remote: "100.93.29.30" }] });
    handlers["POST /api/fabric/pending/p1/deny"] = () => ({ ok: true });
    wrap(<WorkersPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Deny" }));
    await waitFor(() => expect(sent("POST", "/api/fabric/pending/p1/deny")).toHaveLength(1));
  });

  it("lists environments and keeps model choice separate", async () => {
    handlers["GET /api/fabric"] = () => overview({ workers: [worker()], environments: [{ id: "e1", companyId: "c1", name: "GPU workers", workerId: "w1", requirements: { gpu: true, localModel: "qwen2.5-coder:3b" }, agents: ["a1"] }] });
    wrap(<WorkersPage />);
    expect(await screen.findByText("GPU workers")).toBeTruthy();
    expect(screen.getByText(/separate choice on the agent/)).toBeTruthy();
    expect(screen.getByText("model qwen2.5-coder:3b")).toBeTruthy();
  });
});

it("shows an environment's memory per job, and says so only when there really is no requirement", async () => {
  handlers["GET /api/fabric"] = () => overview({ workers: [worker()], environments: [{ id: "e1", companyId: "c1", name: "Builds", workerId: null, requirements: { memoryMb: 3000 }, agents: [] }, { id: "e2", companyId: "c1", name: "Any", workerId: null, requirements: {}, agents: [] }] });
  wrap(<WorkersPage />);
  expect(await screen.findByText("2.9 GB per job")).toBeTruthy();
  expect(screen.getAllByText("No special needs")).toHaveLength(1);
});

describe("worker detail", () => {
  const detail = (w = worker()) => {
    handlers["GET /api/fabric"] = () => overview({ workers: [w] });
    handlers["GET /api/fabric/workers/w1"] = () => ({
      worker: w,
      leases: [{ id: "l1", workerId: "w1", companyId: "c1", agentId: "agent-9", agentName: "Builder bot", runId: "run-7", environmentId: "e1", workspace: "/workspaces/c1/agent-9", state: "active", createdAt: Date.now() - 60_000 }],
      audit: [{ n: 1, at: Date.now(), actor: "admin@pam", action: "worker.adopted", workerId: "w1", detail: "via pairing" }],
    });
    return wrap(<Routes><Route path="/pve/datacenter/workers/:id" element={<WorkerDetailPage />} /></Routes>, "/pve/datacenter/workers/w1");
  };

  it("shows the worker account as a machine value, and its absence as words", async () => {
    const w = worker();
    w.capabilities!.execution = { user: "epaperclip-worker", uid: 1001, shellSlots: 2, reserveMemoryMb: 1600 };
    const { unmount } = detail(w);
    expect((await screen.findByText("epaperclip-worker")).className).toContain("font-mono");
    unmount();
    delete w.capabilities!.execution;
    detail(w);
    expect((await screen.findByText("Worker account")).nextElementSibling).toMatchObject({ textContent: "Not reported", className: expect.not.stringContaining("font-mono") });
  });
  it("shows capabilities, connection, leases and activity", async () => {
    detail();
    expect(await screen.findByRole("heading", { name: "Orion" })).toBeTruthy();
    expect(screen.getByText("Orin (nvgpu) (jetson)")).toBeTruthy();
    expect(screen.getByText("Connection")).toBeTruthy();
    expect(screen.getByText("SHA256:abcd1234")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: /Leases/ }));
    expect(await screen.findByText("/workspaces/c1/agent-9")).toBeTruthy();
    expect(screen.getByText("Builder bot")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: /Activity/ }));
    expect(await screen.findByText("worker.adopted")).toBeTruthy();
  });

  const openHealth = async (over: Parameters<typeof worker>[0]) => {
    detail(worker(over));
    fireEvent.click(await screen.findByRole("tab", { name: "Health" }));
  };
  const value = (label: string) => screen.getByText(label, { selector: "dt" }).nextElementSibling!.textContent;
  const meter = (label: string) => screen.getByRole("meter", { name: label });

  it("shows every value of a health reading and its age by the host's clock", async () => {
    // The browser's clock is an hour off; the age must not be.
    const at = Date.now() - 3_600_000;
    await openHealth({ lastSeen: at + 12_000, health: health({ at }) });
    expect(screen.getByText(/Reading received 12 s ago/)).toBeTruthy();
    expect(meter("CPU in use").getAttribute("aria-valuenow")).toBe("34");
    expect(value("CPU temperature")).toBe("52 °C");
    expect(meter("Memory in use").getAttribute("aria-valuenow")).toBe("25");
    expect(screen.getByText("2.0 GB of 8.0 GB")).toBeTruthy();
    expect(meter("Workspace disk in use").getAttribute("aria-valuenow")).toBe("34");
    expect(screen.getByText("150 GB free of 229 GB")).toBeTruthy();
    expect(meter("GPU in use").getAttribute("aria-valuenow")).toBe("7");
    expect(value("GPU temperature")).toBe("53 °C");
    expect(screen.getByText("1.0 GB of 4.0 GB")).toBeTruthy();
    expect(value("Ollama service")).toBe("Running");
    expect(value("Tailscale service")).toBe("Failed");
    expect(value("Ollama")).toBe("Answering");
    expect(value("Ollama version")).toBe("0.40.15");
    expect(value("Loaded models")).toBe("qwen2.5-coder:3b (2.0 GB)");
    expect(screen.queryByText(/Unavailable/)).toBeNull();
  });
  it("labels values with a meter like the values beside them, as pairs in the list", async () => {
    await openHealth({ health: health() });
    const labelOf = (label: string) => screen.getByText(label, { selector: "dt" });
    for (const [metered, plain] of [["CPU in use", "CPU temperature"], ["GPU in use", "GPU temperature"]] as const) expect(labelOf(metered).className).toBe(labelOf(plain).className);
    for (const m of screen.getAllByRole("meter")) expect(m.closest("dd")!.previousElementSibling!.textContent).toBe(m.getAttribute("aria-label"));
  });
  it("says Unavailable for each value it could not read, with no meter and no zero", async () => {
    await openHealth({ health: health({ cpu: { pct: null, tempC: null }, memory: { totalMb: null, usedMb: null }, disk: { totalGb: null, freeGb: null }, gpu: { pct: null, tempC: null, memUsedMb: null, memTotalMb: null }, services: { ollama: null, tailscaled: null }, ollama: { answering: null, version: null, loaded: null } }) });
    for (const label of ["CPU in use", "CPU temperature", "Memory in use", "Workspace disk in use", "GPU in use", "GPU temperature", "GPU memory in use", "Ollama service", "Tailscale service", "Ollama", "Ollama version", "Loaded models"]) expect(value(label)).toBe("Unavailable");
    expect(screen.queryByRole("meter")).toBeNull();
  });
  it("shows the known half of a value without a meter", async () => {
    await openHealth({ health: health({ memory: { totalMb: 8192, usedMb: null }, disk: { totalGb: null, freeGb: 150 } }) });
    expect(value("Memory in use")).toBe("Unavailable, 8.0 GB in total");
    expect(value("Workspace disk")).toBe("150 GB free, total unavailable");
    expect(screen.queryByRole("meter", { name: "Memory in use" })).toBeNull();
  });
  it("does not round a nearly full disk to nothing free", async () => {
    await openHealth({ health: health({ disk: { totalGb: 229, freeGb: 0.2 } }) });
    expect(screen.getByText("0.2 GB free of 229 GB")).toBeTruthy();
  });
  it.each([
    ["offline", { online: false, health: null }, /Readings resume when it reconnects/],
    ["connected with nothing received", { health: null }, /first reading arrives within about 15 seconds\. An older worker needs an update/],
    ["connected to a host that predates health", {}, /first reading arrives within about 15 seconds/],
    ["stale", { health: health({ stale: true }) }, /These readings are old/],
    ["without a GPU", { health: health({ gpu: null }) }, /No GPU in this computer/],
    ["whose Ollama does not answer", { health: health({ ollama: { answering: false, version: null, loaded: null } }) }, /Not answering/],
    ["with no models loaded", { health: health({ ollama: { answering: true, version: "0.40.15", loaded: [] } }) }, /No models loaded/],
  ] as const)("explains the health of a worker that is %s in its own words", async (_name, over, text) => {
    await openHealth(over as Parameters<typeof worker>[0]);
    for (const t of [/Readings resume when it reconnects/, /first reading arrives within/, /These readings are old/, /No GPU in this computer/, /Not answering/, /No models loaded/]) {
      expect(screen.queryAllByText(t).length > 0).toBe(text.source.includes(t.source));
    }
    expect(screen.queryByText("Unavailable")).toBeNull();
  });
  it("keeps showing the last values of a stale reading, with their age", async () => {
    const lastSeen = Date.now();
    await openHealth({ lastSeen, health: health({ at: lastSeen - 120_000, stale: true }) });
    expect(screen.getByText(/The last one arrived 2 min ago/)).toBeTruthy();
    expect(screen.getByText("Computer, last known")).toBeTruthy();
    expect(meter("CPU in use")).toBeTruthy();
  });

  it("drains and disables through PATCH", async () => {
    handlers["PATCH /api/fabric/workers/w1"] = () => ({});
    detail();
    fireEvent.click(await screen.findByRole("button", { name: "Drain" }));
    await waitFor(() => expect(sent("PATCH", "/api/fabric/workers/w1")[0]?.body).toEqual({ drain: true }));
    fireEvent.click(screen.getByRole("button", { name: "Disable" }));
    await waitFor(() => expect(sent("PATCH", "/api/fabric/workers/w1")[1]?.body).toEqual({ disabled: true }));
  });

  it("asks before revoking, says it is permanent, and revokes only on confirm", async () => {
    handlers["POST /api/fabric/workers/w1/revoke"] = () => ({ ok: true });
    detail();
    fireEvent.click(await screen.findByRole("button", { name: "Revoke" }));
    const dialog = await screen.findByRole("dialog", { name: "Revoke Orion?" });
    expect(within(dialog).getByText(/permanent for this identity/)).toBeTruthy();
    expect(within(dialog).getByText(/never connect to this device again/)).toBeTruthy();
    expect(within(dialog).getByText(/not touched or powered off/)).toBeTruthy();
    expect(sent("POST", "/api/fabric/workers/w1/revoke")).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(sent("POST", "/api/fabric/workers/w1/revoke")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Revoke permanently" }));
    await waitFor(() => expect(sent("POST", "/api/fabric/workers/w1/revoke")).toHaveLength(1));
  });

  it("offers re-pair only when offline and record removal only when revoked", async () => {
    detail(worker({ online: false }));
    expect(await screen.findByRole("button", { name: /Re-pair/ })).toBeTruthy();
    cleanup();
    detail(worker({ state: "revoked", online: false }));
    expect(await screen.findByRole("button", { name: /Remove record/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Drain" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull();
  });

  it("says when the worker doesn't exist", async () => {
    handlers["GET /api/fabric"] = () => overview();
    wrap(<Routes><Route path="/pve/datacenter/workers/:id" element={<WorkerDetailPage />} /></Routes>, "/pve/datacenter/workers/nope");
    expect(await screen.findByText("No worker with this address")).toBeTruthy();
  });
});

async function createCode() {
  await screen.findByRole("radiogroup", { name: "Connection provider" });
  const b = screen.getByRole("button", { name: "Create pairing code" }) as HTMLButtonElement;
  await waitFor(() => expect(b.disabled).toBe(false));
  fireEvent.click(b);
}

describe("the Manage tab", () => {
  const PATH = "/api/fabric/workers/w1/manage";
  const open = async (w: Parameters<typeof worker>[0] = {}, m: Parameters<typeof management>[0] = {}, answer: () => unknown = () => ({})) => {
    handlers["GET /api/fabric"] = () => overview();
    handlers["GET /api/fabric/workers/w1"] = () => ({ worker: worker({ capabilities: caps({ management: "available" }), ...w }), leases: [], audit: [], management: management(m) });
    handlers[`POST ${PATH}`] = answer;
    wrap(<Routes><Route path="/pve/datacenter/workers/:id" element={<WorkerDetailPage />} /></Routes>, "/pve/datacenter/workers/w1");
    fireEvent.click(await screen.findByRole("tab", { name: "Manage" }));
    await screen.findByText("Recent requests");
  };
  const DISRUPTIVE = ["Restart worker", "Restart Ollama", "Update worker", "Remove model"];
  const none = () => { for (const name of [...DISRUPTIVE, "Download model", "Read log"]) expect(screen.queryByRole("button", { name })).toBeNull(); };

  it("asks before each disruptive action, naming the worker and the effect, and sends it only on confirm", async () => {
    await open();
    const cases = [["Restart worker", "restart-worker", /disconnects for a few seconds/], ["Restart Ollama", "restart-ollama", /Every loaded model is unloaded/], ["Update worker", "update", /release v1\.4\.0, checks its signature/], ["Remove model", "model-remove", /files are deleted/]] as const;
    for (const [i, [name, action, effect]] of cases.entries()) {
      fireEvent.click(screen.getByRole("button", { name }));
      let dialog = await screen.findByRole("dialog");
      expect(dialog.textContent).toMatch(/Orion/);
      expect(dialog.textContent).toMatch(effect);
      expect(sent("POST", PATH)).toHaveLength(i);
      fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(sent("POST", PATH)).toHaveLength(i);
      fireEvent.click(screen.getByRole("button", { name }));
      dialog = await screen.findByRole("dialog");
      fireEvent.click(within(dialog).getByRole("button", { name }));
      await waitFor(() => expect(sent("POST", PATH)).toHaveLength(i + 1));
      expect(sent("POST", PATH)[i]!.body).toEqual(action === "model-remove" ? { action, arg: "qwen2.5-coder:3b" } : { action });
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      await waitFor(() => expect(screen.getByRole("button", { name }).getAttribute("aria-busy")).toBeNull());
    }
  });

  it("disables what would interrupt work and says why in the text; logs and downloads stay available", async () => {
    await open({}, { notIdle: "Drain this worker first: 1 lease is still active or stopping." });
    expect(screen.getByText("Drain this worker first: 1 lease is still active or stopping.")).toBeTruthy();
    for (const name of DISRUPTIVE) {
      const b = screen.getByRole("button", { name });
      expect(b.getAttribute("aria-disabled")).toBe("true");
      fireEvent.click(b);
    }
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.change(screen.getByLabelText("Model to download"), { target: { value: "llama3.2:1b" } });
    fireEvent.click(screen.getByRole("button", { name: "Download model" }));
    expect(await screen.findByText(/llama3\.2:1b is downloading/)).toBeTruthy();
    expect(sent("POST", PATH).map((c) => c.body)).toEqual([{ action: "model-pull", arg: "llama3.2:1b" }]);
  });

  it("shows a log, and an error when an action fails", async () => {
    await open({}, {}, () => ({ text: "line one\ntoken=[redacted]\n" }));
    fireEvent.change(screen.getByLabelText("Service"), { target: { value: "ollama" } });
    fireEvent.click(screen.getByRole("button", { name: "Read log" }));
    expect((await screen.findByLabelText("Log of Ollama")).textContent).toBe("line one\ntoken=[redacted]\n");
    expect(sent("POST", PATH)[0]!.body).toEqual({ action: "logs", arg: "ollama" });
    handlers[`POST ${PATH}`] = () => json({ error: "The result is unknown. The worker disconnected.", code: "result_unknown" }, 504);
    fireEvent.click(screen.getByRole("button", { name: "Restart Ollama" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Restart Ollama" }));
    expect((await screen.findByText("The result is unknown. The worker disconnected.")).getAttribute("role")).toBe("alert");
    expect(screen.queryByText("Ollama restarted.")).toBeNull();
  });

  it("lists recent requests, newest first, with who asked and what happened", async () => {
    await open({}, { records: [{ n: 1, at: 1, actor: "sam@pve", action: "manage.logs", detail: "worker: done" }, { n: 2, at: 2, actor: "kim@pve", action: "manage.update", detail: "refused. Drain this worker first." }] });
    const rows = within(screen.getByRole("list", { name: "Recent management requests" })).getAllByRole("listitem").map((r) => r.textContent);
    expect(rows[0]).toMatch(/Update worker.*kim@pve.*refused\. Drain this worker first\./);
    expect(rows[1]).toMatch(/Read log.*sam@pve.*worker: done/);
  });

  it("without the helper says so and gives the command with this worker's id and the host key", async () => {
    await open({ capabilities: caps({ management: "no_helper" }) });
    expect(screen.getByText("Management isn't available on this worker")).toBeTruthy();
    expect(screen.getByText(/^To let this device \(your Proxmox host\) restart Ollama, .* on that computer/)).toBeTruthy();
    expect(screen.getByText("sudo ./install-manage.sh --worker-id w1 --host-key 0123456789abcdef0123456789abcdef")).toBeTruthy();
    none();
  });

  it.each([
    ["an older worker", { capabilities: caps() }, /Install a newer worker on it first/],
    ["a --user install", { capabilities: caps({ management: "user_install" }) }, /installed with --user.*To manage that computer, install the worker for the whole system/],
    ["a Mac", { capabilities: caps({ management: "unsupported" }) }, /Only Linux workers can be managed/],
    ["an offline worker", { online: false }, /You can manage it again when it reconnects/],
    ["a revoked worker", { online: false, state: "revoked" }, /was revoked and can't connect again/],
  ] as const)("has its own message and no buttons for %s", async (_, w, text) => {
    await open(w);
    expect(screen.getByText(text)).toBeTruthy();
    none();
  });

  it("says so when the device is too old to manage workers", async () => {
    handlers["GET /api/fabric"] = () => overview();
    handlers["GET /api/fabric/workers/w1"] = () => ({ worker: worker(), leases: [], audit: [] });
    wrap(<Routes><Route path="/pve/datacenter/workers/:id" element={<WorkerDetailPage />} /></Routes>, "/pve/datacenter/workers/w1");
    fireEvent.click(await screen.findByRole("tab", { name: "Manage" }));
    expect(screen.getByText(/runs an older ePaperclip/)).toBeTruthy();
    none();
  });

  it("offers no update on a device that isn't a released version", async () => {
    await open({}, { release: null });
    expect(screen.getByText("This device's release (Proxmox host)").parentElement!.textContent).toMatch(/Not a released version$/);
    expect(screen.getByText(/can't tell which worker release belongs to it/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Update worker" }).getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByRole("button", { name: "Restart Ollama" }).getAttribute("aria-disabled")).toBeNull();
  });
});

describe("adopt a worker", () => {
  it("offers providers honestly, with Tailscale recommended and others marked", async () => {
    handlers["GET /api/fabric"] = () => overview();
    wrap(<AdoptWorkerModal onClose={() => {}} />);
    const group = await screen.findByRole("radiogroup", { name: "Connection provider" });
    const radios = within(group).getAllByRole("radio");
    const ts = radios.find((r) => r.textContent?.includes("Tailscale"))!;
    expect(ts.getAttribute("aria-checked")).toBe("true");
    expect(ts.textContent).toMatch(/Recommended/);
    expect(ts.textContent).toMatch(/Detected/);
    const custom = radios.find((r) => r.textContent?.includes("Custom"))!;
    expect((custom as HTMLButtonElement).disabled).toBe(true);
    expect(custom.textContent).toMatch(/Not detected/);
    expect(within(group).getByText(/Headscale/)).toBeTruthy();
    expect(within(group).getAllByText(/Not available yet/).length).toBe(2);
  });

  it("creates a one-use code, shows it with a countdown, then the worker's hardware when it arrives", async () => {
    let arrived = false;
    const exp = Date.now() + 15 * 60_000;
    handlers["GET /api/fabric"] = () => overview({ workers: arrived ? [worker({ id: "new", name: "Jetson-2" })] : [], pairings: arrived ? [] : [{ id: "pr1", name: "", createdAt: Date.now(), expiresAt: exp }] });
    handlers["POST /api/fabric/pairings"] = () => ({ id: "pr1", code: "epw1.abcDEF", expiresAt: exp, installCommand: "epaperclip-worker adopt epw1.abcDEF" });
    wrap(<AdoptWorkerModal onClose={() => {}} />);
    await createCode();
    expect(await screen.findByText("epw1.abcDEF", { selector: "pre" })).toBeTruthy();
    expect(sent("POST", "/api/fabric/pairings")[0].body).toEqual({ companies: null, transport: "tailscale" });
    expect(screen.getByText(/Waiting for the worker to connect/)).toBeTruthy();
    expect(screen.getByLabelText(/^Expires in 1[45]:/)).toBeTruthy();
    expect(screen.getByText(/Shown once/)).toBeTruthy();
    arrived = true;
    await waitFor(() => expect(screen.queryByText(/Waiting for the worker/)).toBeNull(), { timeout: 8000 });
    expect(await screen.findByText("Jetson-2 is connected")).toBeTruthy();
    expect(screen.getByText("Cortex-A78AE, 6 cores")).toBeTruthy();
  }, 15000);

  it("shows an expired code and a code that was used without a worker arriving", async () => {
    handlers["GET /api/fabric"] = () => overview();
    handlers["POST /api/fabric/pairings"] = () => ({ id: "pr1", code: "epw1.x", expiresAt: Date.now() - 1000, installCommand: "x" });
    wrap(<AdoptWorkerModal onClose={() => {}} />);
    await createCode();
    expect(await screen.findByText("This code expired")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Create a new code" })).toBeTruthy();
    cleanup();
    handlers["POST /api/fabric/pairings"] = () => ({ id: "pr2", code: "epw1.y", expiresAt: Date.now() + 600_000, installCommand: "y" });
    wrap(<AdoptWorkerModal onClose={() => {}} />);
    await createCode();
    expect(await screen.findByText("This code is no longer valid")).toBeTruthy();
    expect(screen.getByText(/can't be replayed/)).toBeTruthy();
  });

  it("shows a failure to create a code in the dialog and keeps the choices", async () => {
    handlers["GET /api/fabric"] = () => overview();
    handlers["POST /api/fabric/pairings"] = () => json({ error: "The host can't be reached from the tailnet", code: "unreachable" }, 502);
    wrap(<AdoptWorkerModal onClose={() => {}} />);
    fireEvent.change(await screen.findByLabelText(/Name \(optional\)/), { target: { value: "bench" } });
    fireEvent.click(screen.getByRole("button", { name: "Create pairing code" }));
    expect(await screen.findByText("The host can't be reached from the tailnet")).toBeTruthy();
    expect((screen.getByLabelText(/Name \(optional\)/) as HTMLInputElement).value).toBe("bench");
  });

  it("uses the host's pairing state: used without a worker, and cancelled", async () => {
    const exp = Date.now() + 600_000;
    let st = "used";
    handlers["GET /api/fabric"] = () => overview({ pairings: [{ id: "pr1", name: "", createdAt: Date.now(), expiresAt: exp, state: st as "used" }] });
    handlers["POST /api/fabric/pairings"] = () => ({ id: "pr1", code: "epw1.q", expiresAt: exp, installCommand: "q" });
    wrap(<AdoptWorkerModal onClose={() => {}} />);
    await createCode();
    expect(await screen.findByText("This code is no longer valid")).toBeTruthy();
    cleanup();
    st = "cancelled";
    wrap(<AdoptWorkerModal onClose={() => {}} />);
    await createCode();
    expect(await screen.findByText("This code was cancelled")).toBeTruthy();
  });

  it("cancels an unused code", async () => {
    handlers["GET /api/fabric"] = () => overview({ pairings: [{ id: "pr1", name: "", createdAt: Date.now(), expiresAt: Date.now() + 600_000 }] });
    handlers["POST /api/fabric/pairings"] = () => ({ id: "pr1", code: "epw1.z", expiresAt: Date.now() + 600_000, installCommand: "z" });
    handlers["DELETE /api/fabric/pairings/pr1"] = () => ({ ok: true });
    wrap(<AdoptWorkerModal onClose={() => {}} />);
    await createCode();
    fireEvent.click(await screen.findByRole("button", { name: "Cancel this code" }));
    await waitFor(() => expect(sent("DELETE", "/api/fabric/pairings/pr1")).toHaveLength(1));
  });
});

describe("run agents on a worker", () => {
  it("creates an environment with requirements and agents, and never mentions a model for the agent", async () => {
    handlers["GET /api/fabric"] = () => overview({ workers: [worker()] });
    handlers["POST /api/fabric/environments"] = () => ({ environment: { id: "e1", companyId: "c1", name: "GPU", workerId: "w1", requirements: {}, agents: ["a1"] } });
    wrap(<UseWorkerModal onClose={() => {}} />);
    await screen.findByRole("option", { name: "Orion" });
    fireEvent.change(screen.getByLabelText("Worker"), { target: { value: "w1" } });
    fireEvent.click(screen.getByLabelText("Needs a GPU"));
    fireEvent.change(screen.getByLabelText("Local model"), { target: { value: "qwen2.5-coder:3b" } });
    fireEvent.click(screen.getByLabelText("git"));
    fireEvent.click(screen.getByLabelText("Builder"));
    fireEvent.click(screen.getByRole("button", { name: "Create environment" }));
    await waitFor(() => expect(sent("POST", "/api/fabric/environments")).toHaveLength(1));
    expect(sent("POST", "/api/fabric/environments")[0].body).toEqual({ companyId: "c1", workerId: "w1", requirements: { gpu: true, localModel: "qwen2.5-coder:3b", tools: ["git"] }, assignAgents: ["a1"] });
    expect(await screen.findByText("Environment ready")).toBeTruthy();
  });

  it("offers only models that passed the coding check on an adopted worker", async () => {
    const inference = { ...caps().inference!, models: [{ name: "passed:1b" }, { name: "failed:1b" }, { name: "unchecked:1b" }], qualifications: [{ model: "passed:1b", passed: true, testedAt: 1 }, { model: "failed:1b", passed: false, testedAt: 1 }] };
    handlers["GET /api/fabric"] = () => overview({ workers: [worker({ capabilities: caps({ inference }) }), worker({ id: "w2", name: "Old", state: "revoked" })] });
    wrap(<UseWorkerModal onClose={() => {}} />);
    await screen.findByRole("option", { name: "passed:1b" });
    expect(within(screen.getByLabelText("Local model")).getAllByRole("option").map((o) => o.textContent)).toEqual(["None needed", "passed:1b"]);
  });

  it("does not submit a chosen model that has lost its passing check", async () => {
    let w = worker();
    handlers["GET /api/fabric"] = () => overview({ workers: [w] });
    handlers["POST /api/fabric/environments"] = () => ({ environment: { id: "e1", companyId: "c1", name: "x", workerId: null, requirements: {}, agents: [] } });
    const qc = client();
    render(<QueryClientProvider client={qc}><MemoryRouter><UseWorkerModal onClose={() => {}} /></MemoryRouter></QueryClientProvider>);
    await screen.findByRole("option", { name: "qwen2.5-coder:3b" });
    fireEvent.change(screen.getByLabelText("Local model"), { target: { value: "qwen2.5-coder:3b" } });
    w = worker({ capabilities: caps({ inference: { ...caps().inference!, qualifications: [] } }) });
    await qc.invalidateQueries();
    await waitFor(() => expect(screen.queryByRole("option", { name: "qwen2.5-coder:3b" })).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Create environment" }));
    await waitFor(() => expect(sent("POST", "/api/fabric/environments")).toHaveLength(1));
    expect(sent("POST", "/api/fabric/environments")[0].body.requirements).toEqual({});
  });

  it("has no way to type a model when none has passed, and says how to check one", async () => {
    handlers["GET /api/fabric"] = () => overview({ workers: [worker({ capabilities: caps({ inference: { ...caps().inference!, qualifications: [] } }) })] });
    wrap(<UseWorkerModal onClose={() => {}} />);
    await screen.findByRole("option", { name: "Orion" });
    const field = screen.getByLabelText("Local model");
    expect(field.tagName).toBe("SELECT");
    expect(within(field).getAllByRole("option").map((o) => o.textContent)).toEqual(["None needed"]);
    expect(screen.getByText(/epaperclip-worker qualify --model/)).toBeTruthy();
    expect(screen.getByText("sudo epaperclip-worker install-aider")).toBeTruthy();
    expect(screen.getByText("sudo epaperclip-worker qualify --model <model-id>")).toBeTruthy();
    // It scrolls sideways on a phone, so it has to hint that there is more.
    expect(screen.getByLabelText("Commands for the coding check").className).toContain("edge-fade-x");
    expect(screen.getByText(/refresh its capabilities and select Stop draining/)).toBeTruthy();
  });

  it("keeps the dialog open and says why when creation fails", async () => {
    handlers["GET /api/fabric"] = () => overview({ workers: [] });
    handlers["POST /api/fabric/environments"] = () => json({ error: "Unknown organization", code: "bad_company" }, 400);
    wrap(<UseWorkerModal onClose={() => {}} />);
    expect(await screen.findByText("No adopted workers yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Create environment" }));
    expect(await screen.findByText("Unknown organization")).toBeTruthy();
  });
});

describe("helpers", () => {
  it("maps state to the status vocabulary", () => {
    expect(healthOf(worker()).label).toBe("Online");
    expect(healthOf(worker({ online: false })).label).toBe("Offline");
    expect(healthOf(worker({ draining: true })).label).toBe("Draining");
    expect(healthOf(worker({ disabled: true })).label).toBe("Disabled");
    expect(healthOf(worker({ state: "revoked" })).kind).toBe("critical");
    expect(healthOf(worker({ usage: { shellLeases: 0, inferenceRunning: 0, inferenceQueued: 0, loadAvg: 0, freeMemMb: 100 } })).label).toBe("Low memory");
  });
  it("calls only a connected, undrained worker with an old reading Stale", () => {
    const stale = health({ stale: true });
    const low = { ...worker().usage, freeMemMb: 100 };
    expect(healthOf(worker({ health: stale }))).toMatchObject({ label: "Stale", kind: "warning" });
    expect(healthOf(worker({ health: stale, usage: low })).label).toBe("Stale");
    expect(healthOf(worker({ health: health(), usage: low })).label).toBe("Low memory");
    expect(healthOf(worker({ health: health() })).label).toBe("Online");
    expect(healthOf(worker({ health: null })).label).toBe("Online");
    expect(healthOf(worker()).label).toBe("Online"); // no `health` field at all
    expect(healthOf(worker({ health: stale, online: false })).label).toBe("Offline");
    expect(healthOf(worker({ health: stale, draining: true })).label).toBe("Draining");
    expect(healthOf(worker({ health: stale, disabled: true })).label).toBe("Disabled");
  });
  it("counts down and ends", () => {
    expect(countdown(1000 + 90_000, 1000)).toBe("1:30");
    expect(countdown(1000, 1000)).toBeNull();
  });
});
