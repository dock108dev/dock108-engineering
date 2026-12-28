from test_runtime import confirmed_event
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

import monitoring
import review
import slow_tests as hook


class MonitoringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        self.config = dict(hook.DEFAULTS)

    def event(self, call, command, phase="PreToolUse", session="monitor-test"):
        return {
            "session_id": session,
            "tool_use_id": call,
            "tool_name": "Bash",
            "hook_event_name": phase,
            "cwd": "/project",
            "tool_input": {"command": command},
        }

    def send(self, call, command, at, phase="PreToolUse", session="monitor-test"):
        return confirmed_event(
            self.event(call, command, phase, session), self.state, self.config, now=at, monotonic=at
        )

    def run_window(self, call="first", at=100, duration=1200, script="current_watch.py"):
        command = f"uv run python {script} result.jsonl {duration}"
        self.send(call, command, at)
        return self.send(call, command, at + duration, "PostToolUse")

    def report(self):
        return review.build_report(review.read_data(self.state), now=20000)

    def test_recognizes_observed_watchers_and_explicit_duration_flags(self):
        for command, expected in [
            ("uv run python current_watch.py output.jsonl 1200", 1200),
            ("python storage_partition_watch.py output.jsonl 1800", 1800),
            ("bash observe.sh --duration 20m", 1200),
            ("python monitor.py --duration-seconds=600", 600),
            ("./soak.py --observe-for 1h", 3600),
        ]:
            with self.subTest(command=command):
                self.assertEqual(monitoring.identify(command)["planned_seconds"], expected)

    def test_reading_source_and_test_watch_modes_are_not_monitor_runs(self):
        for command in [
            "cat current_watch.py",
            "rg watch.py .",
            "pytest --watch",
            "npm run watch",
            "python -c 'print(\"monitor.py\")'",
            "cat <<'PY'\npython watch.py out.jsonl 1200\nPY",
        ]:
            with self.subTest(command=command):
                self.assertIsNone(monitoring.identify(command))

    def test_interval_and_timeout_are_not_mistaken_for_requested_duration(self):
        self.assertIsNone(
            monitoring.identify("python watch.py --interval 600 --timeout 1800")["planned_seconds"]
        )
        self.assertIsNone(monitoring.identify("python watch.py 8080 300")["planned_seconds"])

    def test_first_long_window_is_quiet_second_prompts_before_completion(self):
        self.assertIsNone(self.run_window())
        message = self.send("second", "uv run python current_watch.py changed-output.jsonl 1500", 1500)
        for phrase in [
            "25 minutes (planned)",
            "what changed",
            "why this duration",
            "focused reproduction",
            "earlier stop",
            "Proceed autonomously",
        ]:
            self.assertIn(phrase, message)
        decisions = self.report()["monitoring"]["advisories"]
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0]["phase"], "PreToolUse")

    def test_parallel_pair_is_one_window_not_a_repeat(self):
        self.assertIsNone(self.send("one", "python current_watch.py a.jsonl 1200", 100))
        self.assertIsNone(self.send("two", "python storage_partition_watch.py b.jsonl 1200", 101))
        self.assertEqual(self.report()["monitoring"]["long_windows"], 0)
        self.assertEqual(self.report()["monitoring"]["advisories_emitted"], 0)

    def test_different_monitor_script_still_counts_next_window(self):
        self.run_window()
        message = self.send("second", "python storage_partition_watch.py different.jsonl 1800", 1500)
        self.assertIn("1 earlier long observation window", message)

    def test_short_focused_followup_stays_quiet(self):
        self.run_window()
        self.assertIsNone(self.send("second", "python current_watch.py focused.jsonl 60", 1500))

    def test_prior_duration_does_not_predict_unknown_duration(self):
        command = "python monitor.py output.jsonl"
        self.send("one", command, 100)
        self.send("one", command, 700, "PostToolUse")
        self.assertIsNone(self.send("two", command, 800))
        self.assertIn("confirmed", self.send("two", command, 1400, "PostToolUse"))

    def test_post_run_advice_when_duration_was_previously_unknown(self):
        self.run_window(script="current_watch.py")
        command = "python other_monitor.py output.jsonl"
        self.assertIsNone(self.send("two", command, 1500))
        self.assertIsNotNone(self.send("two", command, 2100, "PostToolUse"))

    def test_session_isolation_and_lookback(self):
        self.run_window()
        self.assertIsNone(self.send("two", "python watch.py out.jsonl 1200", 1500, session="other"))
        self.assertIsNone(self.send("three", "python watch.py out.jsonl 1200", 30000))

    def test_cooldown_and_pre_post_deduplication(self):
        self.run_window()
        command = "python current_watch.py second.jsonl 1200"
        self.assertIsNotNone(self.send("second", command, 1500))
        self.assertIsNone(self.send("second", command, 1501))
        self.assertIsNone(self.send("paired", "python storage_watch.py pair.jsonl 1200", 1502))
        self.assertIsNone(self.send("second", command, 2700, "PostToolUse"))
        self.assertEqual(self.report()["monitoring"]["advisories_emitted"], 1)

    def test_observation_only_records_without_injecting_advice(self):
        self.config["advisory_mode"] = "observe"
        self.run_window()
        self.assertIsNone(self.send("two", "python watch.py out.jsonl 1200", 1500))
        self.assertEqual(self.report()["monitoring"]["observe_only"], 1)

    def test_parallel_runtime_is_not_added_twice(self):
        self.run_window("one", 100, 600, "current_watch.py")
        self.run_window("two", 101, 600, "storage_watch.py")
        row = self.report()["monitoring"]["windows"][0]
        self.assertEqual(row["commands"], 2)
        self.assertEqual(row["observed_seconds"], 601)

    def test_monitoring_removed_from_test_detection_queue(self):
        self.run_window()
        report = self.report()
        self.assertEqual(report["summary"]["detected_tests"], 0)
        self.assertEqual(report["assessment"]["detection_fixes"], [])
        self.assertEqual(report["detection_review_queue"], [])
        self.assertIn("Repeated long monitoring", review.render_html(report))

    def test_historical_classification_does_not_create_warnings(self):
        self.run_window()
        with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db, db:
            db.execute("DELETE FROM monitor_runs")
            db.execute("UPDATE command_log SET category='script'")
            monitoring.backfill(db, self.config)
        self.assertEqual(self.report()["monitoring"]["long_windows"], 1)
        self.assertEqual(self.report()["monitoring"]["advisories_emitted"], 0)

    def test_monitor_warning_can_receive_helpfulness_feedback(self):
        self.run_window()
        self.send("two", "python watch.py out.jsonl 1200", 1500)
        ident = self.report()["monitoring"]["advisories"][0]["warning_id"]
        review.label_feedback(self.state, "warning", ident, "helpful")
        self.assertEqual(review.read_data(self.state)["feedback"][0]["label"], "helpful")

    def test_short_historical_monitor_is_not_a_missing_test(self):
        self.run_window(duration=120)
        with closing(sqlite3.connect(self.state / "timings.sqlite3")) as db, db:
            db.execute("DELETE FROM monitor_runs")
            db.execute("UPDATE command_log SET category='script'")
            monitoring.backfill(db, self.config)
        report = self.report()
        self.assertEqual(report["assessment"]["detection_fixes"], [])
        self.assertEqual(report["monitoring"]["long_windows"], 0)


if __name__ == "__main__":
    unittest.main()
