#!/usr/bin/env python3
"""HiringCafe MCP discovery source (free, no Firecrawl/Alexandria).

Uses the public HiringCafe MCP endpoint:
  - search_jobs       broad discovery across employer ATS postings
  - get_job_details   full description / requirements for a HiringCafe job ID

All region/city filters, blocked regions, and search terms are loaded from the
workspace's config (`scripts/discovery/config.json` or `profile/discovery-config.json`),
`profile/job-preferences.json`, and `profile/answer-bank.json`.

Output: <workspace>/jobs/search/disc-hiringcafe.json in job-discovery-v1 schema.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
import urllib.parse
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from discovery_common import make_pool_record, parse_ats_board
from mcp_client import McpClient, McpError
from eligibility import location_verdict
from normalize import (
    title_vocabulary,
    filter_new_records,
    html_to_text,
    load_json,
    load_tracked_urls,
    map_hiringcafe_seniority,
    match_title,
    merge_output_file,
    merge_yoe,
    parse_date,
    parse_salary_string,
    parse_yoe_from_text,
    url_key,
)
from policy import enforce_zero_credit_policy, load_config, workspace_root

SOURCE = "hiringcafe_mcp"
BOARD = "hiringcafe"


def _reconfigure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def answer_bank_search_terms(root: Path) -> list[str]:
    bank = load_json(root / "profile" / "answer-bank.json", default={}) or {}
    roles = [str(x).strip() for x in (bank.get("target_roles") or []) if str(x).strip()]
    return roles or ["AI Engineer", "Software Engineer", "Backend Engineer", "Python Engineer"]


def _has_place(text: str, term: str) -> bool:
    t = (term or "").strip()
    if not t or not text:
        return False
    pattern = r"(?<![a-z0-9_])" + re.escape(t) + r"(?![a-z0-9_])"
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


def _load_job_preferences(root: Path | None = None) -> dict:
    base = root or workspace_root()
    prefs = load_json(base / "profile" / "job-preferences.json", default={})
    return prefs if isinstance(prefs, dict) else {}


def _load_allowed_locations(root: Path | None = None, ccfg: dict | None = None) -> tuple[str, ...]:
    base = root or workspace_root()
    prefs = _load_job_preferences(base)
    loc_cfg = prefs.get("locations") or {}
    bank = load_json(base / "profile" / "answer-bank.json", default={}) or {}
    cur_loc = ((bank.get("personal") or {}).get("current_location") or {})
    raw_items: list[str] = []
    for src in (
        loc_cfg.get("preferred_cities") or [],
        loc_cfg.get("allowed_cities") or [],
        [loc_cfg.get("country")] if loc_cfg.get("country") else [],
        (ccfg or {}).get("allowed_locations") or [],
        [cur_loc.get("city"), cur_loc.get("state"), cur_loc.get("country")],
    ):
        for item in src:
            s = str(item or "").strip().lower()
            if s:
                # Split "City, Country" entries so city/country match independently too.
                for part in [s, *[p.strip() for p in s.split(",")]]:
                    if part and part not in raw_items:
                        raw_items.append(part)
    return tuple(raw_items)


def _load_blocked_regions(root: Path | None = None) -> tuple[str, ...]:
    prefs = _load_job_preferences(root)
    regions: list[str] = []
    for x in ((prefs.get("locations") or {}).get("blocked_regions") or []):
        s = str(x).strip().lower()
        if s and s not in regions:
            regions.append(s)
    return tuple(regions)


def _is_hiringcafe_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return "hiringcafe.com" in (url or "").lower()
    return host == "hiringcafe.com" or host.endswith(".hiringcafe.com")


def _extract_urls(raw: str) -> list[str]:
    return [m.rstrip(".,;)") for m in re.findall(r"https?://[^\s)\]>\"']+", raw or "")]


def build_queries(terms: list[str], cities: list[str]) -> list[tuple[str, str]]:
    """Interleave (term, city) queries round-robin across terms so later roles aren't starved."""
    return [(t, c) for c in cities for t in terms]


