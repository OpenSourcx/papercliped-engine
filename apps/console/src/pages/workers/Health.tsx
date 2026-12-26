import type { ReactNode } from "react";
import { Activity } from "lucide-react";
import { Bar } from "../../ui/meters.tsx";
import { Card, EmptyState, Notice, SectionTitle, Status } from "../../ui/primitives.tsx";
import type { ServiceState, Worker } from "../../data/engine/fabric.ts";
import { Fact } from "./Hardware.tsx";
import { ago, gb } from "./util.ts";

const NONE = "Unavailable";
const SERVICE = { running: "good", stopped: "off", failed: "critical" } as const;
const WORD = { running: "Running", stopped: "Stopped", failed: "Failed" } as const;
/** One decimal when little is left, so a nearly full disk does not read as "0 GB". */
const diskGb = (n: number) => `${n < 10 ? n.toFixed(1) : Math.round(n)} GB`;
const degrees = (c: number | null) => (c === null ? NONE : `${Math.round(c)} °C`);
const service = (s: ServiceState | null) => (s ? <Status kind={SERVICE[s]} label={WORD[s]} /> : NONE);

/** A fact with a meter under its value, so it looks like the facts beside it. */
const Meter = ({ label, pct, value }: { label: string; pct: number; value: string }) => <Fact label={label}><div className="mb-1.5 tabular-nums">{value}</div><Bar label={label} pct={pct} /></Fact>;

/** A meter only when there is a ratio to show; otherwise the parts that are known, in words. */
function Usage({ label, used, total, format, caption }: { label: string; used: number | null; total: number | null; format: (n: number) => string; caption?: string }) {
  if (used !== null && total !== null) return <Meter label={label} pct={(used / total) * 100} value={caption ?? `${format(used)} of ${format(total)}`} />;
  return <Fact label={label}>{used === null && total === null ? NONE : used === null ? `${NONE}, ${format(total!)} in total` : `${format(used)}, total unavailable`}</Fact>;
}
const Percent = ({ label, pct }: { label: string; pct: number | null }) => (pct === null ? <Fact label={label}>{NONE}</Fact> : <Meter label={label} pct={pct} value={`${Math.round(pct)}%`} />);

function Group({ title, children }: { title: string; children: ReactNode }) {
  return <Card className="p-4 sm:p-5"><SectionTitle>{title}</SectionTitle><dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-4">{children}</dl></Card>;
}

const empty = (title: string, body: string) => <Card><EmptyState icon={<Activity className="h-5 w-5" />} title={title} body={body} /></Card>;

/** The worker's latest reading. What it could not read says so: never a zero, and no meter. */
export function HealthPanel({ w }: { w: Worker }) {
  if (w.state === "revoked") return empty("No health readings", "This worker was revoked and can't connect again.");
  if (!w.online) return empty("No current readings", "This worker is offline. Readings resume when it reconnects.");
  const h = w.health;
  if (!h) return empty("No health readings yet", "The first reading arrives within about 15 seconds. An older worker needs an update to report health; it still takes jobs.");
  const { cpu, memory, disk, gpu, services, ollama } = h;
  // For a connected worker `lastSeen` is the host's time of this answer, so a wrong browser clock can't change the age.
  const age = ago(h.at, w.lastSeen ?? undefined).toLowerCase();
  const diskUsed = disk.totalGb !== null && disk.freeGb !== null ? disk.totalGb - disk.freeGb : null;
  return (
    <div className="grid gap-5">
      {h.stale
        ? <Notice tone="warning" title="These readings are old">The last one arrived {age}. The worker is still connected and can take jobs, but it stopped sending readings. If this lasts, restart the worker service on that computer.</Notice>
        : <p className="text-compact text-ink-3">Reading received {age}. The worker sends one every 15 seconds.</p>}
      <Group title={h.stale ? "Computer, last known" : "Computer"}>
        <Percent label="CPU in use" pct={cpu.pct} />
        <Fact label="CPU temperature">{degrees(cpu.tempC)}</Fact>
        <Usage label="Memory in use" used={memory.usedMb} total={memory.totalMb} format={gb} />
        {diskUsed === null && disk.freeGb !== null
          ? <Fact label="Workspace disk">{diskGb(disk.freeGb)} free, total unavailable</Fact>
          : <Usage label="Workspace disk in use" used={diskUsed} total={disk.totalGb} format={diskGb} caption={disk.freeGb !== null && disk.totalGb !== null ? `${diskGb(disk.freeGb)} free of ${diskGb(disk.totalGb)}` : undefined} />}
      </Group>
      <Group title={h.stale ? "GPU, last known" : "GPU"}>
        {gpu === null ? <Fact label="GPU">No GPU in this computer</Fact> : (
          <>
            <Percent label="GPU in use" pct={gpu.pct} />
            <Fact label="GPU temperature">{degrees(gpu.tempC)}</Fact>
            <Usage label="GPU memory in use" used={gpu.memUsedMb} total={gpu.memTotalMb} format={gb} />
          </>
        )}
      </Group>
      <Group title={h.stale ? "Services, last known" : "Services"}>
        <Fact label="Ollama service">{service(services.ollama)}</Fact>
        <Fact label="Tailscale service">{service(services.tailscaled)}</Fact>
        <Fact label="Ollama">{ollama.answering === null ? NONE : ollama.answering ? <Status kind="good" label="Answering" /> : <Status kind="off" label="Not answering" />}</Fact>
        {ollama.answering !== false && (
          <>
            <Fact label="Ollama version" mono={ollama.version !== null}>{ollama.version ?? NONE}</Fact>
            <Fact label="Loaded models" className="sm:col-span-2">
              {ollama.loaded === null ? NONE : ollama.loaded.length === 0 ? "No models loaded" : ollama.loaded.map((m, i) => <span key={i}>{i > 0 && ", "}<span className="font-mono">{m.name}</span> <span className="text-ink-3">({m.sizeMb === null ? "size unavailable" : gb(m.sizeMb)})</span></span>)}
            </Fact>
          </>
        )}
      </Group>
    </div>
  );
}
