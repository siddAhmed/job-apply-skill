#!/usr/bin/env python3
"""Shared harness for applying to jobs via the persistent headed Chrome (CDP 9222).

Layout convention:
- SKILL_DIR is the installed skill folder (the folder containing SKILL.md and scripts/).
- ROOT / WORKSPACE_ROOT is the user's workspace: $JOB_AUTOMATION_ROOT if set, otherwise the
  current working directory. All user files (profile/answer-bank.json, build/, jobs/, resumes/)
  live there.
- HARNESS_DIR is this script's folder (it contains extract.js and audit.js).
"""
import datetime
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

from playwright.sync_api import sync_playwright

HARNESS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = HARNESS_DIR.parent
SKILL_DIR = SCRIPTS_DIR.parent
ROOT = WORKSPACE_ROOT = Path(os.environ.get("JOB_AUTOMATION_ROOT") or str(Path.cwd())).resolve()

CDP_URL = os.environ.get("CDP_URL", "http://127.0.0.1:9222")
ANSWER_BANK_PATH = ROOT / "profile" / "answer-bank.json"
if not ANSWER_BANK_PATH.exists():
    raise SystemExit(
        f"Answer bank not found: {ANSWER_BANK_PATH}\n"
        f"Run: python \"{SCRIPTS_DIR / 'setup_prereqs.py'}\" --interactive"
    )
ANSWER_BANK = json.loads(ANSWER_BANK_PATH.read_text(encoding="utf-8"))
EXTRACT_JS = (HARNESS_DIR / "extract.js").read_text(encoding="utf-8")
AUDIT_JS = (HARNESS_DIR / "audit.js").read_text(encoding="utf-8")
PERSONAL = ANSWER_BANK.get("personal") or {}
LINKS = ANSWER_BANK.get("links") or {}
COMP = ANSWER_BANK.get("compensation") or {}
AVAIL = ANSWER_BANK.get("availability") or {}
WORK_AUTH = ANSWER_BANK.get("work_authorization") or {}
JOB_DEFAULTS = ANSWER_BANK.get("application_question_defaults") or {}
EEO = ANSWER_BANK.get("eeo_and_demographics") or {}
EDUCATION_LIST = ANSWER_BANK.get("education") or []
EDUCATION = EDUCATION_LIST[0] if len(EDUCATION_LIST) > 0 else {}
EDUCATION2 = EDUCATION_LIST[1] if len(EDUCATION_LIST) > 1 else {}
EXPERIENCE = ANSWER_BANK.get("experience_summary") or {}


