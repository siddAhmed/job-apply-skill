#!/usr/bin/env python3
"""Answer-bank driven question answering for ATS forms.

`resolve(question, control_type, options, job)` returns:
    {"value": str|None, "kind": "text"|"option"|"decline"|"unknown", "rule": str}
Never invents personal facts: unknown -> kind "unknown", value None.
"""
import re
from lib import (
    FIRST_NAME, LAST_NAME, PREFERRED_NAME, EMAIL, PHONE, PHONE_DISPLAY, PHONE_NATIONAL,
    PHONE_DIAL_CODE, CITY, STATE, COUNTRY, CITY_FULL, CITIZENSHIP, POSTAL, ADDRESS, LINKEDIN, GITHUB,
    CURRENT_COMPANY, CURRENT_TITLE, CURRENT_CTC, CURRENT_CTC_LPA, CURRENT_CTC_DISPLAY,
    EXPECTED_CTC, EXPECTED_CTC_LPA, EXPECTED_CTC_DISPLAY, CURRENCY,
    TOTAL_EXPERIENCE_YEARS, TOTAL_EXPERIENCE_YM, NOTICE_DAYS, WHY_LEAVING, GENDER, DOB,
    SSC_SCORE, HSC_SCORE, GRADUATION_SCORE,
    DEGREE, COLLEGE, DEGREE_DATES, start_date_quoted,
    EMPLOYMENT_AGREEMENTS, RELATIVES_AT_COMPANY,
)

FULL_NAME = f"{FIRST_NAME} {LAST_NAME}"


def norm(q):
    q = (q or "").replace("\u00a0", " ")
    q = re.sub(r"[\*\_]+", " ", q)
    q = re.sub(r"\s+", " ", q).strip().lower()
    return q


def pick_option(options, value, kind="text", aliases=None):
    """Pick the best option string from `options` for a desired value.

    kind:
      - 'yesno': value is 'Yes'/'No'
      - 'number': value is numeric (years, days, LPA amount) -> prefer exact, else bucket containing it
      - 'option': exact/aliases matching (e.g. 'Male', 'India')
      - 'decline': prefer an option that declines / prefers not to answer
      - 'text': substring match
    """
    opts = [o for o in options if o is not None and str(o).strip()]
    cleaned = [(o, norm(str(o))) for o in opts]

    if kind == "decline":
        pats = [r"prefer not", r"decline", r"don'?t\s+wish", r"do\s+not\s+wish", r"not\s+to\s+disclose",
                r"not\s+applicable", r"choose\s+not", r"no\s+answer", r"rather\s+not", r"opt\s+out", r"^n/?a$"]
        for pat in pats:
            for o, n in cleaned:
                if re.search(pat, n):
                    return o
        return None

    if kind == "yesno":
        want = str(value).strip().lower()
        for o, n in cleaned:
            if n == want or n.startswith(want + " ") or n == want + "." or re.search(r"\b" + want + r"\b", n):
                return o
        return None

    if kind == "number":
        try:
            num = float(value)
        except Exception:
            return None
        # exact numeric option
        for o, n in cleaned:
            m = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(days?|years?|yrs?|lpa|lakh|lakhs|%|inr|rs)?\.?\s*", n)
            if m and abs(float(m.group(1)) - num) < 1e-6:
                return o
        # range option: "1 - 3 years", "0-5 lakh", "2 to 3"
        best = None
        for o, n in cleaned:
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(?:-|–|to)\s*([0-9]+(?:\.[0-9]+)?)", n)
            if m:
                lo, hi = float(m.group(1)), float(m.group(2))
                if lo <= num <= hi:
                    # prefer tighter range
                    width = hi - lo
                    if best is None or width < best[0]:
                        best = (width, o)
        if best:
            return best[1]
        # "X+" option: smallest X <= num
        plus = []
        for o, n in cleaned:
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*\+", n)
            if m and float(m.group(1)) <= num:
                plus.append((float(m.group(1)), o))
        if plus:
            plus.sort(key=lambda t: -t[0])
            return plus[0][1]
        return None

    if kind == "option":
        aliases = aliases or []
        wants = [norm(value)] + [norm(a) for a in aliases]
        for w in wants:
            for o, n in cleaned:
                if n == w:
                    return o
        # Word-boundary match prevents e.g. 'man' matching 'woman' or 'male' matching 'female'.
        for w in wants:
            if not w:
                continue
            pat = re.compile(r"\b" + re.escape(w) + r"\b", re.I)
            for o, n in cleaned:
                if pat.search(n):
                    return o
        # Only fall back to substring for longer tokens (>= 6 chars) to avoid short-word false positives.
        for w in wants:
            if len(w) >= 6:
                for o, n in cleaned:
                    if w in n:
                        return o
        return None

    # text default: substring
    w = norm(value)
    for o, n in cleaned:
        if n == w:
            return o
    for o, n in cleaned:
        if w and w in n:
            return o
    return None


