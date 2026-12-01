# 0012. A human's mode choice is the hard gate on Pin execution

- **Date:** 2026-12-01
- **Status:** accepted
- **Approving maintainer:** Miah — product decision on `M9`, recorded for draft PR #80
- **Supersedes / Superseded by:** _none_

## Context

[Reconciliation row `N7` / maintainer decision `M9`](../RECONCILIATION-2026-11-30.md#g-maintainer-decisions-required)
recorded a contradiction between two documents, verified on 2026-11-30:

- [docs/SECURITY.md](../SECURITY.md) lists, in its "What is enforced, and where" table, that "Pin never
  changes anything itself: action tools only propose".
- [docs/PIN.md](../PIN.md) documents five Agent-mode permission modes, three of which — **Accept edits**,
  **Auto** and **Bypass permissions** — execute actions at once, Bypass "deletes included".

Both were accurate descriptions of something; neither was the authority on what Pin may execute. Six cold-read
comprehension exercises all flagged it, and one could not derive the correct expectation for a Pin write
operation from the documents at all. `A09`'s procedure said the same to any tester.

The missing piece was never which modes exist — it was **what makes execution legitimate in the first
place**. This record supplies that.

## Alternatives considered

- **Declare the security policy's row correct and Pin's executing modes a defect.** Would make three shipped
  modes retroactively non-compliant and is not what the product intends.
- **Declare `PIN.md` correct and strike the security row.** Removes a stated control with nothing in its
  place, and leaves no answer to "when may Pin act at all?".
- **Treat each permission mode as its own authority boundary.** Five boundaries to reason about, with no
  single human decision above them, and no obvious place to enforce.
- **Make one explicit human mode choice the gate** (chosen, and the maintainer's decision).

## Decision

**A human's explicit choice between Assistant Mode and Agent Mode is the hard gate on whether Pin may
execute infrastructure changes.** Nothing else opens it.

1. **The gate is an explicit choice by an authorized human.** Not a default, not an inference from context,
   not a consequence of some other setting.
2. **Assistant Mode may advise or propose. It may not execute infrastructure changes.** A proposal is
   output; an operator acts on it.
3. **Agent Mode may execute only within the authority already granted**, and that limit is **enforced
   independently of the UI** — at the host service, broker or provider. Agent Mode is a gate on execution,
   not a source of authority: it cannot exceed what the acting identity could already do.
4. **No self-selection, and no self-escalation.** Pin, model output, an automation, a connected app or
   another agent may not opt itself into Agent Mode, change the mode, acquire privileges, or **silently fall
   back to a more privileged mode**. A missing, invalid or unreadable mode selection denies execution; it
   does not resolve to the more capable mode.
5. **The mode choice is not a blanket grant.** It is not root, it is not system-wide authority, and it does
   **not** remove existing action-specific protections — typed confirmations, bound approvals, protected
   guests, resource-group scope and Proxmox permissions all continue to apply inside Agent Mode.
6. **Revocation applies to the mode.** Withdrawing the Agent Mode selection, or the underlying authority,
   denies subsequent and queued execution; the residual window for work already running is measured and
   disclosed, not assumed to be zero.
7. **The choice and its use are auditable.** The mode in force, who selected it and when, and the mode under
   which each action ran, are recorded.

### Agent Mode approvals (M16 follow-up)

- **Ask is the default within Agent Mode.** For an otherwise permitted action requiring a routine prompt, show the exact action and target before execution. **Allow once** authorizes only that request; **Always allow** is a revocable rule limited to the same operator, organization, action and resource scope; **Never** is a scoped deny, not a dismissal. Missing or ambiguous approval does not authorize a write.
- **Bypass permissions** is an explicit, audited opt-in by the authorized human. It skips only routine prompts for otherwise permitted actions. It does not override a Never rule, mandatory action-specific approvals (including existing typed confirmations and bound approvals), resource scope, protected guests, or host/broker/provider authorization. Pin cannot enable it or grant itself an exception. Revalidate current policy before queued execution.
- The exact inventory of high-impact actions and the matching code/tests remain follow-up work. Existing hard protections stay in force; an action lacking a clear classification must not become bypass-eligible by default.

### Deliberately not decided here

- **Model and provider fallback** (`M11`) is untouched.
- **Upstream migration scope** (`M4`) is untouched.
- **No runtime change is authorized by this record.** It states the policy the implementation is reviewed
  against. Whether the code enforces it is `A09` and `A07`, both of which remain unverified.

## Consequences

There is now one question to answer before asking what a mode permits: *did an authorized human choose this
mode?* That gives `A09` a testable pass condition it did not have, and gives a contributor a rule where
previously two documents disagreed.

[SECURITY.md](../SECURITY.md) distinguishes intended policy from historical behavior. Existing tests are not evidence that the new approval choices or bypass limits are implemented.

Cost: a legitimate operator who wants Pin to act must make the choice explicitly, and cannot be moved into
Agent Mode by convenience or by a default. That is the point.

## Security implications

This is the substance of the record. Points 1 and 4 together close an authority-laundering path: without
them, the question "may Pin execute?" could be answered by Pin's own context, by model output, or by an
automation's configuration — none of which is a human decision. Point 4's fail-closed rule matters most:
an unreadable or missing mode must deny, because resolving ambiguity toward the more privileged mode is how
a gate becomes a formality.

Point 3 keeps the gate from becoming a grant. Enforcing it independently of the UI is what makes it a
boundary rather than a screen, and it is consistent with the manifesto's requirement that authority be
enforced at a trusted boundary.

Point 5 is a narrowing, not a widening: it explicitly declines to let the mode choice absorb per-action
protections.

Unchanged and still recorded: [docs/SAFETY.md](../SAFETY.md) states the kill switch does not block Pin. This
record does not address that, and it remains a gap worth a maintainer's attention.

## Acceptance IDs

`A09` (Pin) and `A07` (policy enforcement and revocation) — both extended with mode-gate coverage: no
selection, unauthorized selection, allowed transitions, scope, revocation and audit evidence. Relates to
`C15`, `S15`. `A12` remains the row carrying the fail-closed invariant generally.

## Migration and recovery

Documentation and policy only. No code, setting or identifier changed. `MANIFESTO.md` gains the gate in its
Pin section — a strengthening, approved by the maintainer named above, consistent with the manifesto's own
amendment rule. Backing out means reverting this record and the aligned sections, and returning `M9` to
open.
