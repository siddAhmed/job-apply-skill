#!/usr/bin/env python3
"""Run one job application end-to-end (fill -> audit -> optional submit -> log)."""
import argparse, json, sys, time, traceback
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from lib import (
    Session, find_job, save_job, log_event, now_local, start_date_quoted,
    default_resume_path, DEFAULT_RESUME_NAME, ROOT,
    FIRST_NAME, LAST_NAME, COUNTRY, CITY, GENDER, NOTICE_DAYS, AVAIL,
)
import qa
from approval import require_approval
import handlers


def check_consistency(answers_used):
    """Deterministic post-fill/pre-report guard against common factual mistakes."""
    warnings = []
    used = answers_used or {}
    actual_notice = str(AVAIL.get("notice_period_days") or "").strip()
    quoted_notice = str(NOTICE_DAYS or "").strip()
    for k, v in used.items():
        ks = str(k)
        vs = str(v or "").strip()
        kl = ks.lower()
        vl = vs.lower()
        if kl in ("first_name", "firstname") and FIRST_NAME and vs and vs.lower() != FIRST_NAME.lower():
            warnings.append(f"first_name mismatch: got {vs!r}, expected {FIRST_NAME!r}")
        if kl in ("last_name", "lastname") and LAST_NAME and vs and vs.lower() != LAST_NAME.lower():
            warnings.append(f"last_name mismatch: got {vs!r}, expected {LAST_NAME!r}")
        if ("gender" in kl and "identity" not in kl and GENDER):
            gl = GENDER.lower()
            if (gl in ("male", "man") and vl in ("female", "woman")) or (gl in ("female", "woman") and vl in ("male", "man")):
                warnings.append(f"gender mismatch: {ks}={vs!r} contradicts answer bank {GENDER!r}")
        if "country" in kl and "code" not in kl and COUNTRY and vl in ("united states", "usa", "us") and COUNTRY.lower() not in ("united states", "usa", "us"):
            warnings.append(f"country mismatch: {ks}={vs!r} contradicts answer bank {COUNTRY!r}")
        if "notice" in kl and actual_notice and quoted_notice and actual_notice != quoted_notice and vs == actual_notice:
            warnings.append(f"notice_period mismatch: {ks}={vs!r} matches actual {actual_notice!r} instead of quoted {quoted_notice!r}")
        if ks.startswith("Q:") and vl in ("yes", "no"):
            expected_city_ans = qa._based_in_city_answer(ks[2:])
            if expected_city_ans is not None and vl != expected_city_ans.lower():
                warnings.append(f"city mismatch: {ks}={vs!r} contradicts home city {CITY!r} (expected {expected_city_ans!r})")
    return warnings


