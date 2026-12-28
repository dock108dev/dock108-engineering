#!/usr/bin/env python3
"""Advisory Codex test-loop feedback. Standard library only; never blocks tools."""

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import sys
import time

import telemetry
import shell_commands
import reconcile
import monitoring
import launched_tests
import classification

ROOT = Path(__file__).resolve().parent
DEFAULTS = {
    "slow_seconds": 60,
    "repeat_count": 2,
    "window_seconds": 1800,
    "cumulative_seconds": 300,
    "cumulative_min_runs": 3,
    "count_min_seconds": 15,
    "cooldown_seconds": 180,
    "retention_seconds": 604800,
    "telemetry_retention_days": 30,
    "max_log_rows": 20000,
    "advisory_mode": "warn",
    **monitoring.DEFAULTS,
    **launched_tests.DEFAULTS,
}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def runner(tokens, depth=0):
    """Recognize actual test invocations, never execute or expand shell input."""
    if not tokens or depth > 4:
        return None
    while tokens and (
        re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0])
        or tokens[0] in {"env", "time", "command", "exec"}
    ):
        tokens = tokens[1:]
    if not tokens:
        return None
    name = Path(tokens[0]).name
    args = tokens[1:]
    if name in {"bash", "sh", "zsh"} and len(args) >= 2 and args[0] in {"-c", "-lc"}:
        return identify(args[1], depth + 1)
    if name in {"uv", "poetry", "pipenv"} and args and args[0] == "run":
        return runner(args[1:], depth + 1)
    if re.fullmatch(r"python(?:\d+(?:\.\d+)*)?", name):
        if len(args) >= 2 and args[0] == "-m" and args[1] in {"pytest", "unittest"}:
            return args[1]
    if name in {"pytest", "py.test", "jest", "vitest", "mocha", "tox"}:
        return name
    if name in {"npx", "bunx"} and args:
        return runner(args, depth + 1)
    if name == "playwright" and args and args[0] == "test":
        return "playwright test"
    if name in {"npm", "pnpm", "yarn", "bun"}:
        script = (
            args[1] if len(args) > 1 and args[0] in {"run", "run-script"} else (args[0] if args else "")
        )
        if re.match(r"^(test|tests)(?:$|[:_-])", script):
            return name + " test"
        if args and args[0] == "exec":
            return runner(args[1:], depth + 1)
    if name in {"go", "cargo", "dotnet", "swift"} and args and args[0] == "test":
        return name + " test"
    if name == "node" and "--test" in args:
        return "node --test"
    if name == "make" and any(re.match(r"^(test|tests)(?:$|[-_:])", arg) for arg in args):
        return "make test"
    if name == "xcodebuild" and "test" in args:
        return "xcodebuild test"
    return None


def identify(command, depth=0):
    for segment in shell_commands.invocations(command, depth):
        found = runner(segment, depth)
        if found:
            return found
    return None


def settings():
    result = dict(DEFAULTS)
    path = ROOT / "settings.json"
    if path.exists():
        for key, value in json.loads(path.read_text()).items():
            if key == "advisory_mode" and value in {"warn", "observe"}:
                result[key] = value
            elif (
                key in result
                and key != "advisory_mode"
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
                and value > 0
            ):
                result[key] = value
    return result


def warning_for_call(db, call, config, now):
    row = db.execute(
        "SELECT scope, fingerprint, duration, runner, finished, detected FROM command_log "
        "WHERE call=? AND completion_source='runtime_history' AND status='completed'",
        (call,),
    ).fetchone()
    if row is None:
        return None
    scope, fingerprint, duration, label, finished, detected = row
    if (
        not detected
        or duration is None
        or finished is None
        or finished < now - config["window_seconds"]
    ):
        return None
    if db.execute("SELECT 1 FROM warning_log WHERE call=?", (call,)).fetchone():
        return None
    recent = db.execute(
        """SELECT fingerprint, duration FROM command_log
        WHERE scope=? AND detected=1 AND version LIKE '3.%' AND status='completed'
        AND completion_source='runtime_history' AND finished BETWEEN ? AND ?
        AND duration IS NOT NULL""",
        (scope, now - config["window_seconds"], finished),
    ).fetchall()
    repeat, cumulative, repeated, counted = telemetry.test_thresholds(
        recent, fingerprint, duration, config
    )
    if not (repeat or cumulative):
        return None
    reason = "repeat_and_cumulative" if repeat and cumulative else "repeat" if repeat else "cumulative"
    last = db.execute("SELECT last FROM warnings WHERE scope = ?", (scope,)).fetchone()
    if last and now - last[0] < config["cooldown_seconds"]:
        telemetry.warning(db, call, scope, now, reason, "cooldown", config)
        return None
    db.execute("INSERT OR REPLACE INTO warnings VALUES (?, ?)", (scope, now))
    disposition = "emitted" if config["advisory_mode"] == "warn" else "observe_only"
    telemetry.warning(db, call, scope, now, reason, disposition, config)
    if disposition != "emitted":
        return None
    minutes = config["window_seconds"] / 60
    if repeat:
        evidence = (
            f"The same {label} command completed {len(repeated)} slow runs, "
            f"totaling {sum(repeated):.0f}s in the last {minutes:g} minutes "
            f"(latest {duration:.0f}s)."
        )
    else:
        unique = len({key for key, _ in counted})
        evidence = (
            f"{len(counted)} test commands ({unique} distinct) accumulated {sum(sec for _, sec in counted):.0f}s "
            f"in {minutes:g} minutes. Runs can overlap."
        )
    return (
        evidence + " Check what changed before rerunning. "
        "Preserve repository-required checks and final verification."
    )