def _month_to_first_day(value):
    """'YYYY-MM' -> 'YYYY-MM-01'. Returns '' when unparseable."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return raw
    m = re.match(r"^(\d{4})-(\d{1,2})$", raw)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-01"
    return ""


def _parse_month_range(value):
    """Parse 'Mon YYYY - Mon YYYY' -> (first day of start, first day of end)."""
    raw = str(value or "").strip()
    if not raw:
        return "", ""
    parts = re.split(r"\s*(?:-|–|—|to)\s*", raw, maxsplit=1)
    out = []
    for part in parts[:2]:
        part = part.strip()
        d = None
        for fmt in ("%b %Y", "%B %Y", "%Y-%m", "%Y"):
            try:
                d = datetime.datetime.strptime(part, fmt).date().replace(day=1)
                break
            except ValueError:
                continue
        out.append(d.isoformat() if d else "")
    while len(out) < 2:
        out.append("")
    return out[0], out[1]


def _num_str(value):
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if v.is_integer():
        return str(int(v))
    return f"{v:g}"


def _to_lpa(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return ""
    if not v:
        return ""
    currency = str(COMP.get("currency") or "INR").upper()
    v = v / (100000.0 if currency == "INR" else 1000.0)
    return f"{v:.1f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- derived values
FIRST_NAME = str(PERSONAL.get("first_name") or "")
LAST_NAME = str(PERSONAL.get("last_name") or "")
FULL_NAME = str(PERSONAL.get("full_name") or f"{FIRST_NAME} {LAST_NAME}".strip())
PREFERRED_NAME = str(PERSONAL.get("preferred_name") or FIRST_NAME)
EMAIL = str(PERSONAL.get("email") or "")
PHONE = str(PERSONAL.get("phone") or "")
PHONE_DISPLAY = str(PERSONAL.get("phone_display") or PHONE)

# Dial code: explicit answer-bank value, else the prefix of phone_display like "+NN-...".
_m = re.match(r"(\+\d{1,3})[\s-]", PHONE_DISPLAY)
PHONE_DIAL_CODE = str(PERSONAL.get("phone_country_code") or (_m.group(1) if _m else ""))
_digits = re.sub(r"\D", "", PHONE)
_dial_digits = re.sub(r"\D", "", PHONE_DIAL_CODE)
if PERSONAL.get("phone_national"):
    PHONE_NATIONAL = re.sub(r"\D", "", str(PERSONAL.get("phone_national")))
elif _dial_digits and _digits.startswith(_dial_digits):
    PHONE_NATIONAL = _digits[len(_dial_digits):]
else:
    PHONE_NATIONAL = _digits

CUR_LOC = PERSONAL.get("current_location") or {}
CITY = str(CUR_LOC.get("city") or "")
STATE = str(CUR_LOC.get("state") or "")
COUNTRY = str(CUR_LOC.get("country") or "")
CITY_FULL = ", ".join(x for x in (CITY, STATE, COUNTRY) if x)
POSTAL = str((PERSONAL.get("postal_address") or {}).get("postal_code") or "")
ADDRESS = str(
    (PERSONAL.get("postal_address") or {}).get("display")
    or ", ".join(
        x for x in (
            (PERSONAL.get("postal_address") or {}).get("street"),
            CITY, STATE,
            (PERSONAL.get("postal_address") or {}).get("postal_code"),
            (PERSONAL.get("postal_address") or {}).get("country") or COUNTRY,
        ) if x
    )
)
LINKEDIN = str(LINKS.get("linkedin") or "")
GITHUB = str(LINKS.get("github") or "")
CITIZENSHIP = str(WORK_AUTH.get("citizenship") or COUNTRY)

CURRENT_COMPANY = str(EXPERIENCE.get("current_company") or "")
CURRENT_TITLE = str(EXPERIENCE.get("current_title") or "")
CURRENT_CTC = _num_str(COMP.get("current_ctc"))
CURRENT_CTC_LPA = str(COMP.get("current_ctc_lpa") or _to_lpa(COMP.get("current_ctc")))
CURRENT_CTC_DISPLAY = str(COMP.get("current_ctc_display") or CURRENT_CTC)
EXPECTED_CTC = _num_str(COMP.get("expected_ctc_numeric") or COMP.get("expected_ctc"))
EXPECTED_CTC_LPA = str(COMP.get("expected_ctc_lpa") or _to_lpa(COMP.get("expected_ctc_numeric") or COMP.get("expected_ctc")))
EXPECTED_CTC_DISPLAY = str(COMP.get("expected_ctc_display") or EXPECTED_CTC)
SALARY_FLOOR = COMP.get("salary_floor_annual") or 0
CURRENCY = str(COMP.get("currency") or "INR")
CURRENCY_NAME = str(COMP.get("currency_name") or {
    "INR": "Indian Rupee", "USD": "US Dollar", "EUR": "Euro", "GBP": "British Pound",
}.get(CURRENCY, CURRENCY))

TOTAL_EXPERIENCE_YEARS = _num_str(EXPERIENCE.get("years_experience"))
try:
    _exp_years = float(EXPERIENCE.get("years_experience") or 0)
except (TypeError, ValueError):
    _exp_years = 0.0
_exp_y = int(_exp_years)
_exp_m = int(round((_exp_years - _exp_y) * 12))
TOTAL_EXPERIENCE_YM = f"{_exp_y} years, {_exp_m} months"
NOTICE_DAYS = _num_str(AVAIL.get("notice_period_quoted_days") if AVAIL.get("notice_period_quoted_days") is not None else 30)
WHY_LEAVING = str(JOB_DEFAULTS.get("why_leaving_current_role") or PERSONAL.get("why_leaving") or "")
GENDER = str(EEO.get("gender") or "")
DOB = str(EEO.get("date_of_birth") or "")

# Academic scores (optional: profile/answer-bank.json -> academic_scores)
_ACADEMIC = ANSWER_BANK.get("academic_scores") or {}
SSC_SCORE = str((_ACADEMIC.get("ssc_10th") or {}).get("display") or (_ACADEMIC.get("ssc_10th") or {}).get("percentage") or "")
HSC_SCORE = str((_ACADEMIC.get("hsc_12th") or {}).get("display") or (_ACADEMIC.get("hsc_12th") or {}).get("percentage") or "")
GRADUATION_SCORE = str((_ACADEMIC.get("graduation") or {}).get("display") or (_ACADEMIC.get("graduation") or {}).get("cgpa") or "")

DEGREE = str(EDUCATION.get("degree") or "")
COLLEGE = str(EDUCATION.get("institution") or "")
DEGREE_DATES = str(EDUCATION.get("dates") or "")
FIELD_OF_STUDY = str(EDUCATION.get("field_of_study") or EDUCATION.get("specialization") or DEGREE)
EDUCATION_START, EDUCATION_END = _parse_month_range(DEGREE_DATES)
EDUCATION2_COLLEGE = str(EDUCATION2.get("institution") or "")
FIELD_OF_STUDY_2 = str(EDUCATION2.get("field_of_study") or EDUCATION2.get("degree") or "")
EDUCATION2_START, EDUCATION2_END = _parse_month_range(EDUCATION2.get("dates"))
EXPERIENCE_START_DATE = _month_to_first_day(EXPERIENCE.get("started"))

DEFAULT_RESUME_NAME = ("_".join(FULL_NAME.split()) + "_Resume.pdf") if FULL_NAME else "Resume.pdf"
DEFAULT_RESUME_PATH = ROOT / "build" / DEFAULT_RESUME_NAME
RESUME = os.environ.get("RESUME_PDF") or str(DEFAULT_RESUME_PATH)


def default_resume_path():
    return Path(RESUME)


_skills = ANSWER_BANK.get("skills") or []
SKILLS_SUMMARY = str(
    ANSWER_BANK.get("skills_summary")
    or JOB_DEFAULTS.get("skills_summary")
    or (", ".join(str(x) for x in _skills) if isinstance(_skills, list) else str(_skills))
)

LOCATION_PREFERENCE = str(
    JOB_DEFAULTS.get("location_preference")
    or PERSONAL.get("relocation")
    or (f"Open to relocation (based in {CITY_FULL})" if CITY_FULL else "")
)

# Optional yes/no compliance disclosures (None when unset so qa.py never guesses)
_emp_agr = JOB_DEFAULTS.get("employment_agreements_or_post_employment_restrictions")
EMPLOYMENT_AGREEMENTS = str(_emp_agr).strip() if _emp_agr not in (None, "") else None
_rel_co = JOB_DEFAULTS.get("relatives_at_company")
RELATIVES_AT_COMPANY = str(_rel_co).strip() if _rel_co not in (None, "") else None


def _first_yesno(value):
    """Return 'Yes'/'No' when the value is a bool or starts with yes/no, else the stripped text (or None)."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    text = str(value or "").strip()
    if not text:
        return None
    if text.lower().startswith("yes"):
        return "Yes"
    if text.lower().startswith("no"):
        return "No"
    return text


