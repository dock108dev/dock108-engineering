# Single source of truth (SSOT)

Identify where each in-scope decision is made, what authorizes it and which workflows depend on it. A single implementation can enforce the wrong rule consistently.

Apply the [shared scope and preservation rules](playbook.md#scope-and-mode) even when invoked directly. Audits are read-only. Implement only requested work. A focused review does not require a product-wide inventory.

For a product-wide review of process identity, data lineage, and timing from intake to the screen, start with the [full SSOT review playbook](ssot-review.md).

## Establish authority

Use current behavior as a compatibility baseline. For each consequential decision, keep three kinds of evidence separate in your notes and handoff.

| Question | Evidence to record |
| --- | --- |
| What happens today? | Trace one producer and exact input or version through the deciding condition to each affected consumer and user consequence. Include tests that encode it. One implementation can govern multiple workflows. |
| What should happen? | Cite the applicable product requirement, owner decision, supported contract or safety constraint. Check its effective version and scope for each action. The same source may legitimately support different decisions. Code and a passing test alone cannot establish that a disputed policy is required. |
| What do you recommend? | Explain the consequence for the user. Preserve a required safeguard within its scope. Identify a defect when behavior violates a requirement and target the responsible decision. Distinguish engineering advice from a product commitment. |

When authority is missing or conflicting, mark the policy **unresolved**. State the exact decision needed, affected workflows, consequence and source or owner that can settle it. Leave the disputed behavior intact while continuing independent work. For recurring symptoms [reconsider the responsibility](engineering-review.md#test-the-consequential-assumption). For a dependency between workflows, use the [focused performance check](backend-db-cleanup.md#improve-performance-with-evidence).

## Classify removal candidates

Inventory competing implementations, aliases, adapters, disabled switches, fallbacks and apparently unreachable branches in the requested scope. For each consequential candidate record its location, purpose, callers, evidence and disposition. Ask what data would become unreadable or which supported operation could no longer run if it disappeared.

Check relevant entry points, scripts, retained formats and backups, migrations, restore instructions, opt-in modes, seasonal schedules, supported deployments and regression fixtures. A disabled default, an empty caller search or missing recent telemetry alone cannot establish retirement.

- **Proven obsolete.** Cite positive evidence such as an explicit retirement covering affected versions or a completed migration that accounts for retained data and supported readers. Remove the path only when in scope and its remaining consumers are accounted for.
- **Supported but dormant.** Keep the entry point, switch, reader, instructions and distinct regression coverage. An old format can remain a required input after the writer stops producing it.
- **Unresolved usage.** Preserve the path and its current defaults. Name the concrete risk and smallest check that would resolve it, such as checking the last supported deployment manifest with its owner. Continue with independently justified removals.

## Implement and verify authorized changes

- Route duplicate callers through a shared implementation only where the requirement and scope agree. Preserve intentional differences between workflows. Replace silent fallback with explicit failure only when the supported contract requires rejection.
- Simplify callers and update affected configuration, examples and documentation after confirmed retirement. Retire tests only when their obligation is gone or equivalent protection remains. Keep supported recovery instructions discoverable.
- Test the affected public behavior against an independent expectation. For a proposed change to a reader, restore a retained synthetic sample and compare its decoded values with a known result. Separately round-trip a new record. Check the default and opt-in modes where they differ. In a disposable copy, disabling the old reader should make the restore check fail even if new writes still round-trip.

## Closeout

Apply the [shared verification rules](playbook.md#verification-and-stopping). Identify paths consolidated, removed, retained or deferred and why. An audit can leave an explicit policy question open. For implementation, confirm retained supported paths still work.
