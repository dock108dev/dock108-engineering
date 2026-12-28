from contextlib import closing
import io
import fcntl
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import launched_tests
import slow_tests as hook
import telemetry
import review


class RecorderReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def event(self, call, command="pwd"):
        return {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "session_id": "fixture-session",
            "tool_use_id": call,
            "cwd": "/fixture",
            "tool_input": {"command": command},
        }

    def test_live_process_probe_does_not_hold_the_writer_lock(self):
        config = dict(hook.DEFAULTS, launcher_test_seconds=10)
        hook.process(self.event("one", "python launcher.py"), self.root, config, now=100, monotonic=100)
        checked = []

        def probe(*args):
            with closing(sqlite3.connect(self.root / "timings.sqlite3", timeout=0.05)) as db, db:
                db.execute("CREATE TABLE probe_touched (value INTEGER)")
                db.execute("INSERT INTO probe_touched VALUES (1)")
            checked.append(True)
            return []

        with patch.object(launched_tests, "running_tests", side_effect=probe):
            hook.process(self.event("two"), self.root, config, now=120, monotonic=120)
        self.assertEqual(checked, [True])

    def test_report_reader_does_not_block_recording(self):
        hook.process(self.event("one"), self.root, hook.DEFAULTS, now=100, monotonic=100)
        with closing(sqlite3.connect(self.root / "timings.sqlite3")) as reader:
            self.assertEqual(reader.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            reader.execute("BEGIN")
            reader.execute("SELECT * FROM command_log").fetchall()
            hook.process(self.event("two"), self.root, hook.DEFAULTS, now=110, monotonic=110)
            reader.rollback()
            self.assertEqual(reader.execute("SELECT count(*) FROM command_log").fetchone()[0], 2)

    def test_busy_retry_records_metadata_without_payload(self):
        busy = sqlite3.OperationalError("database is locked")
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        busy.sqlite_errorname = "SQLITE_BUSY"
        raw = json.dumps({**self.event("one"), "private": "never-store-this"})
        with (
            patch.object(hook, "ROOT", self.root),
            patch("sys.stdin", io.StringIO(raw)),
            patch.object(hook, "settings", return_value=hook.DEFAULTS),
            patch.object(hook, "process", side_effect=[busy, None]) as process,
        ):
            hook.main()
        r = json.loads((self.root / "state/health.jsonl").read_text())
        self.assertEqual((process.call_count, r["status"], r["retries"]), (2, "ok", 1))
        self.assertNotIn("never-store-this", json.dumps(r))

    def test_invalid_input_explains_decode_failure_without_saving_input(self):
        raw = '{"private":"never-store-this'
        with patch.object(hook, "ROOT", self.root), patch("sys.stdin", io.StringIO(raw)):
            hook.main()
        r = json.loads((self.root / "state/health.jsonl").read_text())
        self.assertEqual(
            (r["operation"], r["reason"], r["input_bytes"]), ("input_decode", "invalid_json", len(raw))
        )
        self.assertNotIn("never-store-this", json.dumps(r))

    def test_busy_health_log_does_not_discard_an_error(self):
        import time

        with (self.root / "health.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            telemetry.health(
                self.root,
                time.perf_counter(),
                "PreToolUse",
                "error",
                sqlite3.OperationalError("private error text"),
            )
        errors = review.read_data(self.root)["health"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["error_type"], "OperationalError")
        self.assertNotIn("private error text", json.dumps(errors))


if __name__ == "__main__":
    unittest.main()
