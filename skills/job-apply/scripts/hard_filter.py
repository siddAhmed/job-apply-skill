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
from collections import Counter
from functools import lru_cache
import datetime as _dt
import json
import os
import re
import sys
from pathlib import Path

_DISC_DIR = Path(__file__).resolve().parent / "discovery"
if str(_DISC_DIR) not in sys.path:
    sys.path.insert(0, str(_DISC_DIR))
from normalize import parse_yoe_from_text as _parse_yoe_from_text, tracking_rows, url_key as canonical_url
from eligibility import location_verdict, salary_verdict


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


def norm_company(name: str | None) -> str:
    s = re.sub(r"[^a-z0-9\s]", " ", (name or "").lower())
    s = COMPANY_SUFFIX_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_role(role: str | None) -> str:
    s = re.sub(r"[^a-z0-9\s]", " ", (role or "").lower())
    return re.sub(r"\s+", " ", s).strip()


@lru_cache(maxsize=1024)
def term_pattern(t):
    return re.compile(r"(?<![a-z0-9])" + re.escape(t).replace(r"\ ", r"[\s/_–-]+") + r"(?![a-z0-9])", re.I)


def has_term(text: str, term: str) -> bool:
    """Boundary-safe matcher that works for .net, c#, c++, rag, go, and underscore-delimited titles."""
    t = term.strip()
    if not t or not text:
        return False
    # Treat underscores as separators so 'Full_Stack' matches 'full stack' and '_Python_' matches 'python'.
    norm_text = text.replace("_", " ")
    return term_pattern(t).search(norm_text) is not None


_MTS_TITLE_RE = re.compile(r"\bmember\s+of\s+(?:the\s+)?technical\s+staff\b", re.IGNORECASE)
_LEAD_DOMAIN_RE = re.compile(
    r"\blead\s+(?:gen|generation|scoring|nurture|nurturing|routing|management|conversion|enrichment|qualification|pipeline)\b",
    re.IGNORECASE,
)
_EXPLICIT_STAFF_RE = re.compile(
    r"\b(?:senior\s+staff|sr\.?\s+staff|staff\+|staff\s+(?:engineer|developer|software|ml|ai|data|backend|frontend|full|scientist|architect|product|sre|security|devops|infrastructure|platform))\b",
    re.IGNORECASE,
)
_REMOTE_GLOBAL_TOKENS = {
    "remote",
    "anywhere",
    "global",
    "worldwide",
    "fully",
    "work",
    "from",
    "home",
    "wfh",
    "distributed",
}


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


def parse_date_age_days(val, today):
    from normalize import parse_date

    try:
        return (today - _dt.date.fromisoformat(parse_date(val, today=today))).days
    except (ValueError, TypeError, OverflowError):
        return None


def destination_board(url):
    from urllib.parse import urlsplit

    host = urlsplit(url).hostname or ""
    for suffix, board in (
        ("amazon.jobs", "amazon"),
        ("myworkdayjobs.com", "workday"),
        ("myworkdaysite.com", "workday"),
        ("avature.net", "avature"),
        ("oraclecloud.com", "oraclecloud"),
        ("jobs.apple.com", "apple"),
        ("successfactors.com", "successfactors"),
        ("successfactors.eu", "successfactors"),
        ("phenompeople.com", "phenompeople"),
    ):
        if host == suffix or host.endswith("." + suffix):
            return board
    return ""


_TRACKED_PAIR_STATUSES = {
    "applied",
    "interview",
    "offer",
    "blocked_question",
    "withdrawn",
    "rejected",
}


def load_tracked_state(root: Path) -> tuple[set[str], set[tuple[str, str]]]:
    urls, pairs = set(), set()
    for r in tracking_rows(root):
        status = r.get("status")
        if status not in {"shortlisted", "discovered"}:
            urls.update(r["keys"])
        if status in _TRACKED_PAIR_STATUSES:
            pairs.add(
                (
                    norm_company(r.get("company") or r.get("company_name")),
                    norm_role(r.get("role") or r.get("job_title")),
                )
            )
    return urls, pairs