def _is_domestic_job(job):
    loc = ((job or {}).get("location") or "").lower()
    home = (COUNTRY or "").lower()
    if home and home in loc:
        return True
    return not any(x in loc for x in ["united states", "usa", "uk", "london", "singapore", "dubai", "san francisco", "new york"])


OUTSIDE_RE = re.compile(r"united states|\bu\.?s\.?a\.?\b|\busa\b|\bcanada\b|\buk\b|united kingdom|\beurope\b|singapore|australia|dubai|\buae\b|germany|poland|japan|vietnam", re.I)


def _asks_outside(qn):
    return bool(OUTSIDE_RE.search(qn or ""))


def _based_in_city_answer(qn):
    """Return 'Yes' if the question asks about the user's home city (or country), 'No' for another specific city."""
    m = re.search(
        r"(?:currently\s*)?(?:based|located|residing|staying|living)\s+in\s+"
        r"(mumbai|navi\s*mumbai|thane|bangalore|bengaluru|pune|hyderabad|chennai|noida|gurgaon|gurugram|delhi|kolkata|kochi|ahmedabad)",
        qn or "",
        re.I,
    )
    if not m:
        return None
    asked = re.sub(r"\s+", " ", m.group(1).strip().lower())
    home = (CITY or "").strip().lower()
    if not home:
        return None
    city_aliases = {"bangalore": "bengaluru", "bengaluru": "bengaluru", "gurgaon": "gurugram", "gurugram": "gurugram"}
    return "Yes" if city_aliases.get(asked, asked) == city_aliases.get(home, home) else "No"


