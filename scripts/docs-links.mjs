// Relative-link and anchor checker for tracked Markdown.
//
// Run with: node scripts/docs-links.mjs [--report]
// Used by scripts/governance-checks.test.mjs.
//
// Checks only links that point inside the repository: a broken relative link is a repository defect, while
// an external URL needs the network and would make the check flaky. Anchors are resolved with GitHub's
// heading-slug rules so that a link to a renamed heading fails here rather than in a reader's browser.
import { readFileSync, existsSync, statSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { dirname, join, normalize, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

// fileURLToPath, not URL.pathname: on Windows the latter yields "/C:/...", which resolve() cannot use.
const repoRoot = fileURLToPath(new URL("..", import.meta.url));

/** Tracked files, so untracked scratch files and ignored build output are never checked. */
export function trackedFiles(root = repoRoot) {
  return execFileSync("git", ["ls-files", "-z"], { cwd: root, maxBuffer: 64 * 1024 * 1024 })
    .toString("utf8")
    .split("\0")
    .filter(Boolean);
}

/** Strip fenced and inline code so links inside examples are not treated as real links. */
export function stripCode(md) {
  return md
    .replace(/^```[\s\S]*?^```/gm, (m) => m.replace(/[^\n]/g, " "))
    .replace(/^~~~[\s\S]*?^~~~/gm, (m) => m.replace(/[^\n]/g, " "))
    .replace(/`[^`\n]*`/g, (m) => " ".repeat(m.length));
}

/** GitHub's heading slug: lowercase, drop punctuation, spaces to hyphens, de-duplicate with -1, -2, ... */
export function slug(heading) {
  const base = heading
    .trim()
    .replace(/`/g, "")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[*_~]/g, "")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s-]/gu, "")
    .trim()
    .replace(/\s+/g, "-");
  return base;
}

export function headingAnchors(md) {
  const seen = new Map();
  const out = new Set();
  for (const line of stripCode(md).split("\n")) {
    const m = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/.exec(line);
    if (!m) continue;
    const s = slug(m[2]);
    if (!s) continue;
    const n = seen.get(s) ?? 0;
    seen.set(s, n + 1);
    out.add(n === 0 ? s : `${s}-${n}`);
  }
  return out;
}

/** Markdown inline links and reference definitions, excluding code. */
export function linksIn(md) {
  const body = stripCode(md);
  const out = [];
  for (const m of body.matchAll(/!?\[(?:[^\]]*)\]\(\s*([^)\s]+)(?:\s+"[^"]*")?\s*\)/g)) out.push(m[1]);
  for (const m of body.matchAll(/^\s*\[[^\]]+\]:\s*(\S+)/gm)) out.push(m[1]);
  return out;
}

const EXTERNAL = /^(https?:|mailto:|tel:|data:|#?\/\/)/i;

export function checkFile(file, root = repoRoot) {
  const abs = join(root, file);
  const md = readFileSync(abs, "utf8");
  const problems = [];
  for (const raw of linksIn(md)) {
    if (EXTERNAL.test(raw)) continue;
    const [pathPart, anchor] = raw.split("#");
    if (!pathPart) {
      // Same-file anchor.
      if (anchor && !headingAnchors(md).has(anchor.toLowerCase()))
        problems.push({ file, link: raw, reason: `no heading matches anchor #${anchor}` });
      continue;
    }
    if (pathPart.startsWith("/"))
      { problems.push({ file, link: raw, reason: "root-absolute link does not resolve on a clone" }); continue; }
    const target = normalize(join(dirname(abs), pathPart));
    if (!target.startsWith(root))
      { problems.push({ file, link: raw, reason: "link escapes the repository" }); continue; }
    if (!existsSync(target))
      { problems.push({ file, link: raw, reason: `missing target ${relative(root, target)}` }); continue; }
    if (anchor && statSync(target).isFile() && /\.md$/i.test(target)) {
      const anchors = headingAnchors(readFileSync(target, "utf8"));
      if (!anchors.has(anchor.toLowerCase()))
        problems.push({ file, link: raw, reason: `${relative(root, target)} has no heading for #${anchor}` });
    }
  }
  return problems;
}

export function checkAll(root = repoRoot) {
  const files = trackedFiles(root).filter((f) => /\.md$/i.test(f));
  const problems = [];
  let links = 0;
  for (const f of files) {
    links += linksIn(readFileSync(join(root, f), "utf8")).length;
    problems.push(...checkFile(f, root));
  }
  return { files: files.length, links, problems };
}

if (process.argv[1] && resolve(process.argv[1]) === resolve(fileURLToPath(import.meta.url))) {
  const { files, links, problems } = checkAll();
  for (const p of problems) console.error(`${p.file}: ${p.link} -> ${p.reason}`);
  console.log(`${files} markdown files, ${links} links, ${problems.length} problem(s)`);
  if (!process.argv.includes("--report") && problems.length) process.exit(1);
}
