"""Evidence-backed script classifications; names alone never imply test execution."""

import hashlib
import json
from pathlib import Path
import re
import shlex
import shell_commands

RULES = Path(__file__).with_name("script_rules.json")


def rules():
    try:
        return json.loads(RULES.read_text())["rules"]
    except (OSError, ValueError, KeyError):
        return []


def command_rules():
    try:
        return json.loads(RULES.read_text()).get("commands", [])
    except (OSError, ValueError):
        return []


def identify(command, cwd):
    try:
        fingerprint = hashlib.sha256(
            json.dumps(shlex.split(command), ensure_ascii=True).encode()
        ).hexdigest()
    except ValueError:
        fingerprint = hashlib.sha256(command.encode()).hexdigest()
    for rule in command_rules():
        if fingerprint == rule["fingerprint"]:
            return {
                "script": rule["name"],
                "planned_seconds": None,
                "classification": rule["kind"],
                "evidence": rule["evidence"],
            }
    try:
        groups = shell_commands.invocations(command)
    except ValueError:
        return None
    for group in groups:
        index = 1 if re.fullmatch(r"python[\d.]*|bash|sh|zsh|node", Path(group[0]).name) else 0
        if len(group) <= index:
            continue
        path = Path(group[index])
        if not path.is_absolute():
            path = Path(cwd) / path
        for rule in rules():
            if path.resolve() != Path(rule["path"]).resolve():
                continue
            try:
                if path.stat().st_size > 262144:
                    continue
                checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                continue
            if checksum == rule["sha256"]:
                return {
                    "script": path.name,
                    "planned_seconds": None,
                    "classification": rule["kind"],
                    "evidence": rule["evidence"],
                }
    return None


def initialize(db):
    db.executescript("""CREATE TABLE IF NOT EXISTS command_classifications (
       call TEXT PRIMARY KEY, kind TEXT, evidence TEXT, at REAL);""")


def backfill(db, now):
    initialize(db)
    # Historical IDs were reviewed against actual source. Never generalize by basename.
    for rule in rules() + command_rules():
        for fingerprint in rule.get("historical_fingerprints", [rule.get("fingerprint")]):
            for call, scope, started, project in db.execute(
                "SELECT call,scope,started,project_name FROM command_log WHERE fingerprint=? AND detected=0",
                (fingerprint,),
            ).fetchall():
                if project != rule["project"]:
                    continue
                db.execute(
                    "INSERT OR REPLACE INTO command_classifications VALUES (?,?,?,?)",
                    (call, rule["kind"], rule["evidence"], now),
                )
                category = "test_launcher" if rule["kind"] == "test_launcher" else "monitoring"
                db.execute("UPDATE command_log SET category=? WHERE call=?", (category, call))
                if category == "monitoring":
                    db.execute(
                        "INSERT OR IGNORE INTO monitor_runs VALUES (?,?,?,?,NULL,'reviewed_source')",
                        (
                            call,
                            scope,
                            started,
                            Path(rule["path"]).name if "path" in rule else rule["name"],
                        ),
                    )
    for (call,) in db.execute("SELECT call FROM launcher_advice").fetchall():
        db.execute(
            "INSERT OR IGNORE INTO command_classifications VALUES (?,'test_launcher','Observed attributed child test process',?)",
            (call, now),
        )
        db.execute(
            "UPDATE command_log SET category='test_launcher' WHERE call=? AND detected=0", (call,)
        )
