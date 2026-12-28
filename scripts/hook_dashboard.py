#!/usr/bin/env python3
"""Refresh the shared hook ledger and a portable, searchable review dashboard."""

import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime
import fcntl
import html
import json
import os
from pathlib import Path
import shlex
import sqlite3
import sys
import tempfile
import time
from zoneinfo import ZoneInfo
import store
import collection_health

ROOT = Path(__file__).resolve().parent
TZ = ZoneInfo("America/New_York")
DISPLAY_EVENT_LIMIT = 1000


def learning_snapshot(root, home):
    """Refresh outside all writer transactions; keep a labeled stale snapshot on failure."""
    import learning  # Optional archived module, never imported during refresh.

    path = root / "reports/learning.json"
    previous = {}
    try:
        previous = json.loads(path.read_text())
    except (OSError, ValueError):
        pass
    if (
        previous.get("version") == learning.VERSION
        and time.time() - previous.get("generated_at", 0) < 60
    ):
        return previous
    try:
        result = learning.collect(home)
        atomic(path, json.dumps(result, indent=2) + "\n")
        for episode in result["episodes"]:
            # Only symbols/counts enter the shared ledger. Narrative remains in
            # the specialized local report, never in generic event telemetry.
            signature = learning.hashlib.sha256(
                json.dumps(episode, sort_keys=True).encode()
            ).hexdigest()
            store.emit(
                "learning-timeline",
                "outcome",
                root=root,
                source="imported",
                event_id="learning:" + signature,
                at=episode["updated"],
                session=episode["id"],
                project=episode["project"],
                data={"outcome": "learning_history_observed", "version": str(learning.VERSION)},
            )
        return result
    except (OSError, ValueError, sqlite3.Error) as exc:
        store.emit(
            "learning-timeline",
            "health",
            root=root,
            data={**store.error_details(exc), "operation": "learning_report"},
        )
        return {
            **previous,
            "coverage": {
                **previous.get("coverage", {}),
                "status": "stale_after_error" if previous else "unavailable",
            },
        }


def retirement_time(root):
    marker = Path(root) / "retired-at"
    return float(marker.read_text()) if marker.exists() else None


def atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def refresh_legacy(hooks_root):
    sys.path.insert(0, str(hooks_root / "slow-tests"))
    from importlib.util import spec_from_file_location, module_from_spec

    spec = spec_from_file_location("legacy_hook_review", hooks_root / "slow-tests/review.py")
    legacy = module_from_spec(spec)
    spec.loader.exec_module(legacy)
    state = hooks_root / "slow-tests/state"
    repair = legacy.repair_state(state)
    data = legacy.read_data(state)
    result = legacy.build_report(data, 7)
    result["recorder_errors"] = [r for r in data["health"] if r.get("status") != "ok"]
    result["completion_tracking"]["refresh_reconciliation"] = repair
    result["completion_tracking"]["history_errors"] = sorted(
        set(result["completion_tracking"]["history_errors"] + repair.get("errors", []))
    )
    for name, content in [
        ("latest.json", json.dumps(result, indent=2)),
        ("latest.html", legacy.render_html(result)),
    ]:
        atomic(hooks_root / "slow-tests/reports" / name, content + "\n")
    return result


def import_existing(db, result):
    commands = {r["call"]: r for r in result["commands"]}

    def event(hook, kind, ident, at, project="", **data):
        store.insert(
            db,
            hook,
            kind,
            event_id="import:" + hook + ":" + kind + ":" + ident,
            at=at,
            project=project,
            source="imported",
            data=data,
        )

    for r in result["warning_decisions"]:
        c = commands.get(r["call"], {})
        event(
            "slow-tests",
            "advisory",
            r["call"],
            r["at"],
            c.get("project_name", ""),
            reason=r["reason"],
            disposition=r["disposition"],
            source_id=r["call"],
            version=r["version"],
        )
    for r in result["monitoring"]["decisions"]:
        c = commands.get(r["call"], {})
        event(
            "monitoring",
            "advisory",
            r["call"],
            r["at"],
            c.get("project_name", ""),
            reason="repeated_observation",
            disposition=r["disposition"],
            source_id=r["call"],
        )
    for r in result["launcher_advice"]:
        event(
            "launcher-tests",
            "advisory",
            r["call"],
            r["at"],
            r.get("project", ""),
            reason="long_child_test",
            disposition=r["disposition"],
            source_id=r["call"],
        )
    for r in result["followups"]:
        # Evolving observations replace an imported projection, not a live event.
        ident = "import:slow-tests:outcome:" + r["warning_id"]
        db.execute("DELETE FROM events WHERE id=?", (ident,))
        event(
            "slow-tests",
            "outcome",
            r["warning_id"],
            r["at"],
            r.get("project", ""),
            outcome=r.get("result", "unknown_exit"),
            reason=r.get("target_change", r["outcome"]),
            exit_code=r.get("next_test_exit_code"),
            source_id=r["warning_id"],
        )
    for r in result["completion_tracking"]["recovery_events"]:
        event(
            "slow-tests",
            "outcome",
            "recovery:" + r["call"],
            r["recovered_at"],
            commands.get(r["call"], {}).get("project_name", ""),
            outcome="completion_recovered",
            source_id=r["call"],
        )