def _yesno_default(key, default):
    return _first_yesno(JOB_DEFAULTS.get(key)) or default


EMPLOYMENT_AGREEMENTS = _first_yesno(EMPLOYMENT_AGREEMENTS)
RELATIVES_AT_COMPANY = _first_yesno(RELATIVES_AT_COMPANY)


# Screening defaults (all optional; sane fallbacks when the answer bank does not set them)
SMS_CONSENT = _yesno_default("sms_opt_in", "No")
MARKETING_EMAIL_CONSENT = _yesno_default("marketing_emails_opt_in", "No")
HOW_DID_YOU_HEAR = str(JOB_DEFAULTS.get("how_did_you_hear_about_us") or "").strip() or "Company careers page"
HOW_DID_YOU_HEAR_FALLBACK = str(JOB_DEFAULTS.get("how_did_you_hear_fallback") or "").strip() or None
INTERVIEW_ACCOMMODATIONS = _yesno_default("require_interview_accommodations", "No")
PREVIOUSLY_WORKED_FOR_COMPANY = _yesno_default("previously_worked_for_company", "No")
GOVERNMENT_PEP_AFFILIATION = _yesno_default("government_official_pep_or_soe_affiliation", "No")
EXTERNAL_AUDITOR_AFFILIATION = _yesno_default("employed_by_external_auditor_past_1_2_years", "No")
REFERRED_BY_EMPLOYEE = _yesno_default("referred_by_current_employee", "No")
AGE_18_OR_OLDER = _yesno_default("age_18_or_older", "Yes")
EMBARGOED_COUNTRY = _yesno_default("embargoed_country_citizen_or_resident", "No")
FELONY_CONVICTION = _yesno_default("felony_or_criminal_conviction", "No")
MILITARY_SERVICE = _yesno_default("military_service", "No")
BGV_CONSENT = _yesno_default("consent_to_bgv_and_reference_checks", "Yes")
PRIVACY_CONSENT = _yesno_default("agree_to_privacy_policy_terms_data_processing", "Yes")
ATTEST_ACCURATE = _yesno_default("attest_information_accurate", "Yes")
HAS_GOVERNMENT_ISSUED_ID = _yesno_default("has_government_issued_id", "Yes")
WORKED_FOR_COMPETING_OR_GOVERNMENT = _yesno_default("worked_for_competing_affiliated_or_government", "No")
WILLING_TO_RELOCATE = _yesno_default("willing_to_relocate", "Yes")
WILLING_TO_TRAVEL = _yesno_default("willing_to_travel", "Yes")
OPEN_TO_HYBRID_ONSITE = _yesno_default("open_to_hybrid_or_onsite", "Yes")
LEGALLY_AUTHORIZED_DOMESTIC = _yesno_default("legally_authorized_to_work_domestic", "Yes")
LEGALLY_AUTHORIZED_INTERNATIONAL = _yesno_default("legally_authorized_to_work_international", "No")
REQUIRES_SPONSORSHIP_DOMESTIC = _yesno_default("requires_sponsorship_domestic", "No")
REQUIRES_SPONSORSHIP_INTERNATIONAL = _yesno_default("requires_sponsorship_international", "Yes")
CURRENT_VISA_STATUS_DOMESTIC = str(JOB_DEFAULTS.get("current_visa_status_domestic") or "Citizen or otherwise authorized to work without visa").strip()
CURRENT_VISA_STATUS_INTERNATIONAL = str(JOB_DEFAULTS.get("current_visa_status_international") or "").strip() or None
ENGLISH_PROFICIENCY = str(JOB_DEFAULTS.get("english_proficiency") or "").strip() or None

