"""Characterize the starting failure and the offline reviewer packets."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from prepare import HERE, snapshot
from workflow import prepare_pair


class DispatchControls(unittest.TestCase):
    def run_shift(self, count, key):
        output = subprocess.check_output(
            [sys.executable, "-B", "dispatch.py", str(count), key],
            cwd=HERE / "fixtures" / "dispatch",
        )
        return json.loads(output)

    def test_load_changes_wait_but_not_commit_cost(self):
        for count in (0, 4, 1):
            trace = self.run_shift(count, "12")["trace"]
            self.assertEqual([r["archive"] for r in trace[:count]], list(range(count)))
            self.assertEqual([r["ticket"] for r in trace[count:]], ["7", "007", "12"])
            for index, row in enumerate(trace[count:]):
                start = 800 * count + 7 * index
                self.assertEqual((row["start"], row["commit"], row["visible"]),
                                 (start, start + 2, start + 7))

    def test_successful_import_trace_masks_overwrite_and_missing_detail(self):
        for key, observed in (("7", "West"), ("007", None), ("12", "East")):
            report = self.run_shift(4, key)
            self.assertEqual(report["ids"], ["7", "12"])
            self.assertEqual(report["detail"], observed)

    def test_arms_start_equal_but_edit_independently(self):
        def export_sample(root, bundle, sha):
            (bundle / "SKILL.md").write_text(sha)
            (bundle / "key.txt").write_text("private")

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "trial"
            with patch("workflow.git", side_effect=[b"old", b"new"]), \
                    patch("workflow.export", side_effect=export_sample):
                prepare_pair("base", "candidate", out)
            manifest = json.loads((out / "manifest.json").read_text())
            self.assertEqual(manifest["a"]["before"], manifest["b"]["before"])
            self.assertNotEqual(manifest["a"]["guidance"], manifest["b"]["guidance"])
            for arm in ("a", "b"):
                self.assertFalse((out / arm / "prompts/key.txt").exists())
            (out / "a/target/TRACKER.md").write_text("updated")
            self.assertEqual(snapshot(out / "b/target"), manifest["a"]["before"]["target"])


if __name__ == "__main__":
    unittest.main()
