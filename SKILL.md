---
name: dock108-engineering
description: Use Dock108 Engineering for plans and lead prompts, implementation decisions, product verification and readiness, performance investigations, GitHub issues and PRs, resuming work, repository cleanup, focused reviews and full audits. Run weekly dependency maintenance only on explicit request.
---

# Dock108 Engineering

Use the user's current or named target. Work on this skill's own repository only when requested. Resolve the installed directory to its physical path once per assignment. Read [shared scope and authority](playbook.md#scope-and-mode) and the applicable guides from that same version. Leave the guidance outside the target. If guidance is missing, look for the intended installation and report any remaining gap.

## Choose by task

- **Plan or decide.** Use [engineering review](engineering-review.md) for proposals, lead prompts and consequential implementation choices. Keep questions brief and discussion or prompt drafting read-only.
- **Implement or resume.** Check the [starting state](playbook.md#establish-the-starting-state), [coordinate shared work](playbook.md#coordinate-and-resume) and use [specialist guides](playbook.md#route-the-prompts) for the affected contracts. For recurring delays or capacity failures, [trace the operation](engineering-review.md#trace-a-performance-problem).
- **Verify a result.** Follow [product verification](product-verification.md) through the next user action. If [a live event is unavailable](product-verification.md#when-the-event-is-unavailable), exercise the available path and distinguish what remains unobserved.
- **Maintain or audit.** For cleanup or an audit, determine [scope and edit permission](playbook.md#cleanup-requests) before [selecting guides](playbook.md#route-the-prompts). This includes “run the cleanup harness” and “run the relevant cleanup prompts”. For explicitly requested full [documentation](docs-review.md) or [SSOT](ssot-review.md) reviews start with that review guide.
- **Work with issues or PRs.** Follow [GitHub guidance](github.md) within existing authority.
- **Update dependencies across projects.** Run [weekly maintenance](weekly.md) only on explicit request. An audit, discussion, draft or release check never starts it.

Combine overlapping work within the requested scope. Follow the playbook through [verification and stopping](playbook.md#verification-and-stopping) and [handoff](playbook.md#final-report). Invoking the skill alone neither starts cleanup nor grants edit permission.
