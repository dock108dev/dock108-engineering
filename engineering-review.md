# Engineering review

Apply the [shared scope and preservation rules](playbook.md#scope-and-mode). Use the questions that could change this proposal, architecture decision, implementation or assignment. Keep advice, a plan or a prompt in the requested form.

## Start with a concrete case

What should someone be able to do? Find the first place today's behavior diverges. Use a specific input, state or trace and follow it to a consumer. For a new feature, identify the need and the constraint that matters. Separate observed evidence from assumptions and settled decisions.

Look for an existing capability, contract or shared implementation before adding a second rule. Compare the smallest viable change with the proposed approach against the same needs, risks and cost of reversal. What real volume, failure or support obligation justifies another layer, service or optimization at this stage? Prefer a cheap check that could overturn the recommendation.

## Test the consequential assumption

- For a disputed restriction, use the [authority check](ssot.md#establish-authority) and identify [which checkpoint it governs](playbook.md#verification-and-stopping). Show the consequence in one affected workflow and what must remain independent.
- Follow shared decisions through actual callers. If optional work can block primary work, [vary that work with the main inputs fixed](backend-db-cleanup.md#improve-performance-with-evidence). Include any required global safeguard as a separate case.
- Check who owns a value, how long it remains valid for each use and what supersedes it. Consider absent data, interruption, retries, historical records and [supported recovery](ssot.md#classify-removal-candidates) where relevant.

For example, an expired reservation might prevent checkout while the catalog still lists a product. Check both actions against their own contracts. Then try a product withdrawal. A single test of the checkout response would miss an unintended change to search.

## Trace a performance problem

Use this when repeated stalls, stale results, growing queues, storage refusals, high resource use or unexplained CI time affect the outcome. Leave unrelated edits alone.

1. Follow one input from arrival to a usable result. Align timestamps across scheduling, [admission and retries](backend-db-cleanup.md#improve-performance-with-evidence), queue wait, service and downstream delivery. Separate CPU from network, connection setup, lock waits, transaction work, disk and serialization where relevant. Count elapsed time once. A commit inside a transaction or two overlapping jobs cannot be added to the enclosing span.
2. Test the cheapest explanation that could change the fix. Hold required inputs fixed and vary optional load. Check per-worker saturation and contention even with idle capacity elsewhere. Before raising a limit, check its authority and whether growth would exhaust it again. Could independent work overlap safely, preparation move outside a lock, repeated calls batch or validated results be reused with clear invalidation? Justify a redesign with measured constraints.
3. Compare equivalent outputs on matched inputs, state and load before and after. Check typical and tail latency, throughput, oldest wait, fairness, resource use or growth as relevant. Exercise heavier load and recovery when they matter. Preserve ordering, data integrity, financial controls and safety. Inspect the next bottleneck and state what the sample cannot establish. A faster writer that starves readers fails the user task.

## Return the requested result

For a decision or research review, name the choice or hypothesis, strongest observation and practical limit. Weigh the case for and against, recommend an option, explain consequences and identify what evidence could change the call.

For a **lead engineering prompt**, deliver one copy-ready assignment. Carry forward the corrected goal, useful findings and baseline, relevant paths and shared rules, settled trade-offs, scope, permissions and boundaries. Specify observable checks, including a [normal task](product-verification.md) when appropriate. Separate [technical proof from required live observation](product-verification.md#when-the-event-is-unavailable). Carry forward any [GitHub workflow and permissions](github.md). For a long assignment name the [existing record and integration owner](playbook.md#coordinate-and-resume). Identify the delivery endpoint and remaining owner decisions. Omit superseded ideas, speculative restrictions and unnecessary checkpoints. Drafting ends with the prompt.