def confirmed_advice(db, scope, config, now, phase, activated):
    # A report refresh can reconcile a callback after the hook has returned.
    # Revisit eligible commands at the next boundary in this session and cwd.
    # Newest first, so late results cannot take precedence over newer work.
    messages = []
    rows = db.execute(
        """
        SELECT c.call, c.detected FROM command_log c
        LEFT JOIN monitor_runs m ON m.call=c.call
        WHERE c.scope=? AND c.version=? AND c.started>=?
          AND c.completion_source='runtime_history' AND c.status='completed'
          AND c.finished BETWEEN ? AND ? AND (
            (c.detected=1 AND c.duration>=? AND NOT EXISTS
                (SELECT 1 FROM warning_log w WHERE w.call=c.call))
            OR (m.call IS NOT NULL AND c.duration>=? AND NOT EXISTS
                (SELECT 1 FROM monitor_warnings w WHERE w.call=c.call)))
        ORDER BY c.finished DESC, c.call
    """,
        (
            scope,
            telemetry.VERSION,
            activated,
            now - config["window_seconds"],
            now,
            min(config["count_min_seconds"], config["slow_seconds"]),
            config["monitor_long_seconds"],
        ),
    ).fetchall()
    for key, is_test in rows:
        message = (
            warning_for_call(db, key, config, now)
            if is_test
            else monitoring.advisory(db, key, config, now, phase, proposal=False)
        )
        if message:
            messages.append(message)
    return "\n\n".join(messages)


