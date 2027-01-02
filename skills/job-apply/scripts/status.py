#!/usr/bin/env python3
"""Actionable status summary for the job-apply workspace.

Reads `jobs/applications.jsonl` (append-only tracker) and optional `jobs/active_batch.json`,
groups blocked applications by reason, and prints suggested next actions.

Usage:
  python scripts/status.py
  python scripts/status.py --json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def workspace_root() -> Path:
    return Path(os.environ.get("JOB_AUTOMATION_ROOT") or str(Path.cwd())).resolve()


def _classify_blocker(text: str) -> str:
    t = (text or "").lower()
    if any(w in t for w in ("captcha", "hcaptcha", "recaptcha", "turnstile", "human")):
        return "captcha"
    if any(w in t for w in ("otp", "security code", "verification code", "email code")):
        return "otp"
    if any(w in t for w in ("login", "sign in", "sign-in", "account", "password", "auth", "workos", "successfactors")):
        return "login_or_account"
    if any(w in t for w in ("missing", "question", "unknown", "answer", "unresolved", "required")):
        return "missing_answer"
    return "other"


def load_tracker_latest(root: Path) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    p = root / "jobs" / "applications.jsonl"
    if not p.is_file():
        return latest
    for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            rec = json.loads(raw)
        except json.JSONDecodeError:
            continue
        jid = rec.get("id")
        if jid:
            latest[str(jid)] = {**latest.get(str(jid), {}), **rec}
    return latest


def load_active_batch(root: Path) -> list[dict]:
    p = root / "jobs" / "active_batch.json"
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("items", "candidates", "jobs", "batch"):
            if isinstance(data.get(k), list):
                return data[k]
    return []


def build_status(root: Path) -> dict:
    latest = load_tracker_latest(root)
    counts: dict[str, int] = {}
    blocked_groups: dict[str, list[dict]] = {}

    for jid, rec in sorted(latest.items()):
        st = str(rec.get("status") or "unknown")
        counts[st] = counts.get(st, 0) + 1
        if st in ("blocked_question", "blocked_auth", "blocked_captcha"):
            reason = str(rec.get("blocked_reason") or rec.get("notes") or "")
            cat = "captcha" if st == "blocked_captcha" else ("login_or_account" if st == "blocked_auth" else _classify_blocker(reason))
            blocked_groups.setdefault(cat, []).append({
                "id": jid,
                "company": rec.get("company") or "",
                "role": rec.get("role") or "",
                "reason": reason[:160],
                "url": rec.get("apply_url") or rec.get("url") or "",
            })

    batch = load_active_batch(root)
    batch_counts: dict[str, int] = {}
    ready_to_apply = 0
    terminal_statuses = {"applied", "skipped", "rejected", "withdrawn", "blocked_question", "blocked_auth", "blocked_captcha", "blocked_board", "closed", "failed"}
    for item in batch:
        ast = str(item.get("approval_status") or item.get("status") or "unknown")
        run_st = str(item.get("status") or "").lower()
        batch_counts[ast] = batch_counts.get(ast, 0) + 1
        if ast == "approved" and run_st not in terminal_statuses:
            ready_to_apply += 1

    next_steps: list[str] = []
    if batch_counts.get("pending_approval"):
        next_steps.append(
            f"Review {batch_counts['pending_approval']} job(s) waiting in jobs/active_batch.json (reply e.g. 'approve 1-5, drop 3')."
        )
    if ready_to_apply:
        next_steps.append(
            f"Run apply loop for {ready_to_apply} approved job(s) remaining in jobs/active_batch.json."
        )
    if blocked_groups.get("missing_answer"):
        next_steps.append(
            f"Answer missing question(s) for {len(blocked_groups['missing_answer'])} blocked job(s) to unblock submission."
        )
    if blocked_groups.get("captcha") or blocked_groups.get("login_or_account"):
        n_captcha = len(blocked_groups.get("captcha", []))
        n_login = len(blocked_groups.get("login_or_account", []))
        solver_note = ""
        try:
            from captcha_setup import check_status as _captcha_status
            cap_status = _captcha_status(root)
            if cap_status.get("enabled") and cap_status.get("healthy"):
                solver_note = " (optional CAPTCHA solver is enabled: re-run apply.py or scripts/solve_captcha.py)"
            elif cap_status.get("enabled"):
                solver_note = " (CAPTCHA solver is enabled but its local server is not running; run scripts/captcha_setup.py --start)"
            else:
                solver_note = " (optional self-hosted solver is off; enable with scripts/captcha_setup.py --interactive)"
        except Exception:
            pass
        if n_captcha:
            next_steps.append(
                f"Handle {n_captcha} CAPTCHA job(s) with the solver or best-effort manual solve in the visible Chrome window{solver_note}."
            )
        if n_login:
            next_steps.append(f"Handle {n_login} login/account-gated job(s) — these need the user to sign in or decide.")
    if blocked_groups.get("otp"):
        next_steps.append(
            f"Check Gmail OTP code for {len(blocked_groups['otp'])} job(s) using `scripts/gmail_otp.py`."
        )
    if not next_steps:
        next_steps.append("Run `/job-run --discover` to find new matches, or paste a job URL to apply directly.")

    return {
        "workspace_root": str(root).replace("\\", "/"),
        "tracker_total": len(latest),
        "status_counts": dict(sorted(counts.items())),
        "blocked_total": sum(len(v) for v in blocked_groups.values()),
        "blocked_by_reason": blocked_groups,
        "active_batch_total": len(batch),
        "active_batch_counts": dict(sorted(batch_counts.items())),
        "active_batch_ready_to_apply": ready_to_apply,
        "next_steps": next_steps,
    }


def print_human(data: dict) -> None:
    print(f"Job-apply status  (workspace: {data['workspace_root']})")
    print(f"Tracker total: {data['tracker_total']}")
    if data["status_counts"]:
        parts = [f"{k}={v}" for k, v in data["status_counts"].items()]
        print("  By status: " + ", ".join(parts))
    else:
        print("  (no tracker entries yet)")

    if data["active_batch_total"]:
        bparts = [f"{k}={v}" for k, v in data["active_batch_counts"].items()]
        rdy = data.get("active_batch_ready_to_apply", 0)
        print(f"Active batch: {data['active_batch_total']} ({', '.join(bparts)}; ready_to_apply={rdy})")

    if data["blocked_total"]:
        print(f"\nBlocked ({data['blocked_total']}):")
        for cat, items in data["blocked_by_reason"].items():
            print(f"  [{cat}] ({len(items)})")
            for it in items[:10]:
                label = f"{it['id']} {it['company']} — {it['role']}".strip(" —")
                print(f"    - {label}" + (f" :: {it['reason']}" if it["reason"] else ""))
            if len(items) > 10:
                print(f"    ... and {len(items) - 10} more")

    print("\nSuggested next steps:")
    for i, s in enumerate(data["next_steps"], 1):
        print(f"  {i}. {s}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Summarize job-apply tracker, active batch, and blockers.")
    ap.add_argument("--root", default=os.environ.get("JOB_AUTOMATION_ROOT") or str(Path.cwd()))
    ap.add_argument("--json", action="store_true", help="Output JSON instead of human-readable summary")
    args = ap.parse_args()

    data = build_status(Path(args.root).resolve())
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print_human(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
