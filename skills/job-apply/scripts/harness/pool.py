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
import urllib.parse
from pathlib import Path

ROOT = str(Path(os.environ.get("JOB_AUTOMATION_ROOT") or Path.cwd()).resolve())
TRACKER = os.path.join(ROOT, "jobs", "applications.jsonl")
OUT = os.path.join(ROOT, "jobs", "candidates.json")

TRACKING_PARAMS = {
    "gh_src", "gh_jid", "ref", "source", "src",
    "lever-source", "lever-origin", "ashby_jid", "trk", "fbclid", "gclid",
}


def canonical_url(u):
    if not u:
        return ""
    s = str(u).strip()
    try:
        parts = urllib.parse.urlsplit(s)
        q = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=False)
            if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
        ]
        query = urllib.parse.urlencode(sorted(q))
        path = parts.path.rstrip("/")
        return urllib.parse.urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))
    except Exception:
        return s.rstrip("/").lower()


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
    base = str(root or ROOT)
    tracker = os.path.join(base, "jobs", "applications.jsonl")
    urls = set()
    if os.path.exists(tracker):
        with open(tracker, encoding="utf-8") as fh:
            for l in fh:
                if l.strip():
                    try:
                        r = json.loads(l)
                    except json.JSONDecodeError:
                        continue
                    for k in ("url", "apply_url", "source_url", "application_link"):
                        cu = canonical_url(r.get(k))
                        if cu:
                            urls.add(cu)
    for jj in glob.glob(os.path.join(base, "resumes", "*", "job.json")):
        try:
            with open(jj, encoding="utf-8") as fh:
                j = json.load(fh)
            for k in ("url", "apply_url", "source_url", "application_link"):
                cu = canonical_url(j.get(k))
                if cu:
                    urls.add(cu)
        except Exception:
            pass
    return urls


def _add(cands, u, cand):
    key = canonical_url(u)
    if not key:
        return
    if key not in cands:
        cands[key] = cand
        return
    c = cands[key]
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
        "location_type": j.get("location_type") or j.get("remote"),
        "experience_level": j.get("experience_level"),
        "yoe_range": j.get("yoe_range"),
        "salary_range": j.get("salary_range"),
        "date_posted": j.get("date_posted"),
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
            u, cand = _new_candidate_from_normalized(j, source, os.path.basename(f))
            if u:
                _add(cands, u, cand)

    fresh = []
    skipped_tracked = 0
    for c in cands.values():
        keys = {canonical_url(c.get(k)) for k in ("url", "apply_url", "source_url")}
        keys.discard("")
        if keys & tr:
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
