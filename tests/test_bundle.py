"""Exercise distribution boundaries in disposable checkouts."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from scripts.bundle import ROOT, git, identity
from scripts.validate import LINK, REQUIRED, guide_sections, markdown_prose


class DistributionTests(unittest.TestCase):
    def test_feedback_template_is_discoverable(self):
        name = ".github/ISSUE_TEMPLATE/prompt-feedback.md"
        guide = markdown_prose((ROOT / "CONTRIBUTING.md").read_text())
        self.assertIn(name, LINK.findall(guide))
        template = (ROOT / name).read_text()
        self.assertTrue(template.startswith("---\n"))
        metadata, body = template[4:].split("\n---\n", 1)
        for field in ("name", "about"):
            self.assertRegex(metadata, rf"(?m)^{field}: \S")
        self.assertIn("https://github.com/dock108dev/dock108-engineering/security/policy",
                      LINK.findall(markdown_prose(body)))

    def test_standalone_prompts_link_to_shared_scope(self):
        catalog = (ROOT / "README.md").read_text().split("## Prompt catalog")[1].split("## Boundaries")[0]
        prompts = [name for name in LINK.findall(catalog) if name.endswith(".md") and "pilot" not in name]
        self.assertIn("github.md", prompts)
        for name in prompts:
            with self.subTest(prompt=name):
                self.assertIn("playbook.md#scope-and-mode", LINK.findall(
                    markdown_prose((ROOT / name).read_text())))

    def test_one_skill_routes_engineering_and_maintenance(self):
        def links(name):
            return set(LINK.findall(markdown_prose((ROOT / name).read_text())))

        self.assertIn("SKILL.md", links("README.md"))
        self.assertIn("SKILL.md", links("harness.md"))
        routes = links("SKILL.md")
        self.assertNotIn("harness.md", routes)
        self.assertTrue({"engineering-review.md", "product-verification.md", "weekly.md",
                         "playbook.md#scope-and-mode", "playbook.md#cleanup-requests",
                         "playbook.md#route-the-prompts", "playbook.md#verification-and-stopping",
                         "playbook.md#final-report"} <= routes)
        domains = {"cleanup.md", "docs.md", "backend-db-cleanup.md", "abend.md",
                   "security.md", "ssot.md", "testing.md", "ci.md"}
        for source in ("playbook.md", "README.md"):
            self.assertEqual(domains - links(source), set(), source)

    def test_review_routes_in_this_distribution(self):
        for domain in ("docs", "ssot"):
            guide = f"{domain}-review.md"
            pilot = f"{domain}-review-predict-pilot.md"
            for source, target in [
                ("SKILL.md", guide), ("playbook.md", guide), ("README.md", guide),
                (f"{domain}.md", guide), (guide, pilot), ("README.md", pilot),
            ]:
                with self.subTest(source=source, target=target):
                    self.assertIn(target, LINK.findall(markdown_prose((ROOT / source).read_text())))
                    self.assertTrue((ROOT / target).is_file())

    def test_workflow_routes_reach_exported_guidance(self):
        for destination, sources in (
            ("github.md", ("SKILL", "playbook", "docs", "ci")),
            ("playbook.md#coordinate-and-resume", ("SKILL", "engineering-review")),
            ("playbook.md#verification-and-stopping",
             ("github", "product-verification", "ssot-review", "docs-review")),
            ("ssot.md#establish-authority",
             ("engineering-review", "ssot-review", "playbook", "backend-db-cleanup")),
            ("product-verification.md#check-completeness",
             ("testing", "ssot-review", "backend-db-cleanup")),
            ("product-verification.md#when-the-event-is-unavailable",
             ("SKILL", "playbook", "engineering-review", "testing")),
            ("engineering-review.md#trace-a-performance-problem",
             ("SKILL", "product-verification", "backend-db-cleanup", "ci")),
        ):
            name, _, fragment = destination.partition("#")
            for source in sources:
                with self.subTest(source=source, destination=destination):
                    links = LINK.findall(markdown_prose((ROOT / (source + ".md")).read_text()))
                    self.assertIn(destination, links)
            if fragment:
                with self.subTest(destination=destination):
                    self.assertIn(fragment, guide_sections(ROOT / name))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "clone"
        self.root.mkdir()
        self.git("init", "-q")
        (self.root / "SKILL.md").write_text("Initial instructions\n")
        self.git("add", "SKILL.md")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgSign=false", "commit", "-qm", "Initial")

    def git(self, *args):
        git(self.root, *args)

    def test_link_and_copy_reflect_installed_bytes(self):
        link = self.root.parent / "installed"
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError:
            link = self.root
        copy = self.root.parent / "copy"
        shutil.copytree(self.root, copy, ignore=shutil.ignore_patterns(".git"))
        clean = identity(link)
        self.assertIn(" clean ", clean)
        self.assertEqual(clean.split("=")[1], identity(copy).split("=")[1])
        (self.root / "SKILL.md").write_text("Edited\n")
        dirty = identity(link)
        self.assertIn(" modified ", dirty)
        self.assertNotEqual(clean.split("=")[1], dirty.split("=")[1])
        self.assertEqual((self.root / "SKILL.md").read_text(), "Edited\n")

    def test_staged_export_cannot_use_unstaged_guide(self):
        # A missing guide must stop validation before test discovery.
        for name in (*REQUIRED, "scripts/validate.py", "tests/test_validate.py"):
            dest = self.root / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / name, dest)
        self.git("add", ".")
        self.git("restore", "--staged", "docs-review.md")
        index = self.root / ".git/index"
        before = index.read_bytes()
        result = subprocess.run([sys.executable, "scripts/bundle.py", "--staged"],
                                cwd=self.root, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing required file: docs-review.md", result.stderr)
        self.assertTrue((self.root / "docs-review.md").is_file())
        self.assertEqual(index.read_bytes(), before)
