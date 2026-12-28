"""Advisories for repeated observation windows, separate from test warnings."""

import json
import math
from pathlib import Path
import re

import shell_commands

DEFAULTS = {
    "monitor_long_seconds": 300,
    "monitor_window_seconds": 21600,
    "monitor_pair_grace_seconds": 60,
    "monitor_cooldown_seconds": 600,
}
NAME = re.compile(r"(?:^|[_-])(watch|monitor|observe|observation|soak)(?:[_-]|$)", re.I)
FLAGS = {
    "--duration",
    "--duration-seconds",
    "--seconds",
    "--window-seconds",
    "--observe-for",
    "--soak-seconds",
}


def seconds(value):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(s|m|h)?", str(value))
    if not match:
        return None
    result = float(match[1]) * {None: 1, "s": 1, "m": 60, "h": 3600}[match[2]]
    return result if math.isfinite(result) and 0 < result <= 7 * 86400 else None


def script_name(value):
    name = Path(value).name
    if re.fullmatch(r"[\w.-]{1,100}\.(?:py|sh|js|mjs)", name) and NAME.search(Path(name).stem):
        return name
    return None


def identify(command):
    """Inspect executable/script positions only, never search arguments or code."""
    try:
        groups = shell_commands.invocations(command)
    except ValueError:
        return None
    found = []
    for group in groups:
        if [Path(group[0]).name, *group[1:3]] == ["gh", "run", "watch"]:
            found.append({"script": "gh run watch", "planned_seconds": None})
            continue
        executable = Path(group[0]).name
        index = 1 if re.fullmatch(r"python(?:\d+(?:\.\d+)*)?|bash|sh|zsh|node", executable) else 0
        if len(group) <= index:
            continue
        name = script_name(group[index])
        if not name:
            continue
        args, planned = group[index + 1 :], None
        for i, arg in enumerate(args):
            flag, separator, value = arg.partition("=")
            if flag in FLAGS:
                planned = seconds(value if separator else args[i + 1] if i + 1 < len(args) else "")
        # The observed watcher convention is SCRIPT OUTPUT_FILE DURATION_SECONDS.
        if planned is None and len(args) >= 2 and Path(args[0]).suffix in {".jsonl", ".json", ".csv"}:
            planned = seconds(args[1])
        found.append({"script": name, "planned_seconds": planned})
    # A compound call has one elapsed timer; do not add its subcommands' durations.
    return max(found, key=lambda r: r["planned_seconds"] or 0) if found else None


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS monitor_runs (
            call TEXT PRIMARY KEY,scope TEXT,started REAL,script TEXT,
            planned_seconds REAL,origin TEXT);
        CREATE INDEX IF NOT EXISTS monitor_scope ON monitor_runs(scope,started);
        CREATE TABLE IF NOT EXISTS monitor_warnings (
            call TEXT PRIMARY KEY,at REAL,phase TEXT,disposition TEXT,evidence TEXT);
        CREATE TABLE IF NOT EXISTS monitor_cooldowns (scope TEXT PRIMARY KEY,last REAL);
    """)


def register(db, call, scope, now, item):
    if not item:
        return
    db.execute(
        "INSERT OR IGNORE INTO monitor_runs VALUES (?,?,?,?,?,'command_syntax')",
        (call, scope, now, item["script"], item["planned_seconds"]),
    )
    db.execute("UPDATE command_log SET category='monitoring' WHERE call=? AND detected=0", (call,))


def backfill(db, config):
    """Classify readable, completed historical watchers; never emit past advice."""
    for call, scope, started, display in db.execute(
        """SELECT call,scope,started,display FROM command_log
        WHERE version LIKE '3.%' AND detected=0 AND status='completed' AND duration>=?
        AND call NOT IN (SELECT call FROM monitor_runs)""",
        (0,),
    ).fetchall():
        # Prior summaries preserve script basenames but not duration arguments.
        match = re.match(
            r"^(?:(?:python[\d.]*|bash|sh|zsh|node) )?([\w.-]+\.(?:py|sh|js|mjs))(?: |$)", display or ""
        )
        if match and script_name(match[1]):
            db.execute(
                "INSERT OR IGNORE INTO monitor_runs VALUES (?,?,?,?,NULL,'historical_summary')",
                (call, scope, started, match[1]),
            )
            db.execute("UPDATE command_log SET category='monitoring' WHERE call=?", (call,))


def windows(rows, grace):
    grouped = []
    for row in sorted(rows, key=lambda r: r["started"]):
        if not grouped or row["started"] - grouped[-1][0]["started"] > grace:
            grouped.append([row])
        else:
            grouped[-1].append(row)
    return grouped


def union_seconds(rows):
    intervals = []
    for row in rows:
        if row.get("finished") is not None and row.get("duration") is not None:
            # The native duration excludes delayed result collection.
            intervals.append((row["finished"] - row["duration"], row["finished"]))
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([start, end])
    return sum(end - start for start, end in merged)


def advisory(db, call, config, now, phase, *, proposal=True):
    current = db.execute(
        "SELECT scope,started,script,planned_seconds FROM monitor_runs WHERE call=?", (call,)
    ).fetchone()
    if current is None or db.execute("SELECT 1 FROM monitor_warnings WHERE call=?", (call,)).fetchone():
        return None
    scope, started, script, planned = current
    measured = db.execute(
        "SELECT duration,detected,status,completion_source FROM command_log WHERE call=?", (call,)
    ).fetchone()
    if not measured or measured[1]:
        return None
    long_seconds = config["monitor_long_seconds"]
    if proposal:
        # Only an explicit duration on the pending command is evidence of intent.
        if (
            phase != "PreToolUse"
            or measured[2] != "started"
            or planned is None
            or planned < long_seconds
        ):
            return None
        actual = None
    else:
        if (
            measured[2:] != ("completed", "runtime_history")
            or measured[0] is None
            or measured[0] < long_seconds
        ):
            return None
        actual = measured[0]
    previous = [
        dict(zip(("started", "finished", "duration", "script", "planned_seconds"), row))
        for row in db.execute(
            """SELECT m.started,c.finished,c.duration,m.script,m.planned_seconds FROM monitor_runs m
        JOIN command_log c ON c.call=m.call WHERE m.scope=? AND m.call!=? AND m.started>=?
        AND m.started<=? AND c.detected=0 AND c.status='completed' AND c.completion_source='runtime_history'
        AND c.finished<=? AND c.duration>=?""",
            (
                scope,
                call,
                now - config["monitor_window_seconds"],
                started - config["monitor_pair_grace_seconds"],
                started,
                long_seconds,
            ),
        )
    ]
    if not previous:
        return None
    groups = windows(previous, config["monitor_pair_grace_seconds"])
    evidence = {
        "script": script,
        "planned_seconds": planned,
        "actual_seconds": actual,
        "prior_windows": len(groups),
        "prior_commands": len(previous),
        "prior_completed_commands": sum(r["finished"] is not None for r in previous),
        "prior_observed_seconds": round(union_seconds(previous), 3),
        "thresholds": {key: config[key] for key in DEFAULTS},
    }
    last = db.execute("SELECT last FROM monitor_cooldowns WHERE scope=?", (scope,)).fetchone()
    disposition = (
        "cooldown"
        if last and now - last[0] < config["monitor_cooldown_seconds"]
        else "emitted"
        if config["advisory_mode"] == "warn"
        else "observe_only"
    )
    db.execute(
        "INSERT OR IGNORE INTO monitor_warnings VALUES (?,?,?,?,?)",
        (call, now, phase, disposition, json.dumps(evidence)),
    )
    if disposition != "cooldown":
        db.execute("INSERT OR REPLACE INTO monitor_cooldowns VALUES (?,?)", (scope, now))
    if disposition != "emitted":
        return None
    timing = (
        f"requests {planned / 60:g} minutes (planned)"
        if proposal
        else f"ran for {actual / 60:.1f} minutes (confirmed)"
    )
    return (
        f"{script} {timing}. {len(groups)} earlier long observation window(s) in "
        f"{config['monitor_window_seconds'] / 3600:g} hours. Check what changed, why this duration is needed "
        "and whether a focused reproduction or earlier stop suffices. Preserve required intervals. Proceed autonomously."
    )


def prune(db, now, config):
    db.execute("DELETE FROM monitor_runs WHERE call NOT IN (SELECT call FROM command_log)")
    db.execute("DELETE FROM monitor_warnings WHERE call NOT IN (SELECT call FROM command_log)")
    db.execute(
        "DELETE FROM monitor_cooldowns WHERE last<?",
        (now - config["telemetry_retention_days"] * 86400,),
    )


def summarize(data, commands, config):
    by_call = {r["call"]: r for r in commands}
    scopes = {}
    for monitor in data.get("monitor_runs", []):
        command = by_call.get(monitor["call"])
        if not command or command["detected"]:
            continue
        if (
            command.get("completion_source") != "runtime_history"
            or command["status"] != "completed"
            or (command["duration"] or 0) < config["monitor_long_seconds"]
        ):
            continue
        scopes.setdefault(monitor["scope"], []).append({**command, **monitor})
    records = []
    for rows in scopes.values():
        for group in windows(rows, config["monitor_pair_grace_seconds"]):
            planned = [r["planned_seconds"] for r in group if r["planned_seconds"] is not None]
            records.append(
                {
                    "project": group[0].get("project_name"),
                    "started": group[0]["started"],
                    "scripts": ", ".join(sorted({r["script"] for r in group})),
                    "commands": len(group),
                    "completed_commands": sum(r["finished"] is not None for r in group),
                    "observed_seconds": round(union_seconds(group), 3),
                    "requested_seconds": max(planned) if planned else None,
                    "scope": group[0]["scope"],
                }
            )
    records.sort(key=lambda r: r["started"], reverse=True)
    decisions = [r for r in data.get("monitor_warnings", []) if r["call"] in by_call]
    warnings = []
    for row in decisions:
        if row["disposition"] != "emitted":
            continue
        command = by_call[row["call"]]
        evidence = json.loads(row["evidence"])
        warnings.append(
            {
                "warning_id": row["call"][:16],
                "project": command.get("project_name"),
                "script": evidence["script"],
                "at": row["at"],
                "phase": row["phase"],
                "prior_windows": evidence["prior_windows"],
                "requested_seconds": evidence["planned_seconds"],
                "observed_seconds": command["duration"],
                "exit_code": command["exit_code"],
                "status": command["status"],
            }
        )
    return {
        "windows": records,
        "long_windows": len(records),
        "advisories_emitted": len(warnings),
        "cooldown_suppressed": sum(r["disposition"] == "cooldown" for r in decisions),
        "observe_only": sum(r["disposition"] == "observe_only" for r in decisions),
        "advisories": warnings,
        "decisions": decisions,
        "note": "Start-time grouping is heuristic. Completed overlapping durations count once per window. "
        "Requested duration is intent, not elapsed time. Reasons and adequacy of verification are not automatically scored.",
    }
