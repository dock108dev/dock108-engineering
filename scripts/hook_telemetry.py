"""Bounded, local-only evidence for reviewing the slow-test advisory."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid

import shell_commands

VERSION = "3.7"
SAFE_WORDS = set(
    "python python3 uv poetry pipenv run npm pnpm yarn bun bunx npx exec pytest py.test unittest jest vitest mocha tox playwright test tests cargo go dotnet swift node make xcodebuild bash sh zsh env time command git rg cat echo cd ls find curl wget docker compose build check lint verify coverage ci unit integration e2e -m -q -v -x --test --run --watch --watchAll --no-watch -k -t --filter --grep --testNamePattern --testPathPattern --last-failed --lf --ff".split()
)
FILTER_FLAGS = {
    "-k",
    "-t",
    "--filter",
    "--grep",
    "--testNamePattern",
    "--testPathPattern",
    "--last-failed",
    "--lf",
}
TEST_HINT = re.compile(
    r"(?:^|[/_.:\-])(tests?|pytest|vitest|jest|spec|check|verify|coverage|ci)(?:$|[/_.:\-])", re.I
)


def safe_name(value):
    name = Path(str(value)).name
    if re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", name) and not re.search(
        r"(?:sk-|ghp_|token=|secret=)", name, re.I
    ):
        return name
    return "unnamed"


def project_name(cwd):
    path = Path(str(cwd))
    for parent in [path, *list(path.parents)[:5]]:
        if (parent / ".git").exists():
            return safe_name(parent.name)
    return safe_name(path.name)


def describe(command, label):
    """Readable executable/file names; source bodies and argument values stay private."""
    try:
        calls = shell_commands.invocations(command)
    except ValueError:
        return {
            "shape": "<unparsed-shell>",
            "display": "Shell command (not parsed)",
            "category": "unknown",
            "candidate": 0,
            "selection": "unknown",
            "parse_error": 1,
        }
    summaries, kinds, selections, candidates = [], [], [], []
    target_signatures = []
    for tokens in calls:
        name, args = safe_name(tokens[0]), tokens[1:]
        category, hint, selection = "other", False, "unknown"
        if name in {"rg", "grep", "find"}:
            display, category = "Search files (" + name + ")", "search"
        elif name in {"cat", "sed", "head", "tail", "ls", "pwd", "wc"}:
            display, category = "Read files (" + name + ")", "read"
        elif re.fullmatch(r"python(?:\d+(?:\.\d+)*)?", name) and ("-c" in args or "-" in args):
            display, category = name + " · inline script", "script"
        else:
            display = name
            for i, arg in enumerate(args):
                if i and args[i - 1] in FILTER_FLAGS:
                    continue
                if arg in FILTER_FLAGS or arg.split("=", 1)[0] in FILTER_FLAGS:
                    display += " " + arg.split("=", 1)[0] + " <filter>"
                    selection = "filtered"
                elif arg in {
                    "-m",
                    "pytest",
                    "unittest",
                    "test",
                    "tests",
                    "run",
                    "check",
                    "build",
                    "-q",
                    "-v",
                }:
                    display += " " + arg
                elif re.fullmatch(r"[\w./-]+\.(?:py|sh|js|mjs|ts|tsx|go|rs)(?:::[\w:]+)?", arg):
                    display += " " + safe_name(arg.split("::")[0])
                    if selection != "filtered":
                        selection = "filtered" if "::" in arg else "file_target"
                    hint |= bool(TEST_HINT.search(arg))
                elif name in {"npm", "pnpm", "yarn", "bun", "make"} and re.fullmatch(
                    r"(?:test|verify|check|lint|build)[\w:-]*", arg
                ):
                    display += " " + arg
                    hint |= bool(TEST_HINT.search(arg))
            if not args and "/" in tokens[0]:
                display = safe_name(tokens[0])
            if (
                label
                and (label.split()[0] in {name, "pytest", "unittest"})
                and (name not in {"python", "python3"} or "-m" in args)
            ):
                # Match the actual runner, not unrelated segments in a compound command.
                root = label.split()[0]
                if root == name or ("-m" in args and root in args):
                    category = "test"
                    selection = "unspecified" if selection == "unknown" else selection
            if category != "test":
                if name in {"git", "ruff", "eslint", "tsc"} or "build" in args or "lint" in args:
                    category = "build" if name != "git" else "other"
                elif name.endswith((".py", ".sh", ".js")) or name.startswith("python"):
                    category = "script"
            hint |= bool(TEST_HINT.search(name))
        summaries.append(display[:180])
        kinds.append(category)
        selections.append(selection)
        selected = []
        if category == "test":
            for i, arg in enumerate(args):
                if i and args[i - 1] in FILTER_FLAGS:
                    selected.append(("filter", args[i - 1], arg))
                elif arg.split("=", 1)[0] in FILTER_FLAGS:
                    selected.append(("filter_flag", arg))
                elif not arg.startswith("-") and (
                    re.search(r"\.(py|js|ts|tsx|go|rs)(::|$)", arg)
                    or "/" in arg
                    or arg in {"tests", "test"}
                ):
                    selected.append(("target", arg))
        target_signatures.append(
            hashlib.sha256(json.dumps(sorted(selected)).encode()).hexdigest()
            if category == "test"
            else None
        )
        candidates.append(int(hint and category not in {"test", "search", "read", "build"}))
    chosen = (
        kinds.index("test") if "test" in kinds else next((i for i, v in enumerate(candidates) if v), 0)
    )
    display = summaries[chosen] if summaries else "Empty shell command"
    if len(summaries) > 1:
        display += " (+ " + str(len(summaries) - 1) + " other commands)"
    return {
        "shape": display,
        "display": display,
        "category": kinds[chosen] if kinds else "other",
        "candidate": max(candidates, default=0),
        "selection": selections[chosen] if kinds else "unknown",
        "parse_error": 0,
        "selection_signature": target_signatures[chosen] if kinds else None,
    }


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS command_log (
            call TEXT PRIMARY KEY, scope TEXT, project TEXT, fingerprint TEXT,
            started REAL, clock REAL, finished REAL, duration REAL,
            detected INTEGER, runner TEXT, shape TEXT, candidate INTEGER,
            selection TEXT, parse_error INTEGER, exit_code INTEGER,
            status TEXT, mode TEXT, version TEXT);
        CREATE INDEX IF NOT EXISTS command_log_scope ON command_log(scope, started);
        CREATE TABLE IF NOT EXISTS warning_log (
            call TEXT PRIMARY KEY, scope TEXT, at REAL, reason TEXT,
            disposition TEXT, thresholds TEXT, version TEXT);
        CREATE TABLE IF NOT EXISTS feedback (
            subject TEXT, identifier TEXT, label TEXT, at REAL,
            PRIMARY KEY(subject, identifier));
        CREATE TABLE IF NOT EXISTS telemetry_meta (key TEXT PRIMARY KEY, value REAL);
    """)
    columns = {row[1] for row in db.execute("PRAGMA table_info(command_log)")}
    for name in (
        "project_name",
        "display",
        "category",
        "completion_source",
        "native_status",
        "reconciled_at",
        "callback_duration",
        "selection_signature",
    ):
        if name not in columns:
            try:
                db.execute(
                    "ALTER TABLE command_log ADD COLUMN "
                    + name
                    + (" REAL" if name in {"reconciled_at", "callback_duration"} else " TEXT")
                )
            except Exception as exc:
                if "duplicate column" not in str(exc):
                    raise


