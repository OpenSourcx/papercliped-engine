// Run with: node --test scripts/governance-checks.test.mjs   (or: pnpm test:scripts)
//
// Lint-grade checks on this repository's own governance documents and workflow permissions.
// They catch drift and broken references. They do NOT verify that any security control works, and
// passing them is not evidence for any acceptance row -- see docs/GOVERNANCE.md#enforcement.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, existsSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { checkAll, trackedFiles, stripCode } from "./docs-links.mjs";

// fileURLToPath, not URL.pathname: on Windows the latter yields "/C:/...".
const root = fileURLToPath(new URL("..", import.meta.url));
const read = (p) => readFileSync(resolve(root, p), "utf8");

const ADR_STATUSES = ["proposed", "accepted", "superseded", "rejected"];
const ACCEPTANCE_STATUSES = ["PASS", "FAIL", "BLOCKED", "NOT RUN"];

test("every relative documentation link and anchor resolves", () => {
  const { problems } = checkAll(root);
  assert.deepEqual(
    problems.map((p) => `${p.file}: ${p.link} -> ${p.reason}`),
    [],
  );
});

test("the authority documents exist at their canonical paths", () => {
  for (const p of [
    "MANIFESTO.md",
    "AGENTS.md",
    "CLAUDE.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "README.md",
    "docs/GOVERNANCE.md",
    "docs/ARCHITECTURE.md",
    "docs/SECURITY.md",
    "docs/ROADMAP.md",
    "docs/README.md",
    "docs/decisions/README.md",
    "docs/decisions/TEMPLATE.md",
    "docs/validation/RELEASE-ACCEPTANCE.md",
    "docs/validation/README.md",
  ])
    assert.ok(existsSync(resolve(root, p)), `missing ${p}`);
});