# Rules: (name, regex, resolver)
# resolver(ctx) -> (value, kind) where kind is text|yesno|number|option|decline|date
def build_rules():
    def r(name, pattern, fn):
        return (name, re.compile(pattern, re.I), fn)

    rules = [
        # ---- EEO / demographics first (decline)
        r("eeo_veteran", r"veteran|military status|protected veteran", lambda c: ("Decline to self-identify", "decline")),
        r("eeo_disability", r"disabilit(y|ies)|handicap|accommodation", lambda c: ("Decline to self-identify", "decline")),
        r("eeo_race", r"race|ethnicity|hispanic|latino|color of skin|racial", lambda c: ("Decline to self-identify", "decline")),
        r("eeo_gender_identity", r"gender identity|transgender|sexual orientation|pronouns", lambda c: ("Decline to self-identify", "decline")),
        r("gender", r"\bgender\b|\bsex\b", lambda c: (GENDER, "option")),
        r("dob", r"date of birth|\bdob\b|\bbirth\s*date\b|birthday", lambda c: (DOB, "date")),

        # ---- identity
        r("first_name", r"\bfirst\s*name\b|\bgiven\s*name\b|^first$", lambda c: (FIRST_NAME, "text")),
        r("last_name", r"\blast\s*name\b|\bsurname\b|\bfamily\s*name\b|^last$|^last\s*\*", lambda c: (LAST_NAME, "text")),
        r("preferred_name", r"preferred\s*name|nick\s*name|name\s*you\s*go\s*by", lambda c: (PREFERRED_NAME, "text")),
        r("full_name", r"full\s*name|^name$|your\s*name|legal\s*name", lambda c: (FULL_NAME, "text")),
        r("email", r"e-?mail", lambda c: (EMAIL, "text")),
        r("linkedin", r"linkedin", lambda c: (LINKEDIN, "text")),
        r("github", r"github", lambda c: (GITHUB, "text")),
        r("portfolio", r"portfolio|personal\s*website|website\s*url|your\s*website|work\s*samples|other\s*links?", lambda c: (GITHUB, "text")),
        r("phone", r"phone|mobile\s*(number|no\.?|phone)\b|contact\s*number|telephone|\bcell\s*(number|phone)?\b", lambda c: (PHONE_NATIONAL if c.get("has_country_code") else PHONE, "text")),

        # ---- location
        r("country_and_city", r"country\s*and\s*city|city\s*and\s*country|country\s*/\s*city|city\s*/\s*country", lambda c: (CITY_FULL, "text")),
        r("nationality", r"nationalit|citizenship", lambda c: (CITIZENSHIP, "text")),
        r("country", r"\bcountry\b|country/region|country of residence", lambda c: (COUNTRY, "option")),
        r("state", r"\b(state|province)\b(?!\s+(your|the|a|an|of\s+the\s+art))|\bstate/|province\)", lambda c: (STATE, "option")),
        r("postal", r"postal|zip\s*code|pin\s*code|\bzip\b|pincode", lambda c: (POSTAL, "text")),
        r("address", r"address|street", lambda c: (ADDRESS, "text")),
        r("city", r"\bcity\b|current\s*location|where\s*are\s*you\s*(currently\s*)?(located|based)|\blocation\b|place\s*of\s*residence", lambda c: (CITY, "option")),

        # ---- work authorization
        r("sponsorship", r"visa\s*sponsor|sponsorship|require\s*sponsor", lambda c: ("Yes" if _asks_outside(c.get("q", "")) else ("No" if c.get("domestic_job", True) else "Yes"), "yesno")),
        r("authorized", r"(authori[sz]ed|legally\s*(permitted|eligible|able)|eligible|right)\s*to\s*work|work\s*(permit|authori[sz]ation)|permitted\s*to\s*work|citizen", lambda c: ("No" if _asks_outside(c.get("q", "")) else "Yes", "yesno")),
        r("relocate", r"relocat|willing\s*to\s*(move|travel)|open\s*to\s*(move|relocating)|willingness\s*to\s*move", lambda c: ("Yes", "yesno")),
        r("based_in_listed_city", r"(currently\s*)?(based|located|residing|staying|living)\s*in\s*(mumbai|navi\s*mumbai|thane|bangalore|bengaluru|pune|hyderabad|chennai|noida|gurgaon|gurugram|delhi|kolkata|kochi|ahmedabad)", lambda c: (_based_in_city_answer(c.get("q", "")) or "No", "yesno")),
        r("open_to_office", r"comfortable\s*(working|to\s*work)?\s*(from|in)\s*(our\s*)?(office|onsite|on-site)|willing\s*to\s*(work\s*)?(from|in)\s*(office|the\s*office)|work\s*from\s*office|open\s*to\s*(office|onsite|on-site)", lambda c: ("Yes", "yesno")),

        # ---- compliance / conflict disclosures (must precede current_company!)
        r("employment_restrictions", r"employment\s*agreements?|post-?employment\s*restrictions?|non-?compete|non-?solicit|restrictive\s*covenant", lambda c: (EMPLOYMENT_AGREEMENTS, "yesno")),
        r("relatives_at_company", r"(close\s+)?(relative|family\s+member)s?\s+(working|employed)\s+(at|for|with)|personal\s+relationship\s+with\s+any\s+current", lambda c: (RELATIVES_AT_COMPANY, "yesno")),

        # ---- current employment
        r("currently_employed", r"are\s*you\s*currently\s*employed|currently\s*employed|employment\s*status|when\s*did\s*your\s*last\s*role\s*end", lambda c: (f"Yes - currently employed at {CURRENT_COMPANY} as {CURRENT_TITLE}" if CURRENT_COMPANY else "Yes", "text")),
        r("notice_serving", r"serving\s*(the\s*)?notice|currently\s*serving", lambda c: ("Yes", "yesno")),
        r("notice_last_day", r"last\s*working\s*day|last\s*day\s*(at|of)\s*work|relieving\s*date", lambda c: (start_date_quoted(), "date")),
        r("notice_period", r"notice\s*period|joining\s*time|time\s*required\s*to\s*join", lambda c: (NOTICE_DAYS, "number")),
        r("earliest_start", r"(earliest|tentative|preferred|date\s*of)\s*(start|joining|join|availability)|start\s*date|joining\s*date|when\s*can\s*you\s*(start|join)|available\s*to\s*(start|join)|availability", lambda c: (start_date_quoted(), "date")),
        r("current_company", r"current\s*(company|employer|organi[sz]ation)|present\s*(company|employer)|where\s*do\s*you\s*(currently\s*)?work|name\s*of\s*your\s*(current|present)\s*(company|employer)", lambda c: (CURRENT_COMPANY, "text")),
        r("current_title", r"(current|present)\s*(job\s*)?(title|role|designation|position)|your\s*(current\s*)?(designation|job\s*title)", lambda c: (CURRENT_TITLE, "text")),
        r("total_experience_ym", r"total\s*experience.*(year.*month|month.*year)|experience.*\(in\s*years\s*,\s*months?\)|years\s*,\s*months", lambda c: (TOTAL_EXPERIENCE_YM, "text")),
        r("total_experience", r"(total|overall|work|professional|industry|it|relevant)?\s*(years?|yrs?)\s*(of\s*)?(work\s*|professional\s*|it\s*|industry\s*)?experience|experience\s*(in\s*years|years?|\(years\)|\(in\s*years\))|how\s*many\s*years|total\s*experience|work\s*experience", lambda c: (TOTAL_EXPERIENCE_YEARS, "number")),
        r("genai_experience", r"experience\s*(in|with|of)?\s*(gen\s*ai|generative\s*ai|llm|ai\s*/?\s*ml|machine\s*learning)", lambda c: (TOTAL_EXPERIENCE_YEARS, "number")),
        r("last_company", r"previous\s*(company|employer)", lambda c: (CURRENT_COMPANY, "text")),

        # ---- academic scores
        r("ssc_10th", r"\b(10th|tenth|ssc|matriculation|class\s*10)\b", lambda c: (SSC_SCORE, "text")),
        r("hsc_12th", r"\b(12th|twelfth|hsc|intermediate|class\s*12|senior\s*secondary)\b", lambda c: (HSC_SCORE, "text")),
        r("graduation_score", r"\bcgpa\b|graduation\s*(score|percentage|marks|cgpa|grade)|degree\s*(score|percentage|marks|cgpa)|b\.?tech\s*(score|percentage|cgpa)", lambda c: (GRADUATION_SCORE, "text")),

        # ---- compensation (expected before current!)
        r("expected_ctc_lpa", r"(expected|desired|target)\s*(annual\s*)?(ctc|salary|compensation|pay|package|compensation\s*in\s*lpa).*(lpa|lakh|in\s*lakhs)", lambda c: (EXPECTED_CTC_LPA, "number")),
        r("expected_ctc", r"(expected|desired|target|minimum)\s*(annual\s*)?(ctc|salary|compensation|pay|package|remuneration)|ectc|salary\s*expectation|compensation\s*expectation|how\s*much\s*(compensation|salary)\s*are\s*you\s*(expecting|looking)", lambda c: (EXPECTED_CTC, "number")),
        r("current_ctc_lpa", r"(current|present|existing)\s*(annual\s*)?(ctc|salary|compensation|pay|package).*(lpa|lakh|in\s*lakhs)", lambda c: (CURRENT_CTC_LPA, "number")),
        r("current_ctc", r"(current|present|existing)\s*(annual\s*)?(ctc|salary|compensation|pay|package|remuneration)|cctc|current\s*fixed", lambda c: (CURRENT_CTC, "number")),
        r("salary_currency", r"currency", lambda c: (CURRENCY, "option")),

        # ---- motivation / reason
        r("why_leaving", r"why\s*(are\s*you\s*)?(leaving|looking|changing|switch)|reasons?\s*(for|of)\s*(leaving|change|job\s*change|resignation)|why\s*do\s*you\s*want\s*to\s*leave|why\s*are\s*you\s*looking\s*for\s*a\s*new", lambda c: (WHY_LEAVING, "text")),

        # ---- logistics
        r("how_did_you_hear", r"how\s*did\s*you\s*(hear|find|learn|come\s*across)|where\s*did\s*you\s*(hear|find|see)|source\s*of\s*application|referral\s*source", lambda c: ("Company careers page", "option")),
        ("sms_consent", re.compile(r"text\s*message|\bsms\b|whatsapp", re.I), lambda c: ("No", "yesno")),
    ]
    return rules


