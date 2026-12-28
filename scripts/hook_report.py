#!/usr/bin/env python3
"""Review local measurements and explicitly label detection/advisory quality."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
import html
import json
import math
import re
from pathlib import Path
import sqlite3
import time
from zoneinfo import ZoneInfo

import monitoring
import telemetry

ROOT = Path(__file__).resolve().parent
TZ = ZoneInfo("America/New_York")


def test_result(row):
    if row.get("next_test_status") is None:
        return "no_followup"
    if row["next_test_status"] != "completed":
        return "pending"
    code = row.get("next_test_exit_code")
    if code is None:
        return "unknown_exit"
    return "passed" if code == 0 else "failed"


def followup_counts(rows):
    counts = Counter(test_result(r) for r in rows)
    counts["shorter_passed"] = sum(
        test_result(r) == "passed" and r.get("shorter_followup") is True for r in rows
    )
    counts["shorter_failed"] = sum(
        test_result(r) == "failed" and r.get("shorter_followup") is True for r in rows
    )
    return dict(counts)


def result_label(row):
    status = test_result(row)
    if status == "failed":
        return f"Failed / error (exit {row['next_test_exit_code']})"
    return {
        "passed": "Passed (exit 0)",
        "unknown_exit": "Exit unknown",
        "pending": "Completion pending",
        "no_followup": "No follow-up observed",
    }[status]


def actionable_review(commands, warnings, outcomes, now):
    thresholds = {"slow_seconds": 60, "window_seconds": 1800, "repeat_count": 2}
    try:
        configured = json.loads((ROOT / "settings.json").read_text())
        thresholds.update(
            {
                k: v
                for k, v in configured.items()
                if k in thresholds and type(v) in {int, float} and v > 0
            }
        )
    except (OSError, ValueError):
        pass
    current = [r for r in commands if r["version"].startswith("3.")]
    ordinary = [
        r
        for r in current
        if r.get("project_name")
        not in {"slow-tests", "observability", "handoff-review", "early-review"}
    ]
    completed = [r for r in ordinary if r["status"] == "completed"]
    tests = [r for r in completed if r["detected"] and r["duration"] is not None]
    slow = [r for r in tests if r["duration"] >= thresholds["slow_seconds"]]
    groups = defaultdict(list)
    for row in slow:
        groups[(row["scope"], row["fingerprint"])].append(row)
    loops = []
    for rows in groups.values():
        rows.sort(key=lambda r: r["finished"])
        # One review item per command/scope: its most expensive 30-minute window.
        windows = [
            [
                r
                for r in rows
                if end["finished"] - thresholds["window_seconds"] <= r["finished"] <= end["finished"]
            ]
            for end in rows
        ]
        repeated = [window for window in windows if len(window) >= thresholds["repeat_count"]]
        if not repeated:
            continue
        window = max(repeated, key=lambda rs: sum(r["duration"] for r in rs))
        loops.append(
            {
                "project": rows[-1].get("project_name"),
                "command": rows[-1].get("display"),
                "runs": len(window),
                "seconds": sum(r["duration"] for r in window),
                "action": "Check what changed between these runs; use affected tests if another full run adds no new evidence.",
                "command_id": rows[-1]["fingerprint"][:16],
            }
        )
    loops.sort(key=lambda r: r["seconds"], reverse=True)
    review_items = []
    for row in completed:
        if (
            row["detected"]
            or (row["duration"] or 0) < thresholds["slow_seconds"]
            or row.get("category") in {"read", "search", "monitoring", "test_launcher"}
        ):
            continue
        review_items.append(
            {
                "project": row.get("project_name"),
                "command": row.get("display"),
                "seconds": row["duration"],
                "command_id": row["fingerprint"][:16],
                "action": "Add wrapper detection if this command runs tests."
                if row["candidate"]
                else "Check whether this slow command is a test runner.",
            }
        )
    review_items.sort(key=lambda r: r["seconds"], reverse=True)
    current_calls = {r["call"] for r in ordinary}
    relevant_warnings = [
        w for w in warnings if w["call"] in current_calls and w["disposition"] == "emitted"
    ]
    relevant_outcomes = [
        r for r in outcomes if any(w["call"].startswith(r["warning_id"]) for w in relevant_warnings)
    ]
    incomplete = [r for r in ordinary if r["duration"] is None]
    stale = [r for r in incomplete if now - r["started"] > 300]
    incomplete_tests = [r for r in incomplete if r["detected"]]
    stale_tests = [r for r in stale if r["detected"]]
    if not current:
        verdict = "The old report cannot tell us whether the hook helps."
        next_step = "The corrected recorder is installed. Collect a normal coding session before judging its effect."
    elif not relevant_warnings:
        verdict = "No useful evidence of improvement yet."
        next_step = (
            "Investigate the missing test completions before trusting test timing totals."
            if stale_tests
            else "Review the expensive repetitions below; none has a recorded warning."
            if loops
            else "Keep collecting normal coding work. There has not been a completed slow-loop warning to evaluate."
        )
    else:
        counts = followup_counts(relevant_outcomes)
        verdict = (
            f"{len(relevant_warnings)} warnings. First follow-ups: {counts.get('passed', 0)} passed "
            f"({counts.get('shorter_passed', 0)} shorter), {counts.get('failed', 0)} failed or errored "
            f"({counts.get('shorter_failed', 0)} shorter), {counts.get('unknown_exit', 0)} had unknown exits, "
            f"{counts.get('pending', 0)} are pending, and {counts.get('no_followup', 0)} had no detected follow-up. "
            "Influence is unproven."
        )
        next_step = "Review the before/after examples below to decide whether the warning was useful."
    return {
        "verdict": verdict,
        "next_step": next_step,
        "completed_tests": len(tests),
        "slow_tests": len(slow),
        "warnings": len(relevant_warnings),
        "loops": loops[:10],
        "detection_fixes": review_items[:10],
        "followups": relevant_outcomes,
        "followup_results": followup_counts(relevant_outcomes),
        "legacy_records": len(commands) - len(current),
        "self_check_records": len(current) - len(ordinary),
        "incomplete": len(incomplete),
        "stale": len(stale),
        "incomplete_tests": len(incomplete_tests),
        "incomplete_other": len(incomplete) - len(incomplete_tests),
        "test_seconds": sum(r["duration"] for r in tests),
        "collection_since": min((r["started"] for r in current), default=None),
        "thresholds": thresholds,
    }


def percentile(values, fraction):
    return round(sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)], 3) if values else None


def read_data(directory):
    path = directory / "timings.sqlite3"
    data = {
        "command_log": [],
        "warning_log": [],
        "feedback": [],
        "completion_recovery": [],
        "completion_checks": [],
        "command_classifications": [],
        "history_cursors": [],
        "monitor_runs": [],
        "monitor_warnings": [],
        "launcher_advice": [],
    }
    storage_error = None
    if path.exists():
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
                db.row_factory = sqlite3.Row
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table in data:
                    if table in tables:
                        data[table] = [dict(r) for r in db.execute("SELECT * FROM " + table)]
        except sqlite3.Error as exc:
            storage_error = type(exc).__name__
    data["storage_error"] = storage_error
    health = []
    for name in ("health.previous.jsonl", "health.jsonl"):
        path = directory / name
        if path.exists():
            for line in path.read_text().splitlines():
                try:
                    health.append(json.loads(line))
                except ValueError:
                    continue
    for path in sorted((directory / "health-errors").glob("*.json")):
        try:
            health.append(json.loads(path.read_text()))
        except (OSError, ValueError):
            continue
    data["health"] = health
    return data


def runtime_recheck(rows, original, warning):
    """Replay the threshold alone, without issuing a warning or changing history."""
    cfg = json.loads(warning["thresholds"])
    # The older receipts omitted the per-command minimum.
    if original.get("completion_source") != "runtime_history" or original["duration"] is None:
        return None
    if "count_min_seconds" not in cfg:
        if warning.get("version") != "3.5":
            return None
        cfg["count_min_seconds"] = 15
    end = original["finished"]
    tests = [
        r
        for r in rows
        if r["detected"]
        and r["version"].startswith("3.")
        and r.get("finished") is not None
        and (warning["at"] if warning.get("version") == "3.7" else end) - cfg["window_seconds"]
        <= r["finished"]
        <= end
    ]
    if any(r.get("completion_source") != "runtime_history" or r["duration"] is None for r in tests):
        return None
    repeat, cumulative, _, counted = telemetry.test_thresholds(
        [(r["fingerprint"], r["duration"]) for r in tests],
        original["fingerprint"],
        original["duration"],
        cfg,
    )
    return {
        "meets_threshold": repeat or cumulative,
        "counted_seconds": round(sum(s for _, s in counted), 2),
        "commands": len(counted),
        "minimum_seconds": cfg["count_min_seconds"],
        "assumed_minimum": "count_min_seconds" not in json.loads(warning["thresholds"]),
    }


def build_report(data, days=7, now=None):
    now = time.time() if now is None else now
    cutoff = now - days * 86400
    commands = []
    for source in data["command_log"]:
        if source["started"] < cutoff:
            continue
        row = dict(source)
        if row.get("completion_source") != "runtime_history" or row["status"] != "completed":
            # Old databases stored callback latency in duration. Preserve it
            # only in the diagnostics column, never in a performance statistic.
            if row.get("callback_duration") is None:
                row["callback_duration"] = row.get("duration")
            row["duration"] = None
        commands.append(row)
    warnings = [r for r in data["warning_log"] if r["at"] >= cutoff]
    feedback = [r for r in data["feedback"] if r["at"] >= cutoff]
    health = [r for r in data["health"] if r["at"] >= cutoff]
    completed = [r for r in commands if r["status"] == "completed"]
    tests = [r for r in completed if r["detected"] and r["duration"] is not None]
    emitted = [r for r in warnings if r["disposition"] == "emitted"]
    by_call = {r["call"]: r for r in commands}
    scoped = defaultdict(list)
    for row in commands:
        scoped[row["scope"]].append(row)
    for rows in scoped.values():
        rows.sort(key=lambda r: r["started"])

    outcomes = []
    for warning in emitted:
        original = by_call.get(warning["call"])
        if original is None:
            continue
        window = json.loads(warning["thresholds"])["window_seconds"]
        following = [
            r
            for r in scoped[warning["scope"]]
            if warning["at"] < r["started"] <= warning["at"] + window
        ]
        next_test = next((r for r in following if r["detected"]), None)
        item = {
            "warning_id": warning["call"][:16],
            "at": warning["at"],
            "reason": warning["reason"],
            "next_command_detected": bool(following[0]["detected"]) if following else None,
            "next_command_shape": following[0]["shape"] if following else None,
            "original_seconds": original["duration"],
            "next_test_seconds": None,
            "project": original.get("project_name"),
            "original_command": original.get("display"),
            "next_command": next_test.get("display") if next_test else None,
        }
        if next_test is None:
            item["outcome"] = (
                "awaiting_followup" if now < warning["at"] + window else "no_detected_test_in_window"
            )
        else:
            item["next_test_id"] = next_test["fingerprint"][:16]
            item["next_test_seconds"] = next_test["duration"]
            same = next_test["fingerprint"] == original["fingerprint"]
            item["outcome"] = "same_command" if same else "different_command"
            item["selection_hint_added"] = (
                not same
                and original["selection"] == "unspecified"
                and next_test["selection"] in {"filtered", "file_target"}
            )
            a, b = original.get("selection_signature"), next_test.get("selection_signature")
            item["target_change"] = (
                "changed" if a and b and a != b else "same" if a and b else "unknown"
            )
            item["target_evidence"] = "hashed_selection" if a and b else "historical_summary"
            if not (a and b):
                targets = lambda r: set(
                    re.findall(r"\b[\w.-]+\.(?:py|js|ts|tsx|go|rs)\b", r.get("display") or "")
                )
                before, after = targets(original), targets(next_test)
                if before and after and before != after:
                    item["target_change"] = "changed_named_targets"
            item["timing_basis"] = (
                "runtime"
                if original.get("completion_source")
                == next_test.get("completion_source")
                == "runtime_history"
                else "includes_callback_timing"
            )
            item["shorter_followup"] = (
                next_test["duration"] < original["duration"]
                if next_test["duration"] is not None and original["duration"] is not None
                else None
            )
            item["next_test_status"] = next_test["status"]
            item["next_test_exit_code"] = next_test["exit_code"]
        item["runtime_recheck"] = runtime_recheck(scoped[warning["scope"]], original, warning)
        item["result"] = test_result(item)
        item["shorter_passed"] = item["result"] == "passed" and item.get("shorter_followup") is True
        if item["result"] == "failed":
            later = next(
                (
                    r
                    for r in following
                    if r["detected"]
                    and r["started"] > next_test["started"]
                    and r["status"] == "completed"
                    and r["duration"] is not None
                    and r["exit_code"] == 0
                ),
                None,
            )
            if later:
                item["later_passing_check"] = {
                    "command": later.get("display"),
                    "seconds": later["duration"],
                    "started": later["started"],
                    "exit_code": 0,
                }
        outcomes.append(item)

    groups = defaultdict(list)
    for row in commands:
        groups[(row["project"], row["fingerprint"])].append(row)
    manual = {r["identifier"]: r["label"] for r in feedback if r["subject"] == "command"}
    ranked, candidates = [], []
    for (project, fingerprint), rows in groups.items():
        done = [r for r in rows if r["duration"] is not None]
        seconds = sum(r["duration"] for r in done)
        item = {
            "command_id": fingerprint[:16],
            "project_id": project[:12],
            "shape": rows[-1]["shape"],
            "runner": rows[-1]["runner"],
            "runs": len(rows),
            "completed": len(done),
            "total_seconds": round(seconds, 3),
            "max_seconds": round(max((r["duration"] for r in done), default=0), 3),
            "manual_label": manual.get(fingerprint),
        }
        if any(r["detected"] for r in rows):
            if done:
                ranked.append(item)
        elif any(r.get("category") == "monitoring" for r in rows):
            continue
        elif any(r["candidate"] or r["parse_error"] for r in rows) or any(
            (r["duration"] or 0) >= 60 for r in rows
        ):
            item["review_reason"] = (
                "parse_error"
                if any(r["parse_error"] for r in rows)
                else "test_like_syntax"
                if any(r["candidate"] for r in rows)
                else "slow_unrecognized_command"
            )
            candidates.append(item)
    ranked.sort(key=lambda r: r["total_seconds"], reverse=True)
    candidates.sort(key=lambda r: (r["manual_label"] != "not_test", r["total_seconds"]), reverse=True)

    daily = defaultdict(lambda: {"commands": 0, "detected_tests": 0, "test_seconds": 0, "warnings": 0})
    for row in commands:
        date = datetime.fromtimestamp(row["started"], TZ).date().isoformat()
        daily[date]["commands"] += 1
        if row["detected"]:
            daily[date]["detected_tests"] += 1
            daily[date]["test_seconds"] += row["duration"] or 0
    for row in emitted:
        date = datetime.fromtimestamp(row["at"], TZ).date().isoformat()
        daily[date]["warnings"] += 1
    for values in daily.values():
        values["test_seconds"] = round(values["test_seconds"], 3)
    durations = [r["duration"] for r in tests]
    overhead = [r["processing_ms"] for r in health]
    monitor_config = dict(monitoring.DEFAULTS)
    try:
        configured = json.loads((ROOT / "settings.json").read_text())
        monitor_config.update(
            {
                k: v
                for k, v in configured.items()
                if k in monitor_config and type(v) in {int, float} and v > 0
            }
        )
    except (OSError, ValueError):
        pass
    launcher_advice = []
    all_commands = {row["call"]: row for row in data["command_log"]}
    for row in data.get("launcher_advice", []):
        parent = all_commands.get(row["call"])
        if cutoff <= row["at"] <= now and parent is not None:
            launcher_advice.append(
                {
                    **row,
                    "project": parent.get("project_name"),
                    "command": parent.get("display"),
                    "status": parent["status"],
                    "exit_code": parent.get("exit_code"),
                }
            )
    return {
        "report_schema_version": 10,
        "classifications": data.get("command_classifications", []),
        "launcher_advice": launcher_advice,
        "monitoring": monitoring.summarize(data, commands, monitor_config),
        "completion_tracking": {
            "recovered_completions": sum(
                r["call"] in by_call for r in data.get("completion_recovery", [])
            ),
            "runtime_confirmed": sum(r.get("completion_source") == "runtime_history" for r in commands),
            "callback_only": sum(
                r["status"] == "completed" and r.get("completion_source") != "runtime_history"
                for r in commands
            ),
            "history_errors": sorted(
                {r["error"] for r in data.get("history_cursors", []) if r.get("error")}
            ),
            "recovery_events": [r for r in data.get("completion_recovery", []) if r["call"] in by_call],
            "unresolved": [
                {
                    "call": r["call"],
                    "project": r.get("project_name"),
                    "command": r.get("display"),
                    "state": next(
                        (
                            c["state"]
                            for c in data.get("completion_checks", [])
                            if c["call"] == r["call"]
                        ),
                        "not_checked",
                    ),
                    "test": bool(r["detected"]),
                }
                for r in commands
                if r["status"] in {"started", "missing_start", "invalid_clock"}
            ],
        },
        "assessment": actionable_review(commands, warnings, outcomes, now),
        "generated_at": datetime.fromtimestamp(now, TZ).isoformat(),
        "days": days,
        "timezone": str(TZ),
        "summary": {
            "commands_observed": len(commands),
            "completed_commands": len(completed),
            "detected_tests": sum(r["detected"] for r in commands),
            "completed_tests": len(tests),
            "test_seconds": round(sum(durations), 3),
            "test_median_seconds": percentile(durations, 0.5),
            "test_p95_seconds": percentile(durations, 0.95),
            "warnings_emitted": len(emitted),
            "warnings_suppressed_by_cooldown": sum(r["disposition"] == "cooldown" for r in warnings),
            "warnings_observed_only": sum(r["disposition"] == "observe_only" for r in warnings),
            "started_without_completion": sum(r["status"] == "started" for r in commands),
            "missing_start": sum(r["status"] == "missing_start" for r in commands),
            "invalid_clock": sum(r["status"] == "invalid_clock" for r in commands),
            "parse_errors": sum(r["parse_error"] for r in commands),
            "known_failed_commands": sum(
                r["exit_code"] is not None and r["exit_code"] != 0 for r in commands
            ),
            "unknown_exit_codes": sum(r["exit_code"] is None for r in completed),
        },
        "hook_health": {
            "callbacks_logged": len(health),
            "errors": sum(r["status"] != "ok" for r in health),
            "current_version_errors": sum(
                r["status"] != "ok" and r["version"].startswith("3.") for r in health
            ),
            "previous_version_errors": sum(
                r["status"] != "ok" and not r["version"].startswith("3.") for r in health
            ),
            "storage_error": data.get("storage_error"),
            "processing_p50_ms": percentile(overhead, 0.5),
            "processing_p95_ms": percentile(overhead, 0.95),
            "processing_max_ms": max(overhead, default=None),
            "error_types": dict(
                Counter(r["error_type"] or r["status"] for r in health if r["status"] != "ok")
            ),
        },
        "followup_summary": dict(Counter(r["outcome"] for r in outcomes)),
        "followups": outcomes,
        "warning_decisions": warnings,
        "commands": commands,
        "expensive_tests": ranked[:50],
        "detection_review_queue": candidates[:50],
        "daily": [{"date": date, **values} for date, values in sorted(daily.items())],
        "feedback": feedback,
        "collection_modes": dict(Counter(r["mode"] for r in commands)),
        "limitations": [
            "Warnings emitted are not proof that the agent read or followed them.",
            "Follow-ups are observational: shorter or more targeted commands do not establish time saved or equivalent coverage.",
            "No detected test in the follow-up window is inconclusive; the task may have ended or detection may have missed a command.",
            "Selection hints are syntax heuristics, not measured test scope. Parallel runs can overlap; summed durations are not elapsed task time.",
            "A follow-up is a command started after the warning, within the same session/directory and configured window; already-running commands are excluded.",
            "Detection review candidates require human labels; no precision/recall or causal improvement rate is claimed.",
            "Health records measure handler processing before health-log append; interpreter startup and killed/uninvoked hooks are not included.",
            "Retention is bounded; empty data does not prove hook activation. Older pre-telemetry timing records are not backfilled.",
        ],
    }


def render_html(report):
    def esc(value):
        return html.escape(str(value if value is not None else "Unknown"))

    def duration(value):
        if value is None:
            return "Runtime unconfirmed"
        return f"{value / 60:.1f} min" if value >= 60 else f"{value:.1f} sec"

    def table(rows):
        if not rows:
            return ""
        fields = list(rows[0])
        head = "".join("<th>" + esc(key) + "</th>" for key in fields)
        body = "".join(
            "<tr>" + "".join("<td>" + esc(row.get(key)) + "</td>" for key in fields) + "</tr>"
            for row in rows
        )
        return (
            "<div class='scroll'><table><thead><tr>"
            + head
            + "</tr></thead><tbody>"
            + body
            + "</tbody></table></div>"
        )

    def section(title, content):
        return "<section><h2>" + esc(title) + "</h2>" + content + "</section>" if content else ""

    a, monitor, health = report["assessment"], report["monitoring"], report["hook_health"]
    tracking = report["completion_tracking"]

    def when(timestamp):
        return datetime.fromtimestamp(timestamp, TZ).strftime("%b %d, %I:%M %p")

    warning_rows = []

    def add_warning(time, project, command, reason, outcome):
        warning_rows.append(
            (
                time,
                {
                    "Time (Eastern)": when(time),
                    "Project": project,
                    "Command": command,
                    "Why it fired": reason,
                    "What followed": outcome,
                },
            )
        )

    completed_followups = 0
    for row in a["followups"]:
        if row.get("next_test_status") == "completed":
            completed_followups += 1
        if row.get("next_command"):
            after = (
                f"{row['next_command']} · {duration(row['next_test_seconds'])} · {result_label(row)}"
            )
            if row.get("later_passing_check"):
                later = row["later_passing_check"]
                after += f" · Later passed: {later['command']} ({duration(later['seconds'])})"
        elif row["outcome"] == "awaiting_followup":
            after = "Waiting for a later test"
        else:
            after = "No later test detected in the follow-up window"
        reason = {
            "repeat": "Same slow check repeated",
            "cumulative": "Several tests accumulated enough runtime",
            "repeat_and_cumulative": "Repeated slow check and accumulated test time",
        }[row["reason"]]
        add_warning(
            row["at"],
            row["project"],
            row["original_command"],
            reason + f" · triggering run {duration(row['original_seconds'])}",
            after,
        )
    for row in monitor["advisories"]:
        reason = f"{row['prior_windows']} earlier long monitoring window(s)"
        if row["requested_seconds"] is not None:
            reason += f" · requested {duration(row['requested_seconds'])}"
        after = duration(row["observed_seconds"])
        if row["exit_code"] is not None:
            after += f" · exit {row['exit_code']}"
        add_warning(row["at"], row["project"], row["script"], reason, after)
    for row in report.get("launcher_advice", []):
        if row["disposition"] == "emitted":
            after = "Launcher completion pending"
            if row.get("status") == "completed":
                after = "Launcher completed"
                if row.get("exit_code") is not None:
                    after += f" · exit {row['exit_code']}"
            add_warning(
                row["at"],
                row["project"],
                row.get("command") or row["runner"],
                f"{row['runner']} inside launcher had run for {duration(row['child_seconds'])}",
                after,
            )
    warning_rows.sort(key=lambda pair: pair[0], reverse=True)
    warnings = len(warning_rows)
    warning_table = (
        table([row for _, row in warning_rows]) or "<p>No warnings issued during this period.</p>"
    )
    warning_section = (
        "<section id='warnings'><h2>Warnings issued ("
        + str(warnings)
        + ")</h2>"
        + warning_table
        + "</section>"
    )
    warning_section += (
        "<section><h2>What followed the test warnings</h2><p>"
        + esc(a["verdict"])
        + "</p><p>Changed targets do not prove narrower scope or sufficient coverage. Shorter runs do not establish time saved.</p></section>"
    )

    cards = [
        ("Confirmed test runtimes", a["completed_tests"], "tests"),
        ("Repeated test groups", len(a["loops"]), "repeats"),
        ("Long monitoring windows", monitor["long_windows"], "windows"),
        ("Warnings issued", warnings, "warnings"),
    ]
    tests = sorted(
        (
            r
            for r in report["commands"]
            if r["version"].startswith("3.")
            and r.get("project_name")
            not in {"slow-tests", "observability", "handoff-review", "early-review"}
            and r["status"] == "completed"
            and r["duration"] is not None
            and r["detected"]
        ),
        key=lambda r: r["started"],
        reverse=True,
    )
    test_rows = [
        {
            "Time (Eastern)": when(r["started"]),
            "Project": r.get("project_name"),
            "Test command": r.get("display"),
            "Duration": duration(r["duration"]),
            "Result": result_label(
                {"next_test_status": r["status"], "next_test_exit_code": r["exit_code"]}
            ),
        }
        for r in tests
    ]
    loops = [
        {
            "Project": r["project"],
            "Command": r["command"],
            "Evidence": f"{r['runs']} runs · {duration(r['seconds'])}",
            "Next step": r["action"],
        }
        for r in a["loops"]
    ]
    by_project = defaultdict(list)
    for row in monitor["windows"]:
        by_project[row["project"]].append(row)
    monitor_summary = [
        {
            "Project": project,
            "Windows": len(rows),
            "Longest observed": duration(max((r["observed_seconds"] for r in rows), default=0)),
            "Most recent": datetime.fromtimestamp(max(r["started"] for r in rows), TZ).strftime(
                "%b %d %H:%M"
            ),
        }
        for project, rows in sorted(
            by_project.items(), key=lambda item: max(r["started"] for r in item[1]), reverse=True
        )
    ]
    monitor_section = section(
        "Repeated long monitoring",
        table(monitor_summary)
        + (
            "<p class='muted'>Parallel watchers are grouped. Duration alone does not establish wasted time.</p>"
            if monitor_summary
            else ""
        ),
    )

    # Keep troubleshooting evidence available without turning it into repeated alerts.
    diagnostic = [
        {"Measure": "Current recorder errors", "Value": health["current_version_errors"]},
        {"Measure": "Older records excluded", "Value": a["legacy_records"]},
        {"Measure": "Hook development commands excluded", "Value": a["self_check_records"]},
        {"Measure": "Completions recovered", "Value": tracking["recovered_completions"]},
        {"Measure": "Commands without confirmed timing", "Value": a["incomplete"]},
        {
            "Measure": "Warnings without a completed test follow-up",
            "Value": max(0, a["warnings"] - completed_followups),
        },
        {
            "Measure": "Handler processing, 95th percentile",
            "Value": str(health["processing_p95_ms"]) + " ms",
        },
    ]
    grouped_fixes = {}
    for r in a["detection_fixes"]:
        command = re.sub(r" \(\+ \d+ other commands\)$", "", r["command"] or "Unknown")
        key = (r["project"], command)
        item = grouped_fixes.setdefault(
            key, {"Project": r["project"], "Command": command, "Records": 0, "Longest": 0}
        )
        item["Records"] += 1
        item["Longest"] = max(item["Longest"], r["seconds"])
    fixes = [{**r, "Longest": duration(r["Longest"])} for r in grouped_fixes.values()]
    monitor_rows = [
        {
            "Started": datetime.fromtimestamp(r["started"], TZ).strftime("%b %d %H:%M"),
            "Project": r["project"],
            "Monitors": r["scripts"],
            "Observed": duration(r["observed_seconds"])
            if r["completed_commands"]
            else "Completion not recorded",
        }
        for r in monitor["windows"]
    ]
    details = "<details><summary>Supporting records and collection health</summary>" + table(diagnostic)
    if a["incomplete"]:
        details += "<p>Unfinished commands are not counted as zero-second runs.</p>"
    if tracking.get("unresolved"):
        details += "<h3>Unresolved command records</h3>" + table(
            [
                {
                    "Project": r["project"],
                    "Command": r["command"],
                    "Evidence": r["state"].replace("_", " "),
                }
                for r in tracking["unresolved"]
            ]
        )
    if fixes:
        details += "<h3>Detection review candidates</h3>" + table(fixes)

    details += "<p><a href='latest.json'>Detailed data</a> includes historical records and warning decisions.</p></details>"
    alerts = []
    if health["storage_error"]:
        alerts.append("Recording needs attention: " + str(health["storage_error"]))
    if tracking["history_errors"]:
        alerts.append("Completion tracking needs attention: " + ", ".join(tracking["history_errors"]))
    if a["incomplete_tests"]:
        alerts.append(str(a["incomplete_tests"]) + " tests have no confirmed runtime.")
    alert_html = "".join("<p class='notice'>" + esc(x) + "</p>" for x in alerts)
    period = "Last 24 hours" if report["days"] == 1 else f"Last {report['days']} days"
    updated = datetime.fromisoformat(report["generated_at"]).strftime("%b %d, %Y at %I:%M %p %Z")
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Iteration review</title><style>"
        + "\n*{box-sizing:border-box}body{font:16px/1.55 system-ui,sans-serif;margin:0;background:#f4f6f9;color:#1e2b3a}main{max-width:1040px;margin:48px auto;padding:0 24px}h1{font-size:34px;line-height:1.2;letter-spacing:-.8px;margin:12px 0}h2{font-size:21px;margin:0 0 10px}.muted{color:#657184;font-size:14px}.hero{padding:28px;border:1px solid #cbd9e6;border-radius:16px;background:#eaf1f8;margin:24px 0}.hero h2{font-size:25px}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:24px 0}.card{padding:18px;border:1px solid #dce2e9;border-radius:12px;background:white}.card strong{display:block;font-size:28px;margin-top:8px}.card span{font-size:13px;color:#586779}section,details{margin:18px 0;background:white;padding:24px;border:1px solid #dce2e9;border-radius:12px}p{max-width:85ch;margin:8px 0}.notice{border-left:3px solid #b88635;padding:8px 14px;color:#66502d;background:#fff9ed;margin:16px 0}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;vertical-align:top;padding:12px 8px;border-bottom:1px solid #e3e8ee;overflow-wrap:anywhere}th{color:#586779;font-size:12px;text-transform:uppercase}td:nth-child(2){max-width:300px}summary{cursor:pointer;font-weight:600}a{color:#165b94}footer{font-size:13px;color:#657184;padding:12px 0 32px}@media(max-width:650px){main{margin:24px auto;padding:0 16px}.cards{grid-template-columns:repeat(2,1fr)}h1{font-size:28px}section,.hero,details{padding:18px}}\n"
        + "</style></head><body><main>"
        "<div class='muted'>ITERATION REVIEW</div><h1>Are the warnings helping?</h1><p class='muted'>"
        + esc(period)
        + " · Updated "
        + esc(updated)
        + "</p>"
        + alert_html
        + ("<p>No command data has been collected yet.</p>" if not report["commands"] else "")
        + "<div class='cards'>"
        + "".join(
            f"<a class='card' href='#{target}'><span>{esc(label)}</span><strong>{value}</strong></a>"
            for label, value, target in cards
        )
        + "</div>"
        + warning_section
        + "<section id='repeats'><h2>Repeated test groups</h2>"
        + (
            table(loops)
            or "<p>No identical slow test command repeated within the configured window.</p>"
        )
        + "</section>"
        + "<div id='windows'>"
        + monitor_section
        + (
            "<details><summary>See individual monitoring windows</summary>"
            + table(monitor_rows)
            + "</details>"
            if monitor_rows
            else "<p>No long monitoring windows recorded.</p>"
        )
        + "</div>"
        + "<section id='tests'><h2>Confirmed test runtimes</h2><details><summary>See all "
        + str(len(test_rows))
        + " commands</summary>"
        + table(test_rows)
        + "</details></section>"
        + details
        + "<footer>Refresh with “Review performance.command”. Older recorder data and hook development checks are excluded from the main assessment. Raw logs remain available for review.</footer></main></body></html>"
    )


def label_feedback(directory, subject, prefix, label):
    allowed = {
        "command": {"missed_test", "not_test", "correct_test", "false_positive"},
        "warning": {"helpful", "not_helpful", "required_verification"},
    }
    if label not in allowed[subject]:
        raise ValueError(
            "Unsupported label for " + subject + "; use " + ", ".join(sorted(allowed[subject]))
        )
    if not 8 <= len(prefix) <= 64 or any(c not in "0123456789abcdef" for c in prefix):
        raise ValueError("Use an 8–64 character ID prefix from the report.")
    path = directory / "timings.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db, db:
        field, table = (
            ("fingerprint", "command_log") if subject == "command" else ("call", "warning_log")
        )
        matches = db.execute(
            "SELECT DISTINCT " + field + " FROM " + table + " WHERE " + field + " LIKE ?",
            (prefix + "%",),
        ).fetchall()
        if (
            subject == "warning"
            and db.execute("SELECT 1 FROM sqlite_master WHERE name='monitor_warnings'").fetchone()
        ):
            matches = sorted(
                set(
                    matches
                    + db.execute(
                        "SELECT call FROM monitor_warnings WHERE call LIKE ?", (prefix + "%",)
                    ).fetchall()
                )
            )
        if (
            subject == "warning"
            and db.execute("SELECT 1 FROM sqlite_master WHERE name='launcher_advice'").fetchone()
        ):
            matches = sorted(
                set(
                    matches
                    + db.execute(
                        "SELECT call FROM launcher_advice WHERE call LIKE ?", (prefix + "%",)
                    ).fetchall()
                )
            )
        if len(matches) != 1:
            raise ValueError("ID must match exactly one stored " + subject + ".")
        db.execute(
            "INSERT OR REPLACE INTO feedback VALUES (?, ?, ?, ?)",
            (subject, matches[0][0], label, time.time()),
        )


def repair_state(directory, codex_home=None):
    path = directory / "timings.sqlite3"
    if not path.exists():
        return {"recovered": 0, "sessions": 0, "errors": []}
    import reconcile
    import telemetry
    import classification

    try:
        with closing(sqlite3.connect(path, timeout=1)) as db:
            telemetry.initialize(db)
            reconcile.initialize(db)
            monitoring.initialize(db)
            result = reconcile.all_sessions(db, codex_home)
            with db:
                config = dict(monitoring.DEFAULTS)
                try:
                    values = json.loads((ROOT / "settings.json").read_text())
                    config.update(
                        {
                            k: v
                            for k, v in values.items()
                            if k in config and type(v) in {int, float} and v > 0
                        }
                    )
                except (OSError, ValueError):
                    pass
                monitoring.backfill(db, config)
                classification.backfill(db, time.time())
            return result
    except sqlite3.Error as exc:
        return {"recovered": 0, "sessions": 0, "errors": [type(exc).__name__]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=ROOT / "state")
    sub = parser.add_subparsers(dest="action", required=True)
    report = sub.add_parser("report")
    report.add_argument("--days", type=int, default=7)
    report.add_argument("--output-dir", type=Path, default=ROOT / "reports")
    label = sub.add_parser("label")
    label.add_argument("subject", choices=("command", "warning"))
    label.add_argument("id")
    label.add_argument("label")
    args = parser.parse_args()
    try:
        if args.action == "label":
            label_feedback(args.state_dir.resolve(), args.subject, args.id, args.label)
            print("Saved review label; regenerate the report to include it.")
            return
        if not 1 <= args.days <= 365:
            raise ValueError("--days must be between 1 and 365")
        repair = repair_state(args.state_dir.resolve())
        result = build_report(read_data(args.state_dir.resolve()), args.days)
        result["completion_tracking"]["refresh_reconciliation"] = repair
        if repair.get("errors"):
            result["completion_tracking"]["history_errors"] = sorted(
                set(result["completion_tracking"]["history_errors"] + repair["errors"])
            )
        args.output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name, content in (
            ("latest.json", json.dumps(result, indent=2)),
            ("latest.html", render_html(result)),
        ):
            path = args.output_dir / name
            path.write_text(content + "\n")
            path.chmod(0o600)
            print(path)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, "Review failed: " + str(exc) + "\n")


if __name__ == "__main__":
    main()
