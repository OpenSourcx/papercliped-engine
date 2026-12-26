import { useState } from "react";
import { Wrench } from "lucide-react";
import { fabricApi, fabricErrorText, type ManageAction, type Management, useFabricAction, type Worker } from "../../data/engine/fabric.ts";
import { ConfirmModal } from "../../ui/Confirm.tsx";
import { Button, Card, EmptyState, Field, Notice, SectionTitle, Select } from "../../ui/primitives.tsx";
import { Fact } from "./Hardware.tsx";
import { clock, modelNames } from "./util.ts";

const LABEL: Record<ManageAction, string> = { "restart-worker": "Restart worker", "restart-ollama": "Restart Ollama", "model-pull": "Download model", "model-remove": "Remove model", logs: "Read log", update: "Update worker" };
interface Ask { action: ManageAction; arg?: string }

const useManage = (id: string) => useFabricAction((a: Ask) => fabricApi.manage(id, a));
const Failure = ({ error }: { error: unknown }) => (error ? <p role="alert" className="mt-3 text-sm text-critical">{fabricErrorText(error)}</p> : null);

/** The six things the host may do on a worker's machine. The host and the worker enforce every rule shown here themselves. */
export function ManagePanel({ w, m }: { w: Worker; m: Management | undefined }) {
  if (!m) return <Card><EmptyState icon={<Wrench className="h-5 w-5" />} title="Management isn't available" body="This device runs an older ePaperclip. Update it to manage its workers." /></Card>;
  return (
    <div className="grid gap-5">
      <Controls w={w} m={m} />
      <Card className="p-4 sm:p-5">
        <SectionTitle>Recent requests</SectionTitle>
        {m.records.length === 0 ? <p className="text-compact text-ink-3">No one has sent this worker a management request yet.</p> : (
          <ol aria-label="Recent management requests" className="divide-y divide-line">
            {[...m.records].reverse().map((r) => (
              <li key={r.n} className="py-2.5 flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
                <span className="text-xs text-ink-3 tabular-nums">{clock(r.at)}</span>
                <span className="text-sm font-medium">{LABEL[r.action.replace("manage.", "") as ManageAction] ?? "Unknown action"}</span>
                <span className="text-xs text-ink-3">by {r.actor}</span>
                {r.detail && <span className="basis-full text-xs text-ink-2 break-words">{r.detail}</span>}
              </li>
            ))}
          </ol>
        )}
      </Card>
    </div>
  );
}

function Controls({ w, m }: { w: Worker; m: Management }) {
  const none = (title: string, body: string) => <Card><EmptyState icon={<Wrench className="h-5 w-5" />} title={title} body={body} /></Card>;
  if (w.state === "revoked") return none("This worker can't be managed", "It was revoked and can't connect again.");
  if (!w.online) return none("This worker is offline", m.occupied ? `${m.occupied} The worker connects again by itself when it is done.` : "You can manage it again when it reconnects.");
  const can = w.capabilities?.management;
  if (can === "unsupported") return none("Management isn't available on this worker", "Only Linux workers can be managed. It still takes jobs.");
  if (can === "user_install") return none("Management isn't available on this worker", "It was installed with --user, for one account. That account can change the worker's program, so root can't trust it. To manage that computer, install the worker for the whole system. It still takes jobs.");
  if (can !== "available") return <NoHelper w={w} m={m} />;
  return (
    <>
      <Services w={w} m={m} />
      <Models w={w} m={m} />
      <Logs w={w} />
    </>
  );
}

function NoHelper({ w, m }: { w: Worker; m: Management }) {
  return (
    <Card className="p-4 sm:p-5">
      <SectionTitle>Management isn't available on this worker</SectionTitle>
      <div className="space-y-3 text-compact text-ink-2">
        <p>{w.capabilities?.management ? "The root helper isn't installed there." : "Its version is too old to be managed. Install a newer worker on it first."} The worker still takes jobs.</p>
        <p>To let this device (your Proxmox host) restart Ollama, read two service logs and install signed updates on that computer, an administrator runs this there, in the unpacked worker release:</p>
        <pre tabIndex={0} aria-label="Command that installs the root helper" className="rounded-lg border border-line bg-code p-3 text-xs font-mono whitespace-pre-wrap break-words select-all">sudo ./install-manage.sh --worker-id {w.id} --host-key {m.hostKey}</pre>
        <p>Then choose Refresh capabilities. It needs a worker that was installed for the whole system, not with --user.</p>
      </div>
    </Card>
  );
}