test("CLAUDE.md imports AGENTS.md and claims no authority of its own", () => {
  const claude = read("CLAUDE.md");
  // The documented Claude Code import route. Must not be inside a code fence, or it is inert.
  assert.match(stripCode(claude), /^@AGENTS\.md$/m, "CLAUDE.md must import @AGENTS.md outside a code fence");
  assert.match(claude, /AGENTS\.md[^\n]*wins|canonical/i, "CLAUDE.md must defer to AGENTS.md");
  // A thin pointer. If this grows, the two files can contradict each other.
  assert.ok(claude.split("\n").length < 40, "CLAUDE.md should stay a thin import, not a second rulebook");
  for (const forbidden of [/^\s*-\s*MUST/mi, /^##+\s*MUST/mi])
    assert.doesNotMatch(claude, forbidden, "normative rules belong in AGENTS.md, not CLAUDE.md");
});

test("the root security file points at the canonical policy and stays non-normative", () => {
  const rootSec = read("SECURITY.md");
  assert.match(rootSec, /docs\/SECURITY\.md/, "root SECURITY.md must point at docs/SECURITY.md");
  assert.ok(rootSec.split("\n").length < 40, "root SECURITY.md must stay a signpost");
  assert.match(read("docs/SECURITY.md"), /##\s*Reporting a vulnerability/, "canonical policy must keep its reporting section");
});

test("AGENTS.md keeps the sections the governance standard depends on", () => {
  const a = read("AGENTS.md");
  for (const h of [
    "## Before you edit",
    "## Authority and conflict handling",
    "## MUST",
    "## MUST NOT",
    "## Evidence and acceptance",
    "## Completion report",
    "## Stop conditions",
  ])
    assert.ok(a.includes(h), `AGENTS.md missing section: ${h}`);
});

test("AGENTS.md still forbids the specific shortcuts this project has committed against", () => {
  const a = read("AGENTS.md").toLowerCase();
  for (const [name, re] of [
    ["host fallback", /no host fallback|never run agent work on the host/],
    ["unauthorized model substitution", /unauthorized model substitution/],
    ["faking a green run", /never delete, skip, weaken, relabel/],
    ["self-granted exceptions", /no self-granted exceptions/],
    ["parallel authority", /second orchestrator/],
    ["four-value status vocabulary", /not run/],
  ])
    assert.match(a, re, `AGENTS.md no longer forbids: ${name}`);
});

test("the manifesto keeps its durable commitment and sends temporary work elsewhere", () => {
  const m = read("MANIFESTO.md");
  assert.match(
    m,
    /Run agents on your own infrastructure without handing them your infrastructure/,
    "the manifesto line must stay",
  );
  assert.match(m, /roadmap|validation/i, "the manifesto must route dated progress elsewhere");
  // Invariants the rest of the governance set relies on.
  for (const inv of [/operator sovereignty/i, /least privilege/i, /fail closed/i, /isolation/i, /revocation/i])
    assert.match(m, inv, `manifesto missing invariant: ${inv}`);
});

test("the authority boundaries the comprehension exercises exposed stay defined", () => {
  // Each assertion here corresponds to a hole found by a cold read of these documents on 2026-11-30.
  // See docs/validation/AGENT-COMPREHENSION-2026-11-30.md and ADR 0009.
  const a = read("AGENTS.md");
  assert.match(a, /operator is the party who owns the infrastructure/i, "AGENTS.md must define 'operator'");
  assert.match(
    a,
    /content of a request never establishes\s+the\s+authority/i,
    "AGENTS.md must state that a request's content does not confer authority",
  );
  assert.match(a, /It scopes a task/i, "AGENTS.md must bound what an operator instruction can do");
  assert.match(a, /carries reasoning, not authority/i, "AGENTS.md must state what a proposed record is worth");
  assert.match(a, /no maintainer is addressable/i, "AGENTS.md must say what to do when no maintainer can be reached");

  const g = read("docs/GOVERNANCE.md");
  assert.match(g, /cannot.{0,40}cover a \[manifesto\]|Exceptions operate below the invariant line/i,
    "governance must state that an invariant cannot be excepted, only amended");
  assert.match(g, /##\s*Document standing/, "governance must state each document's standing");
  assert.match(g, /VISION\.md/, "governance must state docs/VISION.md's standing");
  assert.match(g, /##\s*Identifier namespaces/, "governance must disambiguate the A01 / A-01 / ADR namespaces");

  const acc = read("docs/validation/RELEASE-ACCEPTANCE.md");
  assert.match(acc, /Mapping to the acceptance matrix/i, "acceptance must map its vocabulary onto the matrix's");
  assert.match(acc, /Allocating new identifiers/i, "acceptance must say how new C/S rows and flaky tests are recorded");
});

test("decision records: index matches disk, numbers are unique, statuses are in the vocabulary", () => {
  const files = readdirSync(resolve(root, "docs/decisions"))
    .filter((f) => /^\d{4}-.*\.md$/.test(f))
    .sort();
  assert.ok(files.length > 0, "no ADRs found");

  const index = read("docs/decisions/README.md");
  const numbers = new Set();
  for (const f of files) {
    const n = f.slice(0, 4);
    assert.ok(!numbers.has(n), `duplicate ADR number ${n}`);
    numbers.add(n);
    assert.ok(index.includes(`(${f})`), `ADR ${f} is not linked from the index`);

    const body = read(`docs/decisions/${f}`);
    const status = /^-\s*\*\*Status:\*\*\s*(.+)$/m.exec(body);
    assert.ok(status, `${f} has no Status line`);
    assert.ok(
      ADR_STATUSES.includes(status[1].trim()),
      `${f} status ${JSON.stringify(status[1].trim())} is not one of ${ADR_STATUSES.join(", ")}`,
    );
    for (const h of ["## Context", "## Decision", "## Consequences", "## Security implications", "## Acceptance IDs", "## Migration and recovery"])
      assert.ok(body.includes(h), `${f} missing section: ${h}`);
    // An agent may propose but not approve: an accepted record must name its approver.
    if (status[1].trim() === "accepted")
      assert.doesNotMatch(
        body,
        /\*\*Approving maintainer:\*\*\s*_none yet_/,
        `${f} is accepted but names no approving maintainer`,
      );
  }
  // Every ADR referenced by the index must exist.
  for (const m of index.matchAll(/\((\d{4}-[a-z0-9-]+\.md)\)/g))
    assert.ok(files.includes(m[1]), `index links a missing ADR: ${m[1]}`);
});

test("release acceptance: the mandatory set is complete, with a status and subsumed IDs per row", () => {
  const acc = read("docs/validation/RELEASE-ACCEPTANCE.md");
  // The ID cell links to the row's runnable procedure: "| [A01](ACCEPTANCE-PROCEDURES.md#...) | ..."
  const rows = [...acc.matchAll(/^\|\s*\[(A\d{2})\]\(([^)]+)\)\s*\|(.+)$/gm)];
  const ids = rows.map((r) => r[1]);
  const expected = Array.from({ length: 15 }, (_, i) => `A${String(i + 1).padStart(2, "0")}`);
  assert.deepEqual(ids, expected, "A01..A15 must each appear exactly once, in order");

  for (const [, id, href, rest] of rows) {
    assert.match(href, /^ACCEPTANCE-PROCEDURES\.md#a\d{2}-/, `${id} must link to its own procedure section`);
    const cells = rest.split("|").map((c) => c.trim());
    assert.ok(cells.length >= 4, `${id} row has too few columns`);
    const status = cells[2];
    assert.ok(
      ACCEPTANCE_STATUSES.some((s) => status.includes(s)),
      `${id} status ${JSON.stringify(status)} uses none of ${ACCEPTANCE_STATUSES.join("/")}`,
    );
    assert.ok(cells[3].length > 0, `${id} must record which C/S rows it subsumes (or an explicit marker)`);
  }
  assert.match(acc, /blocked mandatory row blocks the release/i, "the blocking rule must stay explicit");
  // Every PASS has to name the environment that produced it.
  for (const [, id, , rest] of rows) {
    const status = rest.split("|").map((c) => c.trim())[2];
    if (/PASS/.test(status))
      assert.match(status, /\((unit|simulated|fake-Proxmox|nested|real-host)[^)]*\)/, `${id}: a PASS must name its environment class`);
  }
});

test("every acceptance row has a runnable procedure with the sections a tester needs", () => {
  const proc = read("docs/validation/ACCEPTANCE-PROCEDURES.md");
  const ids = [...proc.matchAll(/^##\s+(A\d{2})\b/gm)].map((m) => m[1]);
  const expected = Array.from({ length: 15 }, (_, i) => `A${String(i + 1).padStart(2, "0")}`);
  assert.deepEqual(ids, expected, "ACCEPTANCE-PROCEDURES.md must carry A01..A15 once each, in order");

  // Split on the row headings and require the per-row sections in each block.
  const blocks = proc.split(/^##\s+(?=A\d{2}\b)/m).slice(1);
  assert.equal(blocks.length, 15);
  for (const block of blocks) {
    const id = block.slice(0, 3);
    for (const [label, re] of [
      ["prerequisites", /\*\*Prerequisites:\*\*/],
      ["environment class", /\*\*Environment:\*\*/],
      ["preconditions", /\*\*Preconditions:\*\*/],
      ["expected outcome", /\*\*Expected/],
      ["required evidence", /\*\*Evidence/],
      ["failure conditions", /\*\*Failure conditions:\*\*/],
      ["security boundary", /\*\*Security boundary:\*\*/],
      ["preserved historical results", /\*\*Historical results \(preserved\):\*\*/],
      ["explicit uncertainty", /\*\*Uncertainty/],
    ])
      assert.match(block, re, `${id} procedure is missing: ${label}`);
    // Steps: every row except the one blocked on a scope decision must give concrete steps.
    if (id !== "A13") assert.match(block, /\*\*Steps\*\*/, `${id} procedure is missing concrete steps`);
  }

  // Denial checks must be framed defensively, and must not become exploit instructions.
  assert.match(proc, /What a denial check is, and is not/, "procedures must define what a denial check is");
  assert.match(
    proc,
    /not mean attempting to break out of a container|never\s+exploit or escape reproduction|Do not write, run or publish escape or exploit procedures/i,
    "procedures must rule out exploit and escape reproduction",
  );
  assert.match(proc, /own disposable fixtures/i, "procedures must require the tester's own disposable fixtures");
  assert.match(proc, /How to score a run/, "procedures must state the scoring rules");
  assert.match(proc, /exact scope and build/i, "procedures must require scoring only evidence for the exact scope and build");
});

test("the two prerequisite suites do not depend on each other", () => {
  // An artificial A03 <-> A04 cycle would make each gate wait for the other. See ADR 0010.
  const proc = read("docs/validation/ACCEPTANCE-PROCEDURES.md");
  const block = (id) => {
    const m = proc.split(/^##\s+(?=A\d{2}\b)/m).find((b) => b.startsWith(id));
    assert.ok(m, `no procedure block for ${id}`);
    return m.slice(0, m.indexOf("**Steps**") === -1 ? 1200 : m.indexOf("**Steps**"));
  };
  assert.match(block("A03"), /\*\*Not A04\*\*|Not A04/, "A03 must state it does not depend on A04");
  assert.match(block("A04"), /\*\*Not A03\*\*|Not A03/, "A04 must state it does not depend on A03");
  assert.match(proc, /No circular prerequisite/, "procedures must carry the acyclicity note");

  const acc = read("docs/validation/RELEASE-ACCEPTANCE.md");
  // Find the rows first and assert they exist, so this check can never pass vacuously.
  const row = (id) => {
    const line = acc.split("\n").find((l) => new RegExp(`^\\|\\s*\\[${id}\\]`).test(l));
    assert.ok(line, `${id} row not found in RELEASE-ACCEPTANCE.md — the acyclicity check cannot run`);
    return line;
  };
  assert.doesNotMatch(row("A03"), /prerequisite[^|]*A04/, "A03's prerequisites must not name A04");
  assert.doesNotMatch(row("A04"), /prerequisite[^|]*A03/, "A04's prerequisites must not name A03");
});

test("the roadmap keeps the maintainer's intent for the two prerequisite gates", () => {
  const r = read("docs/ROADMAP.md");
  assert.match(r, /Model Orc/, "the roadmap must keep the Model Orc label");
  assert.match(r, /not a component name and not a second orchestrator/i, "Model Orc must be framed as a label, not a new component");
  assert.match(r, /Completion is not verification/i, "the roadmap must separate completion from verification");
  assert.match(r, /Component qualification is not full lab acceptance/i, "the roadmap must separate component qualification from full lab acceptance");
  assert.match(r, /ACP container setup and lifecycle/i, "ACP container setup and lifecycle must remain an explicit gate");
  assert.match(r, /\*\*G1 and G2 both verified\.\*\*|G1 and G2 both verified/, "both gates must sit ahead of integrated remote testing");
  assert.match(r, /do not depend on each other/i, "the roadmap must state the two gates are independent");
});

test("the repository map is discoverable and carries what a newcomer needs", () => {
  const m = read("docs/REPOSITORY-MAP.md");
  for (const [label, re] of [
    ["current tree", /##\s*Current tree/],
    ["component boundaries", /##\s*Component boundaries/],
    ["ownership distinction", /functional owners versus GitHub handles|Functional ownership/i],
    ["documentation migration map", /##\s*Documentation migration map/],
  ])
    assert.match(m, re, `repository map is missing: ${label}`);
  // Functional ownership must not be presented as approval authority.
  assert.match(m, /Handle unverified|handle is asserted/i, "the map must mark approval handles as unverified");
  // It must be reachable from the documentation index.
  assert.match(read("docs/README.md"), /REPOSITORY-MAP\.md/, "docs/README.md must link the repository map");
});

test("contributor warnings point at the contested documents rather than resolving them", () => {
  // M9 was decided on 2026-12-01 by ADR 0012; what remains open from it is M16.
  for (const [file, decision] of [
    ["docs/PIN.md", "M16"],
    ["docs/ROUTER.md", "M11"],
    ["docs/SECURITY.md", "M16"],
  ]) {
    const body = read(file);
    assert.match(body, new RegExp(decision), `${file} must point at the open maintainer decision ${decision}`);
    assert.match(body, /maintainer decision|Maintainer decision|product decision/i, `${file} must say the question is a maintainer decision`);
  }
  // The security policy must warn against publishing exploit detail, and record the reporting gap.
  const sec = read("docs/SECURITY.md");
  assert.match(sec, /Never include exploit detail/i, "the policy must warn against publishing exploit detail");
  assert.match(sec, /no working private channel/i, "the policy must record that private reporting is disabled");
});

test("the accepted mode gate stays stated, and stays a gate rather than a grant", () => {
  // ADR 0012, accepted 2026-12-01: a human's explicit mode choice is the hard gate on Pin execution.
  const adr = "docs/decisions/0012-mode-choice-is-the-hard-gate.md";
  assert.ok(existsSync(resolve(root, adr)), `missing ${adr}`);
  const d = read(adr);
  assert.match(d, /^-\s*\*\*Status:\*\*\s*accepted\s*$/m, "ADR 0012 must be accepted");
  assert.doesNotMatch(d, /\*\*Approving maintainer:\*\*\s*_none yet_/, "an accepted record must name its approver");

  // The gate must be stated in the manifesto and in the agent instructions.
  for (const [file, label] of [["MANIFESTO.md", "manifesto"], ["AGENTS.md", "agent instructions"]]) {
    const body = read(file);
    assert.match(body, /Assistant Mode/, `${label} must name Assistant Mode`);
    assert.match(body, /Agent Mode/, `${label} must name Agent Mode`);
    assert.match(body, /hard gate/i, `${label} must call the mode choice the hard gate`);
    assert.match(body, /denies\s+execution|\*\*denies\*\*\s+execution/i, `${label} must state that a missing or unreadable selection denies`);
    assert.match(body, /gate,?\s+not a grant|gate on execution,\s+not a grant/i, `${label} must state the choice is a gate, not a grant`);
  }
  // No self-selection or silent escalation.
  const a = read("AGENTS.md");
  assert.match(a, /No self-selected mode, and no silent escalation/i, "AGENTS.md must forbid self-selection and silent escalation");

  // The per-action question must stay visibly open, and must not be presented as settled.
  const recon = read("docs/RECONCILIATION-2026-11-30.md");
  assert.match(recon, /\bM16\b/, "the register must carry the open per-action question as M16");
  for (const f of ["docs/PIN.md", "docs/SECURITY.md"])
    assert.match(read(f), /[Ss]till open/, `${f} must keep the per-action approval question visibly open`);

  // A09 and A07 must carry the mode-gate coverage.
  const proc = read("docs/validation/ACCEPTANCE-PROCEDURES.md");
  const blocks = proc.split(/^##\s+(?=A\d{2}\b)/m);
  const a09 = blocks.find((b) => b.startsWith("A09"));
  assert.ok(a09, "no A09 procedure");
  for (const [label, re] of [
    ["no selection", /\*\*No selection\.\*\*/],
    ["unauthorized selection", /\*\*Unauthorized selection\.\*\*/],
    ["no self-selection", /\*\*No self-selection or self-escalation\.\*\*/],
    ["allowed transitions, scope and revocation", /\*\*Allowed transitions, scope and revocation\.\*\*/],
    ["enforcement outside the console", /Enforcement is not in the console/],
    ["audit of the mode in force", /the mode in force/],
  ])
    assert.match(a09, re, `A09 procedure is missing mode-gate coverage: ${label}`);
  const a07 = blocks.find((b) => b.startsWith("A07"));
  assert.ok(a07, "no A07 procedure");
  assert.match(a07, /Agent Mode selection/, "A07 must cover revocation of the Agent Mode selection");

  // The accepted decision must not be read as removing per-action protections.
  assert.match(d, /not a blanket grant/i, "ADR 0012 must state it is not a blanket grant");
  assert.match(d, /Deliberately not decided here/, "ADR 0012 must record what it does not decide");
});

test("workflows keep least privilege and pin third-party actions to a full commit SHA", () => {
  const dir = resolve(root, ".github/workflows");
  const wfs = readdirSync(dir).filter((f) => /\.ya?ml$/.test(f));
  assert.ok(wfs.length > 0, "no workflows found");

  for (const f of wfs) {
    const wf = readFileSync(resolve(dir, f), "utf8");

    // Never run untrusted pull-request code with a write-capable token.
    assert.doesNotMatch(wf, /^on:\s*$[\s\S]*?^\s{2}pull_request_target:/m, `${f} uses pull_request_target`);
    assert.doesNotMatch(wf, /pull_request_target/, `${f} mentions pull_request_target`);

    // A top-level permissions block, and it must be read-only.
    const top = /^permissions:\s*\n((?:[ \t]+\S.*\n)+)/m.exec(wf);
    assert.ok(top, `${f} has no top-level permissions block`);
    assert.doesNotMatch(top[1], /:\s*write\b/, `${f} grants write at the top level; escalate per job instead`);

    // Third-party actions pinned to a 40-character SHA.
    for (const m of wf.matchAll(/^\s*-?\s*uses:\s*([^\s#]+)/gm)) {
      const ref = m[1];
      if (ref.startsWith("./") || ref.startsWith("docker://")) continue;
      assert.match(ref, /@[0-9a-f]{40}$/, `${f}: action ${ref} is not pinned to a full commit SHA`);
    }

    // Checkout must not leave credentials in the git config of a build job.
    if (/actions\/checkout@/.test(wf)) assert.doesNotMatch(wf, /persist-credentials:\s*true/, `${f} persists checkout credentials`);
  }
});

// Documents that are *about* the retired term, and so must be allowed to name it.
const TERMINOLOGY_EXEMPT = [
  "docs/GOVERNANCE.md", // holds the mapping table
  "docs/decisions/0006-resource-group-is-the-canonical-term.md", // the decision itself
  "MANIFESTO.md", // carries the explicit "some planning material calls this..." note
  "docs/RECONCILIATION-2026-11-30.md", // records the conflict it was found in
  "scripts/governance-checks.test.mjs", // this file
];

test("the retired planning vocabulary is not reintroduced outside its mapping table", () => {
  const offenders = [];
  for (const f of trackedFiles(root).filter((f) => /\.(md|ts|tsx|mjs|js|json|sh|yml|yaml)$/i.test(f))) {
    if (TERMINOLOGY_EXEMPT.includes(f)) continue;
    if (/environment[ -]groups?/i.test(readFileSync(resolve(root, f), "utf8"))) offenders.push(f);
  }
  assert.deepEqual(offenders, [], 'use "resource group"; see docs/GOVERNANCE.md#terminology');
});

test("nested agent instructions, if any, are scoped and cannot grant an exception", () => {
  const nested = trackedFiles(root).filter(
    (f) => /(^|\/)(AGENTS|CLAUDE)\.md$/.test(f) && f !== "AGENTS.md" && f !== "CLAUDE.md",
  );
  for (const f of nested) {
    const body = readFileSync(resolve(root, f), "utf8");
    assert.match(body, /stricter|supplement|scope/i, `${f} must state that it only tightens or supplements AGENTS.md`);
    assert.doesNotMatch(body, /exception|override|instead of AGENTS\.md/i, `${f} must not grant an exception to AGENTS.md`);
  }
});
