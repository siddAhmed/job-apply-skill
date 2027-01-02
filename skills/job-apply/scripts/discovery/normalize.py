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
from functools import lru_cache
import urllib.parse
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
        return (value.astimezone() if value.tzinfo else value).date().isoformat()
    if isinstance(value, _dt.date):
        return value.isoformat()
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e11:
            ts /= 1000.0
        try:
            return _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc).astimezone().date().isoformat()
        except Exception:
            return None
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
            return (base - _dt.timedelta(days=n // (1440 if unit.startswith("min") else 24))).isoformat()
        if unit.startswith("d"):
            return (base - _dt.timedelta(days=n)).isoformat()
        if unit.startswith("w"):
            return (base - _dt.timedelta(days=n * 7)).isoformat()
        if unit.startswith("mo"):
            return (base - _dt.timedelta(days=n * 30)).isoformat()
    try:
        return parse_date(_dt.datetime.fromisoformat(s))
    except ValueError:
        pass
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


def _num_or_none(v: Any) -> int | float | None:
    if is_empty(v):
        return None
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return None


_NON_YOE_LINE_RE = re.compile(
    r"(?i)\b("
    r"great place to work|in business|years?\s+of\s+age|18\+\s*years?|21\+\s*years?|"
    r"combined\s+experience|fortune\s+500|serving\s+(?:clients|customers|enterprises)|"
    r"celebrat(?:ing|ed)\s+\d+|since\s+(?:19|20)\d{2}|for\s+(?:over|more\s+than)\s+\d+\s+years?"
    r")\b"
)

_PREFERRED_HEADING_RE = re.compile(
    r"(?i)^\s*(?:#+\s*|[-*•]\s*)?(?:\*{1,2})?"
    r"(?:preferred(?:\s+qualifications|\s+experience|\s+skills)?|"
    r"nice\s+to\s+haves?|bonus(?:\s+points|\s+qualifications)?|"
    r"desired(?:\s+qualifications|\s+skills)?|"
    r"good\s+to\s+have)"
    r"(?:\s*[:\-])?(?:\*{1,2})?\s*$"
)

_REQUIRED_HEADING_RE = re.compile(
    r"(?i)^\s*(?:#+\s*|[-*•]\s*)?(?:\*{1,2})?"
    r"(?:required|requirements|minimum(?:\s+qualifications)?|basic\s+qualifications|"
    r"must[- ]have|what\s+you(?:'ll)?\s+bring|who\s+you\s+are|qualifications|"
    r"about\s+the\s+role|responsibilities|experience)"
    r"(?:\s*[:\-])?(?:\*{1,2})?\s*$"
)

_YOE_EXP_UNITS = r"(?:years?|yrs?|yr\.?)"
_YOE_NUM = r"(?<![.\d])(\d{1,2}(?:\.\d+)?)"
_YOE_FALSE_AFTER_RE = re.compile(
    r"(?i)^\s*(?:of\s+age|old|in\s+business|serving\b|history\b|ago\b|later\b|celebrat)"
)

_YOE_COMBINED_EXP_RE = re.compile(
    rf"(?i)(?:"
    # 1. Range with explicit experience context: "2-5 years of experience"
    rf"(?P<r1_a>{_YOE_NUM})\s*(?:-|–|—|to)\s*(?P<r1_b>\d{{1,2}}(?:\.\d+)?)\s*\+?\s*{_YOE_EXP_UNITS}(?:\s+of)?(?:\s+[a-z]+){{0,4}}\s+experience|"
    # 2. Plus with explicit experience context: "1.5+ years of development experience"
    rf"(?P<p1_a>{_YOE_NUM})\s*\+\s*{_YOE_EXP_UNITS}(?:\s+of)?(?:\s+[a-z]+){{0,4}}\s+experience|"
    # 3. Minimum / at least N years
    rf"(?:minimum|min\.?|at\s+least)\s*(?:of\s*)?(?P<m1_a>{_YOE_NUM})\s*\+?\s*{_YOE_EXP_UNITS}|"
    # 4. N years of (relevant/professional/work/industry) experience
    rf"(?P<n1_a>{_YOE_NUM})\s+{_YOE_EXP_UNITS}\s+(?:of\s+)?(?:(?:professional|relevant|work|industry|hands[- ]?on|software|development|engineering|data|it|related|total)\s+){{0,4}}experience|"
    # 5. "experience of/:/: 2-5 years" or "experience: 5+ years"
    rf"experience(?:\s+level)?\s*(?:of|:)?\s*(?P<er_a>{_YOE_NUM})\s*(?:-|–|—|to)\s*(?P<er_b>\d{{1,2}}(?:\.\d+)?)\s*\+?\s*{_YOE_EXP_UNITS}|"
    rf"experience(?:\s+level)?\s*(?:of|:)?\s*(?P<ep_a>{_YOE_NUM})\s*\+?\s*{_YOE_EXP_UNITS}"
    rf")"
)

_YOE_BARE_RE = re.compile(
    rf"(?i)(?:"
    rf"(?P<br_a>{_YOE_NUM})\s*(?:-|–|—|to)\s*(?P<br_b>\d{{1,2}}(?:\.\d+)?)\s*\+?\s*{_YOE_EXP_UNITS}\b|"
    rf"(?P<bp_a>{_YOE_NUM})\s*\+\s*{_YOE_EXP_UNITS}\b"
    rf")"
)

_PREFERRED_INLINE_RE = re.compile(r"(?i)\b(?:preferred|nice[- ]to[- ]have|bonus|a\s+plus|ideally)\b")


_YOE_WORD_NUMS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14", "fifteen": "15",
}
_YOE_WORD_NUM_ALT = "|".join(_YOE_WORD_NUMS)
_YOE_WORD_BEFORE_UNIT_RE = re.compile(rf"\b({_YOE_WORD_NUM_ALT})\b(?=\s*(?:years?|yrs?|yr\.?)\b)", re.I)
_YOE_WORD_BEFORE_RANGE_RE = re.compile(
    rf"\b({_YOE_WORD_NUM_ALT})\b(?=\s*(?:-|–|—|to)\s*(?:\d{{1,2}}(?:\.\d+)?|{_YOE_WORD_NUM_ALT})\s*(?:years?|yrs?|yr\.?)\b)",
    re.I,
)


def _normalize_word_yoe(text: str) -> str:
    """Convert word numbers adjacent to year ranges ("three to seven years") to digits."""
    def repl(m):
        return _YOE_WORD_NUMS.get(m.group(1).lower(), m.group(1))
    text = _YOE_WORD_BEFORE_RANGE_RE.sub(repl, text)
    return _YOE_WORD_BEFORE_UNIT_RE.sub(repl, text)


def _extract_yoe_from_segment(segment: str) -> dict | None:
    segment = _normalize_word_yoe(segment or "")
    # Pass 1: explicit experience phrases in document order (handles "5+ yrs ... 1-2 yrs" accurately).
    for m in _YOE_COMBINED_EXP_RE.finditer(segment):
        after = segment[m.end():m.end() + 40]
        before = segment[max(0, m.start() - 40):m.start()]
        if _YOE_FALSE_AFTER_RE.search(after):
            continue
        # Skip inline "5+ years preferred" / "nice to have: 6+ years" on the same line.
        line_before = before.rsplit("\n", 1)[-1]
        line_after = after.split("\n", 1)[0]
        if _PREFERRED_INLINE_RE.search(line_before) or re.match(r"^\s*(?:is\s+)?(?:preferred|a\s+plus|bonus)\b", line_after, re.I):
            continue
        # Handle "BS with 5+ years or MS with 3+ years" — let the loop check or keep lower bound?
        gd = m.groupdict()
        for prefix in ("r1", "er"):
            if gd.get(f"{prefix}_a") is not None:
                a = _num_or_none(gd[f"{prefix}_a"])
                b = _num_or_none(gd[f"{prefix}_b"])
                if a is not None and b is not None and a > b:
                    a, b = b, a
                if a is not None:
                    return {"min": a, "max": b}
        for prefix in ("p1", "m1", "n1", "ep"):
            if gd.get(f"{prefix}_a") is not None:
                a = _num_or_none(gd[f"{prefix}_a"])
                if a is not None:
                    return {"min": a, "max": None}

    # Pass 2: bare "2-4 years" / "5+ years" (strictly excluding company-age/award prose).
    for m in _YOE_BARE_RE.finditer(segment):
        after = segment[m.end():m.end() + 40]
        before = segment[max(0, m.start() - 45):m.start()]
        if _YOE_FALSE_AFTER_RE.search(after):
            continue
        line_before = before.rsplit("\n", 1)[-1]
        line_after = after.split("\n", 1)[0]
        if _PREFERRED_INLINE_RE.search(line_before) or re.match(r"^\s*(?:is\s+)?(?:preferred|a\s+plus|bonus)\b", line_after, re.I):
            continue
        gd = m.groupdict()
        if gd.get("br_a") is not None:
            a = _num_or_none(gd["br_a"])
            b = _num_or_none(gd["br_b"])
            if a is not None and b is not None and a > b:
                a, b = b, a
            if a is not None:
                return {"min": a, "max": b}
        if gd.get("bp_a") is not None:
            a = _num_or_none(gd["bp_a"])
            if a is not None:
                return {"min": a, "max": None}
    return None


def parse_yoe_from_text(text: Any) -> dict | None:
    """Extract a minimum/maximum years-of-experience range from prose.

    Handles decimals (1.5+), yrs/yr abbreviations, ignores company-age/award/legal-age
    lines, scans in document order, and prefers required sections over preferred/bonus ones.
    """
    s = clean_text(text)
    s = re.sub(r"(?i)\b(\w+)-plus years",r"minimum \1 years",s)
    s = re.sub(r"(?i)\b(\d+)\s+or more years",r"\1+ years",s)
    s = re.sub(r"(?i)\b(\d+)\+?\s*months?\s+of\s+(?:professional\s+)?experience",lambda m:f"{int(m[1])/12:g} years of experience",s)
    s = re.sub(r"(?i)\b(\d+)\+?\s*yoe\b",r"\1+ years of experience",s)
    s = re.sub(r"(?i)experience required\s*:", "Experience:", s)
    s = re.sub(r"(?i)\brequires?\s+(\d+) years",r"minimum \1 years",s)
    words = "zero one two three four five six seven eight nine ten eleven twelve".split()
    s = re.sub(r"\b(" + "|".join(words) + r")(?=\s+(?:to\s+\w+\s+)?(?:years?|yrs?)\b)",
               lambda m: str(words.index(m[0].lower())), s, flags=re.I)
    if not s:
        return None
    req_lines: list[str] = []
    in_preferred = False
    for line in s.splitlines():
        stripped = line.strip()
        if _NON_YOE_LINE_RE.search(stripped):
            continue
        if _PREFERRED_HEADING_RE.match(stripped):
            in_preferred = True
            continue
        if in_preferred and _REQUIRED_HEADING_RE.match(stripped):
            in_preferred = False
        if not in_preferred:
            req_lines.append(line)

    # Note: preferred-only sections ("Preferred qualifications: 8+ years") should NOT hard-reject
    # candidates when no minimum is listed, so we intentionally return from req_lines only.
    # Multiple mandatory requirements all apply. Alternatives are reviewed separately.
    required = [r for line in req_lines for part in re.split(r"\s+and\s+|[;•]|(?<=\.)\s+|,\s*(?=\d+\+?\s*(?:yr|year))", line)
                if not re.search(r"\b(?:up to|maximum|less than|at most|our company|our team|strongly preferred|nice to have|is ideal|desirable)\b",part,re.I)
                if (r := _extract_yoe_from_segment(part))]
    return max(required, key=lambda r: r["min"], default=None)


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
    """Parse strings like '$96,155 – $142,335/yr', '$120K-$160K', '₹15L-₹25L', or 'INR 10-12 LPA'."""
    s = clean_text(value)
    if not s or s.lower() in {"pay not listed", "not listed", "not disclosed", "none", "nan"}:
        return None
    low = re.sub(r"\blacs?\b", "lakh", s.lower())
    low = re.sub(r"\bp\.?\s*m\.?(?=\s|$)", "monthly", low)
    if re.search(r"\b(?:negotiable|variable|bonus|experience|equity|esops?|incentives?)\b|%", low):
        return {"ambiguous":True,"raw":s[:250]}
    cur_m = _CURRENCY_RE.search(s.upper())
    currency = "INR" if re.search(r"\brs\.?\s*\d",low) else None
    if cur_m:
        currency = _CURRENCY_MAP.get(cur_m.group("cur"), cur_m.group("cur"))

    if not currency and re.search(r"(?:lpa|lakhs?|crores?)\b", low):
        currency = "INR"
    # Parse numbers together with optional K / L / Cr suffixes attached to each token.
    scaled: list[float] = []
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(crores?|cr\.?|lakhs?|lpa|l|k)?\b", low):
        try:
            n = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        suf = (m.group(2) or "").rstrip(".")
        if suf in {"crore", "crores", "cr"}:
            n *= 10_000_000
        elif suf in {"lakh", "lakhs", "lpa", "l"}:
            n *= 100_000
        elif suf == "k":
            n *= 1_000
        scaled.append(n)
    if not scaled or len(scaled) > 2:
        return None

    min_v, max_v = scaled[0], (scaled[1] if len(scaled) > 1 else scaled[0])
    # Propagate trailing unit across ranges like "10 - 15 LPA", "12-18 lakhs", "1.2 - 1.8 Cr", "$120-160k".
    if re.search(r"\b(?:crores?|cr\.?)\b", low):
        if min_v < 1000:
            min_v *= 10_000_000
        if max_v < 1000:
            max_v *= 10_000_000
    elif re.search(r"(?:lpa|lakhs?)\b|\d\s*l\b", low):
        if min_v < 1000:
            min_v *= 100_000
        if max_v < 1000:
            max_v *= 100_000
    elif re.search(r"\d\s*k\b", low):
        if min_v < 1000:
            min_v *= 1_000
        if max_v < 1000:
            max_v *= 1_000

    period = None
    if re.search(r"/\s*hr|/\s*hour|hourly|per hour", low):
        period = "hourly"
    elif re.search(r"/\s*mo|monthly|per month", low):
        period = "monthly"
    elif re.search(r"/\s*yr|/\s*year|yearly|annual|per year|per annum|\bp\.?\s*a\.?\b|lpa\b|lakhs?\b|\bcrores?\b|\bcr\.?\b|\d\s*l\b", low):
        period = "yearly"
    if min_v > max_v:
        min_v, max_v = max_v, min_v
    if max_v <= 0:
        return None
    lower_only = len(scaled) == 1 and re.search(r"\b(?:from|starting|minimum|min|onwards|at least)\b|\+", low)
    upper_only = len(scaled) == 1 and re.search(r"\b(?:up to|upto|maximum|max)\b", low)
    return {
        "min": None if upper_only else int(min_v) if float(min_v).is_integer() else min_v,
        "max": None if lower_only else int(max_v) if float(max_v).is_integer() else max_v,
        "currency": currency,
        "period": period,
    }


def salary_from_any(value: Any) -> dict | None:
    if is_empty(value):
        return None
    if isinstance(value, str):
        return parse_salary_string(value)
    if isinstance(value, dict):
        if value.get("ambiguous"):
            return value
        lo = value.get("min") if value.get("min") is not None else value.get("minAmount")
        hi = value.get("max") if value.get("max") is not None else value.get("maxAmount")
        if lo is None and hi is None:
            for k in ("compensationTierSummary", "scrapeableCompensationSalarySummary", "summary"):
                if value.get(k):
                    return parse_salary_string(value[k])
            return None
        return {
            "min": lo,
            "max": hi,
            **({"estimated": True} if value.get("estimated") else {}),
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


@lru_cache(maxsize=64)
def _keyword_regex(keywords: Iterable[str]) -> re.Pattern | None:
    parts = []
    seen = set()
    for kw in keywords or []:
        kw = clean_text(kw).lower()
        if not kw:
            continue
        spaced = re.sub(r"[-_/]+", " ", kw).strip()
        for variant in (spaced, spaced.replace(" ", "") if " " in spaced and len(spaced.replace(" ", "")) >= 5 else ""):
            if variant and variant not in seen:
                seen.add(variant)
                # Allow optional space/hyphen inside compound variants like "back end" <-> "backend".
                if variant in {"backend", "fullstack", "frontend", "devops", "genai"}:
                    pat = {
                        "backend": r"back\s*end",
                        "fullstack": r"full\s*stack",
                        "frontend": r"front\s*end",
                        "devops": r"dev\s*ops",
                        "genai": r"gen\s*ai",
                    }[variant]
                    parts.append(pat)
                else:
                    parts.append(re.escape(variant))
    if not parts:
        return None
    return re.compile(r"(?<![a-z0-9])(" + "|".join(parts) + r")(?![a-z0-9])", re.I)


def match_title(title: Any, keywords: Iterable[str]) -> bool:
    t = re.sub(r"[-_/]+", " ", clean_text(title).lower())
    if not t:
        return False
    rx = _keyword_regex(tuple(keywords or ()))
    if rx is None:
        return True
    return bool(rx.search(t))


def url_key(url: Any) -> str:
    """Drop attribution parameters only. Query IDs and hash routes can identify jobs."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        p = urllib.parse.urlsplit(raw)
        query = []
        for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True):
            key = k.lower()
            if key.startswith("utm_") or key in {"gh_src", "src", "lever-source",
                    "lever-origin", "trk", "fbclid", "gclid", "mc_cid", "mc_eid"}:
                continue
            if key in {"ref","source"} and not re.search(r"\d",v):
                continue
            if key == "gh_jid" and (p.hostname or "").endswith(".greenhouse.io") and v.isdigit() and p.path.rstrip("/").endswith("/jobs/" + v):
                continue
            query.append((k, v))
        fragment = "" if p.fragment.lower() in {"apply","application","top","details"} else p.fragment
        return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"),
                                        urllib.parse.urlencode(sorted(query)), fragment))
    except ValueError:
        return raw


def tracking_rows(root: Path):
    """Merge sparse events without letting stale resume metadata undo a completed application."""
    history = {}
    tracker = root / "jobs" / "applications.jsonl"
    def add(row):
        rid = row.get("id") or ("anonymous", len(history))
        entry = history.setdefault(rid, {"keys": set()})
        entry["keys"].update(url_key(row.get(k)) for k in ("url", "apply_url", "resolved_url", "source_url", "application_link") if row.get(k))
        prior = entry.get("status")
        entry.update({k: v for k, v in row.items() if v and k != "keys"})
        if prior in {"applied", "interview", "offer", "withdrawn", "rejected"} and entry.get("status") not in {"applied", "interview", "offer", "withdrawn", "rejected"}:
            entry["status"] = prior
    for path in (root / "resumes").glob("*/job.json"):
        try:
            add(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    if tracker.exists():
        for line in tracker.read_text(encoding="utf-8").splitlines():
            try:
                add(json.loads(line))
            except ValueError:
                continue
    return list(history.values())


def load_tracked_urls(root: Path) -> set[str]:
    return {k for r in tracking_rows(root) if r.get("status") not in {"discovered", "shortlisted"} for k in r["keys"]}


def title_vocabulary(root, keywords):
    if not keywords:
        return []
    roles = load_json(root / "profile/job-preferences.json", default={}).get("roles", {})
    return list(dict.fromkeys([*keywords, *roles.get("discovery_keywords", []), *roles.get("core", []), *roles.get("adjacent_wiggle_room", [])]))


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
    new_keys = []
    updated = 0
    for r in new_records:
        k = url_key(r.get("application_link") or r.get("apply_url"))
        if not k:
            continue
        if k in existing:
            old_rec = existing[k]
            merged = dict(old_rec)
            dates={str(v) for v in (old_rec.get("date_posted"),r.get("date_posted")) if v}
            if len(dates)>1:
                merged["date_conflicts"]=sorted(set(old_rec.get("date_conflicts",[]))|dates)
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
            new_keys.append(k)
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
    return {"total": len(jobs), "_new_keys": new_keys, "added": added, "updated": updated, "path": str(path)}


def job_keys(record):
    """Generic landing pages must not suppress different job-specific URLs."""
    keys=set()
    for field in ("url","application_link","source_url","apply_url","resolved_url"):
        key=url_key(record.get(field))
        if not key:
            continue
        if field not in {"url","application_link"} and re.fullmatch(r"https?://[^/]+(?:/[^/?]+)*/(?:careers|jobs|apply|openings|vacancies)|https?://[^/]+",key,re.I):
            continue
        keys.add(key)
    return keys


def filter_new_records(records: list[dict], tracked: set[str]) -> tuple[list[dict], int]:
    out = []
    skipped = 0
    for r in records:
        keys = job_keys(r)
        keys.discard("")
        if keys & tracked:
            skipped += 1
            continue
        out.append(r)
    return out, skipped