def prune(db, now, config):
    # Avoid scanning/pruning for every command; cap burst growth at the next hourly sweep.
    last = db.execute("SELECT value FROM telemetry_meta WHERE key='last_prune'").fetchone()
    if last and now - last[0] < 3600:
        return
    cutoff = now - config["telemetry_retention_days"] * 86400
    limit = int(config["max_log_rows"])
    db.execute("DELETE FROM command_log WHERE coalesce(finished, started) < ?", (cutoff,))
    db.execute(
        "DELETE FROM command_log WHERE call IN (SELECT call FROM command_log ORDER BY started DESC LIMIT -1 OFFSET ?)",
        (limit,),
    )
    db.execute(
        "DELETE FROM warning_log WHERE at < ? OR call NOT IN (SELECT call FROM command_log)", (cutoff,)
    )
    db.execute("DELETE FROM feedback WHERE at < ?", (cutoff,))
    db.execute("INSERT OR REPLACE INTO telemetry_meta VALUES ('last_prune', ?)", (now,))


def start(db, call, scope, project, fingerprint, now, clock, label, description, config):
    db.execute(
        """INSERT OR IGNORE INTO command_log
        (call,scope,project,fingerprint,started,clock,finished,duration,detected,runner,shape,candidate,
         selection,parse_error,exit_code,status,mode,version,project_name,display,category)
        VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, NULL, 'started', ?, ?, ?, ?, ?)""",
        (
            call,
            scope,
            project,
            fingerprint,
            now,
            clock,
            int(bool(label)),
            label,
            description["shape"],
            description["candidate"],
            description["selection"],
            description["parse_error"],
            config["advisory_mode"],
            VERSION,
            description.get("project_name", "Unknown project"),
            description["display"],
            description["category"],
        ),
    )
    if description.get("selection_signature"):
        db.execute(
            "UPDATE command_log SET selection_signature=? WHERE call=? AND selection_signature IS NULL",
            (description["selection_signature"], call),
        )


