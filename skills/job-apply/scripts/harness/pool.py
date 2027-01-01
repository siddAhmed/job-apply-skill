#!/usr/bin/env python3
"""Build jobs/candidates.json from normalized local discovery files
(jobs/search/disc*.json) and recent legacy search snapshots (hb*.json + web*.json),
deduped against the tracker with canonical URLs.
"""
import argparse
import datetime
import glob
import json
import os
import re
import time
from pathlib import Path

ROOT = str(Path(os.environ.get("JOB_AUTOMATION_ROOT") or Path.cwd()).resolve())
TRACKER = os.path.join(ROOT, "jobs", "applications.jsonl")
OUT = os.path.join(ROOT, "jobs", "candidates.json")

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discovery"))
from normalize import url_key as canonical_url, load_tracked_urls, parse_date, job_keys


def _url_key(u):
    return canonical_url(u)


def _not_empty(v):
    return v not in (None, "", [], {})


def _legacy_max_age_days(root=None):
    base = Path(root or ROOT)
    prefs_path = base / "profile" / "job-preferences.json"
    if prefs_path.exists():
        try:
            prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
            val = (prefs.get("freshness") or {}).get("ignore_legacy_snapshots_older_than_days")
            if val is not None:
                return max(0, float(val))
        except Exception:
            pass
    return 14.0


def _is_legacy_fresh(path, max_age_days, now_ts=None):
    if max_age_days is None:
        return True
    now_v = time.time() if now_ts is None else now_ts
    try:
        return (now_v - os.path.getmtime(path)) <= max_age_days * 86400.0
    except OSError:
        return False


def tracked_urls(root=None):
    return load_tracked_urls(Path(root or ROOT))


def _add(cands, u, cand):
    if not isinstance(cand.get("description_text"),str):
        cand["description_text"]=""
    if not isinstance(cand.get("description_html"),str):
        cand["description_html"]=""
    key = canonical_url(u)
    if not key:
        return
    if key not in cands:
        cands[key] = cand
        return
    c = cands[key]
    dates = {str(v) for v in (c.get("date_posted"),cand.get("date_posted")) if v}
    if len(dates)>1:
        c["date_conflicts"]=sorted(set(c.get("date_conflicts") or []) | dates)
        c["date_posted"]=max(c["date_conflicts"])
    c.setdefault("merged_urls", []).append({"url": u, "source": cand.get("sources"), "reason": "same_canonical_url"})
    if len(cand.get("description_text") or "") > len(c.get("description_text") or ""):
        c["description_text"] = cand["description_text"]
    # Merge provenance and fill missing fields; never overwrite a source's good data
    # with an empty value from a duplicate.
    for s in cand.get("sources") or []:
        if s not in c.setdefault("sources", []):
            c["sources"].append(s)
    for k, v in cand.items():
        if k == "sources":
            continue
        if k == "source":
            if not c.get("source") or c.get("source") == v:
                c["source"] = v
            continue
        if not _not_empty(c.get(k)) and _not_empty(v):
            c[k] = v


def _new_candidate_from_normalized(j, source, file_name):
    u = j.get("application_link") or j.get("url")
    if not u:
        return None, None
    date = j.get("date_posted")
    # Anchor relative timestamps to their original snapshot, never to the replay date.
    if isinstance(date, str) and re.search(r"ago|yesterday|today|just posted|just now|^\d+\+?\s*[a-z]+$", date, re.I):
        stamp = str(j.get("fetched_at") or j.get("first_seen_at") or "")
        try:
            date = parse_date(date, today=datetime.date.fromisoformat(stamp[:10]))
        except ValueError:
            date = None
    return u, {
        "url": u,
        "apply_url": j.get("apply_url") or u,
        "source_url": j.get("source_url") or u,
        "source": j.get("source") or source or "discovery",
        "sources": [file_name],
        "board": j.get("job_board") or j.get("board"),
        "company": j.get("company_name") or j.get("company"),
        "company_link": j.get("company_link"),
        "role": j.get("job_title") or j.get("role") or j.get("title"),
        "location": j.get("location_raw") or j.get("location"),
        "location_type": j.get("location_type") or ("Remote" if j.get("remote") is True else j.get("remote")),
        "country_code": j.get("country_code") or j.get("country"),
        "date_basis": j.get("date_basis"),
        "date_conflicts": j.get("date_conflicts"),
        "requisition_id": j.get("requisition_id"),
        "salary_source": j.get("salary_source"),
        "experience_level": j.get("experience_level"),
        "yoe_range": j.get("yoe_range"),
        "salary_range": j.get("salary_range"),
        "date_posted": date,
        "description_html": j.get("description") or j.get("description_html"),
        "description_text": j.get("description_text") or "",
        "skills": j.get("skills") or [],
        "hiringcafe_job_id": j.get("hiringcafe_job_id"),
        "needs_url_resolution": j.get("needs_url_resolution"),
    }


