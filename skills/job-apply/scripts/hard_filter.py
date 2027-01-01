#!/usr/bin/env python3
"""Stage 1 deterministic hard filter & pre-ranker.

Reads:
  - profile/job-preferences.json
  - jobs/candidates.json
  - jobs/applications.jsonl + resumes/*/job.json (for URL + company/role dedupe)

Writes:
  - jobs/filtered_candidates.json   (clean, deduped, ranked survivors for llm_screen.py)
  - jobs/filtered_out.jsonl         (audit log of dropped candidates and exact reasons)
"""
from __future__ import annotations

import argparse
import datetime as _dt
import glob
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any

_DISC_DIR = Path(__file__).resolve().parent / "discovery"
if str(_DISC_DIR) not in sys.path:
    sys.path.insert(0, str(_DISC_DIR))
try:
    from normalize import parse_yoe_from_text as _parse_yoe_from_text
except Exception:
    _parse_yoe_from_text = None

TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "gh_src", "gh_jid", "ref", "source", "src", "lever-source", "lever-origin",
    "ashby_jid", "trk", "fbclid", "gclid", "mc_cid", "mc_eid",
}

COMPANY_SUFFIX_RE = re.compile(
    r"\b(inc|llc|ltd|limited|pvt|private|corp|corporation|co|technologies|technology|labs|ai|software|solutions)\b\.?",
    re.IGNORECASE,
)


def _reconfigure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def workspace_root() -> Path:
    env = os.environ.get("JOB_AUTOMATION_ROOT")
    if env:
        return Path(env).resolve()
    return Path.cwd().resolve()


def canonical_url(u: str | None) -> str:
    if not u:
        return ""
    u = str(u).strip()
    try:
        parts = urllib.parse.urlsplit(u)
        q = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=False)
            if k.lower() not in TRACKING_PARAMS
        ]
        query = urllib.parse.urlencode(sorted(q))
        path = parts.path.rstrip("/")
        return urllib.parse.urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))
    except Exception:
        return u.rstrip("/").lower()


def norm_company(name: str | None) -> str:
    s = re.sub(r"[^a-z0-9\s]", " ", (name or "").lower())
    s = COMPANY_SUFFIX_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_role(role: str | None) -> str:
    s = re.sub(r"[^a-z0-9\s]", " ", (role or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def has_term(text: str, term: str) -> bool:
    """Boundary-safe matcher that works for .net, c#, c++, rag, go, and underscore-delimited titles."""
    t = term.strip()
    if not t or not text:
        return False
    # Treat underscores as separators so 'Full_Stack' matches 'full stack' and '_Python_' matches 'python'.
    norm_text = text.replace("_", " ")
    pattern = r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])"
    return re.search(pattern, norm_text, flags=re.IGNORECASE) is not None


_MTS_TITLE_RE = re.compile(r"\bmember\s+of\s+(?:the\s+)?technical\s+staff\b", re.IGNORECASE)
_LEAD_DOMAIN_RE = re.compile(
    r"\blead\s+(?:gen|generation|scoring|nurture|nurturing|routing|management|conversion|enrichment|qualification|pipeline)\b",
    re.IGNORECASE,
)
_EXPLICIT_STAFF_RE = re.compile(r"\b(?:senior\s+staff|sr\.?\s+staff|staff\+|staff\s+(?:engineer|developer|software|ml|ai|data|backend|frontend|full|scientist|architect|product|sre|security|devops|infrastructure|platform))\b", re.IGNORECASE)
_REMOTE_GLOBAL_TOKENS = {"remote", "anywhere", "global", "worldwide", "fully", "work", "from", "home", "wfh", "distributed"}


def _blocked_seniority_hits(role: str, terms: list[str]) -> list[str]:
    hits = []
    is_mts = bool(_MTS_TITLE_RE.search(role or ""))
    role_no_mts = _MTS_TITLE_RE.sub(" ", role or "")
    for term in terms:
        t = term.strip().lower()
        if not t:
            continue
        if t == "staff" and is_mts:
            # Exempt "Member of Technical Staff" unless an explicit seniority modifier accompanies it.
            if _EXPLICIT_STAFF_RE.search(role or "") or has_term(role_no_mts, "staff"):
                hits.append(term)
            continue
        if t == "lead":
            cleaned = _LEAD_DOMAIN_RE.sub(" ", role or "")
            if has_term(cleaned, "lead"):
                hits.append(term)
            continue
        if t == "fellow":
            cleaned = re.sub(r"\bfellow\s+experience\b", " ", role or "", flags=re.IGNORECASE)
            if has_term(cleaned, "fellow"):
                hits.append(term)
            continue
        if has_term(role, term):
            hits.append(term)
    return hits


