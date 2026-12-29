# GitHub issues and pull requests

Apply [shared scope and preservation](playbook.md#scope-and-mode) even when invoked directly. Follow the project's workflow, templates and owner instructions. Local work can stay local. For read-only reviews or draft-only requests, return proposed text in chat without changing files, the index or GitHub.

Reuse existing authority. Reading GitHub, creating or editing issues, commenting and closing issues are separate permissions. Distinguish commit, push, PR creation and updates, marking ready, assigning or requesting review, merge, deployment and branch deletion. This guide grants none of those permissions.

## Keep the record current

Handle routine updates within that authority without waiting for reminders.

- **Discovery.** Search open and closed issues and related PRs by symptom and affected workflow. Reuse matching coverage and cross-link related findings. Keep an incidental repair with its parent. Open a focused issue for a distinct consequential outcome. With create-only authority, suggest edits to a match in chat. Avoid administrative umbrellas unless expressly requested and justified.
- **Deliverables.** Follow [kickoff delivery](engineering-review.md#return-the-requested-result) separately. Describe the user impact, desired behavior after implementation and observable checks in each issue. Leave research and solution choice open where appropriate. Finishing design alone leaves implementation open.
- **Decisions.** Keep the reproduction, decisions and dependencies current alongside the outcome. Check for intervening edits. Preserve substantive discussion. When evidence overturns a theory or the owner changes direction, make the current decision prominent and add a short comment explaining what changed and why.
- **Implementation.** Follow the branch and review model, including a single PR for related issues or a final promotion PR when requested. Where appropriate, open a linked draft at the first substantive change. Keep its scope, approach, trade-offs, verification, risks, migration or rollback needs and remaining work current. Explain meaningful CI failures and their resolution. Address review feedback and verify the result.
- **Handoff.** Inspect the complete diff. Match [checks to the actual candidate](ci.md#7-report-what-ran-what-it-protects-and-what-it-cost). Reassess coverage after intervening pushes or base changes. Reconcile issue and PR state with [what is verified](playbook.md#verification-and-stopping). Mark ready when engineering is ready and route review per project practice.
- **Closure.** [Check what survives](playbook.md#verification-and-stopping) before using closing keywords. Include only issues the intended merge should resolve. In the PR targeting the default branch, [repeat the keyword for each issue](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue), for example `Closes #41` and `Closes #45` on separate lines without backticks. Check which issues GitHub actually linked for closure. Reference outstanding observation, deployment, decision or separate repair work without closing it. Update actual merge, deployment and verification status as established. Before authorized branch cleanup, confirm integration and check for active work and dependent branches.

## Write for the decision

Give the issue or PR a descriptive title. Lead with the consequence and next action. Explain unfamiliar terms and include the code or measurement that changes the decision. Post a progress comment when something material changes, skipping routine commit summaries.

Use GitHub Markdown to help readers scan. Choose headings for longer text, numbered steps for reproduction, checklists for work and tables for comparisons. Use inline code for identifiers. Use a callout for a consequential warning and `<details>` for long diagnostics when helpful. Keep risks and decisions visible. Link directly to accessible commits, lines, checks and evidence. Omit raw logs, personal paths, private links, credentials and sensitive data. Check the rendered result and links. Could a newcomer tell what changed, what remains and who acts next?

## Example thread

Synthetic import project. The issue numbers and [replay evidence](#replay-evidence) illustrate what to replace with project links. Use only the messages that matter.

### Issue · Retrying a delivery doubles the stock count

> A single delivery of six units appears as twelve after a retry. Staff could promise stock they do not have.
>
> 1. Start with empty stock. Import delivery `A` with six units.
> 2. Interrupt the response after commit, resend `A`, then open the stock record.
>
> - [ ] Show six after retry.
> - [ ] Still count another delivery of six under a different ID.

### Investigation comment

From a long investigation, cut the chronology (“checked settings, compared driver versions, raised the timeout, traced retries, queried rows…”). Keep the decisive observation, implication and uncertainty.

> [Replay](#replay-evidence) showed two committed rows for `A` after a lost response. Extending the timeout still permits duplicates. Deduplicate by delivery ID. We haven't established how often the provider retries.

### Progress comment

> Sequential retries now leave six units. Two simultaneous retries still produce twelve. Moving the duplicate check inside the stock update transaction is next.

### PR · Count each delivery once

> Stock counts each new delivery once, even when retries overlap. The transaction reserves a unique delivery ID before adding units. This adds one write per delivery and prevents concurrent requests from both claiming it.
>
> [Replay results](#replay-evidence) cover retries and distinct deliveries. **Existing duplicates remain.** The inventory maintainer should review the plan in `#42` to reconcile old rows and seed delivery IDs before rollout.
>
> ```md
> Closes #41
> Related to #42 and #43
> ```

### Follow-up · Confirm provider behavior

> Keep `#43` open for release qualification. On the next authorized live retry, operations should confirm the provider reuses the delivery ID and stock stays unchanged. Record both results here.

### Replay evidence

Each synthetic run starts empty and ends by opening the stock record.

| Deliveries | Before | After |
| --- | ---: | ---: |
| A then A | 12 | 6 |
| A and A concurrently | 12 | 6 |
| A then B | 12 | 12 |

### Simple issue · Correct the import help link

> Help → Import opens a missing page. Point it to the current import guide and check that the link opens the instructions.
