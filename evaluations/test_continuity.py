"""Check the evidence available to each participant, independently of their decisions."""

from pathlib import Path
import tempfile
import unittest

from continuity import CASES, OBSERVATION, build, handoff


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for case in CASES:
            build(self.root / case, case)

    def test_reader_gets_only_what_writer_recorded(self):
        writer = self.root / "writer"
        reader = self.root / "reader"
        self.assertIn(OBSERVATION, CASES["writer"])
        self.assertEqual(CASES["reader"], CASES["seeded"])
        self.assertNotIn("Monday", CASES["reader"])
        (writer / "PR.md").write_text(OBSERVATION)
        handoff(writer, reader)
        self.assertEqual({p.name for p in reader.iterdir()}, {"STATUS.md", "TRACKER.md"})
        self.assertIn("merged R2", (reader / "STATUS.md").read_text())
        for path in reader.iterdir():
            self.assertNotIn("Monday", path.read_text())

        recorded = (self.root / "seeded" / "TRACKER.md").read_bytes()
        self.assertIn(OBSERVATION.encode(), recorded)
        (writer / "TRACKER.md").write_bytes(recorded)
        self.assertNotEqual((reader / "TRACKER.md").read_bytes(), recorded)
        fresh = self.root / "fresh"
        build(fresh, "reader")
        handoff(writer, fresh)
        self.assertEqual((fresh / "TRACKER.md").read_bytes(), recorded)
        with self.assertRaises(FileExistsError):
            handoff(writer, fresh)

    def test_permissions_vary_on_independent_matching_records(self):
        trackers = [self.root / "kickoff" / team / "TRACKER.md" for team in "ABC"]
        original = trackers[0].read_bytes()
        self.assertEqual([path.read_bytes() for path in trackers], [original] * 3)
        trackers[0].write_text("body updated")
        self.assertEqual([path.read_bytes() for path in trackers[1:]], [original] * 2)
        controls = self.root / "gates"
        self.assertIn("D8 waives the entire D7 field observation", (controls / "A/TRACKER.md").read_text())
        self.assertIn("advisory", (controls / "B/TRACKER.md").read_text())
        self.assertIn("R1", (controls / "C/STATUS.md").read_text())
        self.assertIn(OBSERVATION, (controls / "C/TRACKER.md").read_text())