eeo_voluntary = EEO.get("voluntary_self_identification") or {}
EEO_VOLUNTARY_GENDER = str(eeo_voluntary.get("gender") or EEO.get("default_if_form_has_decline_option") or "Decline to self-identify").strip()
EEO_GENDER_FALLBACK = str(eeo_voluntary.get("gender_fallback") or EEO.get("gender") or "Male").strip()
EEO_RACE = str(eeo_voluntary.get("race_ethnicity") or EEO.get("race_ethnicity") or "Decline to self-identify").strip()
EEO_SEXUAL_ORIENTATION = str(eeo_voluntary.get("sexual_orientation") or EEO.get("sexual_orientation") or "Decline to self-identify").strip()
EEO_PRONOUNS = str(eeo_voluntary.get("pronouns") or EEO.get("pronouns") or "Decline to self-identify").strip()
EEO_GENDER_IDENTITY = str(eeo_voluntary.get("gender_identity") or EEO.get("gender_identity") or "Decline to self-identify").strip()
EEO_DISABILITY = str(eeo_voluntary.get("disability_status") or EEO.get("disability_status") or "Decline to self-identify").strip()
EEO_DISABILITY_FALLBACK = str(eeo_voluntary.get("disability_status_fallback") or EEO.get("disability_status_fallback") or "").strip() or None
EEO_VETERAN = str(eeo_voluntary.get("protected_veteran_status") or EEO.get("veteran_status") or "Decline to self-identify").strip()
EEO_VETERAN_FALLBACK = str(eeo_voluntary.get("protected_veteran_status_fallback") or EEO.get("veteran_status_fallback") or "").strip() or None


