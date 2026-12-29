# Dock108 Engineering

[![Validate](https://github.com/dock108dev/dock108-engineering/actions/workflows/validate.yml/badge.svg)](https://github.com/dock108dev/dock108-engineering/actions/workflows/validate.yml)

Dock108 Engineering helps coding agents review a plan, implement a change, verify a user task and hand work over for review. The same [skill](SKILL.md) also handles investigations, repository maintenance and audits. Your request defines the work. The target project supplies its instructions, constraints and checks.

## Quick start with any coding agent

Clone the guidance outside your target project.

```sh
git clone https://github.com/dock108dev/dock108-engineering.git
```

In the target project's chat, supply the clone's actual path and the outcome you want. Here’s a request for a plan review.

> Read PATH_TO_CLONE/SKILL.md. Review the plan for retrying failed imports. Where could a retry create duplicate records? No edits.

For implementation, give the agent the scope and a way to tell whether the change works.

> Read PATH_TO_CLONE/SKILL.md. Fix the duplicate import and verify that retrying after an interruption leaves exactly one record. Keep the changes local.

The agent needs access to both directories. If it cannot read local files, provide the skill, [shared playbook](playbook.md), relevant guides and target files together.

## Install as a Codex skill

Use the [verified installer](docs/install.md) for isolated versions, rollback and optional automatic updates on macOS. [Check for an existing installation](docs/install.md#existing-installations) first. For a fresh linked installation on macOS or Linux, run these commands from the root of the clone above.

```sh
mkdir -p "$HOME/.agents/skills"
ln -s "$(pwd -P)" "$HOME/.agents/skills/dock108-engineering"
```

Keep one entry. Where links are unavailable, copy the entire clone to `.agents/skills/dock108-engineering` under your home directory. Keep the supporting files together.

Start a fresh chat in the target project and try **`$dock108-engineering`** with a task, such as “Verify that I can open the first search result and use its details.” If [skill discovery](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills) is unavailable, use the explicit file path above.

To update a linked installation, review upstream changes and run `git pull --ff-only` in its clone. Refresh copies manually. The checked-out revision and local edits determine which guidance runs.

### Verify the installed or proposed bundle

From the installed directory run `python3 scripts/bundle.py --identity`. This follows a linked clone and reports its Git revision, local Markdown changes and a SHA-256 fingerprint of the sorted top-level Markdown filenames and contents. A copy without Git metadata reports `unversioned` with the same fingerprint for the same bytes. Record the source commit when copying. Keep a sanitized snapshot for unpublished inputs since a digest alone cannot reconstruct them.

Before distribution, run `python3 scripts/bundle.py --commit HEAD` in the clone and match the printed fingerprint to the installation. For a staged proposal use `python3 scripts/bundle.py --staged`. Both run the [exported checks](CONTRIBUTING.md) in a temporary directory. An unstaged guide beside the installation cannot fill a hole in the proposed export.

## Optional runtime hooks

The [Codex hooks](docs/hooks.md) advise on repeated tests and long monitoring windows. They install separately.

## Prompt catalog

| Task | Example request |
| --- | --- |
| [Engineering review](engineering-review.md) | Challenge this migration plan and draft a lead assignment. No edits. |
| [Implementation and continuity](playbook.md#coordinate-and-resume) | Resume the import fix from the current issue and verify the combined changes. |
| [Performance investigation](engineering-review.md#trace-a-performance-problem) | Our writes are fast but readers time out. Find where the time goes. |
| [Product verification](product-verification.md) | Verify search through opening a result. If a live event is missing, [check what can be verified now](product-verification.md#when-the-event-is-unavailable). |
| [Issue and PR work](github.md) | Draft a comment explaining what changed after the replay. Do not post. |
| [Maintenance and audits](playbook.md#cleanup-requests) | Clean up the current diff and verify the affected behavior. |
| [Weekly dependency maintenance](weekly.md) | Run weekly dependency maintenance across my configured repositories. |

Weekly maintenance requires an explicit request and private configuration.

### Specialist guides

Use the [selection table](playbook.md#route-the-prompts) during implementation, investigation, verification or cleanup. For the import fix above, trace what gets stored, check how failures trigger retries and test the result after an interruption.

- [Backend and database](backend-db-cleanup.md) covers APIs, transactions, jobs and recovery.
- [Error handling](abend.md) covers diagnosis, retries, timeouts and cancellation.
- [Testing](testing.md) covers behavior contracts, pruning and efficient test selection.
- [Repository cleanup](cleanup.md) covers structure, readability, ignore rules and tracked artifacts.
- [Documentation](docs.md) covers reader tasks, commands and links. For a [full documentation review](docs-review.md), see the [configuration pilot](docs-review-predict-pilot.md).
- [Security](security.md) covers trust boundaries, dependencies and authorized repairs.
- [Sources of truth](ssot.md) covers decision ownership, shared rules and safe retirement. For a [full SSOT review](ssot-review.md), see the [data lineage pilot](ssot-review-predict-pilot.md).
- [CI design and efficiency](ci.md) covers required checks, selection, execution and reporting.

For standalone use, keep the [playbook](playbook.md#scope-and-mode) beside the guide. Try “Use docs.md to check the quickstart, no edits.”

## Choose the scope

Name a file, subsystem, branch base or whole repository when it matters. A review stays read-only. An implementation request authorizes repairs within its scope. Existing frontend behavior gets relevant functional checks. Design review requires a separate request.

| Maintenance request | Coverage |
| --- | --- |
| “Clean up my changes” or “Run the relevant cleanup prompts” | Staged, unstaged and relevant untracked changes plus affected callers, tests and docs |
| “Run cleanup for this branch against BASE” | Branch diff, local changes and affected behavior |
| “Run cleanup for the backend” | That subsystem and its affected contracts |
| “Audit our test cases for value, no edits” | Test purpose, assertions, gaps and distinct protections |
| “Run broader cleanup across this repo” | All applicable maintenance areas across the repository |
| “Run a full audit, no edits” or “Run a full audit and fix the findings” | Consider all eight areas, with repairs only in the second case |
| “Run a full SSOT review, starting with FLOW” | Trace user-facing flows and data sets through process identity, lineage and timing |
| “Run a full documentation review, starting with TASK” | Reconcile reader journeys with maintained and published documentation |

“Run the cleanup harness” still works as a request for scoped cleanup. With a clean tree and no named range, ordinary cleanup starts with bounded triage. See [scope and mode](playbook.md#scope-and-mode) for the exact rules.

## Boundaries

The [shared playbook](playbook.md) directs agents to preserve existing work and product intent. It does not grant permission to commit, push, deploy, modify production data, spend money, or replace installed builds. Authorization already given in the session still applies. Inspect commands and diffs before approving consequential actions. The agent and its tools control actual permissions.

The agent should stop after completing and verifying the defined scope, or report a specific blocker. A passing local check is not hosted CI, owner acceptance, or release approval.

## Contribute and validate

Read [CONTRIBUTING.md](CONTRIBUTING.md). With Python 3.10+ and Git:

```sh
python3 scripts/validate.py
python3 -m unittest discover -s tests -v
python3 -B -m unittest discover -s evaluations -v
git diff --check
```

CI checks the distribution, guide links, skill metadata, portable paths and text hygiene. It also exercises the installer, supporting tools and evaluation fixtures. Its Actions summary explains each check's purpose and actual result, with limits stated beside the results. It does not evaluate an agent's engineering decisions or the availability of external websites.

Report ordinary bugs through [GitHub issues](https://github.com/dock108dev/dock108-engineering/issues). Report security issues privately as described in [security policy](.github/SECURITY.md). Repository protection policy is documented in [the maintainer guide](.github/MAINTAINERS.md).

Licensed under the [MIT License](LICENSE).
