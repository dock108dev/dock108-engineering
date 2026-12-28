"""Actual-duration checks using temporary state. No installed hook data is read."""

from contextlib import closing
import sqlite3
import unittest

import review
import slow_tests as hook
import test_completions


def confirmed_event(event, state, config, now, monotonic):
    """Supply a synthetic terminal record for existing lifecycle tests."""
    if event["hook_event_name"] == "PostToolUse" and (state / "timings.sqlite3").is_file():
        key = hook.digest(event["session_id"] + "\0" + event["tool_use_id"])
        with closing(sqlite3.connect(state / "timings.sqlite3")) as db, db:
            row = db.execute(
                "select started from command_log where call=? and status='started'", (key,)
            ).fetchone()
            if row and now >= row[0]:
                code = event.get("tool_response") or {}
                code = code.get("exit_code") if isinstance(code, dict) else None
                db.execute(
                    """update command_log set duration=?,finished=?,status='completed',
                    completion_source='runtime_history',exit_code=?,reconciled_at=? where call=?""",
                    (now - row[0], now, code, now, key),
                )
                db.execute(
                    "update runs set duration=?, finished=? where call=?", (now - row[0], now, key)
                )
    return hook.process(event, state, config, now=now, monotonic=monotonic)


class RuntimeOnly(unittest.TestCase):
    setUp = test_completions.CompletionTests.setUp
    event = test_completions.CompletionTests.event
    start = test_completions.CompletionTests.start
    native_completion = test_completions.CompletionTests.native_completion
    collect = test_completions.CompletionTests.collect
    row = test_completions.CompletionTests.row

    def callback(self, call, at):
        return hook.process(
            self.event(call, "PostToolUse"), self.state, self.config, now=at, monotonic=at
        )

    def boundary(self, at, cwd="/project"):
        event = dict(self.event(str(at), command="pwd"), cwd=cwd)
        return hook.process(event, self.state, self.config, now=at, monotonic=at)

    def test_callback_wait_is_diagnostic_and_does_not_consume_cooldown(self):
        for i in range(3):
            self.start(str(i), at=100 + i)
            self.assertIsNone(self.callback(str(i), 493.21 + i))
        report = review.build_report(review.read_data(self.state), now=500)
        self.assertEqual(report["summary"]["warnings_emitted"], 0)
        self.assertIsNone(report["summary"]["test_p95_seconds"])
        self.assertEqual(report["assessment"]["incomplete_tests"], 3)
        self.assertEqual(report["assessment"]["loops"], [])
        self.assertAlmostEqual(self.row("0")["callback_duration"], 393.21)
        for i in range(3):
            self.native_completion(str(i), position=i + 1, duration=12790, finished=112790 + i * 1000)
        self.collect(now=501)
        self.assertIsNone(self.boundary(502))
        report = review.build_report(review.read_data(self.state), now=502)
        self.assertAlmostEqual(report["summary"]["test_seconds"], 38.37)
        self.assertAlmostEqual(self.row("0")["callback_duration"], 393.21)
        self.assertEqual(report["assessment"]["incomplete_tests"], 0)

    def test_background_correction_warns_once_in_original_scope(self):
        self.start()
        self.start("two", at=200)
        self.assertIsNone(self.callback("one", 320))
        self.assertIsNone(self.callback("two", 321))
        self.native_completion()
        self.collect(now=330)
        self.assertIsNone(self.boundary(331))
        self.native_completion("two", position=2, finished=265000)
        self.collect(now=340)
        self.assertIsNone(self.boundary(341, "/elsewhere"))
        self.assertIn("130s", self.boundary(342))
        self.assertIsNone(self.boundary(343))

    def test_expired_confirmations_are_quiet(self):
        self.start()
        self.start("two", at=200)
        self.native_completion()
        self.native_completion("two", position=2, finished=265000)
        self.collect(now=3000)
        self.assertIsNone(self.boundary(3001))

    def test_unconfirmed_prior_monitor_and_plan_are_not_observations(self):
        command = "python monitor.py --duration 600"
        for call, start in [("one", 100), ("two", 900)]:
            for phase, stamp in [("PreToolUse", start), ("PostToolUse", start + 650)]:
                self.assertIsNone(
                    hook.process(
                        self.event(call, phase, command),
                        self.state,
                        self.config,
                        now=stamp,
                        monotonic=stamp,
                    )
                )
        self.native_completion(duration=12000, finished=112000)
        self.collect(now=1600)
        self.assertIsNone(
            hook.process(
                self.event("third", command=command), self.state, self.config, now=1700, monotonic=1700
            )
        )
        report = review.build_report(review.read_data(self.state), now=1750)
        self.assertEqual(report["monitoring"]["long_windows"], 0)
        self.assertEqual(report["monitoring"]["advisories_emitted"], 0)