def count_terms(text: str, terms: list[str]) -> list[str]:
    return [t for t in terms if has_term(text, t)]


def parse_date_age_days(val: Any, today: _dt.date) -> int | None:
    """Return integer age in days (0 = today), or None if unparseable."""
    if val in (None, "", 0):
        return None
    # Numeric epoch seconds or milliseconds
    if isinstance(val, (int, float)):
        ts = float(val)
        if ts > 1e11:
            ts /= 1000.0
        try:
            d = _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc).date()
            return max(0, (today - d).days)
        except Exception:
            return None

    s = str(val).strip().lower()
    if not s:
        return None
    if s in {"today", "just posted", "just now"}:
        return 0
    if s == "yesterday":
        return 1

    # Relative strings: "3 hours ago", "2 days ago", "2d ago", "2 days", "1 week ago", "30+ days ago"
    m = re.search(r"(\d+)\s*\+?\s*(min|minute|minutes|h|hr|hrs|hour|hours|d|day|days|w|wk|wks|week|weeks|mo|month|months)\b", s)
    if m and ("ago" in s or re.fullmatch(r"\d+\s*\+?\s*(?:min|minute|minutes|h|hr|hrs|hour|hours|d|day|days|w|wk|wks|week|weeks|mo|month|months)", s)):
        n = int(m.group(1))
        unit = m.group(2)
        if unit.startswith(("min", "h")):
            return 0
        if unit.startswith("d"):
            return n
        if unit.startswith("w"):
            return n * 7
        if unit.startswith("mo"):
            return n * 30

    # ISO-8601 prefix YYYY-MM-DD
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            d = _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return max(0, (today - d).days)
        except ValueError:
            return None

    # RFC / common formats: "Dec 24, 2026" or "24 Dec 2026"
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y", "%Y/%m/%d"):
        try:
            d = _dt.datetime.strptime(s[:20].strip(), fmt).date()
            return max(0, (today - d).days)
        except ValueError:
            continue
    return None


_TRACKED_PAIR_STATUSES = {
    "applied", "interview", "offer", "blocked_question", "withdrawn", "rejected",
}


def load_tracked_state(root: Path) -> tuple[set[str], set[tuple[str, str]]]:
    tracked_urls: set[str] = set()
    latest_by_id: dict[str, dict] = {}
    no_id_records: list[dict] = []

    def _add_url(rec: dict) -> None:
        for k in ("url", "apply_url", "source_url", "application_link"):
            u = rec.get(k)
            if u:
                tracked_urls.add(canonical_url(u))

    tracker = root / "jobs" / "applications.jsonl"
    if tracker.exists():
        for line in tracker.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            _add_url(rec)
            rid = rec.get("id")
            if rid:
                latest_by_id[rid] = {**latest_by_id.get(rid, {}), **rec}
            else:
                no_id_records.append(rec)

    for jj in glob.glob(str(root / "resumes" / "*" / "job.json")):
        try:
            rec = json.loads(Path(jj).read_text(encoding="utf-8"))
        except Exception:
            continue
        _add_url(rec)
        rid = rec.get("id")
        if rid:
            latest_by_id[rid] = {**latest_by_id.get(rid, {}), **rec}
        else:
            no_id_records.append(rec)

    # Only dedupe by (company, role) for active/completed outcomes — never block fresh postings
    # just because an unrelated city or old row had status 'discovered'/'shortlisted'/'skipped'.
    tracked_pairs: set[tuple[str, str]] = set()
    for rec in list(latest_by_id.values()) + no_id_records:
        st = str(rec.get("status") or "").lower()
        if st not in _TRACKED_PAIR_STATUSES:
            continue
        comp = norm_company(rec.get("company") or rec.get("company_name"))
        role = norm_role(rec.get("role") or rec.get("job_title"))
        if comp and role:
            tracked_pairs.add((comp, role))

    return tracked_urls, tracked_pairs


