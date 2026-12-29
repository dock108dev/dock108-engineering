# Product verification

Follow the [shared scope and preservation rules](playbook.md#scope-and-mode). Choose the smallest representative task that could expose a failure in the claimed outcome. Functional verification can include a frontend without starting a design review. For a component-only claim use [focused checks](testing.md) as appropriate.

## Follow the task through the next action

1. Confirm the candidate actually in use. Check the launcher, installed path or served revision, running process, environment, permissions and relevant data source as applicable. A source commit alone cannot identify a running instance. Use disposable state for writes and stay within authorized access.
2. Use the [intended outcome](engineering-review.md#start-with-a-concrete-case) and independent inputs. Start where a user starts, with the supported app, command or API. Follow the normal steps through the first useful outcome and the action that relies on it. After a successful import, for example, find a record through ordinary search, open it and compare its details with the input. Record any workaround.
3. Inspect what the user actually sees. Can they tell what happened, what remains uncertain and what they can do next without an engineer interpreting logs? Check persistence after reopening when relevant. For consequential actions stop before an unauthorized effect and identify the untested boundary.

## Check completeness

When missing work could change the conclusion, establish what was due **before** the suspect step. Check the source's own coverage, filters, interval and cutoff. Receipts can prove what arrived while omitting work that never arrived. Trace shared selectors, joins and key conversions in diagnostics. Use a hand-checked case or an independent source under the [applicable rule](ssot.md#establish-authority). Avoid maintaining a second production rule.

Compare required and actual effects both ways. Match identities, revisions, actions, order and quantities as the contract requires. For example, A, A, C hides a missing B behind an extra A. Check a valid exclusion. Allow intended grouping and retries. A later update can replace a displayed value while an earlier action remains due.

Locate the first missing handoff. Distinguish pending delivery, confirmed loss and incomplete evidence. Bound conclusions to the observed window. If the denominator is unknown, report observed counts without claiming a coverage rate. For consequential claims, [test the check](testing.md#3-choose-verification-and-repair-supported-weaknesses) in disposable state where feasible. Hold the expectation fixed and disrupt admission or delivery. Does the check fail for that reason and pass after restoration? Otherwise state the strongest evidence and remaining limit.

## Probe likely failures

- **Availability.** Count usable inputs over the [expected population](#check-completeness) and qualifying results over usable inputs. Inspect an unusable example. Can the user interpret repeats, exclusions and gaps, including zero versus unknown? State sampling limits.
- **Recovery.** Exercise a relevant failure, interruption or cancellation in safe state. Check visible status and actual effects, including partial writes. Verify retry or restart reaches the intended result without duplicate effects. Respect product Stop and held states.
- **Time.** When latency matters, [trace recurring delays](engineering-review.md#trace-a-performance-problem) and measure from the user's trigger to the visible, usable result. Include waiting before work starts. Distinguish this from internal processing time. If the event never occurred, report what was observed and leave its latency unknown.

## When the event is unavailable

Name the claim and checkpoint first. Check existing evidence and actively use the strongest proportionate, authorized substitute. Replay representative retained inputs through the real components in disposable state. Control the clock, inject a failure or vary load where it matters. Reproduce the original fault, check the boundary and recovery, then exercise the integrated result through the next action. If an available input still fails, continue diagnosis and authorized repair. Check any available live subset separately within scope.

For example, two real events can show today's delivery path. Replay a retained burst of 27 through intake, storage and delivery, open the results and verify the backlog drains without loss or duplicates. If that satisfies the review contract, hand over the technical result now. Natural delivery of 27 together remains unobserved. Avoid idle polling.

Keep a required observation open when the user requests it, a contract requires it, or production behavior, safety or financial integrity cannot be established otherwise. [Carry that obligation forward](playbook.md#verification-and-stopping). Honor authorized intervals and Stop. Finish independent work without starting unrequested monitoring.

## Close the check

Identify the earliest mismatch and its effect. For authorized repairs, fix the responsible layer and repeat the affected task on the final candidate. Follow [verification and stopping](playbook.md#verification-and-stopping). Report what someone can actually do, the evidence and remaining limits. Keep synthetic results, local app use, installed behavior, hosted checks, live operation and owner acceptance distinct.
