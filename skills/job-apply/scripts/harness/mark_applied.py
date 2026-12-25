#!/usr/bin/env python3
"""Manually promote a job to `applied` in job.json + tracker (when confirmation text wasn't auto-detected)."""
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from lib import find_job, save_job, log_event, now_local, start_date_quoted, DEFAULT_RESUME_NAME, ROOT

ap = argparse.ArgumentParser()
ap.add_argument("--id", required=True)
ap.add_argument("--confirmation", required=True)
ap.add_argument("--note", default="")
ap.add_argument("--applied-at", default=None)
args = ap.parse_args()

job, jdir = find_job(args.id)
when = args.applied_at or now_local()
job["status"] = "applied"
job["applied_at"] = when
job["start_date_quoted"] = start_date_quoted()
job["last_result"] = {"ready": True, "submitted": True, "confirmation": args.confirmation, "blocked_reason": None, "unresolved": []}
job.setdefault("attempts", []).append({"at": when, "status": "applied", "submitted": True, "confirmation": args.confirmation, "blocked_reason": None, "screenshot": str(jdir / "confirmation.png") if (jdir / "confirmation.png").exists() else None})
arts = set(job.get("artifacts") or [])
for f in (DEFAULT_RESUME_NAME, "resume.tex", "job.json", "job.md", "form.png", "confirmation.png"):
    if (jdir / f).exists():
        arts.add(f"{job['dir']}/{f}")
job["artifacts"] = sorted(arts)
save_job(job, jdir)
ev = {"id": job["id"], "company": job.get("company"), "role": job.get("role"), "url": job.get("url"), "apply_url": job.get("url"),
      "board": job.get("board"), "status": "applied", "applied_at": when, "start_date_quoted": job["start_date_quoted"],
      "fit_score": job.get("fit_score"), "artifacts": job["artifacts"],
      "notes": f"Confirmation: {args.confirmation}" + (f" | {args.note}" if args.note else ""),
      "updated_at": now_local()}
log_event(ev)
print("updated", args.id, "->", "applied", when)