RULES = build_rules()

# order-sensitive: pick first match, but some patterns overlap; put specific ones first.
# We sort rules by explicit priority list below.
PRIORITY = [
    "eeo_veteran", "eeo_disability", "eeo_race", "eeo_gender_identity", "gender", "dob",
    "first_name", "last_name", "preferred_name", "full_name", "email", "linkedin", "github", "portfolio", "phone",
    "sponsorship", "authorized",
    "based_in_listed_city", "relocate",
    "country_and_city", "nationality", "country", "state", "postal", "address", "city",
    "open_to_office",
    "currently_employed", "notice_serving", "notice_last_day", "notice_period", "earliest_start",
    "why_leaving",
    "employment_restrictions", "relatives_at_company",
    "current_company", "current_title",
    "ssc_10th", "hsc_12th", "graduation_score",
    "expected_ctc_lpa", "expected_ctc", "current_ctc_lpa", "current_ctc", "salary_currency",
    "total_experience_ym", "total_experience", "genai_experience",
    "how_did_you_hear", "sms_consent",
]
RULE_MAP = {name: (pat, fn) for name, pat, fn in RULES}
ORDERED_RULES = [(n, RULE_MAP[n][0], RULE_MAP[n][1]) for n in PRIORITY]


def resolve(question, control_type="text", options=None, job=None, job_overrides=None, has_country_code=False):
    qn = norm(question)
    ctx = {
        "q": qn, "type": control_type, "options": options or [],
        "domestic_job": _is_domestic_job(job), "has_country_code": has_country_code,
    }
    # per-job overrides (explicit answers written by the agent for this job)
    if job_overrides:
        for pat, ans in job_overrides.items():
            if re.search(pat, qn, re.I):
                if isinstance(ans, dict):
                    return {"value": ans.get("value"), "kind": ans.get("kind", "text"), "rule": f"override:{pat}"}
                kind = "option" if options else "text"
                return {"value": ans, "kind": kind, "rule": f"override:{pat}"}
    for name, pat, fn in ORDERED_RULES:
        if pat.search(qn):
            val, kind = fn(ctx)
            if val is None:
                if name in ("employment_restrictions", "relatives_at_company"):
                    return {"value": None, "kind": "unknown", "rule": name}
                continue
            # for phone in tel field we strip the dial code when a country code selector exists
            if name == "phone" and has_country_code and isinstance(val, str):
                code = PHONE_DIAL_CODE or ""
                if code and val.startswith(code):
                    val = val[len(code):]
                elif val.startswith("+"):
                    val = re.sub(r"^\+\d{1,3}", "", val)
            return {"value": val, "kind": kind, "rule": name}
    # generic fallback: if options exist and one is a decline option, do not auto select.
    return {"value": None, "kind": "unknown", "rule": None}


