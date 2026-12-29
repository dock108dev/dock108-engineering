"""Test the actual exported layout without touching Codex settings or history."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import hook_package


class HookPackageTests(unittest.TestCase):
    def test_built_hooks(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "new install"
            hook_package.build(path)
            with self.assertRaises(FileExistsError):
                hook_package.build(path)
            config = json.loads((path / "hooks.json").read_text())["hooks"]
            self.assertEqual(set(config), {"PreToolUse", "PostToolUse"})
            for group in ("slow-tests", "observability"):
                result = subprocess.run(
                    [sys.executable, "-B", "-m", "unittest", "discover", "-q"],
                    cwd=path / "hooks" / group,
                    env=dict(os.environ, HOME=temp, CODEX_HOME=str(path), PYTHONPATH=""),
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("Ran 0 tests", result.stderr)
                print(group, result.stderr.strip())

    def test_installed_callbacks_then_native_history_then_dashboard(self):
        self.check_installed_callbacks(custom_home=False)

    def test_installed_callbacks_and_report_use_configured_home(self):
        self.check_installed_callbacks(custom_home=True)

    def check_installed_callbacks(self, custom_home):
        import shlex
        import sqlite3
        import time
        from contextlib import closing

        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            output = home / ("custom codex" if custom_home else ".codex")
            hook_package.build(output)
            groups = json.loads((output / "hooks.json").read_text())["hooks"]
            shared = output / "hooks/observability"
            tests = output / "hooks/slow-tests"
            env = dict(os.environ, HOME=temp, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1")
            env.pop("CODEX_HOME", None)
            if custom_home:
                env["CODEX_HOME"] = str(output)
            (shared / "refresh.request").write_text(str(time.time()))
            session = "12345678-aaaa-bbbb-cccc-123456789abc"

            def send(call, phase, command="pytest tests"):
                item = groups[phase][0]["hooks"][0]
                payload = dict(
                    session_id=session,
                    tool_use_id=call,
                    tool_name="Bash",
                    hook_event_name=phase,
                    cwd="/example",
                    tool_input={"command": command},
                )
                return subprocess.run(
                    shlex.split(item["command"]),
                    input=json.dumps(payload),
                    env=env,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=item["timeout"],
                ).stdout

            for key in ("one", "two"):
                self.assertEqual(send(key, "PreToolUse"), "")
                self.assertEqual(send(key, "PostToolUse"), "")
            now = time.time()
            # Simulate two finished commands whose native records arrived late.
            with closing(sqlite3.connect(tests / "state/timings.sqlite3")) as db, db:
                db.execute("UPDATE command_log SET started=?,callback_duration=393.21", (now - 150,))
                db.execute(
                    "UPDATE telemetry_meta SET value=? WHERE key='reconciliation_activated'",
                    (now - 200,),
                )
                db.execute("UPDATE history_cursors SET checked_at=0")
                self.assertEqual(db.execute("SELECT count(*) FROM warning_log").fetchone()[0], 0)
            with closing(sqlite3.connect(output / "thread_history_1.sqlite")) as native, native:
                native.execute(
                    "CREATE TABLE thread_items(thread_id,item_id,updated_at_ordinal,completed_at_ms,item_json,item_type,created_at_ms)"
                )
                for i, k in enumerate(("one", "two")):
                    end = int((now - 75 + 70 * i) * 1000)
                    native.execute(
                        "INSERT INTO thread_items VALUES(?,?,?,?,?,?,?)",
                        (
                            session,
                            k,
                            i,
                            end,
                            json.dumps(dict(status="completed", durationMs=65000, exitCode=0)),
                            "commandExecution",
                            end - 65000,
                        ),
                    )
            with closing(sqlite3.connect(output / "state_5.sqlite")) as state, state:
                state.execute("CREATE TABLE threads(id,cwd,updated_at)")
                state.execute("INSERT INTO threads VALUES(?,?,?)", (session, "/example", now))
            advisory = send("next", "PreToolUse", "pwd")
            self.assertTrue(advisory, "Expected a warning from two confirmed 65-second tests")
            self.assertIn("130s", json.loads(advisory)["hookSpecificOutput"]["additionalContext"])
            self.assertEqual(send("next", "PostToolUse", "pwd"), "")
            subprocess.run(
                [sys.executable, "-B", str(shared / "review.py"), "--wait"],
                env=env,
                capture_output=True,
                check=True,
            )
            snapshot = json.loads((shared / "reports/latest.json").read_text())
            self.assertEqual(snapshot["assessment"]["warnings"], 1)
            self.assertEqual(snapshot["summary"]["test_seconds"], 130)
            self.assertEqual(snapshot["health"]["error_records"], 0)
            self.assertEqual(snapshot["completion"]["history_errors"], [])
            self.assertTrue((shared / "reports/latest.html").is_file())