def evaluate_candidate(
    cand: dict,
    prefs: dict,
    tracked_urls: set[str],
    tracked_pairs: set[tuple[str, str]],
    today: _dt.date,
) -> tuple[bool, str, dict]:
    """Return (keep, reason, meta)."""
    if not isinstance(cand, dict) or any(
        cand.get(k) is not None and not isinstance(cand.get(k), str)
        for k in (
            "role",
            "company",
            "description_text",
            "board",
            "location",
            "url",
            "apply_url",
            "source_url",
            "source",
            "requisition_id",
        )
    ):
        return False, "invalid_record:field_type", {}
    if not re.match(r"^https?://[^/\s]+", cand.get("url") or "", re.I):
        return False, "invalid_record:url", {}
    role = (cand.get("role") or "").strip()
    company = (cand.get("company") or "").strip()
    desc = (cand.get("description_text") or "").strip()
    board = (cand.get("board") or "").strip().lower()

    review = []
    if not company or not role:
        review.append("verify_identity")
    if cand.get("date_conflicts"):
        review.append("verify_conflicting_dates")
    # Only exact URLs suppress. Similar titles stay visible.
    from normalize import job_keys

    if job_keys(cand) & tracked_urls:
        return False, "already_tracked_url", {}
    pair = (norm_company(company), norm_role(role))
    if pair[0] and pair[1] and pair in tracked_pairs:
        review.append("possible_prior_application")

    # 2. Company blacklist (boundary-safe so short names don't substring-match unrelated companies)
    bl_companies = [c.strip() for c in ((prefs.get("companies") or {}).get("blacklist") or []) if c.strip()]
    if company and any(has_term(company, c) for c in bl_companies):
        return False, f"blacklisted_company:{company}", {}

    # 3. Blocked boards
    boards_cfg = prefs.get("boards") or {}
    blocked_boards = {b.lower() for b in (boards_cfg.get("blocked") or [])}
    direct_ats = {b.lower() for b in (boards_cfg.get("direct_ats") or [])}
    targets = {destination_board(cand.get(k) or "") for k in ("url", "apply_url", "resolved_url")} - {""}
    if targets & blocked_boards:
        return False, "blocked_board:" + sorted(targets & blocked_boards)[0], {}
    if board in blocked_boards:
        return False, f"blocked_board:{board}", {}

    # 4. Hard-blacklisted title terms (configured in profile/job-preferences.json)
    roles_cfg = prefs.get("roles") or {}
    bl_title_hits = count_terms(role, roles_cfg.get("hard_blacklist_title_terms") or [])
    if (
        bl_title_hits
        and set(bl_title_hits) <= {"sales", "qa"}
        and re.search(r"\b(sales (forecasting|intelligence)|qa platform integrations)\b", role, re.I)
    ):
        bl_title_hits = []
        review.append("verify_role_domain")
    if bl_title_hits:
        return False, f"blacklisted_title:{','.join(bl_title_hits)}", {}

    # 5. Blocked seniority in title (exempts "Member of Technical Staff" & lead domain nouns)
    exp_cfg = prefs.get("experience") or {}
    sen_hits = _blocked_seniority_hits(role, exp_cfg.get("blocked_seniority_title_terms") or [])
    if re.search(r"\b(?:sr|senior|manager)\b", role, re.I):
        review.append("seniority")
    if sen_hits:
        return False, f"blocked_seniority_title:{','.join(sen_hits)}", {}

    # Keep structured and prose evidence separate. An absent match never erases a supplied minimum.
    ceiling = exp_cfg.get("hard_reject_min_yoe_above")
    bounds = cand.get("yoe_range") or {}
    if not isinstance(bounds, dict):
        return False, "invalid_record:experience", {}
    stored = bounds.get("min")
    parsed = (_parse_yoe_from_text(role + "\n" + desc) or {}).get("min")
    try:
        supplied = float(stored) if stored is not None else None
    except (TypeError, ValueError):
        supplied = None
        review.append("experience_format")
    import math

    try:
        upper = float(bounds["max"]) if bounds.get("max") is not None else None
        if (
            any(v is not None and (not math.isfinite(v) or v < 0) for v in (upper, supplied))
            or upper is not None
            and supplied is not None
            and upper < supplied
        ):
            review.append("experience_bounds")
    except (ValueError, TypeError):
        upper = None
        review.append("experience_bounds")
    months = None
    if exp_cfg.get("start_month"):
        start = _dt.date.fromisoformat(exp_cfg["start_month"] + "-01")
        months = 12 * (today.year - start.year) + today.month - start.month
    if supplied is not None and parsed is not None and supplied != parsed:
        review.append("experience_disagreement")
    if months is not None:
        if upper is not None and upper * 12 < months:
            review.append("verify_maximum_experience")
        if max(supplied or 0, parsed or 0) * 12 > months:
            review.append("experience_stretch")
    if re.search(
        r"\b(?:freshers? only|(?:maximum|max|up to|less than)\s+(?:experience:?\s*)?\d+|[0-9]+\s*(?:months?|years?) only)\b",
        role + "\n" + desc,
        re.I,
    ):
        review.append("verify_experience_limit")
    notice = exp_cfg.get("notice_days", 0)
    if notice and (
        re.search(r"\bimmediate joiners? only", desc, re.I)
        or any(
            int(x) < notice
            for x in re.findall(
                r"(?:notice period|join within|immediate to|joining)[^\n.]{0,40}?\b(\d+)\s*days", desc, re.I
            )
        )
    ):
        review.append("verify_notice")
    if ceiling is not None:
        limit = float(ceiling)
        alternatives = re.search(
            r"\b(?:years?|yrs?)\b[^.]{0,80}\bor\b[^.]{0,80}\d+\+?\s*(?:years?|yrs?)\b", desc, re.I
        )
        if alternatives or (
            supplied is not None and parsed is not None and (supplied > limit) != (parsed > limit)
        ):
            review.append("experience_conflict")
        elif parsed is not None and parsed > limit:
            return False, f"yoe_too_high:{parsed}>{ceiling}", {}
        elif supplied is not None and supplied > limit:
            review.append("verify_structured_experience")

    # 7. Freshness
    fresh_cfg = prefs.get("freshness") or {}
    max_age = int(fresh_cfg.get("max_age_days") or 10)
    age_days = parse_date_age_days(cand.get("date_posted"), today)
    if age_days is not None and age_days > max_age:
        return False, f"stale_posting:{age_days}d>{max_age}d", {}
    if age_days is not None and age_days < 0:
        review.append("future_date")
        age_days = None
    if age_days is None:
        direct = board in direct_ats
        key = "allow_unknown_date_on_direct_ats" if direct else "allow_unknown_date_on_aggregators"
        if not fresh_cfg.get(key, direct):
            review.append("verify_posted_date")
    if age_days is None and "verify_posted_date" not in review:
        review.append("date_unknown")
    if cand.get("date_basis") == "updated":
        review.append("verify_original_date")

    loc_cfg = prefs.get("locations") or {}
    loc_ok, loc_reason = location_verdict(cand, loc_cfg)
    if loc_reason in {"review_sponsorship", "review_remote_relocation"} and re.search(
        r"\b(?:no visa sponsorship|(?:cannot|will not|unable to) sponsor|visa sponsorship (?:is )?not (?:provided|available|offered))\b",
        desc,
        re.I,
    ):
        return False, "sponsorship_unavailable", {}
    if not loc_ok:
        if (
            loc_cfg.get("review_sponsored_abroad")
            and loc_reason.startswith("blocked_region:")
            and loc_reason != "blocked_region:home_excluded"
            and re.search(
                r"\b(?:visa sponsorship (?:is )?(?:provided|available|offered)|(?:provide|offer)s? visa sponsorship|sponsor (?:a |your )?(?:work )?visas?)\b",
                desc,
                re.I,
            )
            and not re.search(r"\b(?:no|not|cannot|unable to|without)\b.{0,40}\bsponsor", desc, re.I)
        ):
            review.append("verify_sponsorship")
        else:
            return False, loc_reason, {}
    if re.search(
        r"\b(?:visa|work permit|work authorization|legally authorized|sponsorship|right to work)\b",
        desc,
        re.I,
    ):
        review.append("verify_work_authorization")
    if not cand.get("salary_range") and re.search(
        r"(?:salary|compensation|ctc|annual pay|pay range)[^\n]{0,55}(?:₹|\b(?:INR|Rs\.?)\s*\d|\d\s*(?:LPA|lakhs?|lacs?))|\d\s*LPA\b",
        desc,
        re.I,
    ):
        review.append("verify_description_pay")
    sal_ok, sal_reason = salary_verdict(cand, prefs.get("compensation") or {})
    if not sal_ok:
        return False, sal_reason, {}
    review.extend(x for x in (sal_reason, loc_reason) if x.startswith("review_"))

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
        mandatory = [
            x
            for x in bl_stack_hits
            if any(
                has_term(line, x)
                and not re.search(
                    r"optional|preferred|nice to have|bonus|a plus|migrat\w*|integrat\w* (?:with|into)|\b(?:no|without|not required)\b",
                    line,
                    re.I,
                )
                and re.search(r"\b(?:must|required|primary|mandatory|using|built with)\b", line, re.I)
                for line in re.split(r"[\n;]|(?<=\.)\s+", desc)
            )
        ]
        if mandatory and (len(mandatory) >= 2 or (is_generic and not ai_skills and len(core_skills) < 3)):
            return False, f"stealth_blacklisted_stack:{','.join(mandatory)}", {}
        review.append("verify_primary_stack")

    min_desc = int((prefs.get("llm_screening") or {}).get("min_description_chars") or 200)
    if len(desc) < min_desc:
        review.append("fetch_description")
    if (core_roles or adj_roles) and not is_core_role and not is_adj_role:
        if len(ai_skills) < 2 and not (has_term(desc, "python") and len(core_skills) >= 3):
            if (
                is_generic
                or core_skills
                or re.search(r"\b(?:ai|ml|llm|genai|engineer|developer|mts)\b", role, re.I)
            ):
                review.append("verify_role")
            else:
                return False, "irrelevant_role_title", {}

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
    preferred_names = [
        name for c in preferred_cities for name in [c, *(loc_cfg.get("aliases", {}).get(c) or [])]
    ]
    if any(has_term(cand.get("location") or "", c) for c in preferred_names):
        score += 6.0
    if board in direct_ats:
        score += 8.0
    if sal_reason == "salary_meets_floor":
        score += 6.0
    if bl_stack_hits:
        # Survived because it also mentions Python/AI; flag for LLM scrutiny
        score -= 8.0 * len(bl_stack_hits)

    if any(
        x in review
        for x in ("review_sponsorship", "review_location", "review_remote_region", "review_remote_relocation")
    ) and not re.search(r"sponsor|work permit|visa support", desc, re.I):
        score -= 15
    meta = {
        "experience_months": months,
        "destination_boards": sorted(targets),
        "decision": "review" if review else "pass",
        "review_reasons": review,
        "experience_evidence": {"stored": stored, "parsed": parsed},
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

    prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
    raw_pool = json.loads(cands_path.read_text(encoding="utf-8"))
    candidates = raw_pool.get("candidates") or []
    tracked_urls, tracked_pairs = load_tracked_state(root)
    today = _dt.datetime.now().astimezone().date()

    survivors: list[dict] = []
    dropped: list[dict] = []
    drop_counts: dict[str, int] = {}

    for c in candidates:
        try:
            keep, reason, meta = evaluate_candidate(c, prefs, tracked_urls, tracked_pairs, today)
        except (ValueError, TypeError, AttributeError, OverflowError) as error:
            keep, reason, meta = False, "invalid_record:" + type(error).__name__, {}
        if not isinstance(c, dict):
            c = {}
        if keep:
            item = dict(c)
            item["hard_filter"] = meta
            item["pre_score"] = meta["pre_score"]
            survivors.append(item)
        else:
            bucket = reason.split(":", 1)[0]
            drop_counts[bucket] = drop_counts.get(bucket, 0) + 1
            dropped.append(
                {
                    "company": c.get("company"),
                    "role": c.get("role"),
                    "board": c.get("board"),
                    "location": c.get("location"),
                    "date_posted": c.get("date_posted"),
                    "url": c.get("url"),
                    "reason": reason,
                }
            )

    # Only merge confirmed destinations or employer-scoped requisitions.
    winners, merges, groups, destinations = {}, [], {}, {}
    for c in sorted(survivors, key=_dedupe_rank_key, reverse=True):
        company = (c.get("company") or "").strip().casefold()
        req = c.get("requisition_id")
        dest = canonical_url(c.get("apply_url") or c.get("url"))
        # A shared application page alone cannot prove two different job URLs are identical.
        key = (
            ("requisition", company, str(req))
            if req and company
            else ("url", canonical_url(c.get("url")) or dest)
        )
        if dest and key in winners:
            winner = winners[key]
            merges.append({"url": c.get("url"), "winner": winner["url"], "reason": key[0]})
            winner.setdefault("alternate_urls", []).append(c.get("url"))
            continue
        winners[key if dest else ("unknown", len(winners))] = c
        if dest:
            destinations.setdefault(dest, []).append(c)
        pair = (norm_company(company), norm_role(c.get("role")))
        if all(pair):
            groups.setdefault(pair, []).append(c)
    descriptions = {}
    for c in winners.values():
        text = (c.get("description_text") or "").strip()
        if len(text) >= 300:
            descriptions.setdefault(text, []).append(c)
    for group in [*groups.values(), *destinations.values(), *descriptions.values()]:
        if len(group) < 2:
            continue
        for c in group:
            c["hard_filter"]["decision"] = "review"
            if "similar_postings" not in c["hard_filter"]["review_reasons"]:
                c["hard_filter"]["review_reasons"].append("similar_postings")
            c["similar_postings"] = sorted(
                set(c.get("similar_postings", [])) | {x["url"] for x in group if x is not c}
            )
    final_survivors = list(winners.values())
    cross_dupes = len(merges)
    final_survivors.sort(
        key=lambda c: (
            -float(c.get("pre_score") or 0.0),
            999
            if (c.get("hard_filter") or {}).get("age_days") is None
            else int((c.get("hard_filter") or {})["age_days"]),
        )
    )

    # Keep the score ordering available while reserving review slots in every screening page.
    passed = [c for c in final_survivors if c["hard_filter"]["decision"] == "pass"]
    review_rows = [c for c in final_survivors if c["hard_filter"]["decision"] == "review"]
    screening_order = []
    for i in range(0, max(len(passed), len(review_rows)), 5):
        screening_order.extend(c["url"] for c in passed[i : i + 5] + review_rows[i : i + 5])
    reasons = Counter(x for c in review_rows for x in c["hard_filter"]["review_reasons"])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(
            {
                "generated_at": _dt.datetime.now().astimezone().isoformat(),
                "input_count": len(candidates),
                "effective_preferences": prefs,
                "pass_count": len(final_survivors) - len(review_rows),
                "review_count": len(review_rows),
                "review_summary": dict(reasons),
                "screening_order": screening_order,
                "merges": merges,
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
    # Surface machine decisions for fresh review without changing any tracker status.
    reconsider = []
    floor = (prefs.get("compensation") or {}).get("min_annual")
    for r in tracking_rows(root):
        if not str(r.get("status", "")).startswith("skipped"):
            continue
        notes = str(r.get("notes") or "")
        if re.search(r"user (?:chose|asked|requested|said)|manual skip", notes, re.I):
            continue
        upper = r.get("salary_max_annual")
        if not upper and (prefs.get("compensation") or {}).get("currency") == "INR":
            cap = re.search(r"caps annual pay at INR ([\d,]+)", notes, re.I)
            if cap:
                upper = cap[1].replace(",", "")
        try:
            pay = bool(floor and upper and float(upper) >= float(floor))
        except (TypeError, ValueError):
            pay = False
        if pay or (
            r.get("skip_reason") == "blocked_board"
            and r.get("board") not in prefs.get("boards", {}).get("blocked", [])
        ):
            reconsider.append({k: r.get(k) for k in ("id", "company", "role", "url", "notes")})
    coverage = root / "jobs/search/run-coverage.json"
    audit = {
        "reconsider_skips": reconsider,
        "coverage_file": str(coverage) if coverage.is_file() else None,
        "date": today.isoformat(),
        "pool_count": len(candidates),
        "drop_summary": drop_counts,
        "tracked": raw_pool.get("tracked_exclusions", []),
        "review_summary": dict(reasons),
        "pass_count": len(final_survivors) - len(review_rows),
        "review_count": len(review_rows),
        "sample_rejections": {
            k: [r for r in dropped if r["reason"].split(":")[0] == k][:3] for k in drop_counts
        },
        "merges": merges,
        "preferences": prefs,
        "pool_merges": [
            {"winner": c["url"], "merged": c["merged_urls"]} for c in candidates if c.get("merged_urls")
        ],
    }
    out_path.with_name("filter_audit.json").write_text(
        json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    drop_log = out_path.with_name("filtered_out.jsonl")
    with drop_log.open("w", encoding="utf-8") as fh:
        for row in dropped:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(
        f"[hard_filter] input={len(candidates)} -> survivors={len(final_survivors)} "
        f"(pass={len(final_survivors) - len(review_rows)}, review={len(review_rows)}, dropped={len(dropped)}, cross_dupes={cross_dupes})"
    )
    print(f"[hard_filter] drop breakdown: {json.dumps(drop_counts, ensure_ascii=False)}")
    for idx, c in enumerate(final_survivors[: args.show], 1):
        hf = c["hard_filter"]
        age = f"{hf['age_days']}d" if hf["age_days"] is not None else "?"
        print(
            f"{idx:2d}. {hf['decision']} pre={c['pre_score']:5.1f} | {age:>3} | {hf['role_bucket']:8} | "
            f"{str(c.get('board') or '')[:12]:12} | {str(c.get('company') or '')[:20]:20} | "
            f"{str(c.get('role') or '')[:42]:42} | {str(c.get('location') or '')[:22]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