def _clean_html(h):
    if not h:
        return ""
    t = re.sub(r"<[^>]+>", " ", h)
    t = re.sub(r"&nbsp;", " ", t)
    t = re.sub(r"&amp;", "&", t)
    t = re.sub(r"&#39;", "'", t)
    t = re.sub(r"&quot;", '"', t)
    return re.sub(r"\s+", " ", t).strip()


def build_pool(root=None, *, include_legacy=False, now_ts=None):
    base = str(root or ROOT)
    out_path = os.path.join(base, "jobs", "candidates.json")
    tr = tracked_urls(base)
    cands = {}
    legacy_max_age = None if include_legacy else _legacy_max_age_days(base)
    skipped_legacy = []

    # Legacy search outputs (ignored when mtime exceeds configured age unless --include-legacy).
    for f in sorted(glob.glob(os.path.join(base, "jobs", "search", "hb*.json"))):
        if not _is_legacy_fresh(f, legacy_max_age, now_ts=now_ts):
            skipped_legacy.append(os.path.basename(f))
            continue
        with open(f, encoding="utf-8") as fh:
            d = json.load(fh)
        for a in (d.get("data") or {}).get("alexandria") or []:
            for j in (a.get("data") or {}).get("jobs", []):
                u = j.get("application_link")
                if not u:
                    continue
                _add(cands, u, {
                    "url": u,
                    "apply_url": u,
                    "source_url": u,
                    "source": "hirebase_jobs_search",
                    "sources": [os.path.basename(f)],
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
                    "description_text": "",
                    "skills": j.get("skills"),
                })

    for f in sorted(glob.glob(os.path.join(base, "jobs", "search", "web*.json"))):
        if not _is_legacy_fresh(f, legacy_max_age, now_ts=now_ts):
            skipped_legacy.append(os.path.basename(f))
            continue
        with open(f, encoding="utf-8") as fh:
            d = json.load(fh)
        for w in (d.get("data") or {}).get("web", []):
            u = w.get("url")
            if not u:
                continue
            _add(cands, u, {
                "url": u, "apply_url": u, "source_url": u,
                "source": "firecrawl_search",
                "sources": [os.path.basename(f)], "board": None,
                "company": None, "company_link": None, "role": w.get("title"),
                "location": None, "location_type": None, "experience_level": None,
                "yoe_range": None, "salary_range": None, "date_posted": None,
                "description_html": w.get("description"), "description_text": "",
                "skills": None,
            })

    # Normalized local discovery output: disc-*.json (job-discovery-v1).
    for f in sorted(glob.glob(os.path.join(base, "jobs", "search", "disc*.json"))):
        with open(f, encoding="utf-8") as fh:
            d = json.load(fh)
        source = d.get("source") or "discovery"
        for j in d.get("jobs") or d.get("records") or []:
            if not isinstance(j,dict):
                continue
            u, cand = _new_candidate_from_normalized(j, source, os.path.basename(f))
            if u:
                _add(cands, u, cand)

    fresh = []
    skipped_tracked = 0
    exclusions = []
    for c in cands.values():
        keys = job_keys(c)
        keys.discard("")
        if keys & tr:
            exclusions.append({"url": c.get("url"), "matched": sorted(keys & tr)})
            skipped_tracked += 1
            continue
        if not c.get("description_text"):
            c["description_text"] = _clean_html(c.get("description_html"))
        # Drop duplicate raw HTML from candidates.json once plain text is extracted (keeps pool small & fast).
        if c.get("description_text"):
            c.pop("description_html", None)
            c.pop("description", None)
        fresh.append(c)

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    payload = {
        "generated_at": datetime.datetime.now().astimezone().date().isoformat(),
        "count": len(fresh),
        "skipped_tracked": skipped_tracked,
        "tracked_exclusions": exclusions,
        "skipped_stale_legacy_files": skipped_legacy,
        "candidates": fresh,
    }
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=1, ensure_ascii=False)
    return payload, out_path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--include-legacy", action="store_true", help="Include hb*.json and web*.json even when older than configured max age")
    args = ap.parse_args(argv)
    payload, out_path = build_pool(include_legacy=args.include_legacy)
    print(
        f"fresh candidates: {payload['count']} -> {out_path} "
        f"(skipped_tracked={payload['skipped_tracked']}, skipped_stale_legacy={len(payload['skipped_stale_legacy_files'])})"
    )


if __name__ == "__main__":
    main()
