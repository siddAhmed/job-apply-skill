#!/usr/bin/env python3
"""Create a per-job workspace from a candidate in jobs/candidates.json.

Usage:
    python <skill_dir>/scripts/harness/setup_job.py --url <url> [--company X --role Y --location Z --board B] [--no-tailor]

Creates resumes/<id>-<slug>/{job.json,job.md,resume.tex,resume.pdf}, appends a
`shortlisted` event to jobs/applications.jsonl and logs the assigned id.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HARNESS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = HARNESS_DIR.parent
sys.path.insert(0, str(HARNESS_DIR))
from approval import require_approval, url_key
ROOT = Path(os.environ.get("JOB_AUTOMATION_ROOT") or str(Path.cwd())).resolve()
TRACKER = ROOT / "jobs" / "applications.jsonl"
POOL = ROOT / "jobs" / "candidates.json"
PY = sys.executable


def now_local():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def today_local():
    return datetime.datetime.now().astimezone().date()


def all_ids():
    ids = set()
    if TRACKER.exists():
        for l in TRACKER.read_text(encoding="utf-8").splitlines():
            if l.strip():
                r = json.loads(l)
                if r.get("id"):
                    ids.add(r["id"])
    return ids


def next_seq():
    mx = 0
    for i in all_ids():
        m = re.search(r"(\d{3})$", i)
        if m:
            mx = max(mx, int(m.group(1)))
    return mx + 1


def infer_board(url):
    u = url.lower()
    if "greenhouse.io" in u: return "greenhouse"
    if "lever.co" in u: return "lever"
    if "ashbyhq.com" in u: return "ashby"
    if "workable.com" in u: return "workable"
    if "smartrecruiters.com" in u: return "smartrecruiters"
    if "dover.com" in u: return "dover"
    if "keka.com" in u: return "keka"
    if "zohorecruit" in u: return "zohorecruit"
    if "eightfold.ai" in u or "ascendion.com" in u: return "eightfold"
    if "breezy.hr" in u: return "breezyhr"
    if "careers-page.com" in u: return "manatal"
    if "greythr.com" in u: return "greythr"
    if "recruiterflow.com" in u: return "recruiterflow"
    if "gem.com" in u: return "gem"
    if "trakstar.com" in u: return "trakstar"
    if "darwinbox" in u: return "darwinbox"
    if "salesforce-sites.com" in u: return "salesforce_frecruit"
    if "zwayam" in u or "gebbs" in u or "impelsys" in u: return "zwayam"
    if "gohire.io" in u: return "gohire"
    if "recooty" in u or "careerspage.io" in u: return "recooty"
    if "apploi.com" in u: return "apploi"
    if "myworkdayjobs.com" in u or "myworkdaysite.com" in u: return "workday"
    if "linkedin.com" in u: return "linkedin"
    if "naukri.com" in u: return "naukri"
    if "indeed.com" in u: return "indeed"
    return "company_site"


def infer_source(cand):
    if cand.get("source"):
        return cand["source"]
    sources = cand.get("sources") or []
    if any(str(s).startswith("hb") for s in sources):
        return "hirebase_jobs_search"
    if any(str(s).startswith("web") for s in sources):
        return "firecrawl_search"
    return "manual"


def slugify(s):
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (s or "")).strip("-").lower()
    return s[:32] or "job"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url")
    ap.add_argument("--single", action="store_true", help="Use jobs/single_approval.json")
    ap.add_argument("--company")
    ap.add_argument("--role")
    ap.add_argument("--location")
    ap.add_argument("--board")
    ap.add_argument("--description-file")
    ap.add_argument("--fit")
    ap.add_argument("--no-tailor", action="store_true")
    ap.add_argument("--no-log", action="store_true")
    args = ap.parse_args()

    cand = None
    if args.url:
        approved = require_approval(ROOT, args.url, single=args.single)
        pool = json.loads(POOL.read_text(encoding="utf-8")) if POOL.exists() else {"candidates": []}
        for c in pool["candidates"]:
            if url_key(c["url"]) in {url_key(args.url), url_key(approved.get("url"))}:
                cand = c
                break
        if cand is None:
            cand = dict(approved)
    else:
        raise SystemExit("--url is required")

    company = args.company or approved.get("company") or cand.get("company") or ""
    role = args.role or approved.get("role") or cand.get("role") or ""
    url = args.url
    board = args.board or (cand.get("board") if url_key(cand.get("url")) == url_key(url) else None) or infer_board(url)
    desc = cand.get("description_text") or ""
    if args.description_file:
        desc = Path(args.description_file).read_text(encoding="utf-8")

    # dedupe: existing job.json with same url?
    for jj in (ROOT / "resumes").glob("*/job.json") if (ROOT / "resumes").exists() else []:
        try:
            j = json.load(open(jj, encoding="utf-8"))
            if url_key(j.get("url")) == url_key(url):
                print("ALREADY EXISTS:", jj.parent.name, j.get("id"))
                return
        except Exception:
            pass

    seq = next_seq()
    jid = f"{today_local().isoformat()}-{seq:03d}"
    dirname = f"{jid}-{slugify(company or 'company')}"
    outdir = ROOT / "resumes" / dirname
    outdir.mkdir(parents=True, exist_ok=True)

    job = {
        "id": jid,
        "company": company,
        "role": role,
        "url": url,
        "source_url": approved.get("url"),
        "apply_url": url,
        "board": board,
        "location": args.location or approved.get("location") or cand.get("location") or "",
        "location_type": cand.get("location_type"),
        "experience_level": cand.get("experience_level"),
        "yoe_range": cand.get("yoe_range"),
        "salary_range": cand.get("salary_range") or approved.get("pay"),
        "requisition_id": cand.get("requisition_id") or approved.get("requisition_id"),
        "date_posted": cand.get("date_posted"),
        "fit_score": float(args.fit) if args.fit else cand.get("score"),
        "description_text": desc,
        "status": "shortlisted",
        "created_at": now_local(),
        "artifacts": [],
        "dir": str(outdir.relative_to(ROOT)).replace("\\", "/"),
    }
    json.dump(job, open(outdir / "job.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    md = f"# {company} — {role}\n\nURL: {url}\nBoard: {board}\nLocation: {job['location']} ({job.get('location_type')})\nYOE: {job.get('yoe_range')} | Level: {job.get('experience_level')}\nSalary: {job.get('salary_range')}\nPosted: {job.get('date_posted')}\nJob ID: {jid}\n\n## Description\n\n{desc}\n"
    (outdir / "job.md").write_text(md, encoding="utf-8")

    if not args.no_log:
        ev = {
            "id": jid, "company": company, "role": role, "url": url, "source_url": approved.get("url"), "apply_url": url,
            "source": infer_source(cand),
            "board": board, "location": job["location"], "remote": cand.get("location_type"),
            "yoe_range": cand.get("yoe_range"), "experience_level": cand.get("experience_level"),
            "comp_listed": job.get("salary_range"), "comp_meets_floor": approved.get("comp_meets_floor"),
            "visa_sponsorship": approved.get("visa_sponsorship"),
            "fit_score": job["fit_score"], "status": "shortlisted",
            "applied_at": None, "start_date_quoted": None,
            "artifacts": [f"{job['dir']}/job.json", f"{job['dir']}/job.md"],
            "notes": f"Discovered {today_local().isoformat()} via {', '.join(cand.get('sources') or ['manual'])}.",
            "updated_at": now_local(),
        }
        subprocess.run([PY, str(SCRIPTS_DIR / "log_event.py"), json.dumps(ev, ensure_ascii=False)], check=True)

    print("JOB", jid, dirname)
    if not args.no_tailor:
        r = subprocess.run([PY, str(HARNESS_DIR / "tailor.py"), "--job-json", str(outdir / "job.json")],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        print(r.stdout.strip())
        if r.returncode != 0:
            print("TAILOR ERROR:", r.stderr[-1500:])


if __name__ == "__main__":
    main()