def inventory(config_path):
    items = []
    try:
        config = json.loads(Path(config_path).read_text())
    except (OSError, ValueError) as e:
        return [
            {
                "hook": "configuration",
                "event": "unknown",
                "instrumented": False,
                "error": type(e).__name__,
            }
        ]
    for event, groups in config.get("hooks", {}).items():
        for group in groups:
            for handler in group.get("hooks", []):
                try:
                    parts = shlex.split(handler.get("command", ""))
                except ValueError:
                    parts = []
                wrapped = str(ROOT / "runner.py") in parts and "--hook" in parts
                hook = (
                    parts[parts.index("--hook") + 1]
                    if wrapped and len(parts) > parts.index("--hook") + 1
                    else "unconnected-" + str(len(items) + 1)
                )
                items.append(
                    {
                        "hook": store.token(hook),
                        "event": store.token(event),
                        "instrumented": wrapped,
                        "handler": Path(parts[1]).name
                        if len(parts) > 1
                        else handler.get("type", "unknown"),
                    }
                )
    return items


def snapshot(db, result, config_path, root):
    db.row_factory = sqlite3.Row
    # Retention is enforced by store.prune, not by the report query. Imports and
    # complete run pairs can exceed its target; count and export every retained row.
    rows = [
        {**dict(r), "data": json.loads(r["data"])}
        for r in db.execute("SELECT * FROM events ORDER BY at DESC")
    ]
    feedback = {r[0]: r[1] for r in db.execute("SELECT event_id,label FROM feedback")}
    for row in rows:
        row["feedback"] = feedback.get(row["id"])
    registry = json.loads((ROOT / "registry.json").read_text())["hooks"]
    configs = inventory(config_path)
    health = collection_health.summarize(rows, root)
    known = {r["id"] for r in registry}
    for name in sorted({r["hook"] for r in rows} | {r["hook"] for r in configs} - known):
        if name not in known:
            registry.append({"id": name, "name": name, "purpose": "Registered hook activity"})
            known.add(name)
    hooks = []
    for h in registry:
        events = [r for r in rows if r["hook"] == h["id"] and r["source"] != "test"]
        runs = [r for r in events if r["kind"] == "run_finished" and r["source"] == "live"]
        finished = {r["run_id"] for r in runs}
        unmatched = [
            r
            for r in events
            if r["kind"] == "run_started" and r["source"] == "live" and r["run_id"] not in finished
        ]
        hooks.append(
            {
                **h,
                "last_event": max((r["at"] for r in events), default=None),
                "runs": len(runs),
                "errors": health["by_hook"].get(h["id"], 0),
                "unresolved_runs": len(unmatched),
                "advisories": sum(
                    r["kind"] == "advisory" and r["data"].get("disposition") == "emitted"
                    for r in events
                ),
                "decisions": sum(r["kind"] == "decision" for r in events),
                "live_observed": bool(runs),
            }
        )
    failures = collection_health.error_records(root)
    return {
        "schema_version": 6,
        "generated_at": datetime.now(TZ).isoformat(),
        "registry": hooks,
        "configuration": configs,
        "health": health,
        "events": rows,
        "feedback": feedback,
        "logging_errors": failures,
        "collection": result["hook_health"],
        "completion": result["completion_tracking"],
        "assessment": result["assessment"],
        "monitoring": result["monitoring"],
        "summary": result.get("summary", {}),
        "launcher_advice": result.get("launcher_advice", []),
        "cutover": retirement_time(root),
        "retention_days": 30,
        "event_cap": 50000,
        "limitations": [
            "An emitted warning does not prove it was read or acted on.",
            "Changed targets and shorter runs do not prove savings or adequate verification.",
            "Imported observations preserve source timestamps; they are not new live hook runs.",
            "Missing endings are classified from receipts and run locks. Age alone does not prove success, failure, or liveness.",
            "This inventory covers the user hooks.json file. Project, plugin, and managed hooks are outside its inventory.",
        ],
    }


