#!/usr/bin/env python3
"""Shared normalization, dedupe and output helpers for discovery sources.

Output schema is intentionally aligned with what the skill's pool.py consumes:
a top-level JSON object with a ``jobs`` list. Each job uses the Hirebase-style
field names (application_link, company_name, job_title, description, ...) plus
provenance fields (source, job_board, source_url, fetched_at).
"""
from __future__ import annotations

import datetime as _dt
import html
import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "job-discovery-v1"

EMPTY_VALUES = (None, "", [], {})


def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    return str(value).strip()


def is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict, tuple, set)):
        return len(value) == 0
    return False


def html_to_text(value: Any) -> str:
    """Small dependency-free HTML -> readable text converter."""
    s = clean_text(value)
    if not s:
        return ""
    # Some ATS feeds (notably Greenhouse) HTML-escape their description markup.
    s = html.unescape(s)
    s = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|section|article|h[1-6]|tr|table|ul|ol)>", "\n", s)
    s = re.sub(r"(?i)<li\b[^>]*>", "\n- ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    lines = []
    for line in s.splitlines():
        line = re.sub(r"[ \t\r\f\v]+", " ", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines).strip()


def parse_date(value: Any, today: _dt.date | None = None) -> str | None:
    """Return YYYY-MM-DD for dates, datetimes, timestamps, relative strings, and common formats."""
    if is_empty(value):
        return None
    if isinstance(value, _dt.datetime):
        return value.date().isoformat()
    if isinstance(value, _dt.date):
        return value.isoformat()
    s = clean_text(value)
    if not s or s.lower() in {"nan", "nat", "none", "null"}:
        return None
    low = s.lower()
    base = today or _dt.datetime.now().astimezone().date()
    if low in {"today", "just posted", "just now"}:
        return base.isoformat()
    if low == "yesterday":
        return (base - _dt.timedelta(days=1)).isoformat()
    m_rel = re.search(
        r"(\d+)\s*\+?\s*(min|minute|minutes|h|hr|hrs|hour|hours|d|day|days|w|wk|wks|week|weeks|mo|month|months)\b",
        low,
    )
    if m_rel and ("ago" in low or re.fullmatch(r"\d+\+?\s*(?:min|minute|minutes|h|hr|hrs|hour|hours|d|day|days|w|wk|wks|week|weeks|mo|month|months)", low)):
        n = int(m_rel.group(1))
        unit = m_rel.group(2)
        if unit.startswith(("min", "h")):
            return base.isoformat()
        if unit.startswith("d"):
            return (base - _dt.timedelta(days=n)).isoformat()
        if unit.startswith("w"):
            return (base - _dt.timedelta(days=n * 7)).isoformat()
        if unit.startswith("mo"):
            return (base - _dt.timedelta(days=n * 30)).isoformat()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y", "%Y/%m/%d"):
        try:
            return _dt.datetime.strptime(s[:24].strip(), fmt).date().isoformat()
        except ValueError:
            continue
    try:
        # pandas Timestamp / other date-like objects
        return value.date().isoformat()  # type: ignore[union-attr]
    except Exception:
        return None


def _int_or_none(v: Any) -> int | None:
    if is_empty(v):
        return None
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def parse_yoe_from_text(text: Any) -> dict | None:
    """Extract a minimum/maximum years-of-experience range from prose."""
    s = clean_text(text)
    if not s:
        return None
    # Prefer phrases that explicitly mention experience.
    patterns = [
        (r"(\d{1,2})\s*(?:-|–|—|to)\s*(\d{1,2})\s*\+?\s*years?(?:\s+of)?(?:\s+[a-z]+){0,4}\s+experience", True),
        (r"(\d{1,2})\s*\+\s*years?(?:\s+of)?(?:\s+[a-z]+){0,4}\s+experience", False),
        (r"(?:minimum|min\.?|at least)\s*(?:of\s*)?(\d{1,2})\s*\+?\s*years?", False),
        (r"(\d{1,2})\s+years?\s+(?:of\s+)?(?:professional\s+|relevant\s+|work\s+|industry\s+)?experience", False),
        (r"experience\s*(?:of|:)?\s*(\d{1,2})\s*(?:-|–|—|to)\s*(\d{1,2})\s*\+?\s*years?", True),
        (r"experience\s*(?:of|:)?\s*(\d{1,2})\s*\+?\s*years?", False),
        (r"(\d{1,2})\s*(?:-|–|—|to)\s*(\d{1,2})\s*\+?\s*years?\b", True),
        (r"(\d{1,2})\s*\+\s*years?\b", False),
    ]
    for pat, is_range in patterns:
        m = re.search(pat, s, flags=re.I | re.S)
        if not m:
            continue
        a = _int_or_none(m.group(1))
        if a is None:
            continue
        if is_range and m.lastindex and m.lastindex >= 2:
            b = _int_or_none(m.group(2))
            return {"min": a, "max": b}
        return {"min": a, "max": None}
    return None


def merge_yoe(*ranges: dict | None) -> dict | None:
    mins = [r.get("min") for r in ranges if isinstance(r, dict) and r.get("min") is not None]
    maxs = [r.get("max") for r in ranges if isinstance(r, dict) and r.get("max") is not None]
    if not mins and not maxs:
        return None
    return {
        "min": min(mins) if mins else None,
        "max": max(maxs) if maxs else None,
    }


_CURRENCY_RE = re.compile(r"(?P<cur>USD|INR|EUR|GBP|AED|CAD|AUD|₹|\$|€|£)")
_CURRENCY_MAP = {"₹": "INR", "$": "USD", "€": "EUR", "£": "GBP"}


def _parse_number_tokens(s: str) -> list[float]:
    out = []
    for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", s):
        try:
            out.append(float(m.group(0).replace(",", "")))
        except ValueError:
            pass
    return out


def parse_salary_string(value: Any) -> dict | None:
    """Parse strings like '$96,155 – $142,335/yr' or 'INR 10-12 LPA'."""
    s = clean_text(value)
    if not s or s.lower() in {"pay not listed", "not listed", "none", "nan"}:
        return None
    low = s.lower()
    cur_m = _CURRENCY_RE.search(s)
    currency = None
    if cur_m:
        currency = _CURRENCY_MAP.get(cur_m.group("cur"), cur_m.group("cur"))
    nums = _parse_number_tokens(s)
    if not nums:
        return None
    # Reject obvious non-salary strings.
    if len(nums) > 6:
        return None
    min_v, max_v = nums[0], (nums[1] if len(nums) > 1 else nums[0])
    is_lpa = bool(re.search(r"\blpa\b|lakh|lakhs", low))
    if is_lpa:
        min_v *= 100000
        max_v *= 100000
    period = None
    if re.search(r"/\s*hr|/\s*hour|hourly|per hour", low):
        period = "hourly"
    elif re.search(r"/\s*mo|monthly|per month", low):
        period = "monthly"
    elif re.search(r"/\s*yr|/\s*year|yearly|annual|per annum|\blpa\b", low):
        period = "yearly"
    if min_v > max_v:
        min_v, max_v = max_v, min_v
    # Guard against a range accidentally parsed from a year/date.
    if max_v <= 0:
        return None
    return {
        "min": int(min_v) if float(min_v).is_integer() else min_v,
        "max": int(max_v) if float(max_v).is_integer() else max_v,
        "currency": currency,
        "period": period,
    }


def salary_from_any(value: Any) -> dict | None:
    if is_empty(value):
        return None
    if isinstance(value, str):
        return parse_salary_string(value)
    if isinstance(value, dict):
        lo = value.get("min") if value.get("min") is not None else value.get("minAmount")
        hi = value.get("max") if value.get("max") is not None else value.get("maxAmount")
        if lo is None and hi is None:
            for k in ("compensationTierSummary", "scrapeableCompensationSalarySummary", "summary"):
                if value.get(k):
                    return parse_salary_string(value[k])
            return None
        return {
            "min": lo,
            "max": hi if hi is not None else lo,
            "currency": value.get("currency"),
            "period": value.get("period") or value.get("interval"),
        }
    return None


def normalize_location_type(value: Any) -> str | None:
    s = clean_text(value).lower()
    if not s:
        return None
    if "remote" in s:
        return "Remote"
    if "hybrid" in s:
        return "Hybrid"
    if any(x in s for x in ("in-person", "in person", "onsite", "on-site", "on site", "office")):
        return "In-Person"
    return clean_text(value)


def map_hiringcafe_seniority(value: Any) -> str | None:
    s = clean_text(value).lower()
    if not s:
        return None
    if "entry" in s:
        return "Entry-Level"
    if "mid" in s:
        return "Mid-Level"
    if "senior" in s:
        return "Senior"
    if "lead" in s or "principal" in s or "staff" in s:
        return "Principal / Staff / Lead"
    return clean_text(value)


def infer_experience_level(text: Any, yoe: dict | None = None) -> str | None:
    s = clean_text(text).lower()
    if re.search(r"\b(principal|staff|lead|head of|director|vp)\b", s):
        return "Principal / Staff / Lead"
    if re.search(r"\bsenior\b", s):
        return "Senior"
    if re.search(r"\b(intern|internship|fresher|entry[- ]level|graduate|trainee)\b", s):
        return "Entry-Level"
    if re.search(r"\b(junior|associate|jr\.?)\b", s):
        return "Junior / Associate"
    if re.search(r"\b(mid[- ]level|intermediate)\b", s):
        return "Mid-Level"
    if yoe and yoe.get("min") is not None:
        if yoe["min"] <= 1:
            return "Entry-Level"
        if yoe["min"] <= 3:
            return "Mid-Level"
        return "Senior"
    return None


def _keyword_regex(keywords: Iterable[str]) -> re.Pattern | None:
    parts = []
    for kw in keywords or []:
        kw = clean_text(kw).lower()
        if not kw:
            continue
        kw = re.sub(r"[-_/]+", " ", kw)
        parts.append(re.escape(kw))
    if not parts:
        return None
    return re.compile(r"(?<![a-z])(" + "|".join(parts) + r")(?![a-z])", re.I)


def match_title(title: Any, keywords: Iterable[str]) -> bool:
    t = re.sub(r"[-_/]+", " ", clean_text(title).lower())
    if not t:
        return False
    rx = _keyword_regex(keywords)
    if rx is None:
        return True
    return bool(rx.search(t))


def url_key(url: Any) -> str:
    u = clean_text(url)
    if not u:
        return ""
    return u.rstrip("/").lower()


def load_tracked_urls(root: Path) -> set[str]:
    """URLs already in applications.jsonl or resumes/*/job.json."""
    keys: set[str] = set()
    tracker = root / "jobs" / "applications.jsonl"
    if tracker.exists():
        for line in tracker.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            for k in ("url", "apply_url", "source_url", "application_link"):
                if row.get(k):
                    keys.add(url_key(row[k]))
    resumes = root / "resumes"
    if resumes.exists():
        for p in resumes.glob("*/job.json"):
            try:
                row = json.load(open(p, encoding="utf-8"))
            except Exception:
                continue
            for k in ("url", "apply_url", "source_url", "application_link"):
                if row.get(k):
                    keys.add(url_key(row[k]))
    return keys


def make_record(
    *,
    application_link: str,
    company_name: str,
    job_title: str,
    source: str,
    job_board: str,
    location_raw: Any = None,
    location_type: Any = None,
    experience_level: Any = None,
    yoe_range: dict | None = None,
    salary_range: Any = None,
    date_posted: Any = None,
    description: Any = None,
    description_text: Any = None,
    skills: Any = None,
    source_url: Any = None,
    apply_url: Any = None,
    company_link: Any = None,
    source_query: Any = None,
    hiringcafe_job_id: Any = None,
    **extra: Any,
) -> dict:
    desc = clean_text(description)
    desc_text = clean_text(description_text) or html_to_text(desc)
    rec = {
        "application_link": clean_text(application_link),
        "apply_url": clean_text(apply_url) or clean_text(application_link),
        "source_url": clean_text(source_url) or clean_text(application_link),
        "company_name": clean_text(company_name),
        "company_link": clean_text(company_link) or None,
        "job_title": clean_text(job_title),
        "location_raw": clean_text(location_raw),
        "location_type": normalize_location_type(location_type),
        "experience_level": clean_text(experience_level) or None,
        "yoe_range": yoe_range,
        "salary_range": salary_from_any(salary_range),
        "date_posted": parse_date(date_posted),
        "description": desc,
        "description_text": desc_text,
        "skills": list(skills) if isinstance(skills, (list, tuple)) else ([s.strip() for s in re.split(r",", skills) if s.strip()] if isinstance(skills, str) else []),
        "job_board": clean_text(job_board) or None,
        "source": clean_text(source) or "discovery",
        "source_query": clean_text(source_query) or None,
        "hiringcafe_job_id": clean_text(hiringcafe_job_id) or None,
        "fetched_at": now_iso(),
    }
    for k, v in extra.items():
        if v is not None:
            rec[k] = v
    return rec


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def merge_output_file(path: Path, new_records: list[dict], source: str) -> dict:
    """Merge new normalized records into a disc-*.json file by URL."""
    existing: dict[str, dict] = {}
    old = load_json(path, default=None)
    if isinstance(old, dict):
        for r in old.get("jobs") or old.get("records") or []:
            k = url_key(r.get("application_link") or r.get("url"))
            if k:
                existing[k] = r
    added = 0
    updated = 0
    for r in new_records:
        k = url_key(r.get("application_link") or r.get("apply_url"))
        if not k:
            continue
        if k in existing:
            old_rec = existing[k]
            merged = dict(old_rec)
            for field, value in r.items():
                if not is_empty(value):
                    merged[field] = value
            # A search-only refresh must not erase a previously fetched detail.
            if old_rec.get("detail_fetched") and not r.get("detail_fetched"):
                for field in (
                    "description", "description_text", "skills", "salary_range",
                    "yoe_range", "experience_level", "detail_fetched", "apply_url",
                ):
                    if not is_empty(old_rec.get(field)):
                        merged[field] = old_rec[field]
            merged["first_seen_at"] = old_rec.get("first_seen_at") or old_rec.get("fetched_at") or now_iso()
            existing[k] = merged
            updated += 1
        else:
            rec = dict(r)
            rec["first_seen_at"] = rec.get("fetched_at") or now_iso()
            existing[k] = rec
            added += 1
    jobs = sorted(
        existing.values(),
        key=lambda r: (r.get("date_posted") or "", (r.get("company_name") or "").lower(), (r.get("job_title") or "").lower()),
        reverse=True,
    )
    payload = {
        "schema": SCHEMA,
        "source": source,
        "generated_at": now_iso(),
        "count": len(jobs),
        "jobs": jobs,
    }
    atomic_write_json(path, payload)
    return {"total": len(jobs), "added": added, "updated": updated, "path": str(path)}


def filter_new_records(records: list[dict], tracked: set[str]) -> tuple[list[dict], int]:
    out = []
    skipped = 0
    for r in records:
        keys = {url_key(r.get(k)) for k in ("application_link", "apply_url", "source_url")}
        keys.discard("")
        if keys & tracked:
            skipped += 1
            continue
        out.append(r)
    return out, skipped
