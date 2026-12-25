import { existsSync } from "node:fs";
import { dirname, join } from "node:path";

/** Holds only what install-aider.sh links there. */
const pinnedTools = () => (process.env.HOME ? join(process.env.HOME, ".local", "share", "epaperclip", "bin") : "");

/**
 * Resolve tools as the service account, not as the person who installed the daemon. The pinned tools come first,
 * so the pinned Aider wins over a global one and the worker's own Node over any other.
 */
export function workerPath() {
  const home = process.env.HOME ?? "";
  return [pinnedTools(), dirname(process.execPath), home ? join(home, ".local", "bin") : "", ...(process.env.PATH ?? "").split(":")]
    .filter((d, i, a) => d && existsSync(d) && a.indexOf(d) === i).join(":");
}

export function inferenceEnvironment(port: number | null): Record<string, string> {
  if (port === null) return { PATH: workerPath() };
  const url = `http://127.0.0.1:${port}`;
  return { PATH: workerPath(), OLLAMA_HOST: url, OLLAMA_API_BASE: url, EPAPERCLIP_INFERENCE_URL: url, EPAPERCLIP_OPENAI_BASE_URL: `${url}/v1` };
}

export function commandEnvironment(base: Record<string, string>, task: Record<string, string>) {
  const env = { ...process.env, ...base, ...task };
  // These describe the worker's local inference lane. Cloud provider variables remain per-task.
  for (const k of ["OLLAMA_HOST", "OLLAMA_API_BASE", "EPAPERCLIP_INFERENCE_URL", "EPAPERCLIP_OPENAI_BASE_URL"]) {
    if (base[k]) env[k] = base[k];
  }
  // A task's own PATH decides every tool except the pinned ones: the coding check vouches for that Aider only.
  if (task.PATH !== undefined) env.PATH = [pinnedTools(), task.PATH].filter((d) => d && (d === task.PATH || existsSync(d))).join(":");
  return env;
}
