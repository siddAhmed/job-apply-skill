#!/usr/bin/env python3
"""Open each job's URL, click common apply buttons, and print a compact summary of required fields."""
import json, re, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from lib import Session, find_job, default_resume_path, DEFAULT_RESUME_NAME, ROOT

def main():
    ids = sys.argv[1:]
    for jid in ids:
        job, jdir = find_job(jid)
        resume = jdir / DEFAULT_RESUME_NAME
        s = Session(resume_pdf=str(resume if resume.exists() else default_resume_path()))
        try:
            s.goto(job["url"]); s.settle(3.0)
            for t in ["Apply Now", "Apply for this Job", "Apply for this job", "I'm interested", "Apply To Position", "Apply now", "Apply"]:
                if s.page.locator("#first_name, #firstname, [name=cName], input#first-name-input, #_systemfield_name").count():
                    break
                loc = s.page.get_by_text(t, exact=True)
                try:
                    if loc.count() and loc.first.is_visible(timeout=400):
                        loc.first.click(timeout=4000); time.sleep(3); break
                except Exception:
                    continue
            res = s.extract()
            print("=" * 100)
            print(jid, "|", job.get("company"), "|", job.get("role"), "|", job.get("board"))
            print("URL:", res["url"])
            print("TITLE:", res["title"])
            print("TOTALS:", res["totals"])
            req = [c for c in res["controls"] if c.get("required")]
            for c in req:
                opts = ""
                if c.get("options"):
                    opts = " OPTIONS=" + json.dumps([o["text"] for o in c["options"] if o["text"]][:15])
                print(f"  REQ {c['tag']}[{c.get('type') or ''}] id={c.get('id')} name={c.get('name')} | {(c.get('label') or '')[:150]}{opts}"[:400])
            other = [c for c in res["controls"] if not c.get("required")]
            print(f"  optional controls: {len(other)}:", [(c.get('id') or c.get('name'), (c.get('label') or '')[:50]) for c in other][:25])
            print("  BUTTONS:", [b.get("text") for b in res.get("buttons", [])][:30])
        except Exception as e:
            print("=" * 100)
            print(jid, "ERROR:", str(e)[:300])
        finally:
            s.close()
            time.sleep(1)

if __name__ == "__main__":
    main()
