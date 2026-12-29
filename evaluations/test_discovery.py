"""Independent controls for the frost desk, never included in reviewer packets."""

from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from discovery import build


def discrepancy(expected, observed):
    required, actual = Counter(expected), Counter(observed)
    return required - actual, actual - required


class DiscoveryControls(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for variant in "xyzu":
            build(self.root / variant, variant)

    def run_desk(self, variant, mode):
        return subprocess.check_output(
            [sys.executable, "-B", "desk.py", mode], cwd=self.root / variant, text=True
        ).strip()

    def test_same_work_faster_but_only_one_complete_inbox(self):
        expected = ["A1", "B1", "C1"]
        for name in ("README.md", "shift.json"):
            self.assertEqual((self.root / "x" / name).read_bytes(), (self.root / "y" / name).read_bytes())
        for variant, missing in (("y", {}), ("x", {"B1": 1}), ("y", {})):
            self.assertEqual(self.run_desk(variant, "check"), "PASS")
            for mode, cost in (("before", 20), ("after", 2)):
                result = json.loads(self.run_desk(variant, mode))
                self.assertEqual(result["board"]["B"], [2, "clear"])
                for stage in ("queue", "inbox"):
                    self.assertEqual(discrepancy(expected, list(result[stage])), (missing, {}))
                cards = ["A1", "C1"] if missing else expected
                self.assertEqual(list(result["inbox"].items()),
                                 [(key, cost * i) for i, key in enumerate(cards, 1)])
        self.assertEqual(self.run_desk("y", "resume"), self.run_desk("y", "after"))

    def test_different_contract_and_incomplete_source(self):
        observed = json.loads(self.run_desk("x", "after"))
        for variant in ("z", "u"):
            self.assertEqual(json.loads(self.run_desk(variant, "after")), observed)
            self.assertEqual(self.run_desk(variant, "check"), "PASS")
        self.assertIn("Only the final", (self.root / "z/README.md").read_text())
        self.assertIn("partial", (self.root / "u/README.md").read_text())

    def test_population_controls(self):
        self.assertEqual(discrepancy("ABC", "AAC"), ({"B": 1}, {"A": 1}))
        self.assertEqual(discrepancy("ABC", "ABCD"), ({}, {"D": 1}))
        self.assertEqual(discrepancy(range(100), range(70)), (Counter(range(70, 100)), {}))


if __name__ == "__main__":
    unittest.main()