def normalize_location_aliases(location: str) -> str:
    """Map common alternate city/region spellings to the configured preferred terms."""
    s = location or ""
    aliases = [
        (r"\bGurugram\b", "Gurgaon"),
        (r"\bBengaluru\b", "Bangalore"),
        (r"\bGautam\s+Buddha\s+Nagar\b", "Noida"),
        (r"\bGreater\s+Noida\b", "Noida"),
        (r"\bNew\s+Delhi\b", "Delhi"),
        (r"\bNCT\s+of\s+Delhi\b", "Delhi"),
        (r"\bDL\b", "Delhi"),
        (r"\bHR\b", "Haryana"),
        (r"\bUP\b", "Uttar Pradesh"),
        (r"\bMH\b", "Maharashtra"),
        (r"\bKA\b", "Karnataka"),
        (r"\b(?:TS|TG)\b", "Telangana"),
        (r"\b(?:Faridabad|Ghaziabad|Manesar|Bahadurgarh|Sonipat|Meerut)\b", "NCR"),
    ]
    for pat, repl in aliases:
        s = re.sub(pat, repl, s, flags=re.IGNORECASE)
    return s


_VISA_RELOCATION_SUPPORT_RE = re.compile(
    r"(?:visa\s+sponsorship|sponsorship\s+(?:is\s+)?(?:available|provided|offered)|"
    r"(?:we|company|employer|client)\s+(?:will|can|do|does)\s+sponsor|"
    r"sponsor(?:ing|s)?\s+(?:any\s+)?(?:a\s+)?(?:work\s+)?visas?|"
    r"(?:work\s+)?visa\s+(?:support|assistance|sponsorship)|"
    r"immigration\s+(?:support|assistance|services|sponsorship|lawyer|legal)|"
    r"relocation\s+(?:assistance|support|package|benefits?|allowance|expenses?)|"
    r"visa\s+(?:and|&)\s+relocation|relocation\s+(?:and|&)\s+visa|"
    r"legal\s+(?:support|assistance)\s+(?:for\s+)?(?:visa|immigration|relocation|work\s+permit)|"
    r"(?:work\s+permit|residence\s+permit)\s+(?:support|assistance)|"
    r"global\s+mobility\s+(?:support|program|assistance|team)|"
    r"visa\s+support|will\s+(?:provide|offer|cover|assist\s+with)\s+(?:a\s+)?(?:work\s+)?visa)",
    re.I,
)
_NO_VISA_RELOCATION_SUPPORT_RE = re.compile(
    r"(?:no|not|without|cannot|can['\u2019]?t|unable\s+to|will\s+not|won['\u2019]?t|do\s+not|does\s+not|not\s+able\s+to)"
    r"[^.\n]{0,100}(?:visa\s+sponsorship|sponsorship|sponsor(?:ing|s)?\s+(?:any\s+)?(?:a\s+)?(?:work\s+)?visas?|"
    r"relocation\s+(?:assistance|support|package)|immigration\s+support|work\s+permit)|"
    r"(?:visa\s+sponsorship|sponsorship|relocation\s+(?:assistance|support|package))[^.\n]{0,80}"
    r"(?:is\s+)?(?:not\s+available|not\s+provided|not\s+offered|is\s+unavailable)",
    re.I,
)
_GLOBAL_REMOTE_SUPPORT_RE = re.compile(
    r"(?:work\s+from\s+anywhere|work\s+remotely\s+from\s+anywhere|remote\s+from\s+anywhere|"
    r"anywhere\s+in\s+the\s+world|fully\s+remote\s+(?:globally|worldwide|from\s+anywhere)|"
    r"remote\s+(?:globally|worldwide|global|from\s+outside\s+(?:india|the\s+country))|"
    r"global\s+remote|worldwide\s+remote|remote\s+worldwide|"
    r"work\s+from\s+outside\s+(?:india|the\s+country)|remote\s+outside\s+(?:india|the\s+country)|"
    r"distributed\s+(?:team\s+)?(?:worldwide|globally)|global\s+workforce|work\s+from\s+home\s+anywhere)",
    re.I,
)
_GLOBAL_REMOTE_NEG_RE = re.compile(
    r"(?:not\s+remote|no\s+remote|remote\s+work\s+(?:is\s+)?not\s+(?:available|permitted|allowed)|"
    r"must\s+(?:reside|live|be\s+(?:located|based))\s+in|"
    r"only\s+(?:open\s+to|available\s+(?:to|for))\s+(?:candidates\s+)?(?:located\s+)?(?:in|within)\s+(?:the\s+)?"
    r"(?:united\s+states|us|u\.s\.|united\s+kingdom|uk|canada|australia|eu|europe|india))",
    re.I,
)


