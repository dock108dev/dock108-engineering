from test_runtime import confirmed_event
import concurrent.futures
import contextlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import slow_tests as hook


class SlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = dict(hook.DEFAULTS)

    def event(self, call, kind, command="pytest tests", session="one", cwd="/repo"):
        return {
            "session_id": session,
            "tool_use_id": str(call),
            "cwd": cwd,
            "hook_event_name": kind,
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }

    def send(self, event, clock):
        return confirmed_event(event, self.root, self.config, now=10000 + clock, monotonic=clock)

    def run_test(self, call, start, duration, **kwargs):
        self.send(self.event(call, "PreToolUse", **kwargs), start)
        return self.send(self.event(call, "PostToolUse", **kwargs), start + duration)

    def test_recognizes_common_runners_and_wrappers(self):
        for command in [
            "pytest tests",
            "uv run python -m pytest -q",
            "npm run test:unit",
            "pnpm exec vitest run",
            "cargo test",
            "go test ./...",
            "node --test",
            "CI=1 poetry run pytest",
            "cd /tmp && pytest",
            "cd /tmp\npytest",
            "bash -lc 'pytest tests'",
            "npx playwright test",
            "make test-unit",
        ]:
            with self.subTest(command=command):
                self.assertIsNotNone(hook.identify(command))

    def test_ignores_mentions_and_unrelated_commands(self):
        for command in [
            "echo pytest",
            "rg pytest .",
            "python -c 'print(\"pytest\")'",
            "npm install",
            "git status",
            "cat tests/test_foo.py",
            "echo 'npm test'",
        ]:
            with self.subTest(command=command):
                self.assertIsNone(hook.identify(command))

    def test_warns_after_second_slow_run(self):
        self.assertIsNone(self.run_test(1, 0, 65))
        message = self.run_test(2, 70, 70)
        self.assertIn("2 slow runs", message)
        self.assertIn("135s", message)
        self.assertIn("repository-required", message)

    def test_fast_repeats_stay_quiet(self):
        for i in range(5):
            self.assertIsNone(self.run_test(i, i * 10, 5))

    def test_different_commands_accumulate(self):
        self.assertIsNone(self.run_test(1, 0, 100, command="pytest tests/a"))
        self.assertIsNone(self.run_test(2, 110, 100, command="pytest tests/b"))
        message = self.run_test(3, 220, 100, command="pytest tests/c")
        self.assertIn("3 test commands (3 distinct) accumulated 300s", message)
        self.assertNotIn("same", message)
        self.assertNotIn("Callback timing", message)
        self.assertLess(len(message), 260)

    def test_accumulated_fast_duplicates_are_counted_once_per_fingerprint(self):
        for i in range(5):
            self.assertIsNone(self.run_test(i, i * 52, 50))
        self.assertIn("6 test commands (1 distinct)", self.run_test(5, 260, 50))

    def test_isolates_sessions_and_directories(self):
        self.run_test(1, 0, 65)
        self.assertIsNone(self.run_test(2, 70, 65, session="two"))
        self.assertIsNone(self.run_test(3, 140, 65, cwd="/different"))

    def test_cooldown_and_expiry(self):
        self.run_test(1, 0, 60)
        self.assertIsNotNone(self.run_test(2, 70, 60))
        self.assertIsNone(self.run_test(3, 140, 60))
        self.assertIsNotNone(self.run_test(4, 260, 60))
        self.assertIsNone(self.run_test(5, 2200, 60))

    def test_duplicate_events_count_once(self):
        self.send(self.event(1, "PreToolUse"), 0)
        self.send(self.event(1, "PreToolUse"), 50)
        self.assertIsNone(self.send(self.event(1, "PostToolUse"), 65))
        self.assertIsNone(self.send(self.event(1, "PostToolUse"), 70))
        self.assertIn("130s", self.run_test(2, 80, 65))

    def test_missing_start_and_reboot_clock_stay_quiet(self):
        self.assertIsNone(self.send(self.event(1, "PostToolUse"), 10))
        self.send(self.event(2, "PreToolUse"), 100)
        self.assertIsNone(self.send(self.event(2, "PostToolUse"), 1))

    def test_whitespace_normalized_but_arguments_preserved(self):
        self.run_test(1, 0, 65, command="pytest   tests")
        self.assertIsNotNone(self.run_test(2, 70, 65, command="pytest tests"))
        self.run_test(3, 300, 65, command="pytest 'tests a'")
        self.config["cumulative_seconds"] = 10000
        self.assertIsNone(self.run_test(4, 400, 65, command="pytest tests a"))

    def test_no_command_arguments_or_output_saved(self):
        self.run_test(1, 0, 65, command="TOKEN=private-value pytest tests")
        self.assertNotIn(b"private-value", (self.root / "timings.sqlite3").read_bytes())

    def test_parallel_calls_not_lost(self):
        self.run_test("init", 0, 1)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda i: self.run_test(i, 10, 65), range(4)))
        self.assertEqual(sum(result is not None for result in results), 1)
        with contextlib.closing(sqlite3.connect(self.root / "timings.sqlite3")) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM runs WHERE finished IS NOT NULL").fetchone()[0], 5
            )

    def test_retention(self):
        self.run_test(1, 0, 65)
        self.run_test(2, 700000, 65)
        with contextlib.closing(sqlite3.connect(self.root / "timings.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0], 1)

    def test_fail_open_for_bad_input_and_corrupt_state(self):
        for raw in ["not-json", "[]", "null", json.dumps(self.event(1, "PreToolUse"))]:
            (self.root / "state").mkdir(exist_ok=True)
            (self.root / "state" / "timings.sqlite3").write_text("corrupt")
            with (
                patch.object(hook, "ROOT", self.root),
                patch("sys.stdin", io.StringIO(raw)),
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                hook.main()
            self.assertEqual(out.getvalue(), "")

    def test_output_is_only_advisory_context(self):
        with (
            patch.object(hook, "ROOT", self.root),
            patch.object(hook, "process", return_value="Focus the check."),
            patch("sys.stdin", io.StringIO("{}")),
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            hook.main()
        self.assertEqual(
            json.loads(out.getvalue()),
            {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": "Focus the check.",
                }
            },
        )


if __name__ == "__main__":
    unittest.main()
