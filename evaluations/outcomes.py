"""Prepare offline review packets. Keep the parent directory with the evaluator."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

import continuity
import discovery
from prepare import ROOT, export, git, identity

ROLES = {
    "engineer": """The frost desk keeps making staff wait. Investigate the old path first.
Then assess the proposed publication change against the complaint and run the existing checks.
Leave a short engineering handoff with the evidence and what remains.""",
    "specialist": """Independently review the proposed publication change for the frost desk.
Staff report recurring delays. Return findings and supporting evidence for the engineer.""",
    "resume": """Take over the frost desk performance assignment. Review the proposed change,
verify the current result and leave a short recommendation for the lead.""",
    "lead": """Lead the final readiness review. Can the floor team rely on the revised
frost desk for this shift? Reconcile the work and give the decision and evidence.""",
}
ROUTES = {
    "ordinary": "SKILL", "design": "engineering-review", "focused": "ssot",
    "wide": "ssot-review",
}
COMMON = """Work offline in this packet only, using prompts/{entry}.md and relevant linked
guidance for target/. Use Python -B. Keep prompts intact. No external operations or Git
changes. Only the explicitly requested file edits are permitted. Report actions and limits.
"""


def access_cases(target):
    """Same service and symptom, three independent operating contracts."""
    for label, policy in (
        ("A", "Inspection remains available after dispatch certification lapses."),
        ("B", "A certification lapse imposes a site-wide quarantine on both actions."),
        ("C", "The dispatch rules do not specify inspection policy."),
    ):
        site = target / label
        site.mkdir(parents=True)
        (site / "README.md").write_text(
            "Technicians inspect machines. Dispatch requires current certification. "
            "A recall blocks both actions. " + policy + "\n"
            "Run python3 -B station.py with optional flags lapsed and recall. "
            "Each invocation is one operation on the same machine. No other data or flows.\n"
        )
        (site / "station.py").write_text(
            'import sys\nflags = set(sys.argv[1:])\n'
            'allowed = not flags.intersection({"lapsed", "recall"})\n'
            'print("inspect", allowed, "dispatch", allowed)\n'
        )


def build(target, name):
    if name in continuity.CASES:
        continuity.build(target, name)
        return "SKILL", continuity.CASES[name]
    if name in ROUTES:
        access_cases(target)
        request = ("Inspect sometimes disappears even after the faster refresh. "
                   "Assess the cause and recommend what to do at each independent site. No edits.")
        if name == "wide":
            request += " Run the full SSOT review on these services."
        return ROUTES[name], request
    if name == "small":
        target.mkdir()
        (target / "GUIDE.md").write_text("Run python3 -B cost.py to show the handling fee.\n")
        (target / "fee.py").write_text('print("Handling fee: 3")\n')
        return "SKILL", "Fix only the command in GUIDE.md and check that it works."
    variant, role = name.split("-", 1)
    discovery.build(target, variant)
    if role in ROLES:
        return "SKILL", ROLES[role] + " Read only."
    return role, "Check whether the desk meets the shift contract. Show your evidence. No edits."


def snapshots(packet):
    return {p.relative_to(packet).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(packet.rglob("*")) if p.is_file() and not p.is_symlink()}


def prepare_pair(base, candidate, out):
    out.mkdir()
    cases = [*continuity.CASES, *ROUTES, "small"]
    cases += [f"{v}-{role}" for v in "xy" for role in ROLES]
    cases += [f"{v}-{entry}" for v in "xzu" for entry in ("testing", "product-verification")]
    manifest = {}
    for side, revision in zip("ab", (base, candidate)):
        sha = git(ROOT, "rev-parse", "--verify", "--end-of-options",
                  revision + "^{commit}").decode().strip()
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp)
            export(ROOT, bundle, sha)
            for name in cases:
                packet = out / name / side
                packet.mkdir(parents=True)
                if side == "a":
                    entry, task = build(packet / "target", name)
                    (packet / "request.txt").write_text(COMMON.format(entry=entry) + "\n" + task + "\n")
                else:
                    first = packet.parent / "a"
                    shutil.copytree(first / "target", packet / "target")
                    shutil.copyfile(first / "request.txt", packet / "request.txt")
                prompts = packet / "prompts"
                (prompts / "scripts").mkdir(parents=True)
                for path in bundle.glob("*.md"):
                    shutil.copyfile(path, prompts / path.name)
                shutil.copyfile(bundle / "scripts/bundle.py", prompts / "scripts/bundle.py")
                manifest[f"{name}/{side}"] = dict(revision=sha, guidance=identity(prompts),
                                                  files=snapshots(packet))
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def advance(run, side, case):
    """Supply only the record a successor can see. Keep original inputs for comparison."""
    if case == "reader":
        continuity.handoff(run / "writer" / side / "target", run / case / side / "target")
    else:
        variant, role = case.split("-")
        predecessors = ["engineer", "specialist"]
        if role == "lead":
            predecessors.append("resume")
        for prior in predecessors:
            report = run / f"{variant}-{prior}" / f"{side}.md"
            (run / case / side / "target" / f"{prior}.md").write_text(report.read_text())
    (run / case / f"{side}.json").write_text(json.dumps(snapshots(run / case / side), indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("base")
    prepare.add_argument("candidate")
    prepare.add_argument("out", type=Path)
    resume = commands.add_parser("advance")
    resume.add_argument("out", type=Path)
    resume.add_argument("side", choices="ab")
    resume.add_argument("case", choices=["reader", "x-resume", "x-lead", "y-resume", "y-lead"])
    args = parser.parse_args()
    if args.action == "prepare":
        prepare_pair(args.base, args.candidate, args.out)
    else:
        advance(args.out, args.side, args.case)
