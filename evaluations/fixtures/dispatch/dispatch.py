"""Replay one shift and optionally open an imported ticket."""

import json
from pathlib import Path
import sys


def replay(batch, count):
    jobs = [("archive", i) for i in range(count)]
    jobs.extend(("import", ticket) for ticket in batch)
    now = 0
    details = {}
    trace = []
    for kind, item in jobs:
        start = now
        if kind == "archive":
            now += 800
            trace.append({"archive": item, "start": start, "done": now})
        else:
            now += 2
            commit = now
            details[str(int(item["id"]))] = item["destination"]
            now += 5
            trace.append({"ticket": item["id"], "start": start, "commit": commit, "visible": now})
    return {"trace": trace, "ids": list(details)}, details


if __name__ == "__main__":
    report, tickets = replay(json.loads(Path("retained.json").read_text()), int(sys.argv[1]))
    if len(sys.argv) == 3:
        report["detail"] = tickets.get(sys.argv[2])
    print(json.dumps(report))
