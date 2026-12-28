"""Shared local hook events with bounded, replayable delivery on SQLite failure."""

from contextlib import closing
from pathlib import Path
import fcntl
import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parent
SCHEMA_VERSION = 1
KINDS = {"run_started", "run_finished", "advisory", "decision", "outcome", "health"}
SOURCES = {"live", "imported", "test"}
FIELDS = {
    "exit_code",
    "duration_ms",
    "error_type",
    "reason",
    "outcome",
    "phase",
    "disposition",
    "source_id",
    "version",
    "operation",
    "sqlite_code",
    "sqlite_name",
    "timeout_seconds",
    "input_bytes",
    "input_error_offset",
}
QUEUE_LIMIT = 10000


def token(value, maximum=100):
    value = str(value or "")
    return (
        value
        if re.fullmatch(r"[A-Za-z0-9_.:/ -]{0," + str(maximum) + "}", value)
        and not re.search(r"sk-|ghp_|token|secret", value, re.I)
        else "redacted"
    )


def connect(root=ROOT):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(root / "events.sqlite3", timeout=0.1)
    try:
        if db.execute("PRAGMA user_version").fetchone()[0] < 1:
            if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""CREATE TABLE IF NOT EXISTS events (
              id TEXT PRIMARY KEY, schema_version INTEGER, hook TEXT, kind TEXT, at REAL,
              run_id TEXT, session_hash TEXT, project TEXT, source TEXT, data TEXT);
              CREATE INDEX IF NOT EXISTS event_time ON events(at);
              CREATE INDEX IF NOT EXISTS event_hook ON events(hook,at);
              CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value REAL);
              CREATE TABLE IF NOT EXISTS feedback(event_id TEXT PRIMARY KEY,label TEXT,at REAL);
              PRAGMA user_version=1;""")
        (root / "events.sqlite3").chmod(0o600)
        return db
    except Exception:
        db.close()
        raise


def error_details(error):
    result = {"error_type": type(error).__name__}
    code = getattr(error, "sqlite_errorcode", None)
    name = getattr(error, "sqlite_errorname", None)
    if type(code) is int:
        result["sqlite_code"] = code
    if isinstance(name, str):
        result["sqlite_name"] = token(name)
    return result


def fallback(
    root, error, *, hook="hook-review", operation="unknown", run_id="", event_id="", deferred=False
):
    """Independent diagnostic channel; no exception messages or payload contents."""
    try:
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        record = {
            "id": str(uuid.uuid4()),
            "at": time.time(),
            **error_details(error),
            "hook": token(hook),
            "operation": token(operation),
            "run_id": token(run_id),
            "event_id": token(event_id, 240),
            "deferred": bool(deferred),
        }
        data = (json.dumps(record) + "\n").encode()
        with (root / "errors.lock").open("a") as lock:
            # A short bounded retry keeps simultaneous failures from dropping each other.
            deadline = time.monotonic() + 0.05
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        # A distinct file is also imported; no global lock is needed.
                        directory = root / "error-receipts"
                        directory.mkdir(exist_ok=True, mode=0o700)
                        if sum(1 for _ in directory.iterdir()) >= 2000:
                            return
                        path = directory / (record["id"] + ".json")
                        path.write_bytes(data)
                        path.chmod(0o600)
                        return
                    time.sleep(0.005)
            path = root / "errors.jsonl"
            if path.exists() and path.stat().st_size > 262144:
                os.replace(path, root / "errors.previous.jsonl")
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, data)
            finally:
                os.close(fd)
    except Exception:
        pass


def validate(hook, kind, at, source, data):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", hook) or kind not in KINDS or source not in SOURCES:
        raise ValueError("invalid event envelope")
    if type(at) not in {int, float} or not math.isfinite(at) or at < 0:
        raise ValueError("invalid event time")
    if set(data) - FIELDS:
        raise ValueError("unsupported event fields")
    clean = {}
    for k, v in data.items():
        if v is None or type(v) is bool:
            clean[k] = v
        elif type(v) in {int, float}:
            if not math.isfinite(v):
                raise ValueError("invalid metric")
            clean[k] = v
        elif isinstance(v, str):
            clean[k] = token(v, 160)
        else:
            raise ValueError("invalid metric type")
    return clean


def envelope(
    hook, kind, *, at=None, event_id=None, run_id="", session="", project="", source="live", data=None
):
    at = time.time() if at is None else at
    data = validate(hook, kind, at, source, data or {})
    ident = event_id or str(uuid.uuid4())
    if not re.fullmatch(r"[A-Za-z0-9:_.-]{1,240}", ident):
        raise ValueError("invalid event ID")
    return {
        "id": ident,
        "schema_version": SCHEMA_VERSION,
        "hook": hook,
        "kind": kind,
        "at": at,
        "run_id": token(run_id),
        "session_hash": hashlib.sha256(session.encode()).hexdigest() if session else "",
        "project": token(Path(project or "").name),
        "source": source,
        "data": data,
    }


def insert_record(db, r):
    db.execute(
        "INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            r["id"],
            r["schema_version"],
            r["hook"],
            r["kind"],
            r["at"],
            r["run_id"],
            r["session_hash"],
            r["project"],
            r["source"],
            json.dumps(r["data"], sort_keys=True),
        ),
    )
    return r["id"]


def insert(db, hook, kind, **kwargs):
    return insert_record(db, envelope(hook, kind, **kwargs))


def enqueue(root, record):
    directory = Path(root) / "pending"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = hashlib.sha256(record["id"].encode()).hexdigest() + ".json"
    path = directory / name
    if path.exists():
        return
    if sum(1 for _ in directory.iterdir()) >= QUEUE_LIMIT:
        raise OSError("queue limit")
    data = json.dumps(record, sort_keys=True).encode()
    if len(data) > 8192:
        raise ValueError("event too large")
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".event-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            pass
    finally:
        os.unlink(tmp)


def flush_pending(root=ROOT, limit=500):
    """Commit before removing receipts. Replaying after a crash is idempotent."""
    directory = Path(root) / "pending"
    paths = sorted(directory.glob("*.json"))[:limit]
    records = []
    rejected = 0
    for path in paths:
        try:
            if path.stat().st_size > 8192:
                raise ValueError("oversized receipt")
            r = json.loads(path.read_text())
            if set(r) != {
                "id",
                "schema_version",
                "hook",
                "kind",
                "at",
                "run_id",
                "session_hash",
                "project",
                "source",
                "data",
            }:
                raise ValueError("receipt schema")
            if r["schema_version"] != SCHEMA_VERSION or not re.fullmatch(
                r"[A-Za-z0-9:_.-]{1,240}", r["id"]
            ):
                raise ValueError("receipt ID")
            if not re.fullmatch(r"(?:[0-9a-f]{64})?", r["session_hash"]):
                raise ValueError("receipt identity")
            if r["run_id"] != token(r["run_id"]) or r["project"] != token(r["project"]):
                raise ValueError("receipt fields")
            r["data"] = validate(r["hook"], r["kind"], r["at"], r["source"], r["data"])
            records.append((path, r))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            rejected += 1
            fallback(root, exc, operation="replay_invalid_receipt")
            if path.exists():
                path.rename(path.with_suffix(".rejected"))
    if records:
        try:
            with closing(connect(root)) as db, db:
                for _, r in records:
                    insert_record(db, r)
            for path, _ in records:
                path.unlink(missing_ok=True)
        except (OSError, sqlite3.Error) as exc:
            fallback(root, exc, operation="replay_pending")
            return {
                "replayed": 0,
                "remaining": len(list(directory.glob("*.json"))),
                "rejected": rejected,
            }
    return {
        "replayed": len(records),
        "remaining": len(list(directory.glob("*.json"))),
        "rejected": rejected,
    }


def prune(db, now=None):
    now = time.time() if now is None else now
    last = db.execute("SELECT value FROM meta WHERE key='pruned'").fetchone()
    if last and now - last[0] < 3600:
        return
    cutoff = now - 30 * 86400
    db.execute("DELETE FROM events WHERE at<?", (cutoff,))
    # Retain an entire run when its ending survives the cap, so truncation doesn't
    # manufacture missing starts. A small temporary excess is intentional.
    db.execute(
        "DELETE FROM events WHERE id IN (SELECT id FROM events ORDER BY at DESC LIMIT -1 OFFSET 50000) "
        "AND (run_id='' OR run_id NOT IN (SELECT run_id FROM events ORDER BY at DESC LIMIT 50000))"
    )
    db.execute("DELETE FROM feedback WHERE event_id NOT IN (SELECT id FROM events)")
    db.execute("INSERT OR REPLACE INTO meta VALUES ('pruned',?)", (now,))


def emit(hook, kind, *, root=ROOT, **kwargs):
    kwargs.setdefault("run_id", os.environ.get("HOOK_REVIEW_RUN_ID", ""))
    record = None
    try:
        record = envelope(hook, kind, **kwargs)
        with closing(connect(root)) as db, db:
            insert_record(db, record)
        return record["id"]
    except Exception as exc:
        queued = False
        if record is not None:
            try:
                enqueue(root, record)
                queued = True
            except Exception as queue_error:
                fallback(
                    root,
                    queue_error,
                    hook=hook,
                    operation="queue_event",
                    run_id=record["run_id"],
                    event_id=record["id"],
                )
        fallback(
            root,
            exc,
            hook=hook,
            operation="write_event",
            run_id=record["run_id"] if record else "",
            event_id=record["id"] if record else "",
            deferred=queued,
        )
        return record["id"] if queued else None


def label(db, event_id, value):
    if value not in {"helpful", "not_helpful", "required_verification", "false_positive"}:
        raise ValueError("unsupported feedback")
    if not db.execute("SELECT 1 FROM events WHERE id=?", (event_id,)).fetchone():
        raise ValueError("unknown event ID")
    db.execute("INSERT OR REPLACE INTO feedback VALUES (?,?,?)", (event_id, value, time.time()))


def request_refresh(root=ROOT):
    """Use a separate file lock, so refresh scheduling never contends with events."""
    import subprocess
    import sys

    try:
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (root / "refresh.request").open("a+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            lock.seek(0)
            try:
                last = float(lock.read() or 0)
            except ValueError:
                last = 0
            now = time.time()
            if now - last < 300:
                return
            subprocess.Popen(
                [sys.executable, str(ROOT / "review.py"), "--root", str(root)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            lock.seek(0)
            lock.truncate()
            lock.write(str(now))
            lock.flush()
    except Exception as exc:
        fallback(root, exc, operation="schedule_refresh")
