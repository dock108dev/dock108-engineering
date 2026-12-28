#!/usr/bin/env python3
"""Preserve hook behavior while recording starts, endings, and process evidence."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid
import store


class HookInterrupted(BaseException):
    """Avoid InterruptedError: subprocess/select may internally retry that type."""

    pass


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--hook", required=True)
    p.add_argument("--timeout", type=float, required=True)
    p.add_argument("--root", default=str(store.ROOT))
    p.add_argument("--no-refresh", action="store_true")
    p.add_argument("command", nargs=argparse.REMAINDER)
    args = p.parse_args()
    cmd = args.command
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        p.error("a hook command is required")
    os.umask(0o077)
    # Existing chats can retain a pre-retirement handler list. Drain the
    # input without interpreting it or starting a retired child process.
    if (
        args.hook in {"launcher-tests", "early-review", "handoff-review"}
        and (Path(args.root) / "retired-at").is_file()
    ):
        while sys.stdin.buffer.read(65536):
            pass
        store.emit(
            args.hook, "outcome", root=args.root, data={"outcome": "retired_registration_skipped"}
        )
        return 0
    raw = sys.stdin.buffer.read()
    event = {}
    input_error = {}
    try:
        event = json.loads(raw)
        if not isinstance(event, dict):
            event = {}
            input_error = {"reason": "non_object_input"}
    except (ValueError, TypeError) as exc:
        input_error = {
            "reason": "empty_input" if not raw.strip() else "invalid_json",
            "input_error_offset": getattr(exc, "pos", 0),
        }
    run = str(uuid.uuid4())
    start = time.monotonic()
    common = {
        "root": args.root,
        "run_id": run,
        "session": str(event.get("session_id") or ""),
        "project": str(event.get("cwd") or ""),
    }
    phase = event.get("hook_event_name", "unknown")
    lock = None
    lock_path = Path(args.root) / "run-locks" / (run + ".lock")
    finished = None
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = lock_path.open("a")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        store.fallback(args.root, exc, hook=args.hook, operation="run_liveness", run_id=run)
    child = None
    code = 1
    failure = None
    out = b""
    err = b""
    interrupted_signal = 0

    def interrupted(signum, frame):
        nonlocal interrupted_signal
        interrupted_signal = signum
        # Let Popen finish assigning its child before unwinding, so cleanup
        # always has the exact process identity it owns.
        if child is not None:
            raise HookInterrupted()

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        store.emit(
            args.hook,
            "run_started",
            **common,
            data={
                "phase": phase,
                "version": "2",
                "timeout_seconds": args.timeout,
                "input_bytes": len(raw),
                **input_error,
            },
        )
        if interrupted_signal:
            raise HookInterrupted()
        env = dict(os.environ, HOOK_REVIEW_RUN_ID=run, HOOK_REVIEW_ROOT=str(args.root))
        child = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            env=env,
        )
        if interrupted_signal:
            raise HookInterrupted()
        out, err = child.communicate(raw, timeout=args.timeout)
        code = child.returncode
    except (subprocess.TimeoutExpired, HookInterrupted) as exc:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        failure = "TimeoutExpired" if isinstance(exc, subprocess.TimeoutExpired) else "InterruptedError"
        code = 124 if isinstance(exc, subprocess.TimeoutExpired) else 143
        if child is not None:
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except PermissionError:
                    try:
                        child.kill()
                    except ProcessLookupError:
                        pass
                    except OSError:
                        failure = "TerminationUnconfirmed"
            try:
                out, err = child.communicate(timeout=0.5)
            except subprocess.TimeoutExpired as cleanup:
                failure = "TerminationUnconfirmed"
                out = cleanup.output or b""
                err = cleanup.stderr or b""
                for stream in (child.stdin, child.stdout, child.stderr):
                    if stream is not None:
                        stream.close()
    except OSError as exc:
        failure = type(exc).__name__
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            payload = json.loads(out)
            advised = bool(
                isinstance(payload, dict)
                and (
                    payload.get("systemMessage")
                    or (payload.get("hookSpecificOutput") or {}).get("additionalContext")
                )
            )
        except (ValueError, TypeError, AttributeError):
            advised = False
        finished = store.emit(
            args.hook,
            "run_finished",
            **common,
            data={
                "phase": phase,
                "version": "2",
                "duration_ms": round((time.monotonic() - start) * 1000, 3),
                "exit_code": code,
                "error_type": failure,
                "outcome": "advisory_output" if advised else "no_advisory_output",
            },
        )
        if lock is not None:
            lock.close()
        if finished:
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass
    if not args.no_refresh:
        store.request_refresh(args.root)
    sys.stdout.buffer.write(out)
    sys.stdout.buffer.flush()
    sys.stderr.buffer.write(err)
    sys.stderr.buffer.flush()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main())
