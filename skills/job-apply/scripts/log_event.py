#!/usr/bin/env python3
"""Append one event to <workspace>/jobs/applications.jsonl (append-only tracker).

The workspace root is `JOB_AUTOMATION_ROOT` if set, otherwise the current working directory.

Usage:
    python <skill_dir>/scripts/log_event.py '{"id": "2026-12-21-013", "status": "applied", ...}'

If "updated_at" is missing it is filled with the current local ISO-8601 timestamp.
"""
import datetime
import json
import os
import sys
from pathlib import Path

WORKSPACE_ROOT = Path(os.environ.get("JOB_AUTOMATION_ROOT") or str(Path.cwd())).resolve()
TRACKER = WORKSPACE_ROOT / "jobs" / "applications.jsonl"


def now_local():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    row = json.loads(sys.argv[1])
    row.setdefault("updated_at", now_local())
    TRACKER.parent.mkdir(parents=True, exist_ok=True)
    with open(TRACKER, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    print("logged:", row.get("id"), row.get("status"), row["updated_at"])


if __name__ == "__main__":
    main()