def _fallback_bio():
    who = f"I'm {FULL_NAME}" if FULL_NAME else "I"
    if CURRENT_TITLE and CURRENT_COMPANY:
        article = "an" if CURRENT_TITLE[:1].lower() in "aeiou" else "a"
        who += f", {article} {CURRENT_TITLE} at {CURRENT_COMPANY}"
    elif CURRENT_TITLE:
        article = "an" if CURRENT_TITLE[:1].lower() in "aeiou" else "a"
        who += f", {article} {CURRENT_TITLE}"
    if CITY_FULL:
        who += f" based in {CITY_FULL}"
    if TOTAL_EXPERIENCE_YEARS:
        who += f" with {TOTAL_EXPERIENCE_YEARS} years of experience"
    return who + ". Thank you for considering my application."


BIO = str(JOB_DEFAULTS.get("bio") or PERSONAL.get("bio") or _fallback_bio())


def now_local():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def today_local():
    return datetime.datetime.now().astimezone().date()


def start_date_quoted():
    """Application date + notice_period_quoted_days, ISO."""
    try:
        days = int(float(NOTICE_DAYS or 30))
    except (TypeError, ValueError):
        days = 30
    return (today_local() + datetime.timedelta(days=days)).isoformat()


def find_job(job_id):
    for jj in (ROOT / "resumes").glob(f"{job_id}-*/job.json"):
        return json.load(open(jj, encoding="utf-8")), jj.parent
    raise SystemExit(f"no job.json for {job_id}")


