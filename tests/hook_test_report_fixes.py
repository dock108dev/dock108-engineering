import unittest

import review
import shell_commands
import slow_tests as hook
import telemetry


class ReportFixes(unittest.TestCase):
    def test_pasted_test_source_is_not_a_test_run(self):
        command = "cat <<'PY' > example.py\npytest tests\nprint(\"don't parse this\")\nPY\n"
        self.assertIsNone(hook.identify(command))
        description = telemetry.describe(command, None)
        self.assertEqual(description["category"], "read")
        self.assertEqual(description["candidate"], 0)
        self.assertNotIn("pytest", description["display"])

    def test_real_test_after_heredoc_is_detected(self):
        command = "python3 - <<'PY'\nprint(\"don't mistake code for shell\")\nPY\nuv run python -m pytest tests/test_price.py -k refund"
        self.assertEqual(hook.identify(command), "pytest")
        description = telemetry.describe(command, "pytest")
        self.assertIn("test_price.py", description["display"])
        self.assertEqual(description["selection"], "filtered")
        self.assertNotIn("refund", description["display"])

    def test_search_mentions_and_quoted_separators_are_not_candidates(self):
        for command in [
            "rg pytest tests/test_price.py",
            "cat tests/test_price.py",
            "echo 'hello; pytest tests'",
            "python -c 'print(\"pytest\")'",
        ]:
            with self.subTest(command=command):
                self.assertIsNone(hook.identify(command))
                self.assertEqual(telemetry.describe(command, None)["candidate"], 0)

    def test_multiple_and_tab_stripped_heredocs(self):
        command = "cat <<A <<-'B'\npytest tests\nA\n\tpytest other\n\tB\npytest real.py"
        self.assertEqual(hook.identify(command), "pytest")
        self.assertEqual(len(shell_commands.invocations(command)), 2)

    def test_comments_and_function_definitions_are_not_test_execution(self):
        self.assertIsNone(hook.identify("echo hello # pytest tests\n# pytest more"))
        with self.assertRaises(ValueError):
            hook.identify("my_test() {\npytest tests\n}")

    def test_readable_summary_preserves_names_but_not_private_values(self):
        description = telemetry.describe(
            "TOKEN=secret pytest /private/project/tests/test_price.py -k private-filter --token secret-value",
            "pytest",
        )
        self.assertIn("test_price.py", description["display"])
        for value in ["private-filter", "secret-value", "TOKEN", "/private/project"]:
            self.assertNotIn(value, description["display"])

    def fixture(self):
        return {
            "call": "a" * 64,
            "scope": "scope",
            "project": "p",
            "project_name": "example-app",
            "fingerprint": "f" * 64,
            "started": 100,
            "finished": 170,
            "duration": 70,
            "detected": 1,
            "runner": "pytest",
            "shape": "pytest tests",
            "display": "pytest tests",
            "candidate": 0,
            "selection": "unspecified",
            "parse_error": 0,
            "exit_code": None,
            "status": "completed",
            "mode": "warn",
            "version": "3.0",
            "completion_source": "runtime_history",
            "category": "test",
        }

    def report(self, rows, warnings=None):
        return review.build_report(
            {"command_log": rows, "warning_log": warnings or [], "feedback": [], "health": []}, now=1000
        )

    def test_legacy_and_hook_development_do_not_inflate_results(self):
        legacy, own, ordinary = self.fixture(), self.fixture(), self.fixture()
        legacy["version"] = "2.0"
        own["project_name"] = "slow-tests"
        a = self.report([legacy, own, ordinary])["assessment"]
        self.assertEqual(a["completed_tests"], 1)
        self.assertEqual(a["legacy_records"], 1)
        self.assertEqual(a["self_check_records"], 1)

    def test_unfinished_test_never_becomes_zero_second_success(self):
        row = self.fixture()
        row.update(status="started", finished=None, duration=None)
        report = self.report([row])
        self.assertEqual(report["assessment"]["completed_tests"], 0)
        self.assertEqual(report["assessment"]["stale"], 1)
        self.assertIn("not counted as zero-second runs", review.render_html(report))

    def test_loops_require_expensive_repetitions_inside_window(self):
        first, second = self.fixture(), self.fixture()
        second.update(started=200, finished=280, duration=80, call="b" * 64)
        a = self.report([first, second])["assessment"]
        self.assertEqual(len(a["loops"]), 1)
        self.assertEqual(a["loops"][0]["seconds"], 150)
        second.update(started=3000, finished=3080)
        self.assertEqual(self.report([first, second])["assessment"]["loops"], [])

    def test_review_queue_contains_slow_unknown_runner_not_fast_searches(self):
        search, wrapper = self.fixture(), self.fixture()
        search.update(detected=0, category="search", candidate=1, duration=0.3)
        wrapper.update(
            detected=0, category="script", candidate=1, display="python run_tests.py", duration=120
        )
        a = self.report([search, wrapper])["assessment"]
        self.assertEqual(len(a["detection_fixes"]), 1)
        self.assertEqual(a["detection_fixes"][0]["command"], "python run_tests.py")

    def test_html_has_real_names_and_hides_internal_ids(self):
        row = self.fixture()
        row.update(detected=0, category="script", candidate=1, display="python run_tests.py")
        page = review.render_html(self.report([row]))
        self.assertIn("example-app", page)
        self.assertIn("python run_tests.py", page)
        self.assertNotIn("ffffffffffffffff", page)
        self.assertNotIn("<arg>", page)
        self.assertIn("<details>", page)


if __name__ == "__main__":
    unittest.main()
