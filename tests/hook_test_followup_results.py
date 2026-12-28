import json
import unittest
import review


class FollowupResults(unittest.TestCase):
    def row(self, call, start, seconds, code, status="completed"):
        return dict(
            call=call,
            scope="scope",
            project="hash",
            project_name="project",
            fingerprint=call,
            started=start,
            finished=start + seconds if seconds is not None else None,
            duration=seconds,
            detected=1,
            runner="pytest",
            shape="pytest",
            display="pytest test_" + call + ".py",
            candidate=0,
            selection="file_target",
            parse_error=0,
            exit_code=code,
            status=status,
            mode="warn",
            version="3.3",
            category="test",
            completion_source="runtime_history",
        )

    def report(self, seconds, code, status="completed", recovery=False):
        rows = [self.row("before", 100, 100, 0), self.row("after", 220, seconds, code, status)]
        if recovery:
            rows.append(self.row("recovery", 240, 2, 0))
        warning = dict(
            call="before",
            scope="scope",
            at=200,
            disposition="emitted",
            reason="repeat",
            thresholds=json.dumps(dict(window_seconds=1800)),
        )
        return review.build_report(
            dict(command_log=rows, warning_log=[warning], feedback=[], health=[]), now=3000
        )

    def test_short_failure_and_later_pass_remain_distinct(self):
        for code in (1, 4, 143):
            with self.subTest(code=code):
                r = self.report(0.1, code, recovery=True)
                f = r["followups"][0]
                self.assertTrue(f["shorter_followup"])
                self.assertFalse(f["shorter_passed"])
                self.assertEqual(f["result"], "failed")
                self.assertEqual(r["assessment"]["followup_results"]["shorter_passed"], 0)
                self.assertEqual(f["later_passing_check"]["command"], "pytest test_recovery.py")
                page = review.render_html(r)
                self.assertIn(f"Failed / error (exit {code})", page)
                self.assertIn("Later passed:", page)

    def test_success_unknown_pending_are_separate(self):
        for duration, code, status, result in [
            (5, 0, "completed", "passed"),
            (5, None, "completed", "unknown_exit"),
            (None, None, "started", "pending"),
        ]:
            with self.subTest(result=result):
                r = self.report(duration, code, status)
                self.assertEqual(r["followups"][0]["result"], result)
                self.assertEqual(r["followups"][0]["shorter_passed"], result == "passed")
        self.assertEqual(review.test_result({}), "no_followup")


if __name__ == "__main__":
    unittest.main()


class Recheck(unittest.TestCase):
    def test_cumulative_corrected_run_and_incomplete_capture(self):
        fixture = FollowupResults()
        rows = [fixture.row(str(i), 100 + i * 110, 100, 0) for i in range(3)]
        warning = {
            "version": "3.5",
            "thresholds": json.dumps(
                dict(
                    window_seconds=1800,
                    slow_seconds=60,
                    repeat_count=2,
                    cumulative_min_runs=3,
                    cumulative_seconds=300,
                )
            ),
        }
        self.assertTrue(review.runtime_recheck(rows, rows[-1], warning)["meets_threshold"])
        rows[0]["duration"] = 12
        self.assertFalse(review.runtime_recheck(rows, rows[-1], warning)["meets_threshold"])
        rows[0]["completion_source"] = "hook_callback"
        self.assertIsNone(review.runtime_recheck(rows, rows[-1], warning))