/** Why an action that interrupts work can't start now. The same sentence is on each button it disables. */
const Reason = ({ children }: { children: string | null }) => (children ? <Notice tone="info" className="mt-4">{children}</Notice> : null);

function Services({ w, m }: { w: Worker; m: Management }) {
  const run = useManage(w.id);
  const [confirm, setConfirm] = useState<"restart-worker" | "restart-ollama" | "update" | null>(null);
  const why = m.occupied ?? m.notIdle;
  const noUpdate = m.release ? null : "This device doesn't run a released version, so it can't tell which worker release belongs to it.";
  const button = (action: NonNullable<typeof confirm>, reason: string | null) => <Button disabled={!!reason} disabledReason={reason ?? undefined} loading={run.isPending && run.variables.action === action} onClick={() => setConfirm(action)}>{LABEL[action]}</Button>;
  const effect = {
    "restart-worker": { title: `Restart the worker on ${w.name}?`, body: "The worker program stops and starts again. It disconnects for a few seconds and takes no jobs until you choose Stop draining." },
    "restart-ollama": { title: `Restart Ollama on ${w.name}?`, body: "Every loaded model is unloaded, and programs on that computer that use Ollama directly are interrupted. The next answer takes longer while its model loads." },
    update: { title: `Update the worker on ${w.name}?`, body: `It downloads the worker that belongs to release ${m.release}, checks its signature and restarts with it. That can take a few minutes. Settings, key and workspaces stay. If the new version doesn't stay up, the old one comes back.` },
  } as const;
  const done = { "restart-worker": "The worker is restarting. It connects again in a few seconds.", "restart-ollama": "Ollama restarted.", update: "The update started. The worker version changes here when it connects again; if it doesn't, the old version came back." } as const;
  return (
    <Card className="p-4 sm:p-5">
      <SectionTitle>Restart and update</SectionTitle>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-3 mb-4">
        <Fact label="Worker version" mono>{w.version}</Fact>
        <Fact label="This device's release (Proxmox host)" mono={!!m.release}>{m.release ?? "Not a released version"}</Fact>
      </dl>
      <div className="flex flex-wrap gap-2">{button("restart-worker", why)}{button("restart-ollama", why)}{button("update", noUpdate ?? why)}</div>
      <Reason>{why}</Reason>
      {noUpdate && <p className="mt-3 text-xs text-ink-3">{noUpdate}</p>}
      {run.data && <Notice tone="good" className="mt-4">{done[run.variables.action as keyof typeof done]}</Notice>}
      <Failure error={run.error} />
      {confirm && <ConfirmModal title={effect[confirm].title} body={effect[confirm].body} label={LABEL[confirm]} danger onClose={() => setConfirm(null)} onConfirm={() => { run.mutate({ action: confirm }); setConfirm(null); }} />}
    </Card>
  );
}

