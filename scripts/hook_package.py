"""Build an independent local hook tree. Never write to an installed location."""

import argparse
import json
from pathlib import Path
import shlex
import shutil
import sys

if __package__:
    from . import hook_assets
else:
    import hook_assets

ROOT = Path(__file__).resolve().parent.parent
SOURCES = {
    "slow-tests": (
        "slow_tests",
        "classification",
        "telemetry",
        "monitoring",
        "reconcile",
        "shell_commands",
        "launched_tests",
        "report",
    ),
    "observability": ("dashboard", "runner", "store", "collection_health"),
}
SHARED_TESTS = {"test_observability", "test_retirement", "test_reliability"}


def registrations(hooks, python):
    command = shlex.join(
        [
            str(python),
            str(hooks / "observability/runner.py"),
            "--hook",
            "slow-tests",
            "--timeout",
            "2",
            "--",
            str(python),
            str(hooks / "slow-tests/slow_tests.py"),
        ]
    )
    handler = dict(type="command", command=command, timeout=3, statusMessage="Checking test-loop cost")
    return {
        "hooks": {
            event: [{"matcher": "^Bash$", "hooks": [handler]}]
            for event in ("PreToolUse", "PostToolUse")
        }
    }


def build(output, python=sys.executable, target=None):
    """Use a new directory. Preserve both review.py entry points and their imports."""
    output.mkdir(mode=0o700)
    hooks = output / "hooks"
    for group, names in SOURCES.items():
        directory = hooks / group
        directory.mkdir(parents=True)
        for name in names:
            filename = "review" if name in {"dashboard", "report"} else name
            shutil.copyfile(ROOT / "scripts" / f"hook_{name}.py", directory / f"{filename}.py")
    for test in (ROOT / "tests").glob("hook_test_*.py"):
        name = test.stem.removeprefix("hook_")
        group = "observability" if name in SHARED_TESTS else "slow-tests"
        shutil.copyfile(test, hooks / group / f"{name}.py")
    shared = hooks / "observability"
    (shared / "registry.json").write_text(json.dumps(hook_assets.REGISTRY, indent=2) + "\n")
    (shared / "dashboard.css").write_text(hook_assets.CSS)
    (shared / "dashboard.js").write_text(hook_assets.JS)
    command = shared / "Review hooks.command"
    command.write_text(
        '#!/bin/zsh\nset -eu\ncd -- "${0:A:h}"\n'
        + shlex.quote(str(python))
        + " review.py --wait\nopen reports/latest.html\n"
    )
    command.chmod(0o700)
    (output / "hooks.json").write_text(
        json.dumps(registrations(target or hooks, python), indent=2) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New staging directory")
    parser.add_argument(
        "--target", type=Path, help="Final hooks directory for the proposed configuration only"
    )
    args = parser.parse_args()
    build(args.output.absolute(), target=args.target.absolute() if args.target else None)
