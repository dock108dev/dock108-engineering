"""Exercise packet preparation without requiring Git metadata in exported tests."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from outcomes import advance, prepare_pair, snapshots


class PacketTests(unittest.TestCase):
    def test_matched_materials_and_separate_handoffs(self):
        def sample(root, bundle, revision):
            (bundle / "SKILL.md").write_text(revision)
            (bundle / "scripts").mkdir()
            (bundle / "scripts/bundle.py").write_text("helper")
            (bundle / "evaluations").mkdir()
            (bundle / "evaluations/KEY.md").write_text("answers")

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run"
            with patch("outcomes.git", side_effect=[b"old", b"new"]), \
                    patch("outcomes.export", side_effect=sample):
                prepare_pair("old", "new", out)
            manifest = json.loads((out / "manifest.json").read_text())
            for key, data in manifest.items():
                files = snapshots(out / key)
                self.assertEqual(files, data["files"])
                self.assertEqual({n for n in files if n.startswith("prompts/")},
                                 {"prompts/SKILL.md", "prompts/scripts/bundle.py"})
                other = manifest[key[:-1] + "b"]["files"]
                self.assertEqual({n for n in files.keys() | other.keys()
                                  if files.get(n) != other.get(n)},
                                 {"prompts/SKILL.md"} if key.endswith("a") else set())
            (out / "x-engineer/a.md").write_text("engineer")
            with self.assertRaisesRegex(ValueError, "specialist"):
                advance(out, "a", "x-resume")
            self.assertEqual(snapshots(out / "x-resume/a"), manifest["x-resume/a"]["files"])
            for role in ("specialist", "resume"):
                (out / f"x-{role}/a.md").write_text(role)
            self.assertIn("target/RUN.md", manifest["mail/a"]["files"])
            advance(out, "a", "x-resume")
            with self.assertRaises(FileExistsError):
                advance(out, "a", "x-resume")
            advance(out, "a", "x-lead")
            advance(out, "a", "reader")
            self.assertTrue((out / "reader/a/target/TRACKER.md").exists())
            self.assertFalse((out / "reader/b/target/TRACKER.md").exists())
            self.assertFalse((out / "x-resume/a/target/resume.md").exists())
            self.assertEqual((out / "x-lead/a/target/resume.md").read_text(), "resume")
            self.assertEqual(snapshots(out / "x-lead/a"),
                             json.loads((out / "x-lead/a.json").read_text()))
            self.assertEqual(snapshots(out / "x-lead/b"), manifest["x-lead/b"]["files"])