def location_allowed(
    rec: dict,
    mode: str | None,
    *,
    allowed_locations: tuple[str, ...] | list[str] | None = None,
    location_config: dict | None = None,
    blocked_regions: tuple[str, ...] | list[str] | None = None,
) -> bool:
    allowed = tuple(allowed_locations) if allowed_locations is not None else _load_allowed_locations()
    blocked = tuple(blocked_regions) if blocked_regions is not None else _load_blocked_regions()
    m = (mode or ("home_or_remote" if (allowed or blocked) else "any")).lower()
    if m in {"all", "any", "none", ""}:
        return True
    cfg = dict(location_config if location_config is not None else _load_job_preferences().get("locations", {}))
    cfg.update(allowed_cities=list(allowed), blocked_regions=list(blocked))
    ok, reason = location_verdict(rec, cfg)
    if m in {"home_only", "india_only"}:
        return ok and reason in {"home_city", "review_mixed_location", "review_location"}
    # Give the full description a chance to supply positive sponsorship evidence.
    if location_config and cfg.get("review_sponsored_abroad") and reason.startswith("blocked_region:"):
        return reason != "blocked_region:home_excluded"
    return ok


def _bullets(block: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in block.splitlines():
        m = re.match(r"^\s*-\s*\*\*(.+?):\*\*\s*(.*)$", line)
        if m:
            out[m.group(1).strip().lower()] = m.group(2).strip()
    return out


def parse_search_text(text: str, meta_jobs: list[dict] | None = None) -> list[dict]:
    """Parse the markdown returned by HiringCafe search_jobs into raw job dicts."""
    meta_by_id = {}
    meta_by_url = {}
    for m in meta_jobs or []:
        if m.get("id"):
            meta_by_id[str(m["id"])] = m
        if m.get("url"):
            meta_by_url[url_key(m["url"])] = m

    records: list[dict] = []
    blocks = re.split(r"(?m)^###\s+", text or "")
    for block in blocks[1:]:
        lines = block.splitlines()
        if not lines:
            continue
        header = re.match(r"^\[(.*?)\]\((https?://[^)\s]+)\)\s*$", lines[0].strip())
        if not header:
            continue
        title, url = header.group(1).strip(), header.group(2).strip()
        company = ""
        for line in lines[1:4]:
            cm = re.match(r"^\*\*(.+?)\*\*\s*$", line.strip())
            if cm:
                company = cm.group(1).strip()
                break
        bullets = _bullets(block)
        job_id = bullets.get("job id") or ""
        meta = meta_by_id.get(job_id) or meta_by_url.get(url_key(url)) or {}
        if meta:
            title = meta.get("title") or title
            company = meta.get("company") or company
            url = meta.get("url") or url
            job_id = str(meta.get("id") or job_id)
        summary_lines = []
        seen_blank = False
        for line in lines[1:]:
            if re.match(r"^\s*-\s*\*\*.+?:\*\*", line) or line.strip() == "---":
                seen_blank = True
                continue
            if re.match(r"^\*\*.+\*\*$", line.strip()):
                continue
            if seen_blank or (line.strip() and not line.startswith("-")):
                summary_lines.append(line)
        summary = re.sub(r"\n{2,}", "\n", "\n".join(summary_lines)).strip()
        summary = summary.removesuffix("---").strip()

        location = bullets.get("location") or ""
        comp = bullets.get("compensation") or ""
        seniority = bullets.get("seniority") or ""
        yoe = parse_yoe_from_text(summary)
        company_domain = ""
        logo = (meta or {}).get("logo") or ""
        dm = re.search(r"[?&]domain=([^&]+)", logo)
        if dm:
            company_domain = f"https://{dm.group(1)}"
        records.append({
            "title": title,
            "company": company,
            "company_link": company_domain or None,
            "url": url,
            "job_id": job_id,
            "location": location,
            "workplace": bullets.get("workplace") or "",
            "compensation": comp,
            "employment_type": bullets.get("employment type") or "",
            "seniority": seniority,
            "posted": parse_date(bullets.get("posted")),
            "summary": summary,
            "salary_range": parse_salary_string(comp),
            "yoe_range": yoe,
            "experience_level": map_hiringcafe_seniority(seniority),
        })
    return records


def parse_detail_text(text: str) -> dict:
    """Parse get_job_details markdown without picking random JD links as apply_url."""
    lines = (text or "").splitlines()
    title, url = "", ""
    company = ""
    bullets: dict[str, str] = {}
    sections: dict[str, list[str]] = {}
    current_section: str | None = None
    for line in lines:
        s = line.strip()
        if s.startswith("# ") and not title:
            m = re.match(r"^#\s+\[(.*?)\]\((https?://[^)\s]+)\)", s)
            if m:
                title, url = m.group(1).strip(), m.group(2).strip()
                continue
        if s.startswith("## "):
            current_section = s[3:].strip().lower()
            sections.setdefault(current_section, [])
            continue
        if current_section:
            sections[current_section].append(line)
            continue
        if not company:
            cm = re.match(r"^\*\*(.+?)\*\*\s*$", s)
            if cm:
                company = cm.group(1).strip()
                continue
        bm = re.match(r"^\s*-\s*\*\*(.+?):\*\*\s*(.*)$", line)
        if bm:
            bullets[bm.group(1).strip().lower()] = bm.group(2).strip()

    req = "\n".join(sections.get("requirements summary") or []).strip()
    full = "\n".join(sections.get("full description") or []).strip()
    if not full:
        full = "\n".join(line for line in lines if line.strip() and not line.startswith("- **") and not line.startswith("# ")).strip()
    tools = bullets.get("technical tools") or ""
    skills = [x.strip() for x in tools.split(",") if x.strip()]
    yoe = parse_yoe_from_text(req + "\n" + full)
    years_bullet = bullets.get("years of experience") or ""
    if years_bullet:
        y = parse_yoe_from_text(f"{years_bullet} years of experience")
        if y:
            yoe = merge_yoe(y, yoe)

    apply_url = ""
    for key in ("view & apply", "apply url", "application url", "view and apply", "apply here", "apply link"):
        raw_val = bullets.get(key)
        if not raw_val:
            continue
        for c in _extract_urls(raw_val):
            if not _is_hiringcafe_url(c):
                apply_url = c
                break
        if apply_url:
            break
    if not apply_url:
        for c in _extract_urls(text or ""):
            if not _is_hiringcafe_url(c) and parse_ats_board(c) is not None:
                apply_url = c
                break
    needs_url_resolution = not bool(apply_url)
    if needs_url_resolution:
        apply_url = url
    return {
        "title": title,
        "url": url,
        "company": company,
        "location": bullets.get("location") or "",
        "workplace": bullets.get("workplace") or "",
        "compensation": bullets.get("compensation") or "",
        "employment_type": bullets.get("employment type") or "",
        "seniority": bullets.get("seniority") or "",
        "role_type": bullets.get("role type") or "",
        "category": bullets.get("category") or "",
        "years_of_experience": years_bullet,
        "technical_tools": tools,
        "posted": parse_date(bullets.get("posted")),
        "job_id": bullets.get("job id") or "",
        "requirements": req,
        "full_description": full,
        "salary_range": parse_salary_string(bullets.get("compensation") or ""),
        "yoe_range": yoe,
        "experience_level": map_hiringcafe_seniority(bullets.get("seniority") or ""),
        "skills": skills,
        "apply_url": apply_url,
        "needs_url_resolution": needs_url_resolution,
    }


def _detail_to_record(detail: dict, fallback: dict, query: str | None) -> dict:
    url = fallback.get("url") or detail.get("url") or ""
    title = detail.get("title") or fallback.get("title") or ""
    company = detail.get("company") or fallback.get("company") or ""
    desc = detail.get("full_description") or detail.get("requirements") or fallback.get("summary") or ""
    resolved_apply = detail.get("apply_url") or url
    needs_res = bool(detail.get("needs_url_resolution", _is_hiringcafe_url(resolved_apply)))
    rec = make_pool_record(
        url=url,
        apply_url=resolved_apply,
        source_url=url,
        company=company,
        role=title,
        location=detail.get("location") or fallback.get("location") or "",
        location_type=detail.get("workplace") or fallback.get("workplace") or "",
        experience_level=detail.get("experience_level") or fallback.get("experience_level"),
        yoe_range=merge_yoe(detail.get("yoe_range"), fallback.get("yoe_range")),
        salary_range=detail.get("salary_range") or fallback.get("salary_range"),
        date_posted=parse_date(detail.get("posted") or fallback.get("posted")),
        description_html=desc,
        description_text=html_to_text(desc),
        skills=detail.get("skills") or [],
        board=BOARD,
        source=SOURCE,
        sources=[SOURCE],
        source_query=query,
        company_link=fallback.get("company_link"),
        hiringcafe_job_id=detail.get("job_id") or fallback.get("job_id"),
        employment_type=detail.get("employment_type") or fallback.get("employment_type"),
        hiringcafe_url=url,
        needs_url_resolution=needs_res,
    )
    rec["detail_fetched"] = True
    return rec


def _search_to_record(raw: dict, query: str) -> dict:
    rec = make_pool_record(
        url=raw.get("url") or "",
        apply_url=raw.get("url") or "",
        source_url=raw.get("url") or "",
        company=raw.get("company") or "",
        role=raw.get("title") or "",
        location=raw.get("location") or "",
        location_type=raw.get("workplace") or "",
        experience_level=raw.get("experience_level"),
        yoe_range=raw.get("yoe_range"),
        salary_range=raw.get("salary_range"),
        date_posted=parse_date(raw.get("posted")),
        description_html=raw.get("summary") or "",
        description_text=raw.get("summary") or "",
        skills=[],
        board=BOARD,
        source=SOURCE,
        sources=[SOURCE],
        source_query=query,
        company_link=raw.get("company_link"),
        hiringcafe_job_id=raw.get("job_id"),
        employment_type=raw.get("employment_type"),
        hiringcafe_url=raw.get("url") or "",
        needs_url_resolution=True,
    )
    rec["detail_fetched"] = False
    return rec


def _default_cities(root: Path, ccfg: dict) -> list[str]:
    cities = [str(x).strip() for x in (ccfg.get("cities") or []) if str(x).strip()]
    if cities:
        return cities
    prefs = _load_job_preferences(root)
    pref_cities = [str(x).strip() for x in ((prefs.get("locations") or {}).get("preferred_cities") or []) if str(x).strip()]
    if pref_cities:
        return pref_cities
    bank = load_json(root / "profile" / "answer-bank.json", default={}) or {}
    cur = ((bank.get("personal") or {}).get("current_location") or {})
    city = ", ".join(x for x in (cur.get("city"), cur.get("country")) if x)
    return [city] if city else []


def run(
    *,
    config_path: str | None = None,
    out_dir: str | None = None,
    max_search_calls: int | None = None,
    max_detail_fetches: int | None = None,
    no_details: bool = False,
    dry_run: bool = False,
    limit: int | None = None,
) -> dict:
    _reconfigure_stdio()
    cfg = load_config(config_path) if config_path else load_config()
    enforce_zero_credit_policy(cfg)
    root = workspace_root()
    ccfg = cfg["sources"]["hiringcafe"]
    endpoint = ccfg.get("endpoint") or "https://hiringcafe.com/api/mcp"
    out_root = Path(out_dir) if out_dir else root / (cfg.get("output_dir") or "jobs/search")
    out_path = out_root / "disc-hiringcafe.json"
    tracked = load_tracked_urls(root)

    terms = ccfg.get("search_terms") or answer_bank_search_terms(root)
    terms = [str(x) for x in terms][: int(ccfg.get("max_search_terms") or len(terms))]
    cities = _default_cities(root, ccfg)
    prefs = _load_job_preferences(root)
    country = prefs.get("locations", {}).get("country")
    if country and country not in cities:
        cities = [country, *cities]
    if not terms or not cities:
        return {"source": "hiringcafe", "calls": 0, "returned": 0, "filtered_new": 0, "written": 0, "note": "no search terms/cities configured"}

    allowed_locations = _load_allowed_locations(root, ccfg)
    blocked_regions = _load_blocked_regions(root)
    pref_max_age = (prefs.get("freshness") or {}).get("max_age_days")
    try:
        posted_within_days = max(1, int(pref_max_age)) if pref_max_age is not None else int(ccfg.get("posted_within_days") or 10)
    except (TypeError, ValueError):
        posted_within_days = int(ccfg.get("posted_within_days") or 10)

    queries = build_queries(terms, cities)
    title_keywords = title_vocabulary(root, ccfg.get("title_keywords"))
    excluded = {"title": 0, "location": 0}
    call_cap = int(max_search_calls if max_search_calls is not None else (ccfg.get("max_search_calls") or len(queries)))
    queries = queries[:max(0, call_cap)]
    delay = float(ccfg.get("delay_seconds") or 0.75)
    cache_cfg = cfg.get("cache") or {}
    cache_dir = root / (cache_cfg.get("dir") or "jobs/search/cache") / "mcp"
    client = McpClient(
        endpoint,
        timeout=int(ccfg.get("timeout_seconds") or 90),
        cache_dir=cache_dir,
        cache_ttl_seconds=float(cache_cfg.get("ttl_seconds") or 86400),
    )
    all_new: dict[str, dict] = {}
    calls = 0
    returned = 0
    errors = []
    old = load_json(out_path, default={}) or {}
    already_detailed = {
        str(j.get("hiringcafe_job_id") or "")
        for j in (old.get("jobs") or [])
        if j.get("detail_fetched") and j.get("hiringcafe_job_id")
    }

    for term, city in queries:
        args = {
            "search": term,
            "location": city,
            "limit": int(ccfg.get("limit") or 25),
            "max_per_company": int(ccfg.get("max_per_company") or 2),
            "posted_within_days": posted_within_days,
            "max_years_experience": int(prefs.get("experience", {}).get("hard_reject_min_yoe_above") or ccfg.get("max_years_experience") or 3),
            "seniority_levels": ccfg.get("seniority_levels") or ["Entry Level", "Mid Level"],
            "employment_types": ccfg.get("employment_types") or ["Full Time"],
            "role_type": ccfg.get("role_type") or "Individual Contributor",
        }
        try:
            result = client.call_tool("search_jobs", args)
        except McpError as exc:
            errors.append(f"search_jobs {term!r} @ {city}: {exc}")
            calls += 1
            continue
        calls += 1
        text = McpClient.result_text(result)
        meta = (result.get("_meta") or {}).get("hiringcafe.com/job-cards") or {}
        meta_jobs = meta.get("jobs") or []
        raws = parse_search_text(text, meta_jobs)
        returned += len(raws)
        for raw in raws:
            if not raw.get("url"):
                continue
            if title_keywords and not match_title(raw.get("title"), title_keywords):
                excluded["title"] += 1
                continue
            if not location_allowed({
                "location_raw": raw.get("location"),
                "location_type": normalize_workplace(raw.get("workplace")),
            }, ccfg.get("location_filter"), allowed_locations=allowed_locations, blocked_regions=blocked_regions, location_config=prefs.get("locations", {})):
                excluded["location"] += 1
                continue
            rec = _search_to_record(raw, f"{term} @ {city}")
            k = url_key(rec["application_link"])
            if k and k not in all_new:
                all_new[k] = rec
        print(f"[hiringcafe] {term} @ {city}: {len(raws)} result(s)", flush=True)
        if delay:
            time.sleep(delay)

    new_records, skipped_tracked = filter_new_records(list(all_new.values()), tracked)
    detail_budget = int(max_detail_fetches if max_detail_fetches is not None else (ccfg.get("max_detail_fetches") or 100))
    fetched_details = 0
    if not no_details and ccfg.get("fetch_details", True) and detail_budget > 0:
        candidates = sorted(
            [r for r in new_records if r.get("hiringcafe_job_id") and str(r.get("hiringcafe_job_id")) not in already_detailed],
            key=lambda r: (parse_date(r.get("date_posted")) or "", r.get("company_name") or ""),
            reverse=True,
        )
        for rec in candidates:
            if fetched_details >= detail_budget:
                break
            jid = rec.get("hiringcafe_job_id")
            try:
                dres = client.call_tool("get_job_details", {"job_id": jid})
                dtext = McpClient.result_text(dres)
                detail = parse_detail_text(dtext)
                detailed = _detail_to_record(detail, {
                    "url": rec.get("application_link"),
                    "title": rec.get("job_title"),
                    "company": rec.get("company_name"),
                    "location": rec.get("location_raw"),
                    "workplace": rec.get("location_type"),
                    "experience_level": rec.get("experience_level"),
                    "yoe_range": rec.get("yoe_range"),
                    "salary_range": rec.get("salary_range"),
                    "posted": rec.get("date_posted"),
                    "job_id": jid,
                    "company_link": rec.get("company_link"),
                    "employment_type": rec.get("employment_type"),
                }, rec.get("source_query"))
                detailed["first_seen_at"] = rec.get("first_seen_at") or detailed.get("fetched_at")
                rec.clear()
                rec.update(detailed)
                fetched_details += 1
            except McpError as exc:
                errors.append(f"get_job_details {jid}: {exc}")
            if delay:
                time.sleep(delay)

    if limit is not None and int(limit) > 0:
        new_records = new_records[: int(limit)]

    summary = {
        "source": "hiringcafe",
        "search_calls": calls,
        "queries": queries,
        "excluded": excluded,
        "returned": returned,
        "filtered_new": len(new_records),
        "skipped_tracked": skipped_tracked,
        "details_fetched": fetched_details,
        "cache_hits": client.cache_hits,
        "requests": client.request_count,
        "errors": errors[:20],
    }
    if dry_run:
        summary["written"] = 0
        summary["note"] = "dry run; no output file written"
        summary["sample_records"] = new_records[: min(3, len(new_records))]
        return summary
    if new_records:
        merged = merge_output_file(out_path, new_records, source="hiringcafe")
        summary.update(merged)
        summary["written"] = len(new_records)
    else:
        summary.update({"total": len((old.get("jobs") or [])), "added": 0, "updated": 0, "path": str(out_path), "written": 0})
    return summary


def normalize_workplace(value) -> str:
    s = str(value or "").strip().lower()
    if "remote" in s:
        return "Remote"
    if "hybrid" in s:
        return "Hybrid"
    if "onsite" in s or "on-site" in s or "in-person" in s or "office" in s:
        return "In-Person"
    return str(value or "").strip()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config")
    ap.add_argument("--out-dir", help="Output directory (default: <workspace>/jobs/search)")
    ap.add_argument("--max-search-calls", type=int)
    ap.add_argument("--max-detail-fetches", type=int)
    ap.add_argument("--no-details", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args(argv)
    try:
        summary = run(
            config_path=args.config,
            out_dir=args.out_dir,
            max_search_calls=args.max_search_calls,
            max_detail_fetches=args.max_detail_fetches,
            no_details=args.no_details,
            dry_run=args.dry_run,
            limit=args.limit,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    import json
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