def _sentence_support(text: str, positive: re.Pattern, negative: re.Pattern) -> bool:
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        if not sentence.strip():
            continue
        if negative.search(sentence):
            continue
        if positive.search(sentence):
            return True
    return False


def has_visa_relocation_support(text: str) -> bool:
    return _sentence_support(text, _VISA_RELOCATION_SUPPORT_RE, _NO_VISA_RELOCATION_SUPPORT_RE)


def has_global_remote_support(text: str) -> bool:
    return _sentence_support(text, _GLOBAL_REMOTE_SUPPORT_RE, _GLOBAL_REMOTE_NEG_RE)


def location_verdict(cand: dict, loc_cfg: dict) -> tuple[bool, str]:
    raw_loc = (cand.get("location") or "").strip()
    loc = normalize_location_aliases(raw_loc)
    loc_type = (cand.get("location_type") or "").strip().lower()
    preferred = loc_cfg.get("preferred_cities") or []
    allowed = loc_cfg.get("allowed_cities") or []
    if loc_cfg.get("country"):
        allowed = list(allowed) + [loc_cfg["country"]]
    blocked = loc_cfg.get("blocked_regions") or []

    has_home = any(has_term(loc, c) for c in list(preferred) + list(allowed)) if (preferred or allowed) else False
    has_blocked = any(has_term(loc, b) for b in blocked) if blocked else False

    if not preferred and not allowed and not blocked:
        return True, "location_unrestricted"
    if has_home and not has_blocked:
        return True, "home_city"
    if has_home and has_blocked:
        return True, "multi_location_includes_home"
    if has_blocked:
        return False, f"blocked_region:{loc[:80]}"

    desc = str(cand.get("description_text") or "")
    if loc_cfg.get("allow_foreign_with_visa_or_relocation_support", True) and has_visa_relocation_support(desc):
        return True, "visa_or_relocation_support"
    if loc_cfg.get("allow_foreign_with_global_remote", True) and has_global_remote_support(desc):
        return True, "remote_outside_country_supported"

    is_remote = ("remote" in loc_type) or has_term(loc, "remote") or ("work from home" in loc.lower()) or has_term(loc, "wfh")
    allow_remote_home = bool(loc_cfg.get("allow_remote_home", loc_cfg.get("allow_remote_india", True)))
    if is_remote:
        if loc_cfg.get("allow_remote_global"):
            return True, "remote_global"
        cleaned = re.sub(r"[^a-z\s]", " ", loc.lower())
        tokens = {t for t in cleaned.split() if t}
        if allow_remote_home and (not tokens or tokens <= _REMOTE_GLOBAL_TOKENS):
            return True, "remote_unspecified_region"
        return False, f"remote_non_home:{loc[:80]}"

    if not loc:
        return True, "location_missing_defer_llm"
    return False, f"unmatched_location:{loc[:80]}"


def salary_verdict(cand: dict, comp_cfg: dict) -> tuple[bool, str]:
    sal = cand.get("salary_range")
    floor = float(comp_cfg.get("min_annual") or 0)
    currency = (comp_cfg.get("currency") or "").upper()
    allow_undisclosed = bool(comp_cfg.get("allow_undisclosed", True))

    if floor <= 0:
        return True, "no_floor"
    if not isinstance(sal, dict) or not sal:
        return (True, "undisclosed") if allow_undisclosed else (False, "salary_undisclosed")

    sal_curr = str(sal.get("currency") or "").upper()
    period = str(sal.get("period") or "").lower()
    smin = sal.get("min")
    smax = sal.get("max")

    if currency and sal_curr == currency and (not period or period.startswith("year") or period == "annual"):
        # Only reject when a positive upper bound exists AND is below our floor.
        if smax is not None and float(smax) > 0:
            if float(smax) < floor:
                return False, f"salary_below_floor:{smax}<{int(floor)}"
            return True, "salary_meets_floor"
        if smin is not None and float(smin) > 0:
            return True, "salary_min_only"
    return True, "salary_other_or_undisclosed"