def process(event, state_dir, config, now=None, monotonic=None):
    kind = event.get("hook_event_name")
    if kind not in {"PreToolUse", "PostToolUse"} or event.get("tool_name") != "Bash":
        return None
    session, call = event.get("session_id"), event.get("tool_use_id")
    tool_input = event.get("tool_input", {})
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not all(isinstance(v, str) and v for v in (session, call, command)):
        return None
    try:
        label = identify(command)
    except ValueError:
        label = None
    description = telemetry.describe(command, label)
    monitor = monitoring.identify(command) if not label else None
    now = time.time() if now is None else now
    monotonic = time.monotonic() if monotonic is None else monotonic
    cwd = tool_input.get("cwd") or tool_input.get("workdir") or event.get("cwd", "")
    reviewed = classification.identify(command, cwd) if not label else None
    monitor = monitor or (
        reviewed
        if reviewed and reviewed["classification"] in {"monitoring", "verification_monitor"}
        else None
    )
    if reviewed and reviewed["classification"] == "test_launcher":
        description["category"] = "test_launcher"
    description["project_name"] = telemetry.project_name(cwd)
    scope = digest(session + "\0" + str(cwd))
    # Hash token arrays: preserve quoted argument boundaries; ignore whitespace differences.
    try:
        fingerprint = digest(json.dumps(shlex.split(command), ensure_ascii=True))
    except ValueError:
        fingerprint = digest(command)
    call = digest(session + "\0" + call)
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(state_dir / "timings.sqlite3", timeout=0.15)
    try:
        if db.execute("PRAGMA journal_mode").fetchone()[0] == "delete":
            db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
                call TEXT PRIMARY KEY, scope TEXT, fingerprint TEXT,
                started REAL, clock REAL, finished REAL, duration REAL);
            CREATE INDEX IF NOT EXISTS runs_scope ON runs(scope, finished);
            CREATE TABLE IF NOT EXISTS warnings (scope TEXT PRIMARY KEY, last REAL);
        """)
        telemetry.initialize(db)
        reconcile.initialize(db)
        monitoring.initialize(db)
        launched_tests.initialize(db)
        classification.initialize(db)
        reconcile.collect(db, session, now=now)
        # Only newly completed work after this deployment can generate live advice.
        activation = db.execute(
            "SELECT value FROM telemetry_meta WHERE key='reconciliation_activated'"
        ).fetchone()
        with db:
            if activation is None:
                db.execute(
                    "INSERT OR IGNORE INTO telemetry_meta VALUES ('reconciliation_activated', ?)",
                    (now,),
                )
        # Process inspection can take hundreds of milliseconds. Do it outside
        # the command-recording write transaction so concurrent hooks can log.
        live = launched_tests.at_boundary(db, session, scope, config, now)
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM telemetry_meta WHERE key='monitoring_backfilled'"
            ).fetchone():
                monitoring.backfill(db, config)
                db.execute(
                    "INSERT OR IGNORE INTO telemetry_meta VALUES ('monitoring_backfilled', ?)", (now,)
                )
            confirmed = confirmed_advice(
                db, scope, config, now, kind, activation[0] if activation else now
            )
            recovered_message = "\n\n".join(filter(None, [confirmed, live])) or None
            telemetry.prune(db, now, config)
            db.execute("DELETE FROM launcher_advice WHERE call NOT IN (SELECT call FROM command_log)")
            db.execute("DELETE FROM launcher_scans WHERE at<?", (now - config["retention_seconds"],))
            monitoring.prune(db, now, config)
            db.execute("DELETE FROM runs WHERE started < ?", (now - config["retention_seconds"],))
            db.execute("DELETE FROM warnings WHERE last < ?", (now - config["retention_seconds"],))
            if kind == "PreToolUse":
                telemetry.start(
                    db,
                    call,
                    scope,
                    digest(str(cwd)),
                    fingerprint,
                    now,
                    monotonic,
                    label,
                    description,
                    config,
                )
                if label:
                    db.execute(
                        "INSERT OR IGNORE INTO runs VALUES (?, ?, ?, ?, ?, NULL, NULL)",
                        (call, scope, fingerprint, now, monotonic),
                    )
                monitoring.register(db, call, scope, now, monitor)
                if reviewed:
                    db.execute(
                        "INSERT OR REPLACE INTO command_classifications VALUES (?,?,?,?)",
                        (call, reviewed["classification"], reviewed["evidence"], now),
                    )
                message = monitoring.advisory(db, call, config, now, kind)
                return "\n\n".join(filter(None, [recovered_message, message])) or None
            observed = db.execute(
                "SELECT scope, fingerprint FROM command_log WHERE call=?", (call,)
            ).fetchone()
            if observed is None:
                telemetry.start(
                    db,
                    call,
                    scope,
                    digest(str(cwd)),
                    fingerprint,
                    now,
                    monotonic,
                    label,
                    description,
                    config,
                )
                db.execute(
                    "UPDATE command_log SET finished=?, status='missing_start' WHERE call=?",
                    (now, call),
                )
            elif observed == (scope, fingerprint):
                telemetry.finish(db, call, now, monotonic, event.get("tool_response"))
            return recovered_message
    finally:
        db.close()


def main():
    # Broken state/config, lock contention, and malformed input must not affect tools.
    started, event_name, status, error = time.perf_counter(), None, "ok", None
    operation, input_bytes, retries = "input_read", None, 0
    try:
        os.umask(0o077)
        raw = sys.stdin.read(1024 * 1024 + 1)
        input_bytes = len(raw.encode("utf-8"))
        if len(raw) > 1024 * 1024:
            status = "input_too_large"
            return
        operation = "input_decode"
        event = json.loads(raw)
        if not isinstance(event, dict):
            status = "invalid_input"
            return
        event_name = event.get("hook_event_name")
        operation = "record_command"
        config = settings()
        for attempt in range(3):
            try:
                message = process(event, ROOT / "state", config)
                break
            except sqlite3.OperationalError as exc:
                if (
                    getattr(exc, "sqlite_errorcode", 0) & 255
                    not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}
                    or attempt == 2
                    or time.perf_counter() - started > 0.75
                ):
                    raise
                retries += 1
                time.sleep(0.025)
        if message:
            print(json.dumps(launched_tests.output(event_name, message)))
    except Exception as exc:
        status, error = "error", exc
    finally:
        telemetry.health(
            ROOT / "state",
            started,
            event_name,
            status,
            error,
            operation=operation,
            input_bytes=input_bytes,
            retries=retries,
        )


if __name__ == "__main__":
    main()
