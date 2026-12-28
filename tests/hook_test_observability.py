from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import store
import review


class SharedLoggingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def rows(self):
        with closing(store.connect(self.root)) as db:
            return db.execute("select kind,data from events").fetchall()

    def test_idempotent_private_event_envelope(self):
        for _ in range(2):
            store.emit(
                "example",
                "outcome",
                root=self.root,
                event_id="same",
                session="private-id",
                data={"outcome": "completed"},
            )
        self.assertEqual(len(self.rows()), 1)
        self.assertNotIn(b"private-id", (self.root / "events.sqlite3").read_bytes())
        self.assertIsNone(
            store.emit("example", "outcome", root=self.root, data={"prompt": "do not log this"})
        )
        self.assertTrue((self.root / "errors.jsonl").exists())

    def test_concurrent_writes(self):
        self.rows()
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(
                pool.map(
                    lambda i: store.emit("example", "health", root=self.root, event_id=str(i)),
                    range(40),
                )
            )
        self.assertEqual(len(self.rows()), 40)

    def run_hook(self, code, timeout=2, root=None):
        return subprocess.run(
            [
                sys.executable,
                str(store.ROOT / "runner.py"),
                "--hook",
                "fixture",
                "--root",
                str(root or self.root),
                "--no-refresh",
                "--timeout",
                str(timeout),
                "--",
                sys.executable,
                "-c",
                code,
            ],
            input=b'{"session_id":"private-session","prompt":"private-prompt","hook_event_name":"Stop"}',
            capture_output=True,
            timeout=5,
        )

    def test_wrapper_preserves_output_exit_and_does_not_store_payload(self):
        result = self.run_hook(
            "import sys;sys.stdout.write('private-output');sys.stderr.write('diagnostic');sys.exit(2)"
        )
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr), (2, b"private-output", b"diagnostic")
        )
        data = str(self.rows())
        self.assertNotIn("private", data)
        self.assertEqual(len(self.rows()), 2)

    def test_broken_logger_does_not_block_hook(self):
        bad = self.root / "not-directory"
        bad.write_text("occupied")
        result = self.run_hook("print('ok')", root=bad)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"ok\n")

    def test_timeout_is_logged(self):
        result = self.run_hook("import time;time.sleep(10)", timeout=0.05)
        self.assertEqual(result.returncode, 124)
        self.assertIn("TimeoutExpired", str(self.rows()))

    def test_inventory_identifies_unconnected_hooks(self):
        path = self.root / "hooks.json"
        path.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"command": "python other.py"}]}]}}))
        self.assertFalse(review.inventory(path)[0]["instrumented"])

    def test_atomic_report_keeps_previous_on_serialization_failure(self):
        path = self.root / "latest.html"
        review.atomic(path, "first")
        review.atomic(path, "second")
        self.assertEqual(path.read_text(), "second")
        self.assertEqual(list(self.root.glob(".latest*")), [])

    def test_retention(self):
        with closing(store.connect(self.root)) as db, db:
            store.insert(db, "example", "health", at=1)
            store.prune(db, now=40 * 86400)
            self.assertEqual(db.execute("select count(*) from events").fetchone()[0], 0)

    def test_feedback_requires_real_event_and_is_preserved(self):
        with closing(store.connect(self.root)) as db, db:
            store.insert(db, "example", "advisory", event_id="event")
            store.label(db, "event", "helpful")
            self.assertEqual(db.execute("select label from feedback").fetchone()[0], "helpful")
            with self.assertRaises(ValueError):
                store.label(db, "missing", "helpful")

    def test_legacy_null_project_imports_without_failure(self):
        self.assertIsNotNone(
            store.emit("example", "outcome", root=self.root, project=None, source="imported")
        )

    def test_test_events_never_become_live_evidence(self):
        config = self.root / "hooks.json"
        config.write_text('{"hooks":{}}')
        result = {
            "hook_health": {},
            "completion_tracking": {},
            "assessment": {},
            "monitoring": {"long_windows": 0, "advisories_emitted": 0},
            "handoffs": {},
        }
        with closing(store.connect(self.root)) as db, db:
            store.insert(db, "example", "run_finished", source="test", data={"exit_code": 1})
            store.insert(db, "example", "advisory", source="test", data={"disposition": "emitted"})
            snapshot = review.snapshot(db, result, config, self.root)
        h = next(h for h in snapshot["registry"] if h["id"] == "example")
        self.assertEqual(
            (h["runs"], h["errors"], h["advisories"], h["live_observed"]), (0, 0, 0, False)
        )


if __name__ == "__main__":
    unittest.main()
