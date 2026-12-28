from test_runtime import confirmed_event
import contextlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

import review
import slow_tests as hook
import telemetry


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.config = dict(hook.DEFAULTS)

    def event(self, call, kind, command, **extra):
        return {
            "hook_event_name": kind,
            "session_id": "session",
            "tool_use_id": str(call),
            "cwd": "/project",
            "tool_name": "Bash",
            "tool_input": {"command": command},
            **extra,
        }

    def send(self, call, kind, command, now, **extra):
        return confirmed_event(
            self.event(call, kind, command, **extra),
            self.directory,
            self.config,
            now=now,
            monotonic=now,
        )

    def run_command(self, call, command, start, duration, **extra):
        self.send(call, "PreToolUse", command, start)
        return self.send(call, "PostToolUse", command, start + duration, **extra)

    def report(self, now=2000):
        return review.build_report(review.read_data(self.directory), now=now)

    def test_logs_non_tests_and_candidates_without_advisories(self):
        self.assertIsNone(self.run_command(1, "git status", 100, 2))
        self.assertIsNone(self.run_command(2, "./scripts/verify.sh", 110, 100))
        report = self.report()
        self.assertEqual(report["summary"]["commands_observed"], 2)
        self.assertEqual(report["summary"]["detected_tests"], 0)
        self.assertEqual(report["detection_review_queue"][0]["review_reason"], "test_like_syntax")

    def test_sensitive_values_never_persist(self):
        command = "TOKEN=secret-env curl --header 'Authorization: Bearer secret-token' https://private.example/secret-url"
        self.run_command(1, command, 100, 90, tool_response={"exit_code": 2, "output": "secret-output"})
        raw = (self.directory / "timings.sqlite3").read_bytes()
        for value in [
            "secret-env",
            "secret-token",
            "private.example",
            "secret-url",
            "secret-output",
            "/project",
        ]:
            self.assertNotIn(value.encode(), raw)
        self.assertEqual(self.report()["summary"]["known_failed_commands"], 1)

    def test_warning_followup_with_selection_and_shorter_duration(self):
        self.run_command(1, "pytest tests", 100, 65)
        self.run_command(2, "pytest tests", 200, 65)
        self.run_command(3, "pytest tests/test_price.py -k refund", 300, 4)
        result = self.report()["followups"][0]
        self.assertEqual(result["outcome"], "different_command")
        self.assertTrue(result["selection_hint_added"])
        self.assertTrue(result["shorter_followup"])
        self.assertEqual(result["next_test_seconds"], 4)

    def test_already_running_parallel_test_is_not_a_response(self):
        self.run_command(1, "pytest tests", 100, 65)
        self.send(2, "PreToolUse", "pytest tests", 200)
        self.send(3, "PreToolUse", "pytest test_other.py", 210)
        self.send(2, "PostToolUse", "pytest tests", 265)
        self.send(3, "PostToolUse", "pytest test_other.py", 275)
        self.assertEqual(self.report(now=300)["followups"][0]["outcome"], "awaiting_followup")
        self.assertEqual(self.report(now=3000)["followups"][0]["outcome"], "no_detected_test_in_window")

    def test_cooldown_and_observe_decisions_are_auditable(self):
        self.config["advisory_mode"] = "observe"
        for i in range(3):
            self.assertIsNone(self.run_command(i, "pytest tests", 100 + i * 70, 60))
        result = self.report()
        self.assertEqual(result["summary"]["warnings_emitted"], 0)
        self.assertEqual(result["summary"]["warnings_observed_only"], 1)
        self.assertEqual(result["summary"]["warnings_suppressed_by_cooldown"], 1)
        self.assertEqual(result["collection_modes"], {"observe": 3})
        self.assertEqual(len(result["warning_decisions"]), 2)

    def test_missing_start_incomplete_and_unknown_status_are_visible(self):
        self.send(1, "PostToolUse", "pytest", 100)
        self.send(2, "PreToolUse", "pytest", 110)
        self.run_command(3, "git status", 120, 3, tool_response="Process exited with code 1")
        result = self.report()["summary"]
        self.assertEqual(result["missing_start"], 1)
        self.assertEqual(result["started_without_completion"], 1)
        self.assertEqual(result["unknown_exit_codes"], 1)
        self.assertEqual(result["known_failed_commands"], 0)

    def test_duplicate_callbacks_do_not_duplicate_commands_or_warnings(self):
        for call, start in [(1, 100), (2, 200)]:
            self.run_command(call, "pytest", start, 65)
            self.send(call, "PostToolUse", "pytest", start + 70)
        result = self.report()
        self.assertEqual(result["summary"]["commands_observed"], 2)
        self.assertEqual(len(result["warning_decisions"]), 1)

    def test_bad_shell_parse_is_visible_without_raw_command(self):
        self.run_command(1, "pytest 'sensitive-unclosed", 100, 70)
        result = self.report()
        self.assertEqual(result["summary"]["parse_errors"], 1)
        self.assertEqual(result["detection_review_queue"][0]["shape"], "<unparsed-shell>")

    def test_old_database_upgrades_without_losing_runs(self):
        with contextlib.closing(sqlite3.connect(self.directory / "timings.sqlite3")) as db, db:
            db.execute(
                "CREATE TABLE runs (call TEXT PRIMARY KEY, scope TEXT, fingerprint TEXT, started REAL, clock REAL, finished REAL, duration REAL)"
            )
            db.execute("INSERT INTO runs VALUES ('old', 'scope', 'fp', 100, 100, 165, 65)")
        self.run_command(1, "git status", 200, 2)
        with contextlib.closing(sqlite3.connect(self.directory / "timings.sqlite3")) as db:
            self.assertIsNotNone(db.execute("SELECT * FROM runs WHERE call='old'").fetchone())

    def test_retention_and_row_cap_preserve_recent_records(self):
        self.config["max_log_rows"] = 2
        for i in range(4):
            self.run_command(i, "git status", 100 + i * 10, 1)
        self.run_command(5, "git status", 4000, 1)
        self.assertLessEqual(len(review.read_data(self.directory)["command_log"]), 3)
        self.run_command(6, "git status", 31 * 86400, 1)
        self.assertEqual(len(review.read_data(self.directory)["command_log"]), 1)

    def test_feedback_is_explicit_and_does_not_change_detection(self):
        self.run_command(1, "./verify.sh", 100, 90)
        row = self.report()["detection_review_queue"][0]
        review.label_feedback(self.directory, "command", row["command_id"], "missed_test")
        result = self.report(now=time.time())
        self.assertEqual(result["feedback"][0]["label"], "missed_test")
        self.assertEqual(hook.identify("./verify.sh"), None)
        with self.assertRaises(ValueError):
            review.label_feedback(self.directory, "command", row["command_id"], "helpful")

    def test_health_errors_do_not_leak_exception_messages(self):
        telemetry.health(
            self.directory, time.perf_counter(), "PostToolUse", "error", ValueError("secret-message")
        )
        raw = (self.directory / "health.jsonl").read_text()
        self.assertNotIn("secret-message", raw)
        result = review.build_report(review.read_data(self.directory))
        self.assertEqual(result["hook_health"]["errors"], 1)
        self.assertEqual(result["hook_health"]["error_types"], {"ValueError": 1})

    def test_corrupt_database_is_recorded_and_hook_remains_nonblocking(self):
        (self.directory / "state").mkdir()
        (self.directory / "state" / "timings.sqlite3").write_text("corrupt")
        event = self.event(1, "PreToolUse", "pytest")
        with (
            patch.object(hook, "ROOT", self.directory),
            patch("sys.stdin", io.StringIO(json.dumps(event))),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            hook.main()
        self.assertEqual(output.getvalue(), "")
        record = json.loads((self.directory / "state" / "health.jsonl").read_text())
        self.assertEqual(record["status"], "error")
        self.assertEqual(record["error_type"], "DatabaseError")
        result = review.build_report(review.read_data(self.directory / "state"))
        self.assertEqual(result["hook_health"]["storage_error"], "DatabaseError")
        self.assertEqual(result["hook_health"]["errors"], 1)

    def test_empty_report_does_not_claim_success(self):
        result = self.report()
        self.assertEqual(result["summary"]["commands_observed"], 0)
        self.assertEqual(result["hook_health"]["processing_p95_ms"], None)
        page = review.render_html(result)
        self.assertIn("No command data", page)
        self.assertIn("do not establish time saved", " ".join(result["limitations"]))


if __name__ == "__main__":
    unittest.main()
