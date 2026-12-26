/**
 * Removes keys and tokens from a worker's log before it leaves the host. A log can hold anything a program printed, so this
 * errs towards removing too much. It takes whole known shapes, so it can't promise to catch a secret that looks like prose.
 */

const GONE = "[redacted]";
/** The root helper sends no more than this. The text comes from the worker, so the limit is applied before any pattern runs. */
const MAX_TEXT = 256 * 1024;
const BEGIN = "-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----";
const END = "-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----";
/** A name such as api_key, "clientSecret" or DB_PASSWORD, then : or =, then its value: quoted, quoted but cut off, or bare. */
const ASSIGNED = /([A-Za-z0-9_.-]{0,64}(?:key|token|secret|password|passwd)[A-Za-z0-9_]{0,32}\\?["']?\s{0,4}[:=]\s{0,4})(\\?"(?:[^"\\\n]|\\[^"\n])*\\?"|'[^'\n]*'|\\?["'][^\n]*|\S+)/gi;
/** The same as a command line option: --token VALUE. */
const OPTION = /(--[a-z-]{0,40}(?:key|token|secret|password)\s+)\S+/gi;

/**
 * Two parts and two dots, with the first "eyJ" of a run of token characters as the start. The lookahead settles once per run
 * whether the dots are there; without it, a run full of "eyJ" would be read to its end again from each of them.
 */
const JWT = /(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{5,}\.)([A-Za-z0-9_-]*?)eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*/g;

export function redactLog(text: string): string {
  // A cut line could hide the start of a key, so it goes, as in the helper.
  const kept = text.length > MAX_TEXT ? text.slice(-MAX_TEXT).replace(/^[^\n]*\n?/, "") : text;
  return kept
    .replace(new RegExp(`${BEGIN}[\\s\\S]*?(?:${END}|$)`, "g"), GONE)
    // Whole blocks are gone, so an END that is left lost its start: everything before it may be the key.
    .replace(new RegExp(`^[\\s\\S]*${END}`), GONE)
    .replace(/\b((?:proxy-)?authorization\\?["']?\s*[:=]\s*)[^\r\n]+/gi, `$1${GONE}`)
    .replace(/\bbearer\s+[^\s"',;]+/gi, `Bearer ${GONE}`)
    .replace(/\b([a-z][a-z0-9+.-]{0,20}:\/\/)[^\s/?#"'<>]*@/gi, `$1${GONE}@`)
    .replace(ASSIGNED, `$1${GONE}`)
    .replace(OPTION, `$1${GONE}`)
    .replace(/(?<![A-Za-z0-9])(?:fct_|ep[cor]_|epw1\.|sk-|gh[pousr]_|github_pat_)[A-Za-z0-9._-]{6,}/g, GONE)
    .replace(JWT, `$1${GONE}`);
}