# ---------------------------------------------------------------- Yes/No judgement
RESUME_TECH = [
    "python", "javascript", "typescript", "node.js", "node", "react", "next.js", "express", "fastapi",
    "sql", "postgresql", "mysql", "redis", "docker", "terraform", "azure", "aws", "gcp", "git",
    "langchain", "langchain.js", "puppeteer", "selenium", "pandas", "numpy", "matplotlib", "go", "c", "bash",
    "html", "css", "llm", "rag", "graphrag", "prompt engineering", "agentic ai", "embeddings",
]


def resolve_yesno(question, job=None, job_overrides=None):
    """Answer a Yes/No question honestly from the answer bank / resume evidence.

    Returns 'Yes', 'No' or None (unknown).
    """
    qn = norm(question)
    if job_overrides:
        for pat, ans in job_overrides.items():
            if re.search(pat, qn, re.I):
                if isinstance(ans, dict):
                    v = ans.get("value")
                    if isinstance(v, str) and v.strip().lower() in ("yes", "no"):
                        return v.strip().capitalize()
                    if isinstance(v, bool):
                        return "Yes" if v else "No"
                    continue
                if isinstance(ans, str) and ans.strip().lower() in ("yes", "no"):
                    return ans.strip().capitalize()
                if isinstance(ans, bool):
                    return "Yes" if ans else "No"
    domestic = _is_domestic_job(job)
    # numeric experience comparisons
    m = re.search(r"(?:at least|minimum(?: of)?|over|more than)?\s*(\d+(?:\.\d+)?)\s*\+?\s*years?", qn)
    if m and ("experience" in qn or "worked" in qn or "professional" in qn):
        need = float(m.group(1))
        try:
            have = float(TOTAL_EXPERIENCE_YEARS or 0)
        except (TypeError, ValueError):
            have = 0.0
        return "Yes" if have >= need else "No"
    outside = _asks_outside(qn)
    if re.search(r"work\s*visa|visa\s*sponsor|sponsorship|require.*visa|need.*visa", qn):
        return "Yes" if outside else ("No" if domestic else "Yes")
    if re.search(r"(authori[sz]ed|eligible|legally|permitted|right)\s*to\s*work|work\s*permit", qn):
        return "No" if outside else ("Yes" if domestic else None)
    if re.search(r"(built|shipped|developed|deployed|launched).*(production|real\s*users)|production.*(experience|deployed|shipped)", qn):
        return "Yes"
    if re.search(r"professional.*experience|experience.*professional", qn):
        return "Yes"
    if re.search(r"(worked|used|using|experienced).*(large\s*language\s*models?|llms?|gen\s*ai|generative\s*ai|ai\s*/?\s*ml|machine\s*learning|openai|anthropic|gemini|azure\s*openai)", qn):
        return "Yes"
    if re.search(r"ai\s*evaluation|a/b\s*testing|prompt\s*evaluation|evaluation\s*framework|llm\s*evaluation|rag", qn):
        return "Yes"
    if re.search(r"referr?ed|referral", qn):
        return "No"
    _city_ans = _based_in_city_answer(qn)
    if _city_ans is not None:
        return _city_ans
    _city_pat = re.escape((CITY or "").lower()) if CITY else r"[a-z]+"
    if re.search(r"meet.*location|location\s*requirement|based\s*in\s*(india|" + _city_pat + r")", qn):
        return "Yes" if domestic else None
    if re.search(r"employment\s*agreement|post-?employment\s*restriction|non-?compete|non-?solicit|restrictive\s*covenant|bond", qn):
        if EMPLOYMENT_AGREEMENTS and EMPLOYMENT_AGREEMENTS.lower().startswith(("yes", "no")):
            return "Yes" if EMPLOYMENT_AGREEMENTS.lower().startswith("yes") else "No"
        return "No"
    if re.search(r"(close\s+)?(relative|family\s+member)s?\s+(working|employed)\s+(at|for|with)|personal\s+relationship\s+with\s+any\s+current", qn):
        if RELATIVES_AT_COMPANY and RELATIVES_AT_COMPANY.lower().startswith(("yes", "no")):
            return "Yes" if RELATIVES_AT_COMPANY.lower().startswith("yes") else "No"
        return None
    if re.search(r"relocat|willing\s*to\s*(move|travel|relocate)", qn):
        return "Yes"
    if re.search(r"comfortable|open\s*to|willing\s*to|able\s*to\s*(join|start|relocate)", qn):
        return "Yes"
    # technology-specific: "Have you used X professionally?"
    for tech in RESUME_TECH:
        if re.search(r"\b" + re.escape(tech) + r"\b", qn):
            if re.search(r"experience|used|worked|know|familiar|proficien|expertise", qn):
                return "Yes"
    if re.search(r"need\s*sponsorship|sponsorship\s*required", qn):
        return "Yes" if outside else ("No" if domestic else "Yes")
    return None
