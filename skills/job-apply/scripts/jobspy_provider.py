#!/usr/bin/env python3
"""python-jobspy fallback provider for Naukri, LinkedIn, Indeed, Glassdoor.

- Conservative sequential defaults (small result counts, freshness window,
  per-site cooldowns).
- Disk cache so a repeated query within TTL makes no request.
- Deduplicates against jobs/applications.jsonl and resumes/*/job.json.
- When a result has a direct URL on a known ATS, appends (ats, slug) to
  scripts/ats_boards.csv so future ATS polling is free.
- Output: jobs/search/disc-jobspy.json (pool-compatible schema).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

from discovery_common import (
    DiskCache,
    UsageTracker,
    append_ats_board,
    filter_tracked,
    load_pipeline_config,
    make_pool_record,
    parse_ats_board,
    reconfigure_stdio,
    workspace_root,
)
# Optional override hook for tests; None resolves dynamically against workspace_root().
ATS_BOARDS_CSV: Path | None = None
from normalize import (
    title_vocabulary, atomic_write_json,
    clean_text,
    html_to_text,
    infer_experience_level,
    load_json,
    match_title,
    merge_output_file,
    parse_yoe_from_text,
    url_key,
)

SOURCE = "jobspy"
SITES = ("naukri", "linkedin", "indeed", "glassdoor")
BOARD_ALIASES = {"breezyhr": "breezy"}


def _json_safe(value: Any):
    """Convert pandas/date/NaN values into JSON-cache-safe primitives."""
    if value is None:
        return None
    if isinstance(value, (_dt.datetime, _dt.date)):
        return value.isoformat()
    if isinstance(value, float):
        if math.isnan(value):
            return None
        return value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    # pandas NaT / Timestamp-like objects
    try:
        if value != value:  # NaN/NaT
            return None
    except Exception:
        pass
    try:
        iso = value.isoformat()
        if isinstance(iso, str):
            return iso
    except Exception:
        pass
    return value


def _val(value: Any):
    if value is None:
        return None
    try:
        if isinstance(value, float) and math.isnan(value):
            return None
    except Exception:
        pass
    if isinstance(value, str) and value.strip().lower() in {"", "nan", "none", "nat"}:
        return None
    return value


def _date_only(value: Any) -> str | None:
    value = _val(value)
    if value is None:
        return None
    try:
        return value.date().isoformat()
    except Exception:
        s = str(value)
        return s[:10] if len(s) >= 10 and s[4] == "-" and s[7] == "-" else None


def _period(value: Any) -> str | None:
    s = clean_text(value).lower()
    if not s:
        return None
    if "hour" in s:
        return "hourly"
    if "month" in s:
        return "monthly"
    if "week" in s:
        return "weekly"
    if "day" in s:
        return "daily"
    if "year" in s or "annual" in s:
        return "yearly"
    return s


def _salary(row: dict) -> dict | None:
    lo = _val(row.get("min_amount"))
    hi = _val(row.get("max_amount"))
    if lo is None and hi is None:
        return None
    try:
        lo = int(float(lo)) if lo is not None else None
        hi = int(float(hi)) if hi is not None else None
    except (TypeError, ValueError):
        pass
    return {
        "min": lo,
        "max": hi,
        "currency": clean_text(_val(row.get("currency"))) or None,
        "period": _period(_val(row.get("interval"))),
    }


def _location_type(row: dict) -> str | None:
    is_remote = _val(row.get("is_remote"))
    if is_remote is True or str(is_remote).lower() == "true":
        return "Remote"
    wfh = clean_text(_val(row.get("work_from_home_type"))).lower()
    if "remote" in wfh:
        return "Remote"
    if "hybrid" in wfh:
        return "Hybrid"
    if "office" in wfh or "on-site" in wfh or "onsite" in wfh:
        return "In-Person"
    return None


def _skills(value: Any) -> list[str]:
    s = clean_text(_val(value))
    if not s:
        return []
    return [x.strip() for x in s.split(",") if x.strip()]


def answer_bank_search_terms(root: Path) -> list[str]:
    bank = load_json(root / "profile" / "answer-bank.json", default={}) or {}
    roles = [str(x).strip() for x in (bank.get("target_roles") or []) if str(x).strip()]
    return roles or ["AI Engineer", "Software Engineer", "Backend Engineer", "Python Engineer"]


def _query_plan(terms: list[str], locations: list[str], cap: int, offset: int = 0) -> list[tuple[str, str]]:
    """Rotate cities each time all terms have been queried, including non-coprime lengths."""
    terms = list(dict.fromkeys(terms))
    locations = list(dict.fromkeys(locations))
    pairs = [(term, locations[(i + shift) % len(locations)])
             for shift in range(len(locations)) for i, term in enumerate(terms)]
    return [pairs[i % len(pairs)] for i in range(offset, offset + min(len(pairs), max(0, cap)))]


def normalize_row(row: dict, *, site: str, term: str, location: str) -> dict | None:
    board_url = clean_text(_val(row.get("job_url")))
    direct_url = clean_text(_val(row.get("job_url_direct")))
    url = direct_url or board_url
    if not url:
        return None
    title = clean_text(_val(row.get("title")))
    company = clean_text(_val(row.get("company")))
    if not title or not company:
        return None
    desc = clean_text(_val(row.get("description")))
    desc_text = html_to_text(desc)
    exp_range = clean_text(_val(row.get("experience_range")))
    yoe = parse_yoe_from_text(exp_range) or parse_yoe_from_text(desc_text)
    level = infer_experience_level(title + " " + clean_text(_val(row.get("job_level"))) + " " + exp_range, yoe)
    parsed_ats = parse_ats_board(direct_url) if direct_url else None
    effective_board = BOARD_ALIASES.get(parsed_ats[0], parsed_ats[0]) if parsed_ats else site
    source = f"jobspy_{site}"
    return make_pool_record(
        url=url,
        apply_url=direct_url or url,
        source_url=board_url or url,
        company=company,
        role=title,
        location=clean_text(_val(row.get("location"))),
        country_code=clean_text(_val(row.get("country_code"))) or None,
        location_type=_location_type(row),
        experience_level=level,
        yoe_range=yoe,
        salary_range=_salary(row),
        salary_source=clean_text(_val(row.get("salary_source"))) or None,
        date_posted=_date_only(row.get("date_posted")),
        description_html=desc,
        description_text=desc_text,
        skills=_skills(row.get("skills")),
        board=effective_board,
        source=source,
        sources=[source],
        source_query=f"{term} @ {location}",
        company_link=clean_text(_val(row.get("company_url"))) or None,
        job_id=clean_text(_val(row.get("id"))) or None,
        job_url_board=board_url or None,
        job_url_direct=direct_url or None,
        job_level=clean_text(_val(row.get("job_level"))) or None,
        experience_range=exp_range or None,
        work_from_home_type=clean_text(_val(row.get("work_from_home_type"))) or None,
    )


def _cache_key(site: str, term: str, loc: str, params: dict) -> dict:
    return {"site": site, "term": term, "location": loc, **params}


def _rows_from_cache(cache: DiskCache, key: dict):
    cached = cache.get(key)
    if cached is None:
        return None
    if isinstance(cached, dict) and cached.get("__rows__") is not None:
        return cached["__rows__"]
    return cached if isinstance(cached, list) else None


def _store_rows(cache: DiskCache, key: dict, rows: list[dict]) -> None:
    cache.set(key, {"__rows__": rows})


def _default_locations(root: Path, jcfg: dict) -> list[str]:
    locs = [str(x).strip() for x in (jcfg.get("locations") or []) if str(x).strip()]
    if locs:
        return locs
    prefs = load_json(root / "profile" / "job-preferences.json", default={}) or {}
    pref_cities = [str(x).strip() for x in ((prefs.get("locations") or {}).get("preferred_cities") or []) if str(x).strip()]
    if pref_cities:
        return pref_cities
    bank = load_json(root / "profile" / "answer-bank.json", default={}) or {}
    city = str(((bank.get("personal") or {}).get("current_location") or {}).get("city") or "").strip()
    return [city] if city else []


def _default_country(root: Path, jcfg: dict) -> str:
    c = str(jcfg.get("country_indeed") or "").strip()
    if c:
        return c
    bank = load_json(root / "profile" / "answer-bank.json", default={}) or {}
    return str(((bank.get("personal") or {}).get("current_location") or {}).get("country") or "").strip()


def run(
    *,
    config_path: str | None = None,
    out_dir: str | None = None,
    sites: list[str] | None = None,
    search_terms: list[str] | None = None,
    locations: list[str] | None = None,
    max_queries_per_site: int | None = None,
    results_wanted: int | None = None,
    hours_old: int | None = None,
    fetch_description: bool | None = None,
    delay_seconds: float | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    usage_file: str | None = None,
    auto_seed_ats: bool | None = None,
) -> dict:
    reconfigure_stdio()
    cfg = load_pipeline_config(config_path)
    root = workspace_root()
    jcfg = cfg["sources"]["jobspy"]
    out_root = Path(out_dir) if out_dir else root / (cfg.get("output_dir") or "jobs/search")
    out_path = out_root / "disc-jobspy.json"
    cache = DiskCache(root, "jobspy", ttl_seconds=float(jcfg.get("cache_ttl_seconds") or 21600))
    tracker = UsageTracker(Path(usage_file) if usage_file else None, dry_run=dry_run)

    try:
        from jobspy import scrape_jobs
    except Exception as exc:
        raise RuntimeError(
            "python-jobspy is not installed in this Python. Use .venv/Scripts/python.exe "
            "(python-jobspy 1.5.0 is installed there)."
        ) from exc

    wanted_sites = [s.lower() for s in (sites or jcfg.get("sites") or SITES)]
    wanted_sites = [s for s in wanted_sites if s in SITES]
    terms = search_terms or jcfg.get("search_terms") or answer_bank_search_terms(root)
    locs = locations or _default_locations(root, jcfg)
    cap = int(max_queries_per_site if max_queries_per_site is not None else (jcfg.get("max_queries_per_site") or 4))
    wanted = int(results_wanted if results_wanted is not None else (jcfg.get("results_wanted") or 8))
    hours = int(hours_old if hours_old is not None else (jcfg.get("hours_old") or 168))
    fetch_desc = bool(fetch_description if fetch_description is not None else jcfg.get("fetch_description", True))
    call_delay = float(delay_seconds if delay_seconds is not None else (jcfg.get("delay_seconds_between_calls") or 20))
    site_delay = float(jcfg.get("delay_seconds_between_sites") or 30)
    country = _default_country(root, jcfg)
    keywords = title_vocabulary(root, jcfg.get("title_keywords"))
    if country and locations is None and country not in locs:
        locs = [country, *locs]
    cursor_path = out_root / "jobspy-cursor.json"
    rotate = not search_terms and not locations and not sites and not limit
    offset = int((load_json(cursor_path, default={}) or {}).get("offset", 0)) if rotate else 0
    seed_ats = jcfg.get("auto_seed_ats", True) if auto_seed_ats is None else bool(auto_seed_ats)
    plan = _query_plan([str(x) for x in terms], [str(x) for x in locs], cap, offset)
    params = {
        "results_wanted": wanted,
        "hours_old": hours,
        "country_indeed": country,
        "fetch_description": fetch_desc,
    }

    errors: list[str] = []
    calls = 0
    cache_hits = 0
    returned = 0
    title_matched = 0
    unique: dict[str, dict] = {}
    ats_boards_added: list[str] = []
    last_call_at = 0.0
    last_site: str | None = None

    for site in wanted_sites:
        for term, loc in plan:
            key = _cache_key(site, term, loc, params)
            rows = _rows_from_cache(cache, key)
            if rows is None:
                now = time.monotonic()
                if last_call_at:
                    wait = call_delay - (now - last_call_at)
                    if last_site is not None and last_site != site:
                        wait = max(wait, site_delay - (now - last_call_at))
                    if wait > 0:
                        print(f"[jobspy] sleeping {wait:.0f}s before {site}: {term} @ {loc}", flush=True)
                        time.sleep(wait)
                try:
                    calls += 1
                    scrape_kw = {
                        "site_name": [site],
                        "search_term": term,
                        "location": loc,
                        "results_wanted": wanted,
                        "hours_old": hours,
                        "fetch_description": fetch_desc,
                        "verbose": 0,
                    }
                    if country:
                        scrape_kw["country_indeed"] = country
                    df = scrape_jobs(**scrape_kw)
                    last_call_at = time.monotonic()
                    last_site = site
                    rows = _json_safe(df.to_dict("records")) if df is not None else []
                    attrs = getattr(df, "attrs", {}) if df is not None else {}
                    for k, v in (attrs.get("errors") or {}).items():
                        errors.append(f"{k}: {v}")
                    for k, v in (attrs.get("warnings") or {}).items():
                        errors.append(f"warning {k}: {v}")
                    _store_rows(cache, key, rows)
                except Exception as exc:
                    last_call_at = time.monotonic()
                    last_site = site
                    errors.append(f"{site} | {term} @ {loc}: {exc}")
                    print(f"[jobspy] {site} | {term} @ {loc} FAILED: {exc}", file=sys.stderr, flush=True)
                    continue
                print(f"[jobspy] {site} | {term} @ {loc}: {len(rows)} result(s)", flush=True)
            else:
                cache_hits += 1
            returned += len(rows)
            for row in rows:
                title = clean_text(_val(row.get("title")))
                if keywords and not match_title(title, keywords):
                    continue
                rec = normalize_row(row, site=site, term=term, location=loc)
                if not rec:
                    continue
                title_matched += 1
                key = url_key(rec["url"])
                if key not in unique or len(rec.get("description_text") or "") > len(unique[key].get("description_text") or ""):
                    unique[key] = rec
                # Auto-feedback: a direct ATS URL becomes a free poll target.
                if seed_ats:
                    direct = rec.get("job_url_direct") or rec.get("url")
                    parsed = parse_ats_board(direct)
                    if parsed:
                        ats, slug = parsed
                        ats = BOARD_ALIASES.get(ats, ats)
                        if append_ats_board(ats, slug, rec.get("company") or "", path=ATS_BOARDS_CSV,
                                            seed_source=f"jobspy_{site}", dry_run=True):
                            label = f"{ats}:{slug}"
                            if label not in ats_boards_added:
                                ats_boards_added.append(label)
                            if not dry_run:
                                append_ats_board(ats, slug, rec.get("company") or "", path=ATS_BOARDS_CSV,
                                                  seed_source=f"jobspy_{site}", dry_run=False)

    all_records = list(unique.values())
    new_records, skipped_tracked = filter_tracked(all_records, root)
    if limit is not None and limit > 0:
        new_records = new_records[: int(limit)]

    tracker.record(
        "jobspy",
        requests=calls,
        errors=len([e for e in errors if not str(e).startswith("warning ")]),
        http_429=len([e for e in errors if "429" in str(e)]),
        event=f"sites={wanted_sites} plan={len(plan)} cache_hits={cache_hits} new={len(new_records)}",
    )
    summary = {
        "provider": "jobspy",
        "sites": wanted_sites,
        "plan_queries_per_site": len(plan),
        "queries": plan,
        "requests": calls,
        "cache_hits": cache_hits,
        "returned": returned,
        "title_matched": title_matched,
        "unique_urls": len(unique),
        "filtered_new": len(new_records),
        "skipped_tracked": skipped_tracked,
        "ats_boards_added_or_seen": sorted(ats_boards_added),
        "errors": errors[:30],
    }
    if dry_run:
        summary["written"] = 0
        summary["note"] = "dry run; no output file written"
        summary["sample_records"] = new_records[: min(3, len(new_records))]
        return summary
    if rotate and plan and (calls or cache_hits):
        atomic_write_json(cursor_path, {"offset": offset + len(plan)})
    if new_records:
        merged = merge_output_file(out_path, new_records, source="jobspy")
        summary.update(merged)
        summary["written"] = len(new_records)
    else:
        old = load_json(out_path, default={}) or {}
        summary.update({"total": len(old.get("jobs") or []), "added": 0, "updated": 0, "path": str(out_path), "written": 0})
    return summary


def main(argv: list[str] | None = None) -> int:
    reconfigure_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config")
    ap.add_argument("--out-dir")
    ap.add_argument("--sites", help="Comma-separated subset of " + ", ".join(SITES))
    ap.add_argument("--max-queries-per-site", type=int)
    ap.add_argument("--results-wanted", type=int)
    ap.add_argument("--hours-old", type=int)
    ap.add_argument("--fetch-description", action="store_true")
    ap.add_argument("--delay-seconds", type=float)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--usage-file")
    ap.add_argument("--no-ats-seed", action="store_true")
    args = ap.parse_args(argv)
    sites = [x.strip().lower() for x in args.sites.split(",")] if args.sites else None
    try:
        summary = run(
            config_path=args.config,
            out_dir=args.out_dir,
            sites=sites,
            max_queries_per_site=args.max_queries_per_site,
            results_wanted=args.results_wanted,
            hours_old=args.hours_old,
            fetch_description=True if args.fetch_description else None,
            delay_seconds=args.delay_seconds,
            limit=args.limit,
            dry_run=args.dry_run,
            usage_file=args.usage_file,
            auto_seed_ats=False if args.no_ats_seed else None,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
