"""Enforce the approved destination before preparing or submitting an application."""

import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discovery"))
from normalize import tracking_rows, url_key, job_keys
from datetime import datetime

COMPLETED = {"applied", "interview", "offer", "rejected", "withdrawn"}


def destination(row):
    return row.get("resolved_url") or row.get("apply_url") or row.get("url")


def require_approval(root, url, job=None, single=False):
    path = root / "jobs" / ("single_approval.json" if single else "active_batch.json")
    if not path.is_file():
        raise SystemExit(f"Approval required in {path.name}")
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = (
        data
        if isinstance(data, list)
        else next(
            (data[k] for k in ("items", "candidates", "jobs", "batch") if isinstance(data.get(k), list)),
            [data],
        )
    )
    key = url_key(url)
    if not key or urlsplit(key).scheme not in ("https", "http") or not urlsplit(key).hostname:
        raise SystemExit("Missing or invalid job destination")
    matches = [r for r in rows if url_key(destination(r)) == key and r.get("approval_status") == "approved"]

    def inactive(value):
        return str(value or "").lower().split("_")[0] in COMPLETED | {
            "skipped",
            "ignored",
            "skip",
            "pending",
            "blocked",
            "closed",
            "failed",
            "cancelled",
            "revoked",
        }

    if len(matches) != 1 or any(inactive(matches[0].get(k)) for k in ("outcome_status", "status")):
        raise SystemExit("Expected one active approval for this exact destination")
    row = matches[0]

    def renewed(event):
        # A user must explicitly approve retrying this specific recorded decision.
        if event.get("status") in COMPLETED or not event.get("id"):
            return False
        if event["id"] not in (row.get("retry_event_ids") or []):
            return False
        try:
            return datetime.fromisoformat(row["approved_at"]) > datetime.fromisoformat(event["updated_at"])
        except (ValueError, KeyError, TypeError):
            return False

    if job is not None:
        if single and row.get("submit_approved") is not True:
            raise SystemExit("Single-job approval covers preparation only")
        if not job.get("id") or row.get("job_id") != job["id"]:
            raise SystemExit("Record the assigned job_id on the approved row before submitting")
        for field in ("company", "role", "location", "requisition_id"):
            if (
                row.get(field)
                and str(job.get(field) or "").strip().casefold() != str(row[field]).strip().casefold()
            ):
                raise SystemExit(f"Approval mismatch for {field}")
        if (inactive(job.get("status")) and not renewed(job)) or url_key(job.get("apply_url") or url) != key:
            raise SystemExit("Completed job or mismatched application destination")
    keys = job_keys(row) | {key}
    for event in tracking_rows(root):
        same_req = (
            row.get("requisition_id")
            and row.get("company")
            and event.get("requisition_id") == row["requisition_id"]
            and event.get("company") == row["company"]
        )
        if (
            inactive(event.get("status"))
            and not renewed(event)
            and (
                same_req
                or keys & event["keys"]
                or event.get("id") in {row.get(k) for k in ("job_id", "discovery_tracker_id") if row.get(k)}
            )
        ):
            raise SystemExit("Application already recorded for this job")
    return row
