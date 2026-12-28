from pathlib import Path
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

import launched_tests as live
import slow_tests as hook


class InFlightTests(unittest.TestCase):
    def test_observe_and_deduplicate(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE command_log (call TEXT, status TEXT, detected INT)")
        db.executemany(
            "INSERT INTO command_log VALUES (?,?,?)",
            [("mine", "started", 0), ("done", "completed", 0), ("direct", "started", 1)],
        )
        live.initialize(db)

        def probe(*unused):
            return [
                ("other", "pytest", 500),
                ("mine", "pytest", 299),
                ("done", "pytest", 600),
                ("direct", "pytest", 600),
                ("mine", "pytest", 300),
                ("mine", "pytest", 500),
            ]

        config = dict(hook.DEFAULTS, advisory_mode="observe")
        self.assertIsNone(live.advise(db, "session", {"mine", "done", "direct"}, config, 1000, probe))
        self.assertEqual(
            db.execute("SELECT call,child_seconds,disposition FROM launcher_advice").fetchall(),
            [("mine", 300, "observe_only")],
        )
        self.assertIsNone(live.advise(db, "session", {"mine"}, hook.DEFAULTS, 1020, probe))

    @unittest.skipUnless(sys.platform == "darwin", "uses local macOS process attribution")
    def test_running_child_and_safe_point_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "launcher.py"
            script.write_text(
                "import subprocess,sys\nsubprocess.run([sys.executable,'-m','unittest','test_timed'])\n"
            )
            (root / "test_timed.py").write_text(
                "import unittest,time\nclass Example(unittest.TestCase):\n def test_case(self): time.sleep(6)\n"
            )
            command = "mkdir -p results && python launcher.py"
            self.assertTrue(live.candidates(command))
            self.assertFalse(live.candidates("cat launcher.py"))
            session, call_id = "fixture-session", "fixture-call"
            config = dict(hook.DEFAULTS, launcher_test_seconds=1, launcher_poll_seconds=0.1)
            event = dict(
                tool_name="Bash",
                hook_event_name="PreToolUse",
                session_id=session,
                tool_use_id=call_id,
                tool_input=dict(command=command, cwd=tmp),
            )
            hook.process(event, root, config)
            # Both children inherit identity from the launcher. The sibling probe
            # attempts attribution with the wrong chat and wrong originating call.
            proc = subprocess.Popen(
                [sys.executable, script.name],
                cwd=root,
                env=dict(os.environ, CODEX_THREAD_ID=session, CODEX_TOOL_CALL_ID=call_id),
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                time.sleep(1.3)
                key = live.identity(session, call_id)
                self.assertEqual(list(live.running_tests("another-chat", {key}, 1)), [])
                self.assertEqual(list(live.running_tests(session, {"unrelated"}, 1)), [])
                self.assertIsNone(proc.poll())
                poll = dict(event, tool_use_id="second-call", tool_input=dict(command="pwd", cwd=tmp))
                self.assertIn("Launcher test advisory", hook.process(poll, root, config))
                self.assertIsNone(hook.process(dict(poll, tool_use_id="third-call"), root, config))
            finally:
                import signal

                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=3)