def finish(db, call, now, clock, response):
    row = db.execute("SELECT clock, finished FROM command_log WHERE call = ?", (call,)).fetchone()
    if row is None or row[1] is not None:
        return
    duration = clock - row[0]
    valid = 0 <= duration <= 7 * 86400
    code = None
    if isinstance(response, dict):
        code = response.get("exit_code", response.get("exitCode"))
    if type(code) is not int:
        code = None
    db.execute(
        "UPDATE command_log SET finished=?, callback_duration=?, exit_code=?, status=?, completion_source='hook_callback' WHERE call=?",
        (now, duration if valid else None, code, "completed" if valid else "invalid_clock", call),
    )


def warning(db, call, scope, now, reason, disposition, config):
    thresholds = {
        key: config[key]
        for key in (
            "slow_seconds",
            "repeat_count",
            "window_seconds",
            "cumulative_seconds",
            "cumulative_min_runs",
            "count_min_seconds",
            "cooldown_seconds",
            "advisory_mode",
        )
    }
    db.execute(
        "INSERT OR IGNORE INTO warning_log VALUES (?, ?, ?, ?, ?, ?, ?)",
        (call, scope, now, reason, disposition, json.dumps(thresholds, sort_keys=True), VERSION),
    )


def health(
    state_dir,
    started,
    event_name,
    status,
    error=None,
    *,
    operation="unknown",
    input_bytes=None,
    retries=0,
):
    """Record handler cost/errors independently, so a broken SQLite file is visible."""
    try:
        directory = Path(state_dir)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Fixed fields only: no exception messages, command strings, or tool output.
        record = {
            "at": time.time(),
            "processing_ms": round((time.perf_counter() - started) * 1000, 3),
            "event": event_name if event_name in {"PreToolUse", "PostToolUse"} else "unknown",
            "status": status,
            "error_type": type(error).__name__ if error else None,
            "version": VERSION,
        }
        record.update(
            operation=operation,
            run_id=os.environ.get("HOOK_REVIEW_RUN_ID", ""),
            input_bytes=input_bytes,
            retries=retries,
        )
        if error is not None:
            code = getattr(error, "sqlite_errorcode", None)
            name = getattr(error, "sqlite_errorname", None)
            if type(code) is int:
                record["sqlite_code"] = code
            if isinstance(name, str):
                record["sqlite_name"] = name
            if isinstance(error, json.JSONDecodeError):
                record["input_error_offset"] = error.pos
                record["reason"] = "empty_input" if not error.doc.strip() else "invalid_json"
        with (directory / "health.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            path = directory / "health.jsonl"
            if path.exists() and path.stat().st_size > 1024 * 1024:
                os.replace(path, directory / "health.previous.jsonl")
            with path.open("a") as stream:
                stream.write(json.dumps(record) + "\n")
    except Exception:
        # An error must not disappear just because another callback holds the
        # health-log lock. Independent files avoid a second shared writer lock.
        if status != "ok" and "record" in locals():
            try:
                pending = Path(state_dir) / "health-errors"
                pending.mkdir(parents=True, exist_ok=True, mode=0o700)
                if sum(1 for _ in pending.iterdir()) >= 2000:
                    return
                path = pending / (str(uuid.uuid4()) + ".json")
                path.write_text(json.dumps(record) + "\n")
                path.chmod(0o600)
            except Exception:
                pass


def test_thresholds(recent, fingerprint, duration, config):
    """Same rule for a live advisory and a recheck with corrected timings."""
    repeated = [sec for key, sec in recent if key == fingerprint and sec >= config["slow_seconds"]]
    counted = [(key, sec) for key, sec in recent if sec >= config["count_min_seconds"]]
    repeat = duration >= config["slow_seconds"] and len(repeated) >= config["repeat_count"]
    cumulative = (
        duration >= config["count_min_seconds"]
        and len(counted) >= config["cumulative_min_runs"]
        and sum(sec for _, sec in counted) >= config["cumulative_seconds"]
    )
    return repeat, cumulative, repeated, counted