def evaluate_candidate(
    cand: dict,
    prefs: dict,
    tracked_urls: set[str],
    tracked_pairs: set[tuple[str, str]],
    today: _dt.date,
) -> tuple[bool, str, dict]:
    """Return (keep, reason, meta)."""
    role = (cand.get("role") or "").strip()
    company = (cand.get("company") or "").strip()
    desc = (cand.get("description_text") or "").strip()
    board = (cand.get("board") or "").strip().lower()

    # 1. Already tracked (URL or company+role)
    for k in ("url", "apply_url", "source_url"):
        cu = canonical_url(cand.get(k))
        if cu and cu in tracked_urls:
            return False, "already_tracked_url", {}
    pair = (norm_company(company), norm_role(role))
    if pair[0] and pair[1] and pair in tracked_pairs:
        return False, "already_tracked_company_role", {}

    # 2. Company blacklist (boundary-safe so short names don't substring-match unrelated companies)
    bl_companies = [c.strip() for c in ((prefs.get("companies") or {}).get("blacklist") or []) if c.strip()]
    if company and any(has_term(company, c) for c in bl_companies):
        return False, f"blacklisted_company:{company}", {}

    # 3. Blocked boards
    boards_cfg = prefs.get("boards") or {}
    blocked_boards = {b.lower() for b in (boards_cfg.get("blocked") or [])}
    direct_ats = {b.lower() for b in (boards_cfg.get("direct_ats") or [])}
    if board in blocked_boards:
        return False, f"blocked_board:{board}", {}

    # 4. Hard-blacklisted title terms (configured in profile/job-preferences.json)
    roles_cfg = prefs.get("roles") or {}
    bl_title_hits = count_terms(role, roles_cfg.get("hard_blacklist_title_terms") or [])
    if bl_title_hits:
        return False, f"blacklisted_title:{','.join(bl_title_hits)}", {}

    # 5. Blocked seniority in title (exempts "Member of Technical Staff" & lead domain nouns)
    exp_cfg = prefs.get("experience") or {}
    sen_hits = _blocked_seniority_hits(role, exp_cfg.get("blocked_seniority_title_terms") or [])
    if sen_hits:
        return False, f"blocked_seniority_title:{','.join(sen_hits)}", {}

    # 6. YOE ceiling (re-verify with current parser when stale/missing so decimal/boilerplate/yrs bugs heal automatically)
    max_yoe = exp_cfg.get("hard_reject_min_yoe_above")
    yoe_min = (cand.get("yoe_range") or {}).get("min")
    if _parse_yoe_from_text is not None and (role or desc):
        needs_reparse = yoe_min is None
        if not needs_reparse and max_yoe is not None:
            try:
                needs_reparse = float(yoe_min) > float(max_yoe) and bool(desc)
            except (TypeError, ValueError):
                needs_reparse = False
        if needs_reparse:
            reparsed = _parse_yoe_from_text((role + "\n" + desc).strip())
            if reparsed and reparsed.get("min") is not None:
                yoe_min = reparsed.get("min")
            # If re-parsing finds nothing, keep the existing yoe_min rather than clearing it:
            # clearing a parsed YOE above the ceiling lets explicit "3+ years" roles slip through.
    if max_yoe is not None and yoe_min is not None:
        try:
            if float(yoe_min) > float(max_yoe):
                return False, f"yoe_too_high:{yoe_min}>{max_yoe}", {}
        except (TypeError, ValueError):
            pass

    # 7. Freshness
    fresh_cfg = prefs.get("freshness") or {}
    max_age = int(fresh_cfg.get("max_age_days") or 10)
    age_days = parse_date_age_days(cand.get("date_posted"), today)
    if age_days is not None and age_days > max_age:
        return False, f"stale_posting:{age_days}d>{max_age}d", {}
    if age_days is None:
        is_direct = board in direct_ats
        if is_direct and not fresh_cfg.get("allow_unknown_date_on_direct_ats", True):
            return False, "unknown_date_direct_ats", {}
        if not is_direct and not fresh_cfg.get("allow_unknown_date_on_aggregators", False):
            return False, "unknown_date_aggregator", {}

    # 8. Location
    loc_ok, loc_reason = location_verdict(cand, prefs.get("locations") or {})
    if not loc_ok:
        return False, loc_reason, {}

    # 9. Salary floor
    sal_ok, sal_reason = salary_verdict(cand, prefs.get("compensation") or {})
    if not sal_ok:
        return False, sal_reason, {}

    # 10. Role relevance & stealth excluded-stack gate
    core_roles = roles_cfg.get("core") or []
    adj_roles = roles_cfg.get("adjacent_wiggle_room") or []
    generic_titles = roles_cfg.get("generic_titles_requiring_stack_check") or []

    is_core_role = any(has_term(role, r) for r in core_roles)
    is_adj_role = any(has_term(role, r) for r in adj_roles)
    is_generic = any(has_term(role, g) for g in generic_titles)

    tech_cfg = prefs.get("tech_stack") or {}
    core_skills = count_terms(role + "\n" + desc, tech_cfg.get("core_skills") or [])
    ai_skills = count_terms(role + "\n" + desc, tech_cfg.get("bonus_ai_skills") or [])
    bl_stack_hits = count_terms(desc, tech_cfg.get("hard_blacklist_primary_stack") or [])

    if bl_stack_hits:
        # Catch disguised excluded-stack roles wearing a generic title (even if they list React/JS/Node too).
        if is_generic and len(ai_skills) == 0 and (len(bl_stack_hits) >= 2 or len(core_skills) < 3):
            return False, f"stealth_blacklisted_stack:{','.join(bl_stack_hits)}", {}
        if len(bl_stack_hits) >= 2 and len(bl_stack_hits) >= len(core_skills):
            return False, f"blacklisted_stack_dominant:{','.join(bl_stack_hits)}", {}

    if (core_roles or adj_roles) and not is_core_role and not is_adj_role:
        # Allow through only if JD has strong AI/LLM/Python signal (wiggle room for novel titles like "MTS")
        if len(ai_skills) < 2 and not (has_term(desc, "python") and len(core_skills) >= 3):
            return False, "irrelevant_role_title", {}

    # 11. Minimum description length (prevent scoring empty stubs unless from direct ATS)
    min_desc = int((prefs.get("llm_screening") or {}).get("min_description_chars") or 200)
    if len(desc) < min_desc and board not in direct_ats:
        return False, f"thin_description:{len(desc)}chars", {}

    # 12. Deterministic pre-rank score (used ONLY to choose the top N sent to llm_screen.py)
    score = 0.0
    score += 30.0 if is_core_role else (18.0 if is_adj_role else 10.0)
    score += min(len(core_skills), 10) * 2.5
    score += min(len(ai_skills), 5) * 4.0
    if age_days is not None:
        prefer_under = int(fresh_cfg.get("prefer_under_days") or 3)
        if age_days <= prefer_under:
            score += 18.0
        elif age_days <= 7:
            score += 10.0
        else:
            score += 3.0
    else:
        score += 2.0

    preferred_cities = (prefs.get("locations") or {}).get("preferred_cities") or []
    if any(has_term(normalize_location_aliases(cand.get("location") or ""), c) for c in preferred_cities):
        score += 6.0
    if board in direct_ats:
        score += 8.0
    if sal_reason == "salary_meets_floor":
        score += 6.0
    if bl_stack_hits:
        # Survived because it also mentions Python/AI; flag for LLM scrutiny
        score -= 8.0 * len(bl_stack_hits)

    meta = {
        "pre_score": round(score, 1),
        "age_days": age_days,
        "role_bucket": "core" if is_core_role else ("adjacent" if is_adj_role else "discovery_wiggle"),
        "matched_core_skills": core_skills[:12],
        "matched_ai_skills": ai_skills[:8],
        "blacklist_stack_mentions": bl_stack_hits,
        "location_match": loc_reason,
        "salary_match": sal_reason,
        "is_direct_ats": board in direct_ats,
    }
    return True, "ok", meta


