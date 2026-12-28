# Runtime advisories for Codex

Two optional Bash callbacks measure test and monitoring work. The hooks offer advice and preserve command results. Dock108 skill updates leave the active hooks, configuration, trust decisions and local data alone.

## What can trigger a warning

| Observation | Decision |
|---|---|
| Same normalized test command | Two confirmed runs of at least 60 seconds within 30 minutes in the same session and working directory. |
| Accumulated tests | At least three confirmed runs of 15 seconds or more totaling five minutes in 30 minutes. Concurrent runs may overlap. |
| Another planned monitor | A pending request explicitly specifies at least five minutes and a prior confirmed long observation completed before this one in the same context within six hours. |
| Monitor without a duration | Reconsider after the new runtime is confirmed. A previous run of the same script cannot predict its duration. |
| Test inside a launcher | At a later Bash callback on macOS, an attributed child process has run for at least five minutes. A child that exits between callbacks can be missed. |

The test cooldown is three minutes. Monitoring uses ten minutes and groups near-simultaneous starts. Report refresh never sends warnings. The next callback in scope can pick up newly verified results for up to 30 minutes after completion. A missing or late result can leave an operation uncounted. Callback latency is stored separately for diagnosis. It cannot qualify a test, satisfy a prior observation or enter a performance total. Old alerts keep their recorded decisions. A recheck evaluates the retained evidence and cannot establish time saved.

## Build and verify

Use Python 3.10 or newer on macOS or Linux. The package uses standard-library SQLite and the system time zone database. From the project root run the following with a new staging directory.

```sh
python3 -B -m unittest discover -s tests -p test_hooks.py -v
stage="$(mktemp -d)"
python3 -B scripts/hook_package.py "$stage/bundle" --target "$HOME/.codex/hooks"
```

[The builder](../scripts/hook_package.py) maps the portable `scripts/hook_*.py` modules and `tests/hook_test_*.py` suites onto the local directories and generates the dashboard assets, launcher and proposed registrations. This layout fits the existing release inventory. The target argument sets the paths in the proposed configuration only. Review the staged tree and compare the interpreter, paths, matcher and timeouts with the intended installation.

To install, back up the current configuration and source files. Copy the reviewed program files from the staged hooks directory to their matching locations, preserving unrelated hooks, settings, state and reports. Merge only the two intended registrations into the user configuration. Keep existing registrations when they match. Use the normal Codex hook review for any new trust decision. A new conversation may be needed to load configuration changes. To roll back, restore the backed-up program files and configuration together and refresh the dashboard. Leave newer observations in place.

Use the macOS Review hooks.command launcher or run `python3 -B ~/.codex/hooks/observability/review.py --wait` for a fresh report. Activity requests background refresh at most once every five minutes. Check both callback counts, collection health and coverage before interpreting results. The detailed report separates unknown runtimes from measured results. Warning feedback is optional.

## Scope and private data

Callbacks and report refreshes read command history from `thread_history_1.sqlite`. Refreshes also read the thread index from `state_5.sqlite` in the same directory. Set `CODEX_HOME` to an absolute path for both processes. If it is unset, empty or relative, both use `~/.codex`. Relative values are never resolved against the project directory. Explicit `collect(native_path=...)` and `all_sessions(codex_home=...)` arguments take precedence. Missing data never triggers a search in another home.

The [history adapter](../scripts/hook_reconcile.py) uses internal Codex SQLite metadata read-only. It requires exact tool identity, valid terminal metadata and a bounded scan for child attribution. Missing history, duplicate child identities or schema changes can limit coverage. The macOS child probe inspects eligible processes in memory and does not retain their environments. Local records include project and script names, timestamps, hashed identities, results and bounded command summaries. Test records have a 30-day ceiling and a 20,000-row pruning target. The shared ledger keeps whole run pairs with a 50,000-event target.

Keep all generated configuration, personal classification rules, databases, reports, credentials, logs and trust records outside Git. The runtime accepts optional local settings and reviewed script rules. Defaults are in the [handler](../scripts/hook_slow_tests.py), [monitor](../scripts/hook_monitoring.py) and [child probe](../scripts/hook_launched_tests.py). Existing local values take precedence.
