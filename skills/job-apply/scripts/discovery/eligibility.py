"""Evidence-based location and salary decisions shared by discovery and screening."""

import math
import re
from functools import lru_cache


def words(text):
    return " ".join(re.findall(r"[^\W_]+", str(text or "").casefold()))


@lru_cache(maxsize=64)
def places(values):
    terms = [re.escape(words(v)) for v in values if words(v)]
    return re.compile(r"(?<!\w)(?:" + "|".join(terms or ["(?!)"]) + r")(?!\w)")


def location_verdict(cand, cfg):
    raw = str(cand.get("location") or cand.get("location_raw") or "")
    loc = words(raw)
    home = list(cfg.get("preferred_cities") or []) + list(cfg.get("allowed_cities") or [])
    home.extend(cfg.get("home_regions") or [])
    for name, aliases in (cfg.get("aliases") or {}).items():
        home.extend([name, *aliases])
    country = words(cfg.get("country"))
    if country:
        home.append(country)
    blocked = tuple(cfg.get("blocked_regions") or [])
    codes = {words(x) for x in cfg.get("country_codes") or []}
    code = words(cand.get("country_code"))
    if not (home or blocked or codes):
        return True, "location_unrestricted"
    local = bool(places(tuple(home)).search(loc) or code and (code in codes or code == country))
    foreign = bool(places(blocked).search(loc) or places(blocked).search(code))
    code_conflict = bool(code and codes and code not in codes and code != country)
    remote = bool(
        re.search(r"\b(remote|wfh|work from home|worldwide|anywhere)\b", loc)
        or "remote" in str(cand.get("location_type")).lower()
    )
    excluded = country and re.search(
        rf"\b(?:(?:except|excluding|(?<!not )outside(?: of)?|not in|no|anywhere but) {re.escape(country)}|{re.escape(country)} (?:(?:is|are) )?(?:not (?:eligible|included|supported)|excluded|ineligible))\b",
        loc,
    )
    international = cfg.get("review_international")
    abroad = bool(places(tuple(cfg.get("foreign_regions", []))).search(loc))
    if excluded:
        if international and cfg.get("allow_remote_global") and remote:
            return True, "review_remote_relocation"
        return False, "blocked_region:home_excluded"
    if international and (abroad or code_conflict):
        return True, "review_mixed_location" if local else (
            "review_remote_region" if remote else "review_sponsorship"
        )
    if local and (foreign or code_conflict):
        return True, "review_mixed_location"
    if foreign:
        return False, "blocked_region:" + raw[:80]
    if remote and not cfg.get("allow_remote_home", cfg.get("allow_remote_india", True)) and local:
        return False, "remote_home_disabled"
    if local:
        return True, "home_city"
    if remote and re.search(r"\b(worldwide|global|anywhere)\b", loc):
        return (
            (True, "remote_global") if cfg.get("allow_remote_global") else (False, "remote_global_disabled")
        )
    if code_conflict:
        return True, "review_country"
    if not home and not codes:
        return True, "location_unrestricted"
    # A preposition or US state abbreviation is not a country code.
    return True, "review_remote_region" if remote else "review_location"


def salary_verdict(cand, cfg):
    floor = float(cfg.get("min_annual") or 0)
    if floor <= 0:
        return True, "no_floor"
    salary = cand.get("salary_range")
    if salary and not isinstance(salary, dict):
        return True, "review_salary_format"
    if isinstance(salary, dict) and salary.get("ambiguous"):
        return True, "review_salary_components"
    if not isinstance(salary, dict) or not salary:
        return (True, "undisclosed") if cfg.get("allow_undisclosed", True) else (False, "salary_undisclosed")
    currency = str(salary.get("currency") or "").upper()
    period = words(salary.get("period"))
    if currency != str(cfg.get("currency") or "").upper() or not currency:
        return True, "review_currency"
    if period in {"month", "monthly", "per month", "mo"}:
        factor = 12
    elif period in {"year", "annual", "annually", "yearly", "per year", "per annum", "yr"}:
        factor = 1
    else:
        return True, "review_salary_period"
    try:
        lo, hi = [float(str(salary.get(k) or 0).replace(",", "")) * factor for k in ("min", "max")]
    except (ValueError, TypeError):
        return True, "review_salary_format"
    if not all(math.isfinite(x) and x >= 0 for x in (lo, hi)) or (hi and lo > hi):
        return True, "review_salary_bounds"
    if (
        salary.get("estimated")
        or cand.get("salary_source") in {"estimate", "estimated"}
        or (
            "glassdoor" in (cand.get("source") or cand.get("board") or "").lower()
            and cand.get("salary_source") != "employer"
        )
    ):
        return True, "review_salary_estimate"
    if not hi:
        return True, "salary_min_only" if lo >= floor else "review_salary_open"
    if hi < floor:
        return False, f"salary_below_floor:{hi:g}<{floor:g}"
    return True, "salary_meets_floor" if lo >= floor else "review_salary_range"