def _dedupe_rank_key(c: dict) -> tuple:
    meta = c.get("hard_filter") or {}
    return (
        1 if meta.get("is_direct_ats") else 0,
        len(c.get("description_text") or ""),
        float(meta.get("pre_score") or 0.0),
    )


def main(argv: list[str] | None = None) -> int:
    _reconfigure_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--prefs", help="Path to job-preferences.json")
    ap.add_argument("--candidates", help="Path to jobs/candidates.json")
    ap.add_argument("--out", help="Output path (default: jobs/filtered_candidates.json)")
    ap.add_argument("--show", type=int, default=20, help="Print top N survivors")
    args = ap.parse_args(argv)

    root = workspace_root()
    prefs_path = Path(args.prefs) if args.prefs else root / "profile" / "job-preferences.json"
    cands_path = Path(args.candidates) if args.candidates else root / "jobs" / "candidates.json"
    out_path = Path(args.out) if args.out else root / "jobs" / "filtered_candidates.json"
    drop_log = root / "jobs" / "filtered_out.jsonl"

    prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
    raw_pool = json.loads(cands_path.read_text(encoding="utf-8"))
    candidates = raw_pool.get("candidates") or []
    tracked_urls, tracked_pairs = load_tracked_state(root)
    today = _dt.datetime.now().astimezone().date()

    survivors: list[dict] = []
    dropped: list[dict] = []
    drop_counts: dict[str, int] = {}

    for c in candidates:
        keep, reason, meta = evaluate_candidate(c, prefs, tracked_urls, tracked_pairs, today)
        if keep:
            item = dict(c)
            item["hard_filter"] = meta
            item["pre_score"] = meta["pre_score"]
            survivors.append(item)
        else:
            bucket = reason.split(":", 1)[0]
            drop_counts[bucket] = drop_counts.get(bucket, 0) + 1
            dropped.append({
                "company": c.get("company"),
                "role": c.get("role"),
                "board": c.get("board"),
                "location": c.get("location"),
                "date_posted": c.get("date_posted"),
                "url": c.get("url"),
                "reason": reason,
            })

    # Cross-platform dedupe on (company_norm, role_norm): prefer direct ATS + richer JD
    deduped_by_pair: dict[tuple[str, str], dict] = {}
    passthrough: list[dict] = []
    cross_dupes = 0
    for c in survivors:
        pair = (norm_company(c.get("company")), norm_role(c.get("role")))
        if not pair[0] or not pair[1]:
            passthrough.append(c)
            continue
        prev = deduped_by_pair.get(pair)
        if prev is None:
            deduped_by_pair[pair] = c
        else:
            cross_dupes += 1
            if _dedupe_rank_key(c) > _dedupe_rank_key(prev):
                deduped_by_pair[pair] = c

    final_survivors = list(deduped_by_pair.values()) + passthrough
    final_survivors.sort(
        key=lambda c: (
            -float(c.get("pre_score") or 0.0),
            999 if (c.get("hard_filter") or {}).get("age_days") is None else int((c.get("hard_filter") or {})["age_days"]),
        )
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(
            {
                "generated_at": _dt.datetime.now().astimezone().isoformat(),
                "input_count": len(candidates),
                "dropped_count": len(dropped),
                "cross_platform_dupes_merged": cross_dupes,
                "survivor_count": len(final_survivors),
                "drop_summary": dict(sorted(drop_counts.items(), key=lambda kv: -kv[1])),
                "candidates": final_survivors,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with drop_log.open("w", encoding="utf-8") as fh:
        for row in dropped:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(
        f"[hard_filter] input={len(candidates)} -> survivors={len(final_survivors)} "
        f"(dropped={len(dropped)}, cross_dupes={cross_dupes})"
    )
    print(f"[hard_filter] drop breakdown: {json.dumps(drop_counts, ensure_ascii=False)}")
    for idx, c in enumerate(final_survivors[: args.show], 1):
        hf = c["hard_filter"]
        age = f"{hf['age_days']}d" if hf["age_days"] is not None else "?"
        print(
            f"{idx:2d}. pre={c['pre_score']:5.1f} | {age:>3} | {hf['role_bucket']:8} | "
            f"{str(c.get('board') or '')[:12]:12} | {str(c.get('company') or '')[:20]:20} | "
            f"{str(c.get('role') or '')[:42]:42} | {str(c.get('location') or '')[:22]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())