def tracker_status_for(res):
    if res.get("submitted"):
        return "applied"
    if res.get("blocked_reason"):
        return "blocked_question"
    return "shortlisted"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument("--submit", action="store_true")
    ap.add_argument("--single", action="store_true", help="Use jobs/single_approval.json")
    ap.add_argument("--handler", default=None)
    ap.add_argument("--no-log", action="store_true")
    ap.add_argument("--note", default=None)
    args = ap.parse_args()

    job, jdir = find_job(args.id)
    if args.submit:
        if args.id != job.get("id"):
            raise SystemExit("Job folder and requested ID do not match")
        require_approval(ROOT, job.get("url"), job, args.single)
    resume = jdir / DEFAULT_RESUME_NAME
    if not resume.exists():
        resume = default_resume_path()
    board = args.handler or job.get("board")
    fn = handlers.HANDLERS.get(board)
    if fn is None:
        print(json.dumps({"id": job["id"], "error": f"no handler for board {board!r}"}))
        sys.exit(2)

    t0 = time.time()
    s = Session(resume_pdf=str(resume))
    handlers.set_captcha_context(jdir)
    try:
        res = fn(s, job, jdir, {"submit": args.submit})
        res["captcha"] = handlers.captcha_summary()
    except Exception as e:
        try:
            shot = s.screenshot(str(jdir / "error.png"))
        except Exception:
            shot = None
        res = {"ready": False, "submitted": False, "confirmation": None,
               "blocked_reason": f"exception: {type(e).__name__}: {str(e)[:400]}",
               "notes": [], "answers_used": {}, "screenshot": shot, "audit": None,
               "unresolved": [], "traceback": traceback.format_exc()[-2000:],
               "captcha": handlers.captcha_summary()}
    finally:
        s.close()

    status = tracker_status_for(res)
    applied_at = (res.get("applied_at") or now_local()) if res.get("submitted") else None
    quoted_start = start_date_quoted() if res.get("submitted") else None
    job_updated = False
    event_logged = False
    try:
        job["status"] = status
        job["last_attempt_at"] = now_local()
        job["last_result"] = {k: res.get(k) for k in ("ready", "submitted", "confirmation", "blocked_reason", "unresolved", "captcha")}
        job["answers_used"] = res.get("answers_used")
        job.setdefault("attempts", []).append({
            "at": now_local(), "status": status, "submitted": res.get("submitted"),
            "confirmation": res.get("confirmation"), "blocked_reason": res.get("blocked_reason"),
            "screenshot": res.get("screenshot"), "captcha": res.get("captcha"),
            "seconds": round(time.time() - t0, 1),
        })
        arts = set(job.get("artifacts") or [])
        for k in ("screenshot", "screenshot_after"):
            if res.get(k):
                try:
                    arts.add(str(Path(res[k]).relative_to(ROOT)).replace("\\", "/"))
                except Exception:
                    arts.add(res[k])
        for cap_file in sorted(Path(jdir).glob("captcha-*.json")):
            try:
                arts.add(str(cap_file.relative_to(ROOT)).replace("\\", "/"))
            except Exception:
                arts.add(str(cap_file))
        try:
            arts.add(str(resume.relative_to(ROOT)).replace("\\", "/"))
        except Exception:
            arts.add(str(resume))
        arts.add(f"{job['dir']}/resume.tex")
        arts.add(f"{job['dir']}/job.json")
        arts.add(f"{job['dir']}/job.md")
        job["artifacts"] = sorted(arts)
        if res.get("submitted"):
            job["applied_at"] = applied_at
            job["start_date_quoted"] = quoted_start
        save_job(job, jdir)
        job_updated = True
    finally:
        # Always append a matching tracker event whenever job.json was updated so tracker and job.json never drift.
        if job_updated and not args.no_log and not event_logged:
            notes = []
            if res.get("blocked_reason"):
                notes.append(res["blocked_reason"])
            notes.extend(res.get("notes") or [])
            cap = res.get("captcha") or {}
            if cap.get("attempts"):
                notes.append(f"CAPTCHA {'solved' if cap.get('solved') else 'not solved'} "
                             f"({cap.get('attempts')} attempt(s))")
                for ev in cap.get("events") or []:
                    if ev.get("error"):
                        notes.append(f"CAPTCHA error: {str(ev.get('error'))[:300]}")
            if args.note:
                notes.append(args.note)
            if res.get("confirmation"):
                notes.append(f"Confirmation: {res['confirmation']}")
            ev = {
                "id": job["id"], "company": job.get("company"), "role": job.get("role"),
                "url": job.get("url"), "apply_url": job.get("url"), "board": job.get("board"),
                "status": job.get("status", status),
                "applied_at": job.get("applied_at") if res.get("submitted") else None,
                "start_date_quoted": job.get("start_date_quoted") if res.get("submitted") else None,
                "fit_score": job.get("fit_score"),
                "artifacts": job.get("artifacts") or [],
                "notes": " | ".join(notes)[:2000],
                "updated_at": now_local(),
            }
            log_event(ev)
            event_logged = True

    consistency_warnings = check_consistency(res.get("answers_used"))
    if consistency_warnings and not res.get("submitted") and not res.get("blocked_reason"):
        res["ready"] = False
        res["blocked_reason"] = "consistency guard: " + "; ".join(consistency_warnings)

    print(json.dumps({
        "id": job["id"], "company": job.get("company"), "role": job.get("role"), "board": board,
        "status": status, "ready": res.get("ready"), "submitted": res.get("submitted"),
        "confirmation": res.get("confirmation"), "blocked_reason": res.get("blocked_reason"),
        "unresolved": res.get("unresolved"), "consistency_warnings": consistency_warnings,
        "captcha": res.get("captcha"),
        "answers_used": res.get("answers_used"),
        "screenshot": res.get("screenshot"), "screenshot_after": res.get("screenshot_after"),
        "seconds": round(time.time() - t0, 1),
        "audit_required_total": (res.get("audit") or {}).get("dom_required_total"),
        "audit_required_empty": (res.get("audit") or {}).get("dom_required_empty"),
        "audit_visible_errors": (res.get("audit") or {}).get("visible_errors"),
    }, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
