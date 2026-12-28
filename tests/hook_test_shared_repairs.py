from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import classification
import reconcile
import telemetry
import monitoring
import test_completions
import test_report_fixes


class ChildRecovery(unittest.TestCase):
    setUp = test_completions.CompletionTests.setUp
    event = test_completions.CompletionTests.event
    start = test_completions.CompletionTests.start
    native_completion = test_completions.CompletionTests.native_completion
    row = test_completions.CompletionTests.row

    def repair(self, **kw):
        with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db:
            return reconcile.reconcile_children(db, {"test-session"}, self.native_path, 200, **kw)

    def test_parent_hook_child_history_recovers_failure(self):
        self.start()
        self.native_completion(session="child-thread", status="failed", code=1)
        self.assertEqual(len(self.repair()["recovered"]), 1)
        self.assertEqual((self.row()["duration"], self.row()["exit_code"]), (65, 1))
        self.assertEqual(self.repair()["recovered"], [])

    def test_known_scope_recovers_a_call_older_than_parent_creation(self):
        self.start()
        self.native_completion(session="child")
        with closing(sqlite3.connect(self.root / "state_5.sqlite")) as state, state:
            state.execute("CREATE TABLE threads(id, cwd, created_at, updated_at)")
            state.execute("INSERT INTO threads VALUES('test-session','/project',5000,5100)")
        with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db:
            stats = reconcile.all_sessions(db, self.root, now=5200)
            self.assertEqual((stats["recovered"], stats["errors"]), (1, []))
        self.assertEqual(self.row()["exit_code"], 0)

    def test_duplicate_outside_fallback_time_is_still_ambiguous(self):
        self.start()
        self.native_completion(session="child")
        self.native_completion(session="fork")
        self.native.execute("UPDATE thread_items SET created_at_ms=990000 WHERE thread_id='fork'")
        self.native.commit()
        self.assertEqual(self.repair()["recovered"], [])
        self.assertIsNone(self.row()["duration"])

    def test_duplicate_native_id_is_ambiguous(self):
        self.start()
        self.native_completion(session="child")
        self.native_completion(session="fork")
        self.assertEqual(self.repair()["recovered"], [])
        with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db:
            self.assertEqual(
                db.execute("select state from completion_checks").fetchone()[0], "ambiguous_identity"
            )

    def test_unknown_command_and_missing_duration_stay_unknown(self):
        self.start()
        self.native_completion("other", session="child")
        self.assertEqual(self.repair()["recovered"], [])
        self.native_completion(session="child", duration=None)
        self.assertEqual(self.repair()["recovered"], [])
        self.assertIsNone(self.row()["duration"])

    def test_scan_limit_does_not_accept_partial_uniqueness(self):
        self.start()
        self.native_completion(session="child")
        self.assertTrue(self.repair(max_rows=0)["errors"])
        self.assertIsNone(self.row()["duration"])

    def test_missing_start_uses_verified_native_runtime(self):
        self.start()
        with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db, db:
            db.execute("UPDATE command_log SET status='missing_start',started=180")
        self.native_completion(session="child", finished=165000, duration=65000)
        self.assertEqual(len(self.repair()["recovered"]), 1)
        self.assertEqual((self.row()["started"], self.row()["duration"]), (100, 65))


class ClassificationTests(unittest.TestCase):
    def test_ci_watch_is_monitoring_but_view_and_mentions_are_not(self):
        self.assertEqual(monitoring.identify("gh run watch 123")["script"], "gh run watch")
        for cmd in ["gh run view 123", "echo 'gh run watch 123'", "rg 'gh run watch' README.md"]:
            self.assertIsNone(monitoring.identify(cmd))

    def test_exact_path_and_content_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "overnight.py"
            path.write_text("import time\ntime.sleep(60)")
            item = {
                "path": str(path),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "kind": "monitoring",
                "evidence": "reviewed source",
            }
            with patch.object(classification, "rules", return_value=[item]):
                self.assertIsNotNone(classification.identify("python overnight.py", tmp))
                self.assertIsNone(classification.identify("cat overnight.py", tmp))
                self.assertIsNone(classification.identify("python -c 'print(\"overnight.py\")'", tmp))
                path.write_text('print("changed")')
                self.assertIsNone(classification.identify("python overnight.py", tmp))

    def test_target_signature_changes_without_leaking_filter(self):
        a = telemetry.describe("pytest tests/test_a.py -k secret_filter", "pytest")
        b = telemetry.describe("pytest tests/test_b.py -k private_filter", "pytest")
        self.assertNotEqual(a["selection_signature"], b["selection_signature"])
        self.assertNotIn("secret_filter", json.dumps(a))

    def test_report_compares_already_targeted_commands(self):
        fixture = test_report_fixes.ReportFixes()
        a = fixture.fixture()
        b = fixture.fixture()
        a.update(selection="file_target", display="pytest test_a.py", selection_signature="a")
        b.update(
            call="b" * 64,
            fingerprint="b" * 64,
            started=180,
            finished=200,
            duration=20,
            selection="file_target",
            display="pytest test_b.py",
            selection_signature="b",
        )
        warning = {
            "call": a["call"],
            "scope": "scope",
            "at": 171,
            "reason": "cumulative",
            "disposition": "emitted",
            "thresholds": json.dumps({"window_seconds": 1800}),
        }
        result = fixture.report([a, b], [warning])
        self.assertEqual(result["followups"][0]["target_change"], "changed")
        self.assertFalse(result["followups"][0]["selection_hint_added"])
        self.assertIn("Influence is unproven", result["assessment"]["verdict"])


if __name__ == "__main__":
    unittest.main()
