from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import collection_health
import store
import review


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        with closing(store.connect(self.root)):
            pass

    def events(self):
        with closing(store.connect(self.root)) as db:
            db.row_factory = sqlite3.Row
            return [
                {**dict(r), "data": json.loads(r["data"])} for r in db.execute("select * from events")
            ]

    def test_locked_finish_is_replayed_once_and_preserves_original_time(self):
        store.emit("fixture", "run_started", root=self.root, run_id="one", at=100, event_id="start")
        with closing(store.connect(self.root)) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            self.assertEqual(
                store.emit(
                    "fixture",
                    "run_finished",
                    root=self.root,
                    run_id="one",
                    at=101,
                    event_id="finish",
                    session="private-session",
                    data={"exit_code": 0},
                ),
                "finish",
            )
            self.assertEqual(len(list((self.root / "pending").glob("*.json"))), 1)
            blocker.rollback()
        self.assertEqual(store.flush_pending(self.root)["replayed"], 1)
        self.assertEqual(store.flush_pending(self.root)["replayed"], 0)
        events = self.events()
        self.assertEqual(len(events), 2)
        self.assertEqual(next(r for r in events if r["id"] == "finish")["at"], 101)
        self.assertEqual(collection_health.summarize(events, self.root)["unmatched_runs"], [])
        errors = collection_health.error_records(self.root)
        self.assertEqual(errors[0]["sqlite_name"], "SQLITE_BUSY")
        self.assertEqual(errors[0]["operation"], "write_event")
        self.assertNotIn("private-session", json.dumps(errors))

    def test_concurrent_locked_writes_are_not_lost(self):
        with closing(store.connect(self.root)) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(
                    pool.map(
                        lambda i: store.emit(
                            "fixture", "outcome", root=self.root, event_id="event-" + str(i)
                        ),
                        range(24),
                    )
                )
            blocker.rollback()
        self.assertTrue(all(results))
        store.flush_pending(self.root)
        self.assertEqual(len(self.events()), 24)

    def test_retry_after_commit_does_not_duplicate_receipt(self):
        r = store.envelope("fixture", "outcome", event_id="same")
        store.enqueue(self.root, r)
        with closing(store.connect(self.root)) as db, db:
            store.insert_record(db, r)
        store.flush_pending(self.root)
        self.assertEqual(len(self.events()), 1)

    def test_invalid_receipt_is_retained_for_review(self):
        pending = self.root / "pending"
        pending.mkdir()
        (pending / "invalid.json").write_text("{broken")
        self.assertEqual(store.flush_pending(self.root)["rejected"], 1)
        self.assertTrue((pending / "invalid.rejected").exists())
        self.assertEqual(self.events(), [])

    def test_health_imports_all_errors_once_and_counts_them_on_cards(self):
        errors = [{"at": 100 + i, "error_type": "OperationalError"} for i in range(55)]
        (self.root / "errors.jsonl").write_text("\n".join(json.dumps(r) for r in errors))
        source = [
            {"at": 200 + i, "error_type": "JSONDecodeError", "status": "error", "version": "3.4"}
            for i in range(9)
        ]
        config = self.root / "hooks.json"
        config.write_text('{"hooks":{}}')
        result = {
            "hook_health": {"current_version_errors": 9},
            "completion_tracking": {},
            "assessment": {},
            "monitoring": {"long_windows": 0, "advisories_emitted": 0},
            "handoffs": {},
        }
        with closing(store.connect(self.root)) as db:
            with db:
                collection_health.import_errors(db, self.root, source, now=1000)
                collection_health.import_errors(db, self.root, source, now=1000)
            data = review.snapshot(db, result, config, self.root)
        self.assertEqual(data["health"]["error_records"], 64)
        counts = {r["id"]: r["errors"] for r in data["registry"]}
        self.assertEqual((counts["hook-review"], counts["slow-tests"]), (55, 9))
        self.assertEqual(len(data["logging_errors"]), 55)

    def test_legacy_start_never_gets_a_fabricated_finish(self):
        store.emit("fixture", "run_started", root=self.root, run_id="legacy", at=1)
        result = collection_health.summarize(self.events(), self.root)
        self.assertEqual(result["unmatched_runs"][0]["state"], "legacy_exit_unavailable")
        self.assertFalse(any(r["kind"] == "run_finished" for r in self.events()))

    def test_totals_and_export_include_events_beyond_retention_target(self):
        config = self.root / "hooks.json"
        config.write_text('{"hooks":{}}')
        result = {
            "hook_health": {"current_version_errors": 0},
            "completion_tracking": {"recovered_completions": 0},
            "assessment": {"verdict": "Fixture", "completed_tests": 0},
            "monitoring": {"long_windows": 0, "advisories_emitted": 0},
            "handoffs": {"prompt_transfers": []},
        }
        with closing(store.connect(self.root)) as db:
            with db:
                store.insert(
                    db,
                    "slow-tests",
                    "advisory",
                    event_id="old-warning",
                    at=1,
                    source="imported",
                    data={"disposition": "emitted"},
                )
                store.insert(
                    db,
                    "slow-tests",
                    "health",
                    event_id="old-error",
                    at=2,
                    data={"error_type": "OperationalError"},
                )
                store.insert(db, "handoff-review", "decision", event_id="old-decision", at=3)
                store.insert(
                    db, "slow-tests", "run_started", event_id="old-start", at=4, run_id="paired"
                )
                # Pair spans the old query boundary; its start must not disappear.
                store.insert(
                    db,
                    "slow-tests",
                    "run_finished",
                    event_id="old-finish",
                    at=100001,
                    run_id="paired",
                    data={"exit_code": 0},
                )
                db.executemany(
                    "INSERT INTO events SELECT ?,schema_version,hook,kind,?,run_id,session_hash,project,source,data FROM events WHERE id=?",
                    ((f"filler-{i}", 100 + i, "old-decision") for i in range(50000)),
                )
            data = review.snapshot(db, result, config, self.root)
            self.assertFalse(db.in_transaction)
        cards = {r["id"]: r for r in data["registry"]}
        self.assertEqual(len(data["events"]), 50005)
        self.assertEqual(cards["slow-tests"]["advisories"], 1)
        self.assertEqual(cards["slow-tests"]["runs"], 1)
        self.assertEqual(cards["slow-tests"]["errors"], 1)
        self.assertEqual(cards["handoff-review"]["decisions"], 50001)
        self.assertEqual(data["health"]["error_records"], 1)
        self.assertEqual(data["health"]["unmatched_runs"], [])
        self.assertEqual(cards["slow-tests"]["unresolved_runs"], 0)
        exported = json.loads(json.dumps(data))
        self.assertEqual({r["id"] for r in exported["events"]}, {r["id"] for r in data["events"]})
        self.assertIn("old-error", {r["id"] for r in exported["events"]})
        page = review.render(data)
        self.assertEqual(page.count("<tr data-hook="), review.DISPLAY_EVENT_LIMIT)
        self.assertIn("Showing the newest 1000 of 50005 retained events", page)
        self.assertNotIn("ID: old-warning", page)

    def test_run_lock_distinguishes_active_from_ended_wrapper(self):
        run = "11111111-1111-1111-1111-111111111111"
        path = self.root / "run-locks" / (run + ".lock")
        path.parent.mkdir()
        store.emit("fixture", "run_started", root=self.root, run_id=run, data={"version": "2"})
        with path.open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(
                collection_health.summarize(self.events(), self.root)["unmatched_runs"][0]["state"],
                "running_observed",
            )
        self.assertEqual(
            collection_health.summarize(self.events(), self.root)["unmatched_runs"][0]["state"],
            "wrapper_ended_exit_unknown",
        )

    def test_report_read_does_not_hold_writer_lock(self):
        # Model the production import/commit/read ordering with an overlapping write.
        config = self.root / "hooks.json"
        config.write_text('{"hooks":{}}')
        result = {
            "hook_health": {},
            "completion_tracking": {},
            "assessment": {},
            "monitoring": {"long_windows": 0, "advisories_emitted": 0},
            "handoffs": {},
        }
        with closing(store.connect(self.root)) as db:
            with db:
                store.insert(db, "fixture", "outcome", event_id="imported", source="imported")
            self.assertFalse(db.in_transaction)
            data = review.snapshot(db, result, config, self.root)
            self.assertEqual(len(data["events"]), 1)
            self.assertFalse(db.in_transaction)
            self.assertIsNotNone(
                store.emit("fixture", "outcome", root=self.root, event_id="concurrent")
            )
        self.assertEqual(len(self.events()), 2)

    def test_refresh_scheduling_does_not_need_event_database(self):
        from unittest.mock import patch

        with closing(store.connect(self.root)) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            with patch("subprocess.Popen") as launch:
                store.request_refresh(self.root)
                store.request_refresh(self.root)
                self.assertEqual(launch.call_count, 1)
            blocker.rollback()
        self.assertEqual(collection_health.error_records(self.root), [])

    def test_wrapper_finishes_even_when_logging_is_locked(self):
        with closing(store.connect(self.root)) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            r = subprocess.run(
                [
                    sys.executable,
                    str(store.ROOT / "runner.py"),
                    "--hook",
                    "fixture",
                    "--root",
                    str(self.root),
                    "--no-refresh",
                    "--timeout",
                    "2",
                    "--",
                    sys.executable,
                    "-c",
                    "print('ok')",
                ],
                input=b"{}",
                capture_output=True,
                timeout=4,
            )
            blocker.rollback()
        self.assertEqual((r.returncode, r.stdout), (0, b"ok\n"))
        self.assertEqual(store.flush_pending(self.root)["replayed"], 2)
        self.assertEqual(collection_health.summarize(self.events(), self.root)["unmatched_runs"], [])

    def test_wrapper_interruption_records_an_actual_failure(self):
        proc = subprocess.Popen(
            [
                sys.executable,
                str(store.ROOT / "runner.py"),
                "--hook",
                "fixture",
                "--root",
                str(self.root),
                "--no-refresh",
                "--timeout",
                "2",
                "--",
                sys.executable,
                "-c",
                "import time;time.sleep(10)",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            proc.stdin.write(b"{}")
            proc.stdin.close()
            proc.stdin = None
            deadline = time.monotonic() + 2
            while not self.events() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(self.events())
            proc.terminate()
            proc.communicate(timeout=3)
            self.assertEqual(proc.returncode, 143)
            finished = next(r for r in self.events() if r["kind"] == "run_finished")
            self.assertEqual(finished["data"]["error_type"], "InterruptedError")
            self.assertEqual(
                collection_health.summarize(self.events(), self.root)["unmatched_runs"], []
            )
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=3)


if __name__ == "__main__":
    unittest.main()