function Models({ w, m }: { w: Worker; m: Management }) {
  const run = useManage(w.id);
  const [pull, setPull] = useState("");
  const [remove, setRemove] = useState("");
  const [confirm, setConfirm] = useState(false);
  const installed = w.capabilities ? modelNames(w.capabilities) : [];
  // A choice that is no longer offered falls back to the first one.
  const toPull = m.pullable.some((x) => x.id === pull) ? pull : m.pullable[0]?.id ?? "";
  const toRemove = installed.includes(remove) ? remove : installed[0] ?? "";
  const why = m.occupied ?? m.notIdle;
  if (!w.capabilities?.inference) return <Card className="p-4 sm:p-5"><SectionTitle>Models</SectionTitle><p className="text-compact text-ink-3">This worker reports no Ollama, so there are no models to manage.</p></Card>;
  return (
    <Card className="p-4 sm:p-5">
      <SectionTitle>Models</SectionTitle>
      <div className="grid gap-4">
        {m.pullable.length === 0 ? <p className="text-compact text-ink-3">Every catalogue model that fits this worker is installed.</p> : (
          <div className="flex flex-wrap items-end gap-3">
            <Field label="Model to download" htmlFor="manage-pull" className="flex-1 min-w-48">
              <Select id="manage-pull" value={toPull} onChange={(e) => setPull(e.target.value)}>{m.pullable.map((x) => <option key={x.id} value={x.id}>{x.label} · ~{x.sizeGb} GB</option>)}</Select>
            </Field>
            <Button disabled={!!m.occupied} disabledReason={m.occupied ?? undefined} loading={run.isPending && run.variables.action === "model-pull"} onClick={() => run.mutate({ action: "model-pull", arg: toPull })}>{LABEL["model-pull"]}</Button>
          </div>
        )}
        {installed.length === 0 ? <p className="text-compact text-ink-3">No models are installed.</p> : (
          <div className="flex flex-wrap items-end gap-3">
            <Field label="Installed model" htmlFor="manage-remove" className="flex-1 min-w-48">
              <Select id="manage-remove" value={toRemove} onChange={(e) => setRemove(e.target.value)}>{installed.map((x) => <option key={x} value={x}>{x}</option>)}</Select>
            </Field>
            <Button disabled={!!why} disabledReason={why ?? undefined} loading={run.isPending && run.variables.action === "model-remove"} onClick={() => setConfirm(true)}>{LABEL["model-remove"]}</Button>
          </div>
        )}
      </div>
      <Reason>{m.occupied ?? (m.notIdle && installed.length ? `Removing a model has to wait. ${m.notIdle}` : null)}</Reason>
      <p className="mt-3 text-xs text-ink-3">Only catalogue models that fit this worker's memory and disk can be downloaded. A downloaded model still has to pass the coding check before agents can use it for coding.</p>
      {run.data && <Notice tone="good" className="mt-4">{run.variables.action === "model-pull" ? `${run.variables.arg} is downloading. The result appears under Recent requests.` : `${run.variables.arg} was removed.`}</Notice>}
      <Failure error={run.error} />
      {confirm && <ConfirmModal title={`Remove ${toRemove} from ${w.name}?`} body="The model's files are deleted from that computer. Agents that need it can't run there until it is downloaded and checked again." label={LABEL["model-remove"]} danger onClose={() => setConfirm(false)} onConfirm={() => { run.mutate({ action: "model-remove", arg: toRemove }); setConfirm(false); }} />}
    </Card>
  );
}

function Logs({ w }: { w: Worker }) {
  const run = useManage(w.id);
  const [unit, setUnit] = useState("worker");
  return (
    <Card className="p-4 sm:p-5">
      <SectionTitle>Logs</SectionTitle>
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Service" htmlFor="manage-log" className="flex-1 min-w-48">
          <Select id="manage-log" value={unit} onChange={(e) => setUnit(e.target.value)}><option value="worker">ePaperclip Worker</option><option value="ollama">Ollama</option></Select>
        </Field>
        <Button loading={run.isPending} onClick={() => run.mutate({ action: "logs", arg: unit })}>{LABEL.logs}</Button>
      </div>
      <p className="mt-3 text-xs text-ink-3">Up to the last 200 lines. Keys and tokens this device recognizes are removed, but read a log before you share it. Logs aren't stored here.</p>
      {run.data && (run.data.text
        ? <pre tabIndex={0} aria-label={`Log of ${run.variables.arg === "ollama" ? "Ollama" : "the worker"}`} className="mt-3 max-h-96 overflow-auto rounded-lg border border-line bg-code p-3 text-xs font-mono whitespace-pre-wrap break-words">{run.data.text}</pre>
        : <p className="mt-3 text-compact text-ink-3" role="status">That log is empty.</p>)}
      <Failure error={run.error} />
    </Card>
  );
}
