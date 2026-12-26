import type { Capabilities } from "./protocol.ts";
import { verifyRaw } from "./identity.ts";
import { MODEL_CATALOG, recommendModels } from "./models.ts";
import { codingProfile, workerLimits } from "./resources.ts";

/**
 * Management requests: the few things the host may ask of a worker's machine. The host signs the exact text below, and
 * both the daemon and the root helper (deploy/worker/epw-admin, which has no JSON parser) check those bytes themselves.
 */

export const MANAGE_ACTIONS = ["restart-worker", "restart-ollama", "model-pull", "model-remove", "logs", "update"] as const;
export type ManageAction = (typeof MANAGE_ACTIONS)[number];
/** These interrupt whatever runs on the worker, so they need a drained, idle one. */
export const DISRUPTIVE_ACTIONS: readonly ManageAction[] = ["restart-worker", "restart-ollama", "model-remove", "update"];

export const MANAGE_MAX_AGE_MS = 120_000;
/** How far ahead the host's clock may be. */
export const MANAGE_MAX_AHEAD_MS = 30_000;

export const RELEASE_TAG = /^v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(-[0-9A-Za-z.]{1,40})?$/;
const MODEL_NAME = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$/;
/** What each action takes; an action without an argument signs `-`. */
const ARGUMENT: Record<ManageAction, RegExp> = {
  "restart-worker": /^-$/, "restart-ollama": /^-$/, "model-pull": MODEL_NAME, "model-remove": MODEL_NAME, logs: /^(worker|ollama)$/, update: RELEASE_TAG,
};

export interface ManageRequest { workerId: string; at: number; action: ManageAction; arg: string }
/** What travels in the encrypted channel. */
export interface SignedManageRequest { text: string; sig: string }

export const isManageAction = (v: unknown): v is ManageAction => MANAGE_ACTIONS.some((a) => a === v);
export const validManageArg = (action: ManageAction, arg: string): boolean => ARGUMENT[action].test(arg);
export const manageText = (r: { workerId: string; at: number; action: string; arg: string }): string => `epw1-manage\n${r.workerId}\n${r.at}\n${r.action}\n${r.arg}\n`;

/** The request, or the plain reason it is refused. `last` is the newest time already accepted. */
export function checkManageRequest(v: SignedManageRequest, o: { hostKey: string | null; workerId: string | null; now: number; last: number }): ManageRequest | string {
  const m = typeof v?.text === "string" && v.text.length <= 1024 ? /^epw1-manage\n([^\n]+)\n([1-9][0-9]{12})\n([^\n]+)\n([^\n]+)\n$/.exec(v.text) : null;
  if (!m || typeof v.sig !== "string") return "The request is malformed.";
  if (!o.hostKey || !verifyRaw(o.hostKey, Buffer.from(v.text), v.sig)) return "The request isn't signed by the host this worker trusts.";
  const [, workerId, time, action, arg] = m as unknown as [string, string, string, string, string];
  const at = Number(time);
  if (workerId !== o.workerId) return "The request is for another worker.";
  if (o.now - at > MANAGE_MAX_AGE_MS) return "The request is older than 2 minutes. Check that both clocks are right.";
  if (at - o.now > MANAGE_MAX_AHEAD_MS) return "The request's time is in the future. Check that both clocks are right.";
  if (!isManageAction(action)) return "Unknown action.";
  if (!validManageArg(action, arg)) return "Bad argument for this action.";
  if (at <= o.last) return "The request was already used, or a newer one was.";
  return { workerId, at, action, arg };
}

const tagged = (name: string) => (name.slice(name.lastIndexOf("/") + 1).includes(":") ? name : `${name}:latest`);
/** Ollama lists a model pulled without a tag as `name:latest`. */
export const installedModel = (caps: Capabilities, name: string) => caps.inference?.models.find((m) => tagged(m.name) === tagged(name));

/** Why the host won't have a worker download this model, or null when it may. */
export function pullRefusal(caps: Capabilities, name: string): string | null {
  const known = recommendModels(caps, { limit: MODEL_CATALOG.length }).find((r) => r.spec.id === name);
  if (!known) return `${name} isn't in the model catalogue.`;
  if (!caps.inference) return "This worker reports no Ollama.";
  if (installedModel(caps, name)) return `${name} is already installed.`;
  if (known.fit === "too_big") return `${name} doesn't fit this worker: ${known.reason}.`;
  const profile = codingProfile(name);
  // The same limit the inference gate applies before it lets a coding model load.
  if (profile && caps.memMb - workerLimits(caps).reserveMemoryMb < profile.memoryMb) return `${name} needs more memory than this worker may use for a model.`;
  return null;
}
