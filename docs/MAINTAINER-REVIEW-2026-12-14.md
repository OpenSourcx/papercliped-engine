# Maintainer review: M11 and follow-up decisions

This is a review proposal, not a change to the runtime, trusted boundaries, or accepted security policy. The dated [reconciliation](RECONCILIATION-2026-11-30.md) is historical evidence; recheck its observations before acting.

## M11 — operator-curated fallback

Proposed decision: an explicit fallback chain saved by an authorized operator is authorization to try its listed model, provider, and account combinations **in that order and only within the chain’s existing scope**. A task pinned to an endpoint or disallowing fallback stays pinned. A suggested model, provider auto-discovery, an agent changing its own profile, or a mismatched or unreadable policy is not authorization.

The trusted Router boundary must check the exact effective policy before each attempt, never add a candidate itself, deny unlisted or out-of-scope targets, and fail closed when configuration is missing or the allowed chain is exhausted. No new account, identity, egress destination, or data class is authorized by the chain alone. Record the selected and actual targets and the fallback reason without recording credentials or prompt contents. No runtime fallback changes are made here.

Acceptance before implementation is called complete: primary success; explicitly authorized fallback; unlisted provider or account denied; pinned requests do not switch; missing, cross-scope, revoked and exhausted chains deny; and the audit record reflects the actual route. Reconcile [Router](ROUTER.md), [security](SECURITY.md), and A03 after the decision is accepted, then run the real-path checks.

## Remaining decision session

- **M1:** KpnWorld write/admin access verified; review CODEOWNERS in this PR. Do not grant access or enable branch rules with this file.
- **M2–M3:** Recheck current repository protections, private vulnerability intake and scanning; recommend changes separately without enabling settings.
- **M4–M8:** Agree upstream migration scope, naming, architecture status, existing ADR dispositions, and which still-open PRs are current.
- **M10, M12–M15:** Resolve ambiguous risk IDs, preserve default worker isolation, keep the stock recovery path independent, re-grade parity from evidence, and review portability of release scripts before changing signing paths.
- **M16:** Keep existing approval defaults and mandatory controls. Decide the high-impact action inventory and run real enforcement tests separately.
