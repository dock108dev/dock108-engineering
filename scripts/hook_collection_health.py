"""One accounting view for hook failures, collector failures, and missing exits."""

from collections import Counter
from pathlib import Path
import fcntl
import hashlib
import json
import math
import re
import time
import store


def error_records(root):
    root = Path(root)
    records = []
    paths = [
        root / "errors.previous.jsonl",
        root / "errors.jsonl",
        *sorted((root / "error-receipts").glob("*.json")),
    ]
    for path in paths:
        try:
            for line in path.read_text().splitlines():
                try:
                    r = json.loads(line)
                    if (
                        not isinstance(r, dict)
                        or type(r.get("at")) not in {int, float}
                        or not math.isfinite(r["at"])
                    ):
                        raise ValueError()
                    records.append(r)
                except ValueError:
                    records.append(
                        {
                            "id": "invalid-" + hashlib.sha256(line.encode()).hexdigest(),
                            "at": path.stat().st_mtime,
                            "error_type": "InvalidErrorRecord",
                            "operation": "read_diagnostics",
                        }
                    )
        except OSError:
            continue
    return records


def import_errors(db, root, recorder_errors, now=None):
    cutoff = (time.time() if now is None else now) - 30 * 86400
    for channel, rows in [("shared_logger", error_records(root)), ("recorder", recorder_errors)]:
        for r in rows:
            if r["at"] < cutoff:
                continue
            ident = r.get("id") or hashlib.sha256(json.dumps(r, sort_keys=True).encode()).hexdigest()
            hook = r.get("hook", "hook-review") if channel == "shared_logger" else "slow-tests"
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", hook):
                hook = "hook-review"
            data = {
                "error_type": r.get("error_type") or r.get("status", "UnknownError"),
                "reason": channel + "_failure",
                "operation": r.get("operation", "not_recorded"),
                "source_id": r.get("event_id") or ident,
            }
            for field in [
                "sqlite_code",
                "sqlite_name",
                "phase",
                "version",
                "input_bytes",
                "input_error_offset",
            ]:
                if r.get(field) is not None:
                    data[field] = r[field]
            if r.get("reason") in {"empty_input", "invalid_json"}:
                data["outcome"] = r["reason"]
            elif r.get("deferred"):
                data["outcome"] = "queued_for_replay"
            store.insert(
                db,
                hook,
                "health",
                event_id="import:health:" + channel + ":" + ident,
                at=r["at"],
                source="imported",
                run_id=r.get("run_id", ""),
                data=data,
            )


def ending_state(row, root):
    if row["data"].get("version") != "2":
        return (
            "legacy_exit_unavailable",
            "The earlier wrapper saved no independent exit receipt or liveness evidence.",
        )
    run = row["run_id"]
    if not re.fullmatch(r"[0-9a-f-]{36}", run):
        return "liveness_unavailable", "No verifiable wrapper identity."
    path = Path(root) / "run-locks" / (run + ".lock")
    try:
        with path.open("r") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return "running_observed", "The wrapper currently holds its run lock."
            return (
                "wrapper_ended_exit_unknown",
                "The wrapper released its run lock, but no hook result was recorded.",
            )
    except FileNotFoundError:
        return (
            "liveness_unavailable",
            "No exit receipt or run lock is available; a result is not inferred.",
        )
    except OSError:
        return "liveness_unavailable", "The run lock could not be inspected."


def summarize(rows, root, now=None):
    now = time.time() if now is None else now
    events = [r for r in rows if r["source"] != "test"]
    ids = {r["id"] for r in events}
    finished = {r["run_id"] for r in events if r["kind"] == "run_finished"}
    errors = []
    unmatched = []
    for r in events:
        d = r["data"]
        if r["kind"] == "health" or (
            r["kind"] == "run_finished" and (d.get("error_type") or d.get("exit_code", 0) != 0)
        ):
            origin = d.get("reason", "handler_failure") if r["kind"] == "health" else "wrapper_failure"
            delivery = (
                "replayed"
                if d.get("outcome") == "queued_for_replay" and d.get("source_id") in ids
                else "pending_replay"
                if d.get("outcome") == "queued_for_replay"
                else "not_applicable"
            )
            errors.append(
                {
                    "id": r["id"],
                    "at": r["at"],
                    "hook": r["hook"],
                    "run_id": r["run_id"],
                    "origin": origin,
                    "error_type": d.get("error_type") or "NonzeroExit",
                    "sqlite_name": d.get("sqlite_name"),
                    "operation": d.get("operation", "not_recorded"),
                    "delivery": delivery,
                }
            )
        if r["kind"] == "run_started" and r["source"] == "live" and r["run_id"] not in finished:
            state, evidence = ending_state(r, root)
            unmatched.append(
                {
                    "run_id": r["run_id"],
                    "hook": r["hook"],
                    "at": r["at"],
                    "project": r["project"],
                    "phase": d.get("phase"),
                    "state": state,
                    "evidence": evidence,
                }
            )
    errors.sort(key=lambda r: r["at"], reverse=True)
    return {
        "error_records": len(errors),
        "errors_last_24h": sum(r["at"] >= now - 86400 for r in errors),
        "errors_last_hour": sum(r["at"] >= now - 3600 for r in errors),
        "by_hook": dict(Counter(r["hook"] for r in errors)),
        "by_origin": dict(Counter(r["origin"] for r in errors)),
        "last_error_at": max((r["at"] for r in errors), default=None),
        "error_history": errors,
        "unmatched_runs": unmatched,
        "ending_states": dict(Counter(r["state"] for r in unmatched)),
        "pending_events": len(list((Path(root) / "pending").glob("*.json"))),
        "rejected_receipts": len(list((Path(root) / "pending").glob("*.rejected"))),
        "note": "Counts error records, not unique failed runs. Historical errors remain after recovery; a successful refresh does not clear them.",
    }
