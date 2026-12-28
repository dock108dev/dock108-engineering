"""Recover command exits from Codex's local command history, read-only.

The internal history schema is isolated here, validated before use, and may
change across Codex releases. No command text, tool output, or user messages are
queried. A completion must match the original session/call hash exactly.
"""

import hashlib
import math
import os
import re
from pathlib import Path
import sqlite3
import time
from contextlib import closing


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS history_cursors (
            thread_id TEXT PRIMARY KEY, ordinal INTEGER NOT NULL DEFAULT -1,
            checked_at REAL NOT NULL DEFAULT 0, error TEXT);
        CREATE TABLE IF NOT EXISTS completion_recovery (
            call TEXT PRIMARY KEY, previous_status TEXT, recovered_at REAL,
            native_finished REAL, source TEXT);
        CREATE TABLE IF NOT EXISTS completion_checks (
            call TEXT PRIMARY KEY, checked_at REAL, state TEXT, native_thread TEXT);
    """)


def record_error(db, session, now, kind):
    with db:
        db.execute(
            "INSERT INTO history_cursors(thread_id,checked_at,error) VALUES (?,?,?) "
            "ON CONFLICT(thread_id) DO UPDATE SET checked_at=excluded.checked_at,error=excluded.error",
            (session, now, kind),
        )


def _codex_home():
    home = Path(os.environ.get("CODEX_HOME", ""))
    return home if home.is_absolute() else Path.home() / ".codex"


def collect(db, session, native_path=None, now=None, force=False, batch_size=500):
    """Return newly recovered calls; update a per-thread incremental cursor."""
    if not isinstance(session, str) or not session:
        return []
    if native_path is None:
        if not re.fullmatch(r"[0-9a-f-]{36}", session):
            return []
        native_path = _codex_home() / "thread_history_1.sqlite"
    else:
        native_path = Path(native_path)
    now = time.time() if now is None else now
    state = db.execute(
        "SELECT ordinal,checked_at FROM history_cursors WHERE thread_id=?", (session,)
    ).fetchone()
    if state and not force and now - state[1] < 2:
        return []
    ordinal = state[0] if state else -1
    if not native_path.exists():
        record_error(db, session, now, "history_unavailable")
        return []
    earliest = db.execute("SELECT min(started) FROM command_log").fetchone()[0]
    if earliest is None:
        return []
    try:
        with closing(
            sqlite3.connect(native_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.15)
        ) as native:
            # Prevent runaway work if a future schema loses the required indexes.
            deadline = time.monotonic() + (0.8 if force else 0.25)
            native.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            rows = native.execute(
                """SELECT item_id,updated_at_ordinal,completed_at_ms,
                json_extract(item_json,'$.status'),json_extract(item_json,'$.durationMs'),
                json_extract(item_json,'$.exitCode')
                FROM thread_items WHERE thread_id=? AND updated_at_ordinal>?
                AND item_type='commandExecution' AND created_at_ms>=?
                ORDER BY updated_at_ordinal LIMIT ?""",
                (session, ordinal, int((earliest - 60) * 1000), batch_size),
            ).fetchall()
    except sqlite3.Error as exc:
        record_error(db, session, now, type(exc).__name__)
        return []
    recovered = []
    with db:
        db.execute("BEGIN IMMEDIATE")
        for ident, position, end_ms, status, duration_ms, exit_code in rows:
            ordinal = max(ordinal, position)
            if status not in {"completed", "failed"}:
                continue
            if not all(type(v) in {int, float} and math.isfinite(v) for v in (end_ms, duration_ms)):
                continue
            if duration_ms < 0 or end_ms <= 0 or end_ms / 1000 > now + 2:
                continue
            call = hashlib.sha256((session + "\0" + ident).encode()).hexdigest()
            original = db.execute(
                "SELECT status,started,completion_source FROM command_log WHERE call=?", (call,)
            ).fetchone()
            if original is None or end_ms / 1000 < original[1] - 1:
                continue
            code = exit_code if type(exit_code) is int else None
            if original[2] == "runtime_history":
                continue
            finished, duration = end_ms / 1000, duration_ms / 1000
            db.execute(
                """UPDATE command_log SET callback_duration=coalesce(callback_duration,duration),finished=?,duration=?,
                exit_code=?,status='completed',completion_source='runtime_history',native_status=?,reconciled_at=?
                WHERE call=?""",
                (finished, duration, code, status, now, call),
            )
            db.execute("UPDATE runs SET finished=?,duration=? WHERE call=?", (finished, duration, call))
            if original[0] != "completed":
                db.execute(
                    "INSERT OR IGNORE INTO completion_recovery VALUES (?,?,?,?,?)",
                    (call, original[0], now, finished, "runtime_history"),
                )
                recovered.append(call)
        db.execute(
            "INSERT INTO history_cursors(thread_id,ordinal,checked_at,error) VALUES (?,?,?,NULL) "
            "ON CONFLICT(thread_id) DO UPDATE SET ordinal=max(ordinal,excluded.ordinal),checked_at=excluded.checked_at,error=NULL",
            (session, ordinal, now),
        )
    return recovered


def all_sessions(db, codex_home=None, now=None):
    """Report-time repair includes idle/finished threads; never emits advisories."""
    home = Path(codex_home) if codex_home is not None else _codex_home()
    now = time.time() if now is None else now
    earliest = db.execute("SELECT min(started) FROM command_log").fetchone()[0]
    if earliest is None:
        return {"recovered": 0, "sessions": 0, "errors": []}
    sessions = {row[0] for row in db.execute("SELECT thread_id FROM history_cursors")}
    try:
        with closing(
            sqlite3.connect(
                (home / "state_5.sqlite").resolve().as_uri() + "?mode=ro", uri=True, timeout=0.15
            )
        ) as state:
            sessions.update(
                row[0]
                for row in state.execute(
                    "SELECT id FROM threads WHERE updated_at>=?", (int(earliest) - 60,)
                )
            )
            # A chat may inherit calls older than its creation timestamp. Recover
            # the parent via the exact stored scope, never via thread lifetime.
            paths = {
                r[0] for r in state.execute("SELECT DISTINCT cwd FROM threads WHERE cwd IS NOT NULL")
            }
            projects = {r[0] for r in db.execute("SELECT DISTINCT project FROM command_log")}
            paths = [p for p in paths if hashlib.sha256(p.encode()).hexdigest() in projects]
            parents = {
                hashlib.sha256((sid + "\0" + path).encode()).hexdigest(): sid
                for sid in sessions
                for path in paths
            }
    except sqlite3.Error:
        return {"recovered": 0, "sessions": 0, "errors": ["thread_index_unavailable"]}
    recovered = []
    for session in sessions:
        # Bounded batches, with catch-up on future refresh if a thread is very large.
        for _ in range(20):
            before = db.execute(
                "SELECT ordinal FROM history_cursors WHERE thread_id=?", (session,)
            ).fetchone()
            recovered.extend(collect(db, session, home / "thread_history_1.sqlite", now, force=True))
            after = db.execute(
                "SELECT ordinal FROM history_cursors WHERE thread_id=?", (session,)
            ).fetchone()
            if after == before:
                break
    cross = reconcile_children(db, sessions, home / "thread_history_1.sqlite", now, parents=parents)
    recovered.extend(cross["recovered"])
    errors = [
        row[0]
        for row in db.execute("SELECT DISTINCT error FROM history_cursors WHERE error IS NOT NULL")
    ]
    errors.extend(cross["errors"])
    return {"recovered": len(recovered), "sessions": len(sessions), "errors": errors}


def reconcile_children(db, sessions, native_path, now, max_rows=50000, parents=None):
    """Match a globally unique tool ID under the hook session, not the history thread.

    Subagent hooks carry the parent session ID. Child threads can be absent from
    the thread index, so lineage joins lose real completions. Only an exact
    SHA256(session + NUL + tool ID) match is accepted; multiple history matches
    are ambiguous. Never match command text, timestamps alone, or project names.
    This bounded recovery runs during report refresh, outside the tool hot path.
    """
    pending = {
        r[0]: r
        for r in db.execute(
            "SELECT call,started,status,duration,scope FROM command_log "
            "WHERE completion_source IS NULL OR completion_source!='runtime_history'"
        )
    }
    if not pending:
        return {"recovered": [], "errors": []}
    matches = {call: [] for call in pending}
    from collections import defaultdict

    by_id = defaultdict(list)
    parents = parents or {}
    known = {parents[r[4]] for r in pending.values() if r[4] in parents}
    # For an unindexed working directory, look up candidates around the
    # callback (same minute plus a minute either side). Never accept time
    # alone. Without a start we must consider all IDs in the bounded scan.
    unknown = [r for r in pending.values() if r[4] not in parents]
    fallback = {int(r[1] // 60) + offset for r in unknown for offset in (-1, 0, 1)}
    all_times = any(r[2] == "missing_start" for r in unknown)
    prefixes = {sid: hashlib.sha256((sid + "\0").encode()) for sid in sessions}
    scoped = [prefixes[sid] for sid in known]
    try:
        with closing(
            sqlite3.connect(Path(native_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=0.15)
        ) as native:
            deadline = time.monotonic() + 5
            native.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            rows = native.execute(
                """SELECT thread_id,item_id,completed_at_ms,
                json_extract(item_json,'$.status'),json_extract(item_json,'$.durationMs'),
                json_extract(item_json,'$.exitCode'),created_at_ms FROM thread_items
                WHERE item_type='commandExecution' AND created_at_ms>=? LIMIT ?""",
                (
                    int(
                        min(
                            r[1] - (7 * 86400 if r[2] == "missing_start" else 60)
                            for r in pending.values()
                        )
                        * 1000
                    ),
                    max_rows + 1,
                ),
            ).fetchall()
        if len(rows) > max_rows:
            raise ValueError("history_scan_limit")
        for *row, created in rows:
            by_id[row[1]].append(row)
            if time.monotonic() > deadline:
                raise ValueError("history_scan_deadline")
            # Include every duplicate across the original scan, including
            # copies outside a fallback time bucket.
            candidates = prefixes.values() if all_times or created // 60000 in fallback else scoped
            ident = row[1].encode()
            for prefix in candidates:
                digest = prefix.copy()
                digest.update(ident)
                call = digest.hexdigest()
                if call in matches:
                    matches[call] = by_id[row[1]]
    except (sqlite3.Error, OSError, ValueError) as exc:
        with db:
            for call in pending:
                db.execute(
                    "INSERT OR REPLACE INTO completion_checks VALUES (?,?,?,NULL)",
                    (call, now, "tracking_failed"),
                )
        return {
            "recovered": [],
            "errors": [
                str(exc)
                if str(exc) in {"history_scan_limit", "history_scan_deadline"}
                else type(exc).__name__
            ],
        }
    recovered = []
    with db:
        for call, original in pending.items():
            rows = matches[call]
            state, thread = "completion_unavailable", None
            if len(rows) > 1:
                state = "ambiguous_identity"
            elif rows:
                thread, ident, end, status, duration, code = rows[0]
                if status == "inProgress":
                    state = "last_seen_running"
                elif status in {"completed", "failed"}:
                    valid = all(type(v) in {int, float} and math.isfinite(v) for v in (end, duration))
                    lower_bound = 0 if original[2] == "missing_start" else original[1] - 1
                    if valid and duration >= 0 and lower_bound <= end / 1000 <= now + 2:
                        db.execute(
                            """UPDATE command_log SET callback_duration=coalesce(callback_duration,duration),finished=?,duration=?,
                            exit_code=?,status='completed',completion_source='runtime_history',native_status=?,
                            reconciled_at=? WHERE call=?""",
                            (
                                end / 1000,
                                duration / 1000,
                                code if type(code) is int else None,
                                status,
                                now,
                                call,
                            ),
                        )
                        if original[2] == "missing_start":
                            db.execute(
                                "UPDATE command_log SET started=? WHERE call=?",
                                ((end - duration) / 1000, call),
                            )
                        db.execute(
                            "UPDATE runs SET finished=?,duration=? WHERE call=?",
                            (end / 1000, duration / 1000, call),
                        )
                        if original[2] != "completed":
                            db.execute(
                                "INSERT OR IGNORE INTO completion_recovery VALUES (?,?,?,?,?)",
                                (call, original[2], now, end / 1000, "runtime_history_exact_tool_id"),
                            )
                            recovered.append(call)
                        state = "verified"
                    else:
                        state = "terminal_metadata_incomplete"
            db.execute(
                "INSERT OR REPLACE INTO completion_checks VALUES (?,?,?,?)", (call, now, state, thread)
            )
        db.execute("DELETE FROM completion_checks WHERE call NOT IN (SELECT call FROM command_log)")
    return {"recovered": recovered, "errors": []}
