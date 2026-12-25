#!/usr/bin/env python3
"""Open a job's URL in the persistent Chrome, optionally click a button, print the extractor summary."""
import argparse, json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from lib import Session, find_job, compact, ROOT

ap = argparse.ArgumentParser()
ap.add_argument("--id")
ap.add_argument("--url")
ap.add_argument("--click", action="append", default=[])
ap.add_argument("--wait", type=float, default=2.0)
ap.add_argument("--save", action="store_true")
ap.add_argument("--shot")
ap.add_argument("--eval")
ap.add_argument("--full", action="store_true")
args = ap.parse_args()

if args.id:
    job, jdir = find_job(args.id)
    url = job["url"]
    resume = str(jdir / "resume.pdf") if (jdir / "resume.pdf").exists() else None
else:
    url = args.url
    resume = None

s = Session(resume_pdf=resume)
try:
    s.goto(url)
    s.settle(args.wait)
    for c in args.click:
        try:
            s.page.get_by_role("button", name=c).first.click(timeout=5000)
        except Exception:
            try:
                s.page.get_by_text(c, exact=True).first.click(timeout=5000)
            except Exception as e:
                print("CLICK FAILED", c, str(e)[:200])
        time.sleep(1.5)
    res = s.extract()
    if args.save:
        jdir = jdir if args.id else ROOT / "jobs" / "tmp"
        jdir.mkdir(parents=True, exist_ok=True)
        json.dump(res, open(jdir / "extract.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(compact(res) if not args.full else json.dumps(res, indent=1)[:20000])
    if args.eval:
        print("EVAL:", json.dumps(s.page.evaluate(args.eval), indent=1)[:5000])
    if args.shot:
        print("SHOT:", s.screenshot(args.shot))
finally:
    s.close()