def render(s):
    def esc(v):
        return html.escape(str(v if v is not None else "Unknown"))

    def when(t):
        return datetime.fromtimestamp(t, TZ).strftime("%b %d, %H:%M") if t else "No sample"

    def table(headers, body, ident=""):
        if not body:
            return "<p>No records in this sample.</p>"
        return (
            '<div class="scroll"><table><thead><tr>'
            + "".join("<th>" + x + "</th>" for x in headers)
            + '</tr></thead><tbody id="'
            + ident
            + '">'
            + body
            + "</tbody></table></div>"
        )

    def row(*fields):
        return "<tr>" + "".join("<td>" + esc(f) + "</td>" for f in fields) + "</tr>"

    def tile(label, value, note):
        return f"<article>{esc(label)}<strong>{esc(value)}</strong><small>{esc(note)}</small></article>"

    def elapsed(t):
        return f"{t:.1f}s" if t is not None else "Unknown duration"

    a, monitor, health, completion = s["assessment"], s["monitoring"], s["health"], s["completion"]
    stamp = s.get("cutover")
    events = s["events"]
    runs = [
        r
        for r in events
        if r["source"] == "live"
        and r["kind"] == "run_finished"
        and r["hook"] == "slow-tests"
        and r["at"] >= (stamp or 0)
    ]
    phases = Counter(r["data"].get("phase") for r in runs)
    active = sum(r["data"].get("outcome") == "advisory_output" for r in runs)
    historical = {"early-review", "handoff-review", "launcher-tests", "learning-timeline"}
    late = [
        r
        for r in events
        if stamp
        and r["at"] >= stamp
        and r["hook"] in historical
        and r["kind"] == "run_started"
        and r["source"] == "live"
    ]
    config = s["configuration"]
    issues = []
    if (
        sorted(r["event"] for r in config if r["hook"] == "slow-tests" and r["instrumented"])
        != ["PostToolUse", "PreToolUse"]
        or len(config) != 2
    ):
        issues.append(
            "Check the configured handlers below. Expected one wrapped Bash handler before and after each command."
        )
    skipped = sum(
        r["source"] == "live"
        and r["hook"] in historical
        and r["kind"] == "outcome"
        and r["data"].get("outcome") == "retired_registration_skipped"
        and r["at"] >= (stamp or 0)
        for r in events
    )
    if s["collection"].get("storage_error"):
        issues.append("Command history unavailable. Activity totals are incomplete.")
    if completion.get("history_errors"):
        issues.append(
            "Completion lookup recorded "
            + ", ".join(completion["history_errors"])
            + ". Some results may be missing."
        )
    if health["pending_events"] or health["rejected_receipts"]:
        issues.append("Review outstanding event receipts below.")
    cutoff = max(stamp or 0, datetime.fromisoformat(s["generated_at"]).timestamp() - 3600)
    if any(x["at"] >= cutoff and x["hook"] not in historical for x in health["error_history"]):
        issues.append(
            "Recent collection errors. See Collection health for affected sources and replay status."
        )
    tests = a.get("followups", [])
    outcomes = {
        "passed": "Passed",
        "failed": "Failed",
        "unknown_exit": "Unknown exit",
        "pending": "Unresolved",
        "no_followup": "No later test",
    }
    reasons = {
        "repeat": "Same command",
        "repeat_and_cumulative": "Repeat + total",
        "cumulative": "Cumulative",
    }
    history = []
    for x in tests:
        after = outcomes.get(x.get("result"), "Unknown")
        if x.get("next_test_seconds") is not None:
            after += " · " + elapsed(x["next_test_seconds"])
        check = x.get("runtime_recheck")
        trigger = elapsed(x["original_seconds"])
        if check:
            trigger += " · " + ("Meets threshold" if check["meets_threshold"] else "Below threshold")
        history.append(
            (
                x["at"],
                row(when(x["at"]), x["project"], reasons.get(x["reason"], x["reason"]), trigger, after),
            )
        )
    for x in monitor.get("advisories", []):
        result = "Exit " + str(x["exit_code"]) if x["exit_code"] is not None else "Exit unknown"
        history.append(
            (
                x["at"],
                row(
                    when(x["at"]),
                    x["project"],
                    x["script"],
                    str(x["prior_windows"])
                    + (" prior window" if x["prior_windows"] == 1 else " prior windows"),
                    elapsed(x["observed_seconds"]) + " · " + result,
                ),
            )
        )
    children = [x for x in s.get("launcher_advice", []) if x["disposition"] == "emitted"]
    for x in children:
        history.append(
            (
                x["at"],
                row(
                    when(x["at"]),
                    x.get("project"),
                    "Inside " + x["runner"],
                    elapsed(x["child_seconds"]),
                    x.get("status"),
                ),
            )
        )
    recent = table(
        ["Eastern", "Project", "Signal", "Trigger", "Next test or monitor result"],
        "".join(v for _, v in sorted(history, reverse=True)[:12]),
    )
    counts = Counter(x.get("reason") for x in tests)
    tiles = "".join(
        [
            tile(
                "Confirmed test runtimes",
                f"{a.get('completed_tests', 0):,}",
                f"{a.get('incomplete_tests', 0)} unconfirmed timings",
            ),
            tile(
                "Test warnings",
                a.get("warnings", 0),
                f"{counts['cumulative']} cumulative only · {counts['repeat'] + counts['repeat_and_cumulative']} repeats",
            ),
            tile(
                "Confirmed long windows",
                monitor["long_windows"],
                f"{monitor['advisories_emitted']} monitoring warnings",
            ),
            tile("Child test warnings", len(children), "Checked at Bash callbacks"),
        ]
    )
    primary = table(
        ["Handler", "Trigger", "Shared logging"],
        "".join(
            row(r["hook"], r["event"], "Connected" if r["instrumented"] else "Check configuration")
            for r in config
        ),
    )
    errors = table(
        ["Eastern", "Source", "Error", "Operation", "Recovery"],
        "".join(
            row(
                when(r["at"]),
                r["hook"],
                r["sqlite_name"] or r["error_type"],
                r["operation"],
                r["delivery"].replace("_", " "),
            )
            for r in health["error_history"]
        ),
    )
    endings = table(
        ["Eastern", "Source", "State", "Evidence"],
        "".join(
            row(when(r["at"]), r["hook"], r["state"].replace("_", " "), r["evidence"])
            for r in health["unmatched_runs"]
        ),
    )
    options = "".join(
        f"<option value='{esc(h['id'])}'>{esc(h['name'])}</option>" for h in s["registry"]
    )
    kinds = "".join(f"<option>{esc(k)}</option>" for k in sorted(store.KINDS))
    rows = []
    for r in events[:DISPLAY_EVENT_LIMIT]:
        d = r["data"]
        info = " · ".join(
            f"{k.replace('_', ' ')} {v}" for k, v in d.items() if k != "source_id" and v is not None
        )
        rows.append(f"""<tr data-hook="{esc(r["hook"])}" data-kind="{esc(r["kind"])}"><td>{when(r["at"])}</td>
        <td>{esc(r["hook"])}<small>{esc(r["project"])}</small></td><td>{esc(r["kind"])}<small>{esc(r["source"])}</small></td>
        <td>{esc(info)}<small>ID: {esc(r["id"])}</small></td></tr>""")
    ledger = table(["Eastern", "Source", "Event", "Details"], "".join(rows), "events")
    updated = (
        datetime.fromisoformat(s["generated_at"]).astimezone(TZ).strftime("%b %d, %Y · %H:%M:%S %Z")
    )
    start = max(
        stamp or 0,
        min(
            (r["at"] for r in events if r["source"] == "live" and r["kind"] == "run_finished"),
            default=0,
        ),
    )
    notices = "".join('<p class="notice">' + esc(i) + "</p>" for i in issues)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Hook Review</title><style>{(ROOT / "dashboard.css").read_text()}</style></head>
