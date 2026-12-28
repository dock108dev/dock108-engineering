from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import reconcile
import review
import slow_tests as hook


class CompletionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.native_path = self.root / "thread_history_1.sqlite"
        self.native = sqlite3.connect(self.native_path)
        self.addCleanup(self.native.close)
        self.native.execute(
            "CREATE TABLE thread_items(thread_id TEXT,item_id TEXT,updated_at_ordinal INTEGER,completed_at_ms INTEGER,item_json TEXT,item_type TEXT,created_at_ms INTEGER)"
        )
        self.native.execute("CREATE INDEX native_index ON thread_items(thread_id,updated_at_ordinal)")
        self.state = self.root / "state"
        self.config = dict(hook.DEFAULTS)

    def event(self, call, kind="PreToolUse", command="pytest tests"):
        return {
            "hook_event_name": kind,
            "session_id": "test-session",
            "tool_use_id": call,
            "cwd": "/project",
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }

    def start(self, call="one", at=100):
        hook.process(self.event(call), self.state, self.config, now=at, monotonic=at)

    def native_completion(
        self,
        call="one",
        position=1,
        duration=65000,
        finished=165000,
        status="completed",
        code=0,
        session="test-session",
    ):
        self.native.execute("DELETE FROM thread_items WHERE thread_id=? AND item_id=?", (session, call))
        # Secret text should never be selected or copied by the adapter.
        self.native.execute(
            "INSERT INTO thread_items VALUES (?,?,?,?,?,?,?)",
            (
                session,
                call,
                position,
                finished,
                json.dumps(
                    {
                        "status": status,
                        "durationMs": duration,
                        "exitCode": code,
                        "aggregatedOutput": "secret-output",
                        "command": "secret-command",
                    }
                ),
                "commandExecution",
                100000,
            ),
        )
        self.native.commit()

    def collect(self, now=200, session="test-session"):
        with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db:
            return reconcile.collect(db, session, self.native_path, now=now, force=True)

    def row(self, call="one"):
        with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db:
            db.row_factory = sqlite3.Row
            return dict(
                db.execute(
                    "SELECT * FROM command_log WHERE call=?", (hook.digest("test-session\0" + call),)
                ).fetchone()
            )

    def test_missing_callback_recovers_exact_runtime_and_exit(self):
        self.start()
        self.native_completion()
        self.assertEqual(len(self.collect()), 1)
        row = self.row()
        self.assertEqual((row["status"], row["duration"], row["exit_code"]), ("completed", 65, 0))
        self.assertEqual(row["completion_source"], "runtime_history")
        self.assertNotIn(b"secret-output", (self.state / "timings.sqlite3").read_bytes())
        self.assertNotIn(b"secret-command", (self.state / "timings.sqlite3").read_bytes())

    def test_failed_command_is_not_mislabeled_success(self):
        self.start()
        self.native_completion(status="failed", code=143)
        self.collect()
        self.assertEqual(self.row()["native_status"], "failed")
        self.assertEqual(self.row()["exit_code"], 143)

    def test_in_progress_record_is_not_completed_until_updated(self):
        self.start()
        self.native_completion(status="inProgress", duration=None, finished=None, code=None)
        self.assertEqual(self.collect(), [])
        self.assertEqual(self.row()["status"], "started")
        self.native_completion(position=2)
        self.assertEqual(len(self.collect()), 1)

    def test_cursor_is_idempotent(self):
        self.start()
        self.native_completion()
        self.collect()
        self.assertEqual(self.collect(), [])
        with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM completion_recovery").fetchone()[0], 1)

    def test_session_identity_is_required(self):
        self.start()
        self.native_completion(session="other-session")
        self.assertEqual(self.collect(session="other-session"), [])
        self.assertEqual(self.row()["status"], "started")

    def test_missing_configured_history_only_recovers_from_explicit_paths(self):
        default = self.root / ".codex"
        configured = self.root / "custom codex"
        default.mkdir()
        configured.mkdir()
        session = "12345678-aaaa-bbbb-cccc-123456789abc"
        with patch.dict(os.environ, HOME=str(self.root), CODEX_HOME=str(configured)):
            event = dict(self.event("live"), session_id=session)
            hook.process(event, self.state, self.config, now=100, monotonic=100)
            self.start("report")
            self.native_completion("live", session=session)
            self.native_completion("report")
            with closing(sqlite3.connect(default / self.native_path.name)) as history:
                self.native.backup(history)
            with closing(sqlite3.connect(default / "state_5.sqlite")) as index, index:
                index.execute("CREATE TABLE threads(id,cwd,updated_at)")
                index.execute("INSERT INTO threads VALUES('test-session','/project',165)")

            with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db:
                self.assertEqual(reconcile.collect(db, session, now=200), [])
                cursor = db.execute(
                    "SELECT error FROM history_cursors WHERE thread_id=?", (session,)
                ).fetchone()
                self.assertEqual(cursor, ("history_unavailable",))
                report = reconcile.all_sessions(db, now=200)
                self.assertEqual(report["errors"], ["thread_index_unavailable"])
                self.assertEqual(report["recovered"], 0)
                self.assertEqual(list(configured.iterdir()), [])

                # The same data must work when explicitly selected outside both homes.
                fixture = default.rename(self.root / "fixture")
                calls = reconcile.collect(
                    db, session, native_path=fixture / self.native_path.name, now=205
                )
                self.assertEqual(calls, [hook.digest(session + "\0live")])
                report = reconcile.all_sessions(db, codex_home=fixture, now=205)
                self.assertEqual((report["recovered"], report["errors"]), (1, []))
                self.assertEqual(self.row("report")["duration"], 65)

    def test_invalid_duration_is_not_fabricated(self):
        self.start()
        self.native_completion(duration=None)
        self.assertEqual(self.collect(), [])
        self.assertIsNone(self.row()["duration"])

    def test_late_callback_does_not_overwrite_native_duration(self):
        self.start()
        self.native_completion()
        self.collect()
        hook.process(self.event("one", "PostToolUse"), self.state, self.config, now=300, monotonic=300)
        self.assertEqual(self.row()["duration"], 65)

    def test_callback_waiting_time_corrected_using_runtime(self):
        self.start()
        hook.process(self.event("one", "PostToolUse"), self.state, self.config, now=300, monotonic=300)
        self.native_completion()
        self.collect(now=301)
        self.assertEqual(self.row()["duration"], 65)
        self.assertEqual(self.row()["callback_duration"], 200)

    def test_history_schema_failure_is_visible_and_nonblocking(self):
        self.start()
        self.native.execute("DROP TABLE thread_items")
        self.native.commit()
        self.assertEqual(self.collect(), [])
        with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db:
            self.assertEqual(
                db.execute("SELECT error FROM history_cursors").fetchone()[0], "OperationalError"
            )

    def test_report_backfill_does_not_invent_delivered_warnings(self):
        self.start()
        self.start("two", at=200)
        self.native_completion()
        self.native_completion("two", position=2, finished=265000)
        self.collect(now=300)
        report = review.build_report(review.read_data(self.state), now=300)
        self.assertEqual(report["completion_tracking"]["recovered_completions"], 2)
        self.assertEqual(report["summary"]["warnings_emitted"], 0)
        self.assertEqual(report["assessment"]["stale"], 0)
        self.assertEqual(len(report["assessment"]["loops"]), 1)

    def test_recovered_live_repetition_can_warn_at_next_tool(self):
        self.start()
        self.start("two", at=200)
        self.native_completion()
        self.native_completion("two", position=2, finished=265000)
        original_collect = reconcile.collect

        def local_collect(db, session, now):
            return original_collect(db, session, self.native_path, now=now, force=True)

        with patch.object(reconcile, "collect", side_effect=local_collect):
            message = hook.process(
                self.event("three", command="git status"),
                self.state,
                self.config,
                now=300,
                monotonic=300,
            )
        self.assertIn("2 slow runs", message)
        with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM warning_log WHERE disposition='emitted'").fetchone()[
                    0
                ],
                1,
            )

    def test_old_recovery_does_not_spam_a_current_session(self):
        self.start()
        self.start("two", at=200)
        self.native_completion()
        self.native_completion("two", position=2, finished=265000)
        with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db, db:
            db.execute("UPDATE telemetry_meta SET value=500 WHERE key='reconciliation_activated'")
        original_collect = reconcile.collect

        def local_collect(db, session, now):
            return original_collect(db, session, self.native_path, now=now, force=True)

        with patch.object(reconcile, "collect", side_effect=local_collect):
            message = hook.process(
                self.event("three", command="git status"),
                self.state,
                self.config,
                now=600,
                monotonic=600,
            )
        self.assertIsNone(message)


if __name__ == "__main__":
    unittest.main()
