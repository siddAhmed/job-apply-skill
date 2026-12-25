#!/usr/bin/env python3
"""Build jobs/candidates.json from all raw search results (Hirebase hb*.json + web*.json),
deduped against the tracker."""
import datetime, glob, json, os, re, sys
from pathlib import Path
ROOT = str(Path(os.environ.get("JOB_AUTOMATION_ROOT") or str(Path.cwd())).resolve())
TRACKER = os.path.join(ROOT, "jobs", "applications.jsonl")
OUT = os.path.join(ROOT, "jobs", "candidates.json")

def tracked_urls():
    urls = set()
    for l in open(TRACKER, encoding="utf-8"):
        if l.strip():
            r = json.loads(l)
            for k in ("url", "apply_url"):
                if r.get(k):
                    urls.add(r[k])
    for jj in glob.glob(os.path.join(ROOT, "resumes", "*", "job.json")):
        try:
            j = json.load(open(jj, encoding="utf-8"))
            if j.get("url"):
                urls.add(j["url"])
        except Exception:
            pass
    return urls

def main():
    tr = tracked_urls()
    cands = {}
    for f in sorted(glob.glob(os.path.join(ROOT, "jobs", "search", "hb*.json"))):
        d = json.load(open(f, encoding="utf-8"))
        for a in d["data"]["alexandria"]:
            for j in a["data"].get("jobs", []):
                u = j.get("application_link")
                if not u:
                    continue
                c = cands.setdefault(u, {
                    "url": u,
                    "sources": [],
                    "board": j.get("job_board"),
                    "company": j.get("company_name"),
                    "company_link": j.get("company_link"),
                    "role": j.get("job_title"),
                    "location": j.get("location_raw"),
                    "location_type": j.get("location_type"),
                    "experience_level": j.get("experience_level"),
                    "yoe_range": j.get("yoe_range"),
                    "salary_range": j.get("salary_range"),
                    "date_posted": j.get("date_posted"),
                    "description_html": j.get("description"),
                    "skills": j.get("skills"),
                })
                c["sources"].append(os.path.basename(f))
                if not c.get("description_html") and j.get("description"):
                    c["description_html"] = j.get("description")
    for f in sorted(glob.glob(os.path.join(ROOT, "jobs", "search", "web*.json"))):
        d = json.load(open(f, encoding="utf-8"))
        for w in (d.get("data") or {}).get("web", []):
            u = w.get("url")
            if not u:
                continue
            if u in cands:
                cands[u]["sources"].append(os.path.basename(f))
                continue
            cands[u] = {
                "url": u, "sources": [os.path.basename(f)], "board": None,
                "company": None, "company_link": None, "role": w.get("title"),
                "location": None, "location_type": None, "experience_level": None,
                "yoe_range": None, "salary_range": None, "date_posted": None,
                "description_html": w.get("description"), "skills": None,
            }
    fresh = [c for u, c in cands.items() if u not in tr]
    def clean_html(h):
        if not h: return ""
        t = re.sub(r"<[^>]+>", " ", h)
        t = re.sub(r"&nbsp;", " ", t); t = re.sub(r"&amp;", "&", t); t = re.sub(r"&#39;", "'", t); t = re.sub(r"&quot;", '"', t)
        return re.sub(r"\s+", " ", t).strip()
    for c in fresh:
        c["description_text"] = clean_html(c.get("description_html"))
    json.dump({"generated_at": datetime.datetime.now().astimezone().date().isoformat(), "count": len(fresh), "candidates": fresh}, open(OUT, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("fresh candidates:", len(fresh), "->", OUT)

if __name__ == "__main__":
    main()