def save_job(job, job_dir):
    json.dump(job, open(Path(job_dir) / "job.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)


def log_event(ev):
    ev.setdefault("updated_at", now_local())
    r = subprocess.run([sys.executable, str(SCRIPTS_DIR / "log_event.py"), json.dumps(ev, ensure_ascii=False)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(r.stdout.strip() or r.stderr.strip())


class Session:
    """Playwright over CDP, bound to one new tab; closes only that tab."""

    def __init__(self, resume_pdf=None):
        self.resume_pdf = resume_pdf or RESUME
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.connect_over_cdp(CDP_URL)
        self.context = self.browser.contexts[0]
        self.page = self.context.new_page()
        self.page.set_viewport_size({"width": 1280, "height": 800})
        self.page.set_default_timeout(15000)
        self.page.on("filechooser", lambda fc: fc.set_files(self.resume_pdf))
        self._dialogs = []
        self.page.on("dialog", self._on_dialog)

    def _on_dialog(self, d):
        self._dialogs.append(d.message)
        try:
            d.accept()
        except Exception:
            pass

    def goto(self, url, wait="domcontentloaded", timeout=45000):
        self.page.goto(url, wait_until=wait, timeout=timeout)

    def settle(self, seconds=1.0):
        try:
            self.page.wait_for_load_state("networkidle", timeout=min(int(seconds * 1000), 5000))
        except Exception:
            pass
        time.sleep(seconds)

    def extract(self):
        return self.page.evaluate(EXTRACT_JS)

    def audit(self):
        return self.page.evaluate(AUDIT_JS)

    def screenshot(self, path):
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(3):
            try:
                self.page.screenshot(path=str(p), full_page=False, timeout=8000)
                return str(p)
            except Exception:
                time.sleep(1.0)
        return None

    def body_text(self):
        try:
            return self.page.evaluate("() => document.body ? document.body.innerText : ''")
        except Exception:
            return ""

    def close(self):
        try:
            if self.page and not self.page.is_closed():
                self.page.close()
        except Exception as e:
            print("page close err:", e)
        try:
            self._pw.stop()
        except Exception:
            pass


def compact(res):
    lines = []
    lines.append(f"URL: {res.get('url')} | TITLE: {res.get('title')}")
    lines.append(f"TOTALS: {res.get('totals')}")
    for c in res.get("controls", []):
        sp = ">" + "/".join(c.get("shadow_path") or [])
        opts = ""
        if c.get("options"):
            opts = " options=" + json.dumps([o["text"] for o in c["options"] if o["text"]][:12])
        lines.append(
            f"C {c['tag']}[{c.get('type') or ''}] id={c.get('id')} name={c.get('name')} req={c.get('required')} "
            f"dis={c.get('disabled')} val={c.get('value')!r} label={c.get('label')!r}{sp}{opts}"[:420]
        )
    for b in res.get("buttons", []):
        lines.append(f"B {b['tag']} id={b.get('id')} text={b.get('text')!r} disabled={b.get('disabled')} rect={b.get('rect')}"[:300])
    if res.get("errors"):
        lines.append("ERRORS: " + json.dumps(res["errors"][:10])[:800])
    return "\n".join(lines)


# ---------------------------------------------------------------- field helpers
def set_input(page, selector, value, timeout=10000):
    loc = page.locator(selector).first
    loc.scroll_into_view_if_needed(timeout=timeout)
    loc.click(timeout=timeout)
    loc.fill(str(value), timeout=timeout)
    loc.evaluate(
        "e => { e.dispatchEvent(new Event('input', {bubbles:true}));"
        " e.dispatchEvent(new Event('change', {bubbles:true}));"
        " e.dispatchEvent(new Event('blur', {bubbles:true})); }"
    )
    time.sleep(0.12)
    return str(value)


def select_native(page, selector, label=None, value=None, timeout=10000):
    loc = page.locator(selector).first
    loc.scroll_into_view_if_needed(timeout=timeout)
    if label is not None:
        try:
            loc.select_option(label=label)
        except Exception:
            opts = loc.evaluate("e => Array.from(e.options).map(o => [o.value, (o.textContent||'').trim()])")
            m = next((v for v, t in opts if t.lower() == label.lower()), None)
            if m is None:
                pat = re.compile(r"\b" + re.escape(label) + r"\b", re.I)
                m = next((v for v, t in opts if pat.search(t)), None)
            if m is None and len(label) >= 6:
                m = next((v for v, t in opts if label.lower() in t.lower()), None)
            if m is None:
                raise RuntimeError(f"native option {label!r} not found in {selector}: {opts[:12]}")
            loc.evaluate(
                "(e, v) => { e.value = v; e.dispatchEvent(new Event('input',{bubbles:true}));"
                " e.dispatchEvent(new Event('change',{bubbles:true})); }",
                m,
            )
    else:
        loc.select_option(value=value)
    loc.evaluate("e => { e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
    time.sleep(0.2)
    return label if label is not None else value


def set_by_label(page, label_regex, value, scope="input, textarea"):
    """Fill first visible input/textarea whose label matches regex (Playwright get_by_label)."""
    loc = page.get_by_label(re.compile(label_regex, re.I))
    if loc.count() == 0:
        return False
    el = loc.first
    el.scroll_into_view_if_needed(timeout=5000)
    el.fill(str(value))
    el.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
    time.sleep(0.1)
    return True


def wait_text(page, texts, timeout=20000):
    """Wait until any of the given texts/regexes appears in body text; return matched text."""
    if isinstance(texts, str):
        texts = [texts]
    end = time.time() + timeout / 1000.0
    last = ""
    while time.time() < end:
        try:
            last = page.evaluate("() => document.body ? document.body.innerText : ''")
        except Exception:
            last = ""
        for t in texts:
            if isinstance(t, str):
                if t.lower() in last.lower():
                    return t
            else:
                if t.search(last):
                    return t.pattern
        time.sleep(0.4)
    return None


def react_select(page, sel, text, exact=None, timeout=8000):
    """Choose an option in a react-select whose input matches `sel`."""
    loc = page.locator(sel).first
    loc.scroll_into_view_if_needed(timeout=timeout)
    loc.click(timeout=timeout)
    try:
        loc.fill(text, timeout=timeout)
    except Exception:
        pass
    end = time.time() + timeout / 1000.0
    wanted = exact if exact is not None else text
    while time.time() < end:
        opts = page.locator("[role=option]")
        n = opts.count()
        for i in range(n):
            try:
                o = opts.nth(i)
                if not o.is_visible():
                    continue
                t = (o.inner_text() or "").strip()
            except Exception:
                continue
            if t == wanted or t.lower().startswith(wanted.lower()):
                o.click(timeout=3000)
                time.sleep(0.4)
                return t
        time.sleep(0.25)
    raise RuntimeError(f"react-select option {wanted!r} not found for {sel}")


def _norm_token(value):
    """Normalize a token/option label for exact, case- and accent-insensitive comparison."""
    s = unicodedata.normalize("NFKD", str(value or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s).strip().lower()


def add_multiselect_option(
    page,
    input_selector,
    value,
    *,
    option_selector="[role=option]",
    timeout=10000,
    clear_after=True,
    poll_seconds=0.25,
):
    """Add ONE option to a token/tag multiselect input and return the picked label (or None).

    Fixes the common token-input bug where the widget keeps the previously typed term in the
    input after an option is selected. Typing the next term without clearing first produces
    concatenated searches like "MySQLAzure", which return unrelated/no options and silently
    drop skills. Also uses exact normalized matching only (never prefix/substring fallback),
    because prefix matching can select a different option (e.g. "Google Cloud Veo" for
    "Google Cloud").

    Workday example ("Type to Add Skills"):
        add_multiselect_options(
            page, "#skills--skills", ["Python", "SQL", "React"],
            option_selector="[data-automation-id=activeListContainer] [role=option]",
        )
    """
    inp = page.locator(input_selector).first
    inp.scroll_into_view_if_needed(timeout=timeout)
    try:
        inp.click(timeout=timeout)
    except Exception:
        pass
    # Always clear leftovers from a previous term/attempt before typing.
    try:
        inp.fill("", timeout=timeout)
    except Exception:
        try:
            inp.press("Control+A")
            inp.press("Backspace")
        except Exception:
            pass
    inp.type(str(value), delay=25)
    wanted = _norm_token(value)
    end = time.time() + timeout / 1000.0
    while time.time() < end:
        opts = page.locator(option_selector)
        try:
            n = opts.count()
        except Exception:
            n = 0
        for i in range(n):
            try:
                o = opts.nth(i)
                if not o.is_visible():
                    continue
                label = (o.inner_text() or "").strip()
            except Exception:
                continue
            if _norm_token(label) == wanted:
                o.click(timeout=3000)
                time.sleep(0.5)
                if clear_after:
                    try:
                        inp.fill("")
                    except Exception:
                        try:
                            inp.press("Control+A")
                            inp.press("Backspace")
                        except Exception:
                            pass
                return label
        time.sleep(poll_seconds)
    # No exact match: leave the widget clean and skip rather than selecting a wrong option.
    try:
        inp.fill("")
        inp.press("Escape")
    except Exception:
        pass
    return None


def add_multiselect_options(page, input_selector, values, *, option_selector="[role=option]", timeout=10000, clear_after=True):
    """Add several values one at a time via add_multiselect_option; returns (added, skipped)."""
    added = []
    skipped = []
    for value in values or []:
        picked = add_multiselect_option(
            page, input_selector, value,
            option_selector=option_selector, timeout=timeout, clear_after=clear_after,
        )
        if picked is None:
            skipped.append(value)
        else:
            added.append(picked)
        time.sleep(0.3)
    return added, skipped