<body><main><header><div><span class="label">CODEX &nbsp; / &nbsp; LOCAL ACTIVITY</span><h1>Hook Review</h1></div>
<div class="time">Snapshot · {updated}<small>Run Hook Review.command for fresh data</small></div></header>
<section class="live"><h2>Bash callbacks</h2><p class="subtitle">Live finishes since {when(start)} ET · {len(config)} registrations</p>
<div class="metrics"><div><b>{phases["PreToolUse"]:,}</b> Before</div><div><b>{phases["PostToolUse"]:,}</b> After</div>
<div><b>{active:,}</b> With advice</div></div><p>Latest finish · {when(runs[0]["at"] if runs else None)} ET</p></section>
{notices}
<div class="heading"><h2>Tests and monitoring</h2><a href="../../slow-tests/reports/latest.html">Detailed report ↗</a></div>
<p>Retained commands from {when(a.get("collection_since"))} ET · Up to 7 days, including activity before retirement</p>
<div class="tiles">{tiles}</div>
<section><h2>Recent warnings</h2><p>Latest 12 advisories. Test rows show the triggering command’s runtime and a recheck of the full window.</p>{recent}<small>Rechecks use retained execution times. Older alerts assume a 15-second minimum per test. A later pass cannot establish time saved. Planned monitoring requests can prompt advice only after a confirmed long window.</small></section>
<details><summary>Collection health · {health["error_records"]} retained errors · {health["errors_last_24h"]} in 24 hours</summary>
<p>All sources, including retired hooks. Counts include recovered errors. {health["pending_events"]} pending receipts · {health["rejected_receipts"]} rejected.</p>
{primary}<p>{len(late)} legacy starts during transition · {skipped} cached calls skipped without starting a retired handler.</p><h3>Errors</h3>{errors}<h3>Unconfirmed endings</h3>{endings}
<p>{completion.get("recovered_completions", 0)} command completions recovered · {len(completion.get("unresolved", []))} unresolved in the command sample.</p></details>
<details><summary>Search event history</summary><p>Showing the newest {len(rows)} of {len(events)} retained events, including historical and imported records.</p>
<div class="controls"><select aria-label="Hook" id="hook"><option value="">All sources</option>{options}</select>
<select aria-label="Event" id="kind"><option value="">All events</option>{kinds}</select>
<input id="search" type="search" aria-label="Search events" placeholder="Project, status or ID"><span id="count" role="status"></span></div>{ledger}</details>
<footer>Shared ledger · Local only &nbsp; / &nbsp; <a href="latest.json">Full JSON export</a></footer>
</main><script>{(ROOT / "dashboard.js").read_text()}</script></body></html>"""


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--no-reconcile", action="store_true")
    p.add_argument("--wait", action="store_true", help="Wait for an in-progress background refresh")
    p.add_argument("--label")
    p.add_argument(
        "--feedback", choices=["helpful", "not_helpful", "required_verification", "false_positive"]
    )
    args = p.parse_args()
    if bool(args.label) != bool(args.feedback):
        p.error("--label and --feedback must be supplied together")
    os.umask(0o077)
    args.root.mkdir(parents=True, exist_ok=True)
    try:
        with (args.root / "refresh.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | (0 if args.wait else fcntl.LOCK_NB))
            except BlockingIOError:
                return
            hooks = ROOT.parent
            replay = store.flush_pending(args.root)
            result = (
                json.loads((hooks / "slow-tests/reports/latest.json").read_text())
                if args.no_reconcile
                else refresh_legacy(hooks)
            )
            with closing(store.connect(args.root)) as db:
                with db:
                    import_existing(db, result)
                    collection_health.import_errors(db, args.root, result.get("recorder_errors", []))
                    if args.label:
                        store.label(db, args.label, args.feedback)
                    store.prune(db)
                # All report construction happens after releasing the write lock.
                s = snapshot(db, result, hooks.parent / "hooks.json", args.root)
                s["replay"] = replay
            atomic(args.root / "reports/latest.json", json.dumps(s, indent=2) + "\n")
            atomic(args.root / "reports/latest.html", render(s))
            print(args.root / "reports/latest.html")
    except Exception as exc:
        store.fallback(args.root, exc, operation="refresh_report")
        print("Hook review refresh failed: " + type(exc).__name__, file=sys.stderr)
        raise


if __name__ == "__main__":
    main()
