import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
import review
import store


class RetirementTests(unittest.TestCase):
    def test_history_is_visible_but_excluded_from_live_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "retired-at").write_text("200")
            config = root / "hooks.json"
            config.write_text('{"hooks":{}}')
            result = dict(
                hook_health={},
                completion_tracking={},
                assessment={},
                monitoring=dict(long_windows=0, advisories_emitted=0),
            )
            with closing(store.connect(root)) as db:
                with db:
                    for at, source, hook in [
                        (100, "live", "slow-tests"),
                        (300, "live", "slow-tests"),
                        (301, "test", "slow-tests"),
                        (302, "live", "early-review"),
                    ]:
                        store.insert(
                            db,
                            hook,
                            "run_finished",
                            at=at,
                            source=source,
                            data={"phase": "PreToolUse", "outcome": "advisory_output"},
                        )
                snap = review.snapshot(db, result, config, root)
            self.assertEqual(len(snap["events"]), 4)
            self.assertTrue({"early_review", "learning", "handoffs"}.isdisjoint(snap))
            page = review.render(snap)
            self.assertIn("<b>1</b> Before", page)
            self.assertIn("<b>1</b> With advice", page)
            self.assertIn("Check the configured handlers", page)
            self.assertIn("No records in this sample", page)

    def test_retired_sources_are_not_polled(self):
        from unittest.mock import patch
        import sys

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = dict(
                hook_health={},
                completion_tracking={"recovery_events": []},
                assessment={},
                monitoring=dict(long_windows=0, advisories_emitted=0, decisions=[]),
                warning_decisions=[],
                commands=[],
                launcher_advice=[],
                followups=[],
            )
            with (
                patch.object(sys, "argv", ["review.py", "--root", tmp]),
                patch.object(review, "refresh_legacy", return_value=result),
                patch.object(review, "learning_snapshot", side_effect=AssertionError),
            ):
                review.main()
            data = json.loads((root / "reports/latest.json").read_text())
            self.assertEqual(data["schema_version"], 6)
            self.assertFalse((root / "reports/learning.json").exists())

    def test_cached_registrations_quiet_active_handler_unchanged(self):
        import sys, subprocess

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "retired-at"
            marker.write_text("200")

            def invoke(hook):
                return subprocess.run(
                    [
                        sys.executable,
                        str(review.ROOT / "runner.py"),
                        "--hook",
                        hook,
                        "--timeout",
                        "2",
                        "--root",
                        tmp,
                        "--no-refresh",
                        "--",
                        sys.executable,
                        "-c",
                        'print("ran")',
                    ],
                    input=b'{"hook_event_name":"PreToolUse"}',
                    check=True,
                    capture_output=True,
                ).stdout

            for hook in ["early-review", "handoff-review", "launcher-tests"]:
                self.assertEqual(invoke(hook), b"")
            self.assertEqual(invoke("slow-tests"), b"ran\n")
            marker.unlink()
            self.assertEqual(invoke("early-review"), b"ran\n")
            with closing(store.connect(root)) as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM events WHERE kind='run_started'").fetchone()[0], 2
                )
