"""macOS live test observations. Persist only attribution hashes, runner and elapsed time."""

import ctypes
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

import shell_commands

DEFAULTS = {"launcher_test_seconds": 300, "launcher_poll_seconds": 15}
PYTHON = re.compile(r"python(?:[0-9.]+)?", re.I)


def candidates(command):
    try:
        groups = shell_commands.invocations(command)
    except ValueError:
        return False
    for group in groups:
        name = Path(group[0]).name
        if Path(name).suffix in {".py", ".sh", ".js", ".mjs"} or name in {"make", "just", "task"}:
            return True
        if PYTHON.fullmatch(name) or name in {"bash", "sh", "zsh", "node"}:
            if any(
                not arg.startswith("-") and Path(arg).suffix in {".py", ".sh", ".js", ".mjs"}
                for arg in group[1:2]
            ):
                return True
    return False


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS launcher_advice (
            call TEXT PRIMARY KEY, at REAL NOT NULL, runner TEXT NOT NULL,
            child_seconds INTEGER NOT NULL, disposition TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS launcher_scans (scope TEXT PRIMARY KEY, at REAL NOT NULL);
    """)


def identity(session, call_id):
    return hashlib.sha256((session + "\0" + call_id).encode()).hexdigest()


def decode(blob, session):
    # Darwin KERN_PROCARGS2: argc, executable, NUL padding, argv, then environment.
    if len(blob) < 5:
        return
    argc = int.from_bytes(blob[:4], sys.byteorder)
    end = blob.find(b"\0", 4)
    if not 0 < argc < 4096 or end < 0:
        return
    fields = blob[end:].lstrip(b"\0").split(b"\0")
    if len(fields) <= argc:
        return
    env = fields[argc:]
    if b"CODEX_THREAD_ID=" + session.encode() not in env:
        return
    call_id = next((s.partition(b"=")[2] for s in env if s.startswith(b"CODEX_TOOL_CALL_ID=")), b"")
    if not call_id:
        return
    return identity(session, os.fsdecode(call_id)), [os.fsdecode(x) for x in fields[:argc]]


def elapsed(value):
    days, _, clock = value.rpartition("-")
    total = 0
    for part in clock.split(":"):
        total = 60 * total + int(part)
    return int(days or 0) * 86400 + total


def running_tests(session, eligible, threshold):
    if sys.platform != "darwin":
        return
    from slow_tests import runner

    # ps never prints arguments or environment. Read argv and matching identity
    # only for plausible runner processes owned by this user and old enough.
    result = subprocess.run(
        ["/bin/ps", "-U", str(os.getuid()), "-o", "pid=,etime=,ucomm="],
        capture_output=True,
        timeout=0.65,
        check=True,
    )
    libc = ctypes.CDLL(None)
    buffer = ctypes.create_string_buffer(262144)
    for line in result.stdout.decode(errors="replace").splitlines():
        fields = line.strip().split(None, 2)
        if len(fields) != 3:
            continue
        pid, age, name = fields
        if not (
            PYTHON.fullmatch(name)
            or name.lower()
            in {
                "pytest",
                "py.test",
                "node",
                "go",
                "cargo",
                "dotnet",
                "swift",
                "xcodebuild",
                "vitest",
                "jest",
                "tox",
            }
        ):
            continue
        age = elapsed(age)
        if age < threshold:
            continue
        mib = (ctypes.c_int * 3)(1, 49, int(pid))
        size = ctypes.c_size_t(len(buffer))
        if libc.sysctl(mib, 3, buffer, ctypes.byref(size), None, 0) != 0:
            continue
        parsed = decode(buffer.raw[: size.value], session)
        if not parsed or parsed[0] not in eligible:
            continue
        call, argv = parsed
        # Console-script pytest often appears as python /venv/bin/pytest ...
        if (
            len(argv) > 1
            and PYTHON.fullmatch(Path(argv[0]).name)
            and Path(argv[1]).name in {"pytest", "py.test", "tox"}
        ):
            argv = argv[1:]
        label = runner(argv)
        if label:
            yield call, label, age


def advise(db, session, eligible, config, now, probe=running_tests):
    threshold = config["launcher_test_seconds"]
    messages = []
    for call, label, seconds in probe(session, eligible, threshold):
        if call not in eligible or seconds < threshold:
            continue
        mode = "emitted" if config["advisory_mode"] == "warn" else "observe_only"
        saved = db.execute(
            """INSERT OR IGNORE INTO launcher_advice
            SELECT call,?,?,?,? FROM command_log WHERE call=? AND status='started' AND detected=0""",
            (now, label, seconds, mode, call),
        ).rowcount
        if saved and mode == "emitted":
            messages.append(
                f"Launcher test advisory: a {label} process inside your still-running command "
                f"has run for {seconds // 60}m {seconds % 60}s. Check progress before rerunning. "
                "Preserve required verification."
            )
    return "\n\n".join(messages) or None


def at_boundary(db, session, scope, config, now):
    open_calls = {
        r[0]
        for r in db.execute(
            """SELECT call FROM command_log WHERE scope=? AND status='started'
        AND detected=0 AND started<=? AND call NOT IN (SELECT call FROM launcher_advice)""",
            (scope, now - config["launcher_test_seconds"]),
        )
    }
    if not open_calls:
        return
    with db:
        scan = db.execute(
            """INSERT INTO launcher_scans VALUES (?,?) ON CONFLICT(scope)
            DO UPDATE SET at=excluded.at WHERE at<=?""",
            (scope, now, now - config["launcher_poll_seconds"]),
        )
    if scan.rowcount:
        try:
            observations = list(running_tests(session, open_calls, config["launcher_test_seconds"]))
            with db:
                return advise(db, session, open_calls, config, now, probe=lambda *args: observations)
        except (OSError, subprocess.SubprocessError):
            return


def output(event, message):
    event = event if event in {"PreToolUse", "PostToolUse"} else "PostToolUse"
    result = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": message}}
    if "Launcher test advisory:" in message:
        result["systemMessage"] = (
            "A test inside a running launcher has crossed the elapsed-time threshold."
        )
    return result
