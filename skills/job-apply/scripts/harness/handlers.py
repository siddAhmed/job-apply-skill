#!/usr/bin/env python3
"""ATS-specific handlers for the application harness.

Each handler fills the form completely and STOPS before the final submit unless
opts["submit"] is True, in which case it submits and verifies the confirmation.
"""
import datetime
import json
import re
import time
from pathlib import Path

import captcha as captcha_solver

from lib import (  # noqa: F401
    Session, now_local, start_date_quoted, ROOT, SCRIPTS_DIR,
    PERSONAL, LINKS, COMP, AVAIL, WORK_AUTH, JOB_DEFAULTS,
    FIRST_NAME, LAST_NAME, FULL_NAME, PREFERRED_NAME, EMAIL, PHONE, PHONE_DISPLAY, PHONE_NATIONAL,
    PHONE_DIAL_CODE, CITY, STATE, COUNTRY, CITY_FULL, POSTAL, ADDRESS, LINKEDIN, GITHUB,
    CURRENT_COMPANY, CURRENT_TITLE, CURRENT_CTC, CURRENT_CTC_LPA, CURRENT_CTC_DISPLAY,
    EXPECTED_CTC, EXPECTED_CTC_LPA, EXPECTED_CTC_DISPLAY, CURRENCY, CURRENCY_NAME,
    TOTAL_EXPERIENCE_YEARS, NOTICE_DAYS, WHY_LEAVING, GENDER, DOB,
    DEGREE, COLLEGE, DEGREE_DATES, FIELD_OF_STUDY, SSC_SCORE, HSC_SCORE, GRADUATION_SCORE,
    EDUCATION_START, EDUCATION_END, EDUCATION2_COLLEGE, FIELD_OF_STUDY_2,
    EDUCATION2_START, EDUCATION2_END, EXPERIENCE_START_DATE,
    BIO, LOCATION_PREFERENCE, SKILLS_SUMMARY,
    PREVIOUSLY_WORKED_FOR_COMPANY, RELATIVES_AT_COMPANY, PRIVACY_CONSENT,
    EEO_VOLUNTARY_GENDER, EEO_GENDER_FALLBACK,
    set_input, select_native, wait_text,
)

SUBMIT_TEXTS = [
    "thanks for applying", "thank you for applying", "application submitted",
    "application has been submitted", "successfully applied", "application received",
    "thank you for your application", "your application has been received",
    "we have received your application", "application complete",
    "thank you so much for your interest in joining", "your application was submitted",
    "application has been received", "thank you for your interest in joining",
    "successfully submitted", "application sent",
    "has been successfully submitted", "application submitted successfully",
    "was received successfully", "was submitted",
]


def result(**kw):
    base = {"ready": False, "submitted": False, "confirmation": None, "blocked_reason": None,
            "notes": [], "answers_used": {}, "screenshot": None, "audit": None, "unresolved": []}
    base.update(kw)
    return base


def click_submit(page, selectors=None, texts=None):
    """Click the final submit/apply button. Returns the locator description clicked."""
    if selectors:
        for sel in selectors:
            loc = page.locator(sel).first
            try:
                if loc.count() and loc.is_visible(timeout=1000) and not loc.is_disabled(timeout=1000):
                    loc.scroll_into_view_if_needed(timeout=3000)
                    loc.click(timeout=8000)
                    return sel
            except Exception:
                continue
    if texts:
        for t in texts:
            for role in ("button", "link"):
                loc = page.get_by_role(role, name=re.compile(t, re.I)).first
                try:
                    if loc.count() and loc.is_visible(timeout=800) and not loc.is_disabled(timeout=800):
                        loc.scroll_into_view_if_needed(timeout=3000)
                        loc.click(timeout=8000)
                        return f"{role}:{t}"
                except Exception:
                    continue
            loc = page.locator(f"button:has-text('{t}'), input[type=submit][value*='{t}' i]").first
            try:
                if loc.count() and loc.is_visible(timeout=800):
                    loc.scroll_into_view_if_needed(timeout=3000)
                    loc.click(timeout=8000)
                    return f"text:{t}"
            except Exception:
                continue
    raise RuntimeError("no enabled submit button found")


CONFIRM_URL_TOKENS = (
    "step=confirmation",
    "/confirmation",
    "/applications/thanks",
    "applythankyou?status=success",
)


def wait_confirmation(page, extra_texts=None, timeout=30000):
    """Poll for confirmation text OR known confirmation URL tokens."""
    texts = list(SUBMIT_TEXTS) + list(extra_texts or [])
    end = time.time() + timeout / 1000.0
    while time.time() < end:
        try:
            url = (page.url or "").lower()
            for tok in CONFIRM_URL_TOKENS:
                if tok in url:
                    return f"url:{tok}"
        except Exception:
            pass
        try:
            body = (page.evaluate("() => document.body ? document.body.innerText : ''") or "").lower()
        except Exception:
            body = ""
        for t in texts:
            if isinstance(t, str):
                if t.lower() in body:
                    return t
            elif t.search(body):
                return t.pattern
        time.sleep(0.4)
    return None


_CAPTCHA_JOB_DIR = None


def set_captcha_context(job_dir):
    """Remember the job folder for CAPTCHA artifacts and reset per-run CAPTCHA events."""
    global _CAPTCHA_JOB_DIR
    _CAPTCHA_JOB_DIR = Path(job_dir) if job_dir else None
    captcha_solver.reset_events()


def captcha_summary():
    return captcha_solver.summary()


def _solve_around(page, action):
    """Run `action` (a submit click) with optional CAPTCHA solving before and after it."""
    captcha_solver.solve_if_present(page, job_dir=_CAPTCHA_JOB_DIR, stage="pre_submit")
    result = action()
    time.sleep(1.5)
    post = captcha_solver.solve_if_present(page, job_dir=_CAPTCHA_JOB_DIR, stage="post_submit")
    if post.get("attempted"):
        try:
            result = action()
        except Exception as e:
            print(f"[captcha] retry submit failed: {e}", flush=True)
    return result


def click_submit_with_captcha(page, selectors=None, texts=None):
    return _solve_around(page, lambda: click_submit(page, selectors=selectors, texts=texts))


def submit_with_captcha(page, selectors=None, texts=None, extra_texts=None, timeout=30000):
    """Click submit (solving a CAPTCHA if enabled and present), then wait for confirmation."""
    click_submit_with_captcha(page, selectors=selectors, texts=texts)
    return wait_confirmation(page, extra_texts=extra_texts, timeout=timeout)


def save_artifacts(s, job, jdir, prefix="", audit=True):
    """Save extract, audit, screenshot, return paths."""
    jdir = Path(jdir)
    out = {}
    try:
        if audit:
            a = s.audit()
            out["audit"] = a
            (jdir / f"{prefix}audit.json").write_text(json.dumps(a, indent=1, ensure_ascii=False), encoding="utf-8")
        e = s.extract()
        (jdir / f"{prefix}extract.json").write_text(json.dumps(e, indent=1, ensure_ascii=False), encoding="utf-8")
        shot = s.screenshot(str(jdir / f"{prefix}form.png"))
        out["screenshot"] = shot
    except Exception as ex:
        out["artifact_error"] = str(ex)
    return out


# ============================================================================
# Generic checkbox-group filler (MUI / plain checkboxes)
# ============================================================================
def fill_checkbox_groups(s, job, overrides=None, log_prefix="cb"):
    p = s.page
    overrides = overrides if overrides is not None else (job.get("custom_answers") or {})
    groups = p.evaluate("""() => {
        const out = [];
        const seen = new Map();
        Array.from(document.querySelectorAll('form input[type=checkbox]')).forEach(cb => {
            let cont = cb.parentElement;
            while (cont && cont.querySelectorAll('input[type=checkbox]').length < 2) cont = cont.parentElement;
            const key = (cb.name || '') ? 'n:' + cb.name : (cont ? 'g:' + Math.round(cont.getBoundingClientRect().top) : 's:' + Math.round(cb.getBoundingClientRect().top));
            if (!seen.has(key)) {
                const g = {key, q: '', options: []};
                if (cont) {
                    let n = cont;
                    for (let i = 0; i < 4 && n; i++) {
                        const lines = (n.innerText || '').split('\\n').map(x => x.trim()).filter(Boolean);
                        if (lines.length && lines[0].length > 20 && !/^(yes|no)$/i.test(lines[0])) { g.q = lines[0].slice(0, 250); break; }
                        n = n.parentElement;
                    }
                }
                seen.set(key, g); out.push(g);
            }
            const g = seen.get(key);
            const lab = cb.labels && cb.labels[0] ? cb.labels[0].innerText.trim() : '';
            g.options.push({id: cb.id || '', name: cb.name || '', value: cb.value, label: lab, checked: cb.checked});
        });
        return out.filter(g => g.options.length > 1 && g.q);
    }""")
    filled, unmatched = {}, []
    for g in groups:
        q = g["q"]; labels = [o["label"] for o in g["options"]]
        if re.search(r"layer|stack|skill|technolog", q, re.I) and job.get("stack_layers"):
            wants = job["stack_layers"]
        else:
            ans = qa_resolve(q, "checkbox", labels, job, job_overrides=overrides)
            if ans["kind"] == "decline":
                o = pick_preferred_or_decline(labels, ans.get("value"), ans.get("fallback")); wants = [o] if o else []
            elif isinstance(ans["value"], list):
                wants = ans["value"]
            elif ans["value"] not in (None, ""):
                if ans["kind"] == "yesno" and len(labels) == 1:
                    wants = labels
                else:
                    o = pick_option(labels, ans["value"], "option")
                    wants = [o] if o else []
            else:
                wants = []
        if not wants:
            unmatched.append({"question": q, "options": labels})
            continue
        for w in wants:
            for o in g["options"]:
                if o["label"].strip().lower() == str(w).strip().lower():
                    if not o["checked"]:
                        p.evaluate("""(label) => {
                            const labels = Array.from(document.querySelectorAll('label'));
                            const lab = labels.find(l => (l.innerText || '').trim().toLowerCase() === label.toLowerCase());
                            if (!lab) return false;
                            const inp = lab.querySelector('input[type=checkbox]') || (lab.htmlFor ? document.getElementById(lab.htmlFor) : null);
                            if (inp && !inp.checked) { inp.click(); return true; }
                            return false;
                        }""", o["label"])
                    filled[f"{log_prefix}:{q[:50]}={o['label']}"] = o["label"]
                    break
            time.sleep(0.15)
    return filled, unmatched


# ============================================================================
# DOVER (jobs.dover.com)
# ============================================================================
def h_dover(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    p.wait_for_selector("#application-firstName", timeout=20000)
    p.wait_for_timeout(1500)
    res = result()
    # resume upload: 2nd file input is the resume dropzone (1st is "autofill from resume")
    try:
        fi = p.locator("input[type=file]")
        n = fi.count()
        target = fi.nth(n - 1) if n > 1 else fi.first
        target.set_input_files(s.resume_pdf)
        time.sleep(2.0)
        res["answers_used"]["resume"] = Path(s.resume_pdf).name
    except Exception as e:
        res["unresolved"].append(f"resume upload failed: {e}")
    set_input(p, "#application-firstName", FIRST_NAME); res["answers_used"]["firstName"] = FIRST_NAME
    set_input(p, "#application-lastName", LAST_NAME); res["answers_used"]["lastName"] = LAST_NAME
    set_input(p, "#application-email", EMAIL); res["answers_used"]["email"] = EMAIL
    set_input(p, "#application-linkedinUrl", LINKEDIN); res["answers_used"]["linkedinUrl"] = LINKEDIN
    set_input(p, "#application-phoneNumber", PHONE_DISPLAY); res["answers_used"]["phoneNumber"] = PHONE_DISPLAY
    time.sleep(1.0)
    # extra custom questions (e.g. Github URL)
    qr = fill_questions(s, job, jdir, skip_ids={"application-firstName", "application-lastName", "application-email", "application-linkedinUrl", "application-phoneNumber"})
    res["answers_used"].update(qr["filled"])
    for u in qr["unmatched"]:
        res["unresolved"].append(f"{u['selector']}: {u['question']}" + (f" [{u.get('why')}]" if u.get("why") else ""))
    rf, ru = fill_radio_groups(s, job)
    res["answers_used"].update(rf)
    for u in ru:
        res["unresolved"].append(f"radio {u['name']}: {u['question']} (options {u['options']})")
    cf, cu = fill_checkbox_groups(s, job)
    res["answers_used"].update(cf)
    for u in cu:
        res["unresolved"].append(f"checkbox group: {u['question']} (options {u['options']})")
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unmapped required fields: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    hit = submit_with_captcha(p, selectors=["button:has-text('Submit application')", "form button[type=submit]"],
                               texts=["Submit application", "Submit"], timeout=30000)
    time.sleep(1.0)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    res["audit"] = s.audit()
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"audit": res["audit"], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS = {
    "dover": h_dover,
}


# ============================================================================
# Generic helpers for custom-question filling
# ============================================================================
from qa import resolve as qa_resolve  # noqa: E402


def question_of(c):
    """Best label for a control from the extractor output."""
    label = (c.get("label") or "").strip()
    label = re.sub(r"^(placeholder:)", "", label)
    if label:
        return label
    ph = c.get("placeholder") or ""
    return ph or c.get("name") or c.get("id") or ""


def fill_native_select(page, sel, answer, options):
    val, kind = answer["value"], answer["kind"]
    from qa import pick_option, pick_preferred_or_decline
    if kind == "yesno":
        opt = pick_option(options, val, "yesno")
    elif kind == "number":
        opt = pick_option(options, val, "number")
    elif kind == "decline":
        opt = pick_preferred_or_decline(options, val, answer.get("fallback"))
    else:
        opt = pick_option(options, val, "option")
    if opt is None:
        return None
    select_native(page, sel, label=opt)
    return opt


def fill_questions(s, job, jdir, skip_ids=(), skip_selectors=(), only_selectors=None, overrides=None, dry=False, skip_regex=None):
    """Fill every visible text/textarea/select control using qa.resolve.

    Returns dict: filled {selector: value}, unmatched [{selector, question, required, tag, options}].
    """
    p = s.page
    ext = s.extract()
    overrides = overrides if overrides is not None else (job.get("custom_answers") or {})
    filled = {}
    unmatched = []
    for c in ext.get("controls", []):
        tag = c.get("tag"); ctype = (c.get("type") or "").lower()
        cid = c.get("id") or c.get("name")
        if tag not in ("input", "textarea", "select"):
            continue
        if tag == "input" and ctype in ("hidden", "submit", "button", "file", "checkbox", "radio", "search", "image"):
            continue
        if cid in skip_ids:
            continue
        if c.get("id") and skip_regex and re.search(skip_regex, c["id"]):
            continue
        if c.get("id"):
            _id = c["id"]
            selector = f"#{_id}" if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", _id) else f'[id="{_id}"]'
        elif c.get("name"):
            selector = f'[name="{c["name"]}"]'
        else:
            continue
        if str(c.get("value") or "").strip():
            continue  # already filled (by handler or resume parser)
        if any(selector == x for x in skip_selectors):
            continue
        if only_selectors is not None and selector not in only_selectors:
            continue
        q = question_of(c)
        if not q:
            continue
        try:
            if p.locator(selector).first.evaluate("e => e.getAttribute('aria-hidden') === 'true' || e.tabIndex === -1"):
                continue
        except Exception:
            pass
        options = [o["text"] for o in c.get("options", [])] if tag == "select" else None
        ans = qa_resolve(q, ctype or tag, options, job, job_overrides=overrides,
                          has_country_code=False)
        if ans["kind"] == "unknown" or ans["value"] in (None, ""):
            if c.get("required"):
                unmatched.append({"selector": selector, "question": q, "tag": tag, "type": ctype, "options": options})
            continue
        if dry:
            filled[selector] = ans["value"]
            continue
        try:
            if tag == "select":
                chosen = fill_native_select(p, selector, ans, options or [])
                if chosen is None:
                    if c.get("required"):
                        unmatched.append({"selector": selector, "question": q, "tag": tag, "type": ctype, "options": options,
                                          "why": f"no option for {ans['value']!r} (rule {ans['rule']})"})
                    continue
                filled[selector] = chosen
            else:
                last_err = None
                for attempt in range(4):
                    try:
                        set_input(p, selector, ans["value"])
                        last_err = None
                        break
                    except Exception as e:
                        last_err = e
                        time.sleep(1.0)
                if last_err is not None:
                    raise last_err
                filled[selector] = ans["value"]
        except Exception as e:
            if c.get("required"):
                unmatched.append({"selector": selector, "question": q, "tag": tag, "type": ctype,
                                  "options": options, "why": f"fill error: {str(e)[:200]}"})
    return {"filled": filled, "unmatched": unmatched}


def upload_resume_file(s, selector=None, index=-1, timeout=15000):
    loc = s.page.locator(selector) if selector else s.page.locator("input[type=file]")
    n = loc.count()
    if n == 0:
        raise RuntimeError("no file input found")
    target = loc.nth(index) if index is not None else loc.last
    target.set_input_files(s.resume_pdf, timeout=timeout)
    time.sleep(1.5)
    return True


# ============================================================================
# WORKABLE (jobs.workable.com / apply.workable.com)
# ============================================================================
def h_workable(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(2.0)
    res = result()
    # cookies
    for t in ("Decline all", "Accept all"):
        loc = p.get_by_role("button", name=t).first
        try:
            if loc.count() and loc.is_visible(timeout=500):
                loc.click(timeout=2000)
                break
        except Exception:
            pass
    # open form if on the job view page
    if p.locator("#firstname").count() == 0:
        opened = False
        for t in ("Apply now", "Apply for this job", "Apply"):
            loc = p.get_by_role("button", name=t).first
            try:
                if loc.count() and loc.is_visible(timeout=800):
                    loc.click(timeout=5000)
                    opened = True
                    break
            except Exception:
                continue
        if not opened:
            # Workable overview pages can render the apply control as an anchor, not a button.
            for sel in ('a[data-ui="apply-button"]', 'a:has-text("Apply for this job")', 'a:has-text("Apply now")'):
                loc = p.locator(sel).first
                try:
                    if loc.count() and loc.is_visible(timeout=800):
                        loc.click(timeout=5000)
                        opened = True
                        break
                except Exception:
                    continue
        if not opened and not re.search(r"/apply/?($|\\?|#)", p.url):
            p.goto(job["url"].rstrip("/") + "/apply/", wait_until="domcontentloaded", timeout=45000)
        p.wait_for_selector("#firstname", timeout=20000)
    s.settle(1.5)
    # fixed fields (only if the form has them)
    for sel, val, key, req in (("#firstname", FIRST_NAME, "firstname", True), ("#lastname", LAST_NAME, "lastname", True),
                                ("#email", EMAIL, "email", True), ("#input_phone", PHONE_NATIONAL, "phone", False)):
        try:
            if p.locator(sel).count() == 0:
                if req:
                    res["unresolved"].append(f"{sel}: missing required field")
                continue
            set_input(p, sel, val)
            res["answers_used"][key] = val
        except Exception as e:
            res["unresolved"].append(f"{sel}: {e}")
    # resume (Workable may render optional Photo + Resume inputs; prefer the one near "Resume"/"CV")
    try:
        inputs = p.locator("input[type=file]")
        picked = None
        for idx in range(inputs.count()):
            near_resume = inputs.nth(idx).evaluate(
                "e => { let n = e; for (let i = 0; i < 6 && n; i++) { n = n.parentElement; if (n && /resume|cv/i.test(n.innerText || '')) return true; } return false; }"
            )
            if near_resume:
                picked = idx
                break
        if picked is not None:
            inputs.nth(picked).set_input_files(s.resume_pdf, timeout=15000)
            time.sleep(1.5)
        else:
            upload_resume_file(s)
        res["answers_used"]["resume"] = Path(s.resume_pdf).name
    except Exception as e:
        res["unresolved"].append(f"resume: {e}")
    time.sleep(1.0)
    # custom questions + any other visible fields
    qr = fill_questions(s, job, jdir, skip_ids={"firstname", "lastname", "email", "input_phone"})
    res["answers_used"].update(qr["filled"])
    for u in qr["unmatched"]:
        res["unresolved"].append(f"{u['selector']}: {u['question']}" + (f" [{u.get('why')}]" if u.get("why") else ""))
    rf, ru = fill_radio_groups(s, job)
    res["answers_used"].update(rf)
    for u in ru:
        res["unresolved"].append(f"radio {u['name']}: {u['question']} (options {u['options']})")
    time.sleep(0.5)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unmapped/invalid required fields: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    hit = submit_with_captcha(p, selectors=["button:has-text('Submit application')", "button[type=submit]"],
                               texts=["Submit application"], timeout=30000)
    time.sleep(1.2)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    res["audit"] = s.audit()
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"audit": res["audit"], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["workable"] = h_workable


# ============================================================================
# EIGHTFOLD (e.g. jobs.ascendion.com / wisdomlabs.eightfold.ai)
# ============================================================================
def fetch_otp(query=None, tries=4, delay=6):
    """Fetch an OTP from Gmail via the skill's gmail_otp.py."""
    import subprocess, sys
    for i in range(tries):
        cmd = [sys.executable, str(SCRIPTS_DIR / "gmail_otp.py"), "--json"]
        if query:
            cmd += ["--query", query]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(ROOT))
        try:
            d = json.loads(r.stdout)
        except Exception:
            d = {}
        if d.get("found") and d.get("code"):
            return d
        time.sleep(delay)
    return None


# ============================================================================
# EIGHTFOLD (eightfold.ai career portals)
# ============================================================================
def _ef_controls(page):
    """Visible non-checkbox/radio controls on an Eightfold application form (label resolved)."""
    return page.evaluate(r"""() => {
      const vis = (el) => {
        const r = el.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) return false;
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden') return false;
        return true;
      };
      const labelFor = (el) => {
        const rid = el.getAttribute('aria-labelledby');
        if (rid) {
          const parts = rid.split(/\s+/).map(id => document.getElementById(id)).filter(Boolean)
            .map(n => (n.innerText || n.textContent || '').trim()).filter(Boolean);
          if (parts.length) return parts.join(' ');
        }
        if (el.labels && el.labels.length) {
          const t = Array.from(el.labels).map(l => (l.innerText || l.textContent || '').trim()).filter(Boolean).join(' ');
          if (t) return t;
        }
        const aria = el.getAttribute('aria-label');
        if (aria) return aria.trim();
        return '';
      };
      return Array.from(document.querySelectorAll('input, textarea, select')).filter(el => {
        if (el.id && (el.id.startsWith('Contact_Information_') || el.id.startsWith('g-recaptcha'))) return false;
        const type = (el.getAttribute('type') || '').toLowerCase();
        if (['hidden', 'submit', 'button', 'file', 'checkbox', 'radio', 'search', 'image'].includes(type)) return false;
        return vis(el);
      }).map(el => ({
        id: el.id || '',
        tag: el.tagName.toLowerCase(),
        type: (el.getAttribute('type') || '').toLowerCase(),
        role: el.getAttribute('role') || '',
        required: !!(el.required || el.getAttribute('aria-required') === 'true'),
        value: el.value || '',
        label: labelFor(el),
        placeholder: el.getAttribute('placeholder') || '',
        cls: String(el.className || ''),
        options: el.tagName.toLowerCase() === 'select' ? Array.from(el.options || []).map(o => (o.textContent || '').trim()) : null,
      }));
    }""")


def _ef_visible_options(page, listbox_id=""):
    return page.evaluate(r"""(lb) => {
        const box = (lb && document.getElementById(lb)) ? document.getElementById(lb) : null;
        const scope = box || document;
        let opts = Array.from(scope.querySelectorAll('[role=option]'))
            .filter(e => e.getBoundingClientRect().width > 0)
            .map(e => e.innerText.trim());
        if (!opts.length) {
            opts = Array.from(document.querySelectorAll('[role=option]'))
                .filter(e => e.getBoundingClientRect().width > 0)
                .map(e => e.innerText.trim());
        }
        return opts;
    }""", listbox_id or "")


def _ef_match_option(options, value, kind="option", fallback=None):
    if not options or value is None:
        return None
    opts = [str(o) for o in options]
    if kind == "decline":
        o = pick_preferred_or_decline(opts, value, fallback)
        if o:
            return o
        for pat in (r"prefer not", r"decline", r"don'?t\s+wish", r"do\s+not\s+wish", r"not\s*to\s*disclose",
                     r"not\s*declared", r"not\s*specified", r"no\s*answer", r"rather\s*not", r"opt\s*out", r"^n/?a$"):
            for cand in opts:
                if re.search(pat, cand, re.I):
                    return cand
        return None
    if kind == "yesno":
        o = pick_option(opts, value, "yesno")
        if o:
            return o
    if kind == "number":
        o = pick_option(opts, value, "number")
        if o:
            return o
    o = pick_option(opts, value, "option")
    if o:
        return o
    w = str(value).strip().lower()
    if w:
        for cand in opts:
            if w in cand.strip().lower():
                return cand
    return None


def _ef_click_option(page, listbox_id, chosen):
    return page.evaluate(r"""([lb, chosen]) => {
        const box = (lb && document.getElementById(lb)) ? document.getElementById(lb) : document;
        const opts = Array.from(box.querySelectorAll('[role=option]'))
            .filter(e => e.getBoundingClientRect().width > 0);
        let o = opts.find(e => e.innerText.trim() === chosen);
        if (!o) o = opts.find(e => e.innerText.trim().toLowerCase() === String(chosen).toLowerCase());
        if (!o) o = opts.find(e => e.innerText.trim().toLowerCase().includes(String(chosen).toLowerCase()));
        if (o) { o.click(); return o.innerText.trim(); }
        return null;
    }""", [listbox_id or "", chosen])


def _ef_answer_question(label, options, required, job, overrides):
    """Answer a non-checkbox/non-radio Eightfold control from the answer bank (never invents facts)."""
    q = re.sub(r"\s*\*+\s*$", "", (label or "").strip())
    ql = q.lower()

    if overrides:
        for pat, ans in overrides.items():
            if re.search(pat, q, re.I):
                if isinstance(ans, dict):
                    return ans.get("value"), ans.get("kind") or "option", ans.get("fallback")
                if isinstance(ans, list):
                    return ans, "list", None
                return ans, ("yesno" if str(ans).strip().lower() in ("yes", "no") else "option"), None

    if re.search(r"\bgiven\s*names?\b", ql):
        return FIRST_NAME, "text", None
    if re.search(r"\bfamily\s*name\b|\bsurname\b", ql):
        return LAST_NAME, "text", None
    if re.search(r"country\s*phone\s*code|phone\s*code|dial(?:ing)?\s*code|country\s*code", ql):
        code = str(PHONE_DIAL_CODE or "")
        val = f"{COUNTRY} ({code})" if (COUNTRY and code) else code
        return val, "option", None
    if re.search(r"phone\s*device\s*type|device\s*type", ql):
        return str(JOB_DEFAULTS.get("phone_device_type") or "Mobile"), "option", None
    if re.search(r"\bphone\s*number\b|mobile\s*(?:number|no\b)", ql):
        return PHONE_NATIONAL, "text", None
    if re.fullmatch(r"country(?:\s*of\s*residence)?", ql):
        return COUNTRY, "option", None
    if re.search(r"how\s*did\s*you\s*(?:hear|find|learn)|where\s*did\s*you\s*(?:hear|find|see)", ql):
        return None, "how_did_you_hear", None
    if re.search(r"\bgender\b|\bsex\b", ql):
        if options:
            opt = pick_preferred_or_decline(options, EEO_VOLUNTARY_GENDER, EEO_GENDER_FALLBACK)
            if opt:
                return opt, "option", None
        return EEO_VOLUNTARY_GENDER, "decline", None
    if re.search(r"previous(?:ly)?\s*(?:employee|employed|worked)|former\s*employee", ql):
        comp = str(job.get("company") or "").strip().lower()
        cur = (CURRENT_COMPANY or "").strip().lower()
        val = "Yes" if (comp and cur and (comp in cur or cur in comp)) else (PREVIOUSLY_WORKED_FOR_COMPANY or "No")
        return val, "yesno", None
    if re.search(r"compete|competitor|business\s*interest", ql):
        return str(JOB_DEFAULTS.get("business_interest_or_board_role_with_competitor") or "No"), "yesno", None

    if options:
        low = {str(o).strip().lower().rstrip(".") for o in options}
        if low and low <= {"yes", "no"}:
            val = resolve_yesno(q, job, overrides)
            if val:
                return val, "yesno", None
    if re.search(r"family\s*relationship|\brelatives?\b|family\s*member", ql) and re.search(r"employee|company|organization|board", ql):
        return (RELATIVES_AT_COMPANY or "No"), "yesno", None

    r = qa_resolve(q, "combobox" if options else "text", options, job, job_overrides=overrides)
    return r.get("value"), r.get("kind") or "option", r.get("fallback")


def _ef_fill_combobox(page, c, job, overrides, res):
    cid = c["id"]
    label = c.get("label") or ""
    required = bool(c.get("required"))
    el = page.locator(f'[id="{cid}"]').first
    try:
        el.scroll_into_view_if_needed(timeout=4000)
        el.click(timeout=5000)
    except Exception as e:
        if required:
            res["unresolved"].append(f"{cid}: {label[:150]} [click failed: {str(e)[:100]}]")
        return False
    time.sleep(0.5)
    lb = el.get_attribute("aria-controls") or ""
    opts = _ef_visible_options(page, lb)
    value, kind, fallback = _ef_answer_question(label, opts, required, job, overrides)

    if kind == "how_did_you_hear":
        pref = qa_resolve(label, "combobox", opts, job, job_overrides=overrides).get("value")
        value = _ef_match_option(opts, pref, "option")
        if not value:
            for pat in (r"direct\s*source", r"company\s*(career|website)", r"career\s*site", r"\bdirect\b", r"\bother\b"):
                for o in opts:
                    if re.search(pat, o, re.I):
                        value = o
                        break
                if value:
                    break
        value = value or pref
        kind = "option"
        fallback = None

    if value in (None, ""):
        page.keyboard.press("Escape")
        time.sleep(0.2)
        if required:
            res["unresolved"].append(f"{cid}: {label[:150]} [no answer]")
        return False

    chosen = _ef_match_option(opts, value, kind, fallback)
    if chosen is None:
        # long option lists are virtualized: type a search hint to filter, then re-read
        hint = str(value)
        if re.search(r"phone\s*code|country\s*code|dial", label, re.I) and COUNTRY:
            hint = COUNTRY
        elif re.fullmatch(r".*\(.*\)", hint):
            hint = re.sub(r"\s*\(.*\)$", "", hint)
        hints = [hint]
        if str(value) != hint:
            hints.append(str(value))
        for h in hints:
            try:
                el.fill(h)
            except Exception:
                break
            deadline = time.time() + 3.0
            while time.time() < deadline:
                time.sleep(0.3)
                lb = el.get_attribute("aria-controls") or lb
                opts2 = _ef_visible_options(page, lb)
                chosen = _ef_match_option(opts2, value, kind, fallback)
                if chosen is not None:
                    break
            if chosen is not None:
                break
    if chosen is not None:
        lb = el.get_attribute("aria-controls") or lb
    if chosen is None:
        page.keyboard.press("Escape")
        time.sleep(0.2)
        if required:
            res["unresolved"].append(f"{cid}: {label[:150]} [option {value!r} not found]")
        return False

    got = _ef_click_option(page, lb, chosen)
    time.sleep(0.4)
    if not got:
        page.keyboard.press("Escape")
        time.sleep(0.2)
        if required:
            res["unresolved"].append(f"{cid}: {label[:150]} [could not select {chosen!r}]")
        return False
    res["answers_used"][f"Q:{label[:70]}"] = got
    return True


def _ef_fill_radios(page, job, overrides, res):
    groups = page.evaluate(r"""() => {
        const map = {};
        document.querySelectorAll('input[type=radio]').forEach(r => {
            const name = r.name || ('anon-' + Math.round(r.getBoundingClientRect().top));
            const label = ((r.labels && r.labels[0] ? r.labels[0].innerText : '') || r.getAttribute('aria-label') || '').trim();
            if (!label) return;
            let g = map[name];
            if (!g) {
                let cont = r.closest('[class*=question], [class*=field], fieldset') || r.parentElement;
                g = map[name] = {name, options: [], checked: false, context: cont ? (cont.innerText || '').slice(0, 800) : ''};
            }
            g.options.push({id: r.id, label, checked: r.checked});
            if (r.checked) g.checked = true;
        });
        return Object.values(map);
    }""")
    for g in groups:
        if g.get("checked"):
            continue
        labels = [o["label"] for o in g["options"]]
        if not labels:
            continue
        want = None
        # EEO self-ID groups: always use the configured decline option
        for o in labels:
            if re.search(r"prefer not|decline|don'?t\s+wish|do\s+not\s+wish|not\s*to\s*disclose|not\s*declared", o, re.I):
                want = o
                break
        # cascading "how did you hear" groups: use the career-site option
        if want is None:
            for o in labels:
                if re.search(r"career\s*site|company\s*(career|website)", o, re.I):
                    want = o
                    break
        if want is None:
            low = {l.strip().lower().rstrip(".") for l in labels}
            if low <= {"yes", "no"}:
                val = resolve_yesno(g.get("context") or "", job, overrides)
                if val:
                    want = pick_option(labels, val, "yesno")
        if want is None:
            r = qa_resolve(g.get("context") or "", "radio", labels, job, job_overrides=overrides)
            if r.get("kind") == "decline":
                want = pick_preferred_or_decline(labels, r.get("value"), r.get("fallback"))
            elif r.get("value") not in (None, ""):
                kind = r.get("kind") if r.get("kind") in ("yesno", "number") else "option"
                want = pick_option(labels, r.get("value"), kind)
        if want is None:
            continue
        target = next((o for o in g["options"] if o["label"].strip().lower() == want.strip().lower()), None)
        if not target:
            continue
        clicked = page.evaluate(r"""(id) => {
            const el = document.getElementById(id);
            if (!el) return false;
            if (!el.checked) el.click();
            return el.checked;
        }""", target["id"])
        if clicked:
            res["answers_used"][f"radio:{want[:60]}"] = want
            time.sleep(0.3)


def _ef_fill_consents(page, res):
    if not str(PRIVACY_CONSENT or "").strip().lower().startswith("yes"):
        return
    cbs = page.evaluate(r"""() => Array.from(document.querySelectorAll('input[type=checkbox]')).map(cb => ({
        id: cb.id || '',
        name: cb.name || '',
        checked: cb.checked,
        disabled: cb.disabled,
        label: ((cb.labels && cb.labels[0] ? cb.labels[0].innerText : '') || cb.getAttribute('aria-label') || '').trim()
    }))""")
    for cb in cbs:
        if cb.get("checked") or cb.get("disabled"):
            continue
        blob = (cb.get("id", "") + " " + cb.get("name", "") + " " + cb.get("label", "")).lower()
        if re.search(r"cookie|marketing|newsletter|promotional|ot-group|category-switch", blob):
            continue
        if not re.search(r"privacy|terms|consent|acknowledge|agree|nondisclosure|non-disclosure|\bnda\b|declaration|accurate|confirm", blob):
            continue
        ok = page.evaluate(r"""(id) => {
            const el = document.getElementById(id);
            if (!el) return false;
            if (!el.checked) el.click();
            return el.checked;
        }""", cb["id"])
        if ok:
            res["answers_used"][f"consent:{cb.get('label', '')[:80]}"] = True
            time.sleep(0.2)


def _eightfold_fill_questions(s, job, jdir, res):
    """Fill Eightfold custom questions: comboboxes, dynamic country fields, date picker, radios, consents."""
    p = s.page
    overrides = job.get("custom_answers") or {}
    answered = set()
    for _pass in range(8):
        changed = False
        controls = _ef_controls(p)
        for c in controls:
            cid = c.get("id") or ""
            label = c.get("label") or ""
            if not cid:
                continue
            key = (cid, label)
            if key in answered:
                continue
            if str(c.get("value") or "").strip():
                answered.add(key)
                continue
            required = bool(c.get("required"))
            is_demo = bool(re.search(r"gender|race|ethnic|veteran|disability|pronoun|hispanic", label, re.I))
            # date picker (e.g. acknowledgement date)
            if c.get("placeholder", "").lower() == "select date" or "ocpicker" in (c.get("cls") or "").lower():
                ok = False
                try:
                    el = p.locator(f'[id="{cid}"]').first
                    el.scroll_into_view_if_needed(timeout=3000)
                    el.click(timeout=4000)
                    time.sleep(0.3)
                    el.fill(datetime.date.today().strftime("%m/%d/%Y"))
                    time.sleep(0.3)
                    p.keyboard.press("Enter")
                    time.sleep(0.3)
                    p.keyboard.press("Escape")
                    time.sleep(0.3)
                    val = el.input_value()
                    if val:
                        res["answers_used"][f"Q:{label[:70]}"] = val
                        ok = True
                except Exception:
                    ok = False
                answered.add(key)
                if ok:
                    changed = True
                elif required:
                    res["unresolved"].append(f"{cid}: {label[:150]} [date not set]")
                continue
            # skip optional non-demographic fields (address, preferred name, etc.)
            if not required and not is_demo:
                answered.add(key)
                continue
            if c.get("role") == "combobox":
                ok = _ef_fill_combobox(p, c, job, overrides, res)
                answered.add(key)
                if ok:
                    changed = True
                continue
            options = c.get("options") if c.get("tag") == "select" else None
            value, kind, fallback = _ef_answer_question(label, options, required, job, overrides)
            if value in (None, ""):
                if required:
                    res["unresolved"].append(f"{cid}: {label[:150]} [no answer]")
                answered.add(key)
                continue
            try:
                if c.get("tag") == "select":
                    chosen = fill_native_select(p, f'[id="{cid}"]', {"value": value, "kind": kind}, options or [])
                    if chosen is None:
                        if required:
                            res["unresolved"].append(f"{cid}: {label[:150]} [no option for {value!r}]")
                        answered.add(key)
                        continue
                    res["answers_used"][f"Q:{label[:70]}"] = chosen
                else:
                    set_input(p, f'[id="{cid}"]', value)
                    res["answers_used"][f"Q:{label[:70]}"] = value
                answered.add(key)
                changed = True
            except Exception as e:
                if required:
                    res["unresolved"].append(f"{cid}: {label[:150]} [fill error: {str(e)[:120]}]")
                answered.add(key)
        # radios and consent checkboxes (radios can appear after selecting a combobox option)
        _ef_fill_radios(p, job, overrides, res)
        _ef_fill_consents(p, res)
        _ef_fill_radios(p, job, overrides, res)
        if not changed:
            break
        time.sleep(0.4)
    # selecting Country can overwrite Contact Information first name from the resume parser
    for sel, val in (
        ("#Contact_Information_firstname", FIRST_NAME),
        ("#Contact_Information_lastname", LAST_NAME),
        ("#Contact_Information_email", EMAIL),
    ):
        try:
            if p.locator(sel).count():
                set_input(p, sel, val)
        except Exception:
            pass
    if p.locator("#Contact_Information_phone").count() and not p.locator("#Contact_Information_phone").input_value():
        try:
            set_input(p, "#Contact_Information_phone", PHONE_NATIONAL)
        except Exception:
            pass


def h_eightfold(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(2.5)
    res = result()
    if p.locator("#Contact_Information_firstname").count() == 0:
        clicked = False
        for loc in (p.get_by_role("link", name=re.compile("Apply Now", re.I)),
                    p.get_by_text("Apply Now", exact=True),
                    p.get_by_role("button", name=re.compile("Apply Now|Apply Now|Apply", re.I)),
                    p.get_by_text("Apply", exact=True)):
            try:
                if loc.count() and loc.first.is_visible(timeout=500):
                    loc.first.click(timeout=5000)
                    clicked = True
                    break
            except Exception:
                continue
        if not clicked:
            res["blocked_reason"] = "could not find Apply Now link"
            return res
        time.sleep(3)
    # Some tenants redirect Apply Now to a mandatory sign-in / account-creation modal
    # before rendering the application form. Detect that instead of waiting 20s for a
    # file input that will never appear and logging a misleading timeout.
    try:
        body_early = (p.evaluate("() => document.body ? document.body.innerText : ''") or "").lower()
    except Exception:
        body_early = ""
    signin_markers = (
        "sign in using microsoft", "sign in using linkedin", "sign in using google",
        "first time here? create an account", "create an account", "sign in to continue",
    )
    if p.locator("input[type=file]").count() == 0 and any(m in body_early for m in signin_markers):
        res["blocked_reason"] = f"sign-in/account required at {p.url}"
        res["screenshot"] = s.screenshot(str(Path(jdir) / "form.png"))
        return res
    # upload resume
    p.wait_for_selector("input[type=file]", state="attached", timeout=20000)
    upload_resume_file(s)
    res["answers_used"]["resume"] = Path(s.resume_pdf).name
    p.wait_for_selector("#confirmUploadResume", timeout=25000)
    time.sleep(1.5)
    # privacy agreement modal text (capture for record)
    try:
        res["notes"].append("privacy modal: " + " ".join((p.locator("#confirmUploadResume").evaluate("e => e.closest('[class*=modal], [role=dialog], body').innerText") or "")[:400].split()))
    except Exception:
        pass
    p.locator("#confirmUploadResume").click()
    # wait for parser to populate
    for _ in range(30):
        time.sleep(1)
        try:
            if p.locator("#Contact_Information_firstname").input_value(timeout=500) or p.locator("#Contact_Information_email").input_value(timeout=500):
                break
        except Exception:
            pass
    time.sleep(6)
    # salutation
    try:
        ext = s.extract()
        sal = [c for c in ext["controls"] if "salutation" in (c.get("label") or "").lower()]
        if sal:
            p.locator("#" + sal[0]["id"]).scroll_into_view_if_needed(timeout=3000)
            p.locator("#" + sal[0]["id"]).click(timeout=5000)
            time.sleep(0.6)
            p.get_by_text("Mr.", exact=True).last.click(timeout=5000)
            res["answers_used"]["salutation"] = "Mr."
    except Exception as e:
        res["unresolved"].append(f"salutation: {e}")
    # reset names and fill contact fields
    for sel, val, key in (
        ("#Contact_Information_firstname", FIRST_NAME, "firstname"),
        ("#Contact_Information_lastname", LAST_NAME, "lastname"),
        ("#Contact_Information_email", EMAIL, "email"),
        ("#Contact_Information_location_detail_city", CITY, "city"),
    ):
        try:
            if p.locator(sel).count():
                set_input(p, sel, val)
                res["answers_used"][key] = val
        except Exception as e:
            res["unresolved"].append(f"{sel}: {e}")
    # phone: ensure country code and phone number
    try:
        if p.locator("#Contact_Information_phone").count() and not p.locator("#Contact_Information_phone").input_value():
            set_input(p, "#Contact_Information_phone", PHONE_NATIONAL)
            res["answers_used"]["phone"] = PHONE_NATIONAL
    except Exception:
        pass
    time.sleep(1)
    # verify to review (email OTP)
    body = s.body_text()
    if p.get_by_role("button", name=re.compile("Verify to review", re.I)).count():
        p.get_by_role("button", name=re.compile("Verify to review", re.I)).first.click(timeout=8000)
        time.sleep(3)
        # wait for digit inputs
        try:
            p.wait_for_selector("input[aria-label='Digit 1 of 6']", timeout=15000)
        except Exception:
            pass
        otp = fetch_otp(tries=4, delay=6)
        if not otp:
            res["blocked_reason"] = "email OTP not found in Gmail"
            return res
        res["answers_used"]["otp"] = otp.get("code")
        res["notes"].append(f"OTP '{otp.get('code')}' fetched from Gmail subject '{otp.get('subject')}' sender '{otp.get('sender')}'")
        for i, ch in enumerate(otp["code"]):
            loc = p.locator(f"input[aria-label='Digit {i+1} of 6']")
            if loc.count():
                loc.first.click(timeout=3000)
                loc.first.fill(ch)
                time.sleep(0.15)
        time.sleep(0.5)
        try:
            p.get_by_role("button", name="Verify", exact=True).first.click(timeout=8000)
        except Exception as e:
            res["blocked_reason"] = f"verify button: {e}"
            return res
        # wait for dialog to close
        for _ in range(30):
            time.sleep(1)
            if p.locator("input[aria-label='Digit 1 of 6']").count() == 0:
                break
        time.sleep(4)
        res["notes"].append("email OTP verification completed")
    # custom questions (Eightfold comboboxes, dynamic country fields, date picker, radios, consents)
    time.sleep(1.0)
    _eightfold_fill_questions(s, job, jdir, res)
    time.sleep(1)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unmapped/invalid required fields: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    click_submit_with_captcha(p, selectors=["button:has-text('Submit application')"], texts=["Submit application"])
    time.sleep(2)
    hit = wait_confirmation(p, extra_texts=["thank you for your application"], timeout=30000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    res["audit"] = s.audit()
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"audit": res["audit"], "confirmation": hit, "body": s.body_text()[:3000]}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["eightfold"] = h_eightfold


# ============================================================================
# BREEZY HR (*.breezy.hr)
# ============================================================================
def tick_consent_checkboxes(s, res, scope="form"):
    """Tick privacy/terms/CCPA consent checkboxes, including custom-styled hidden ones."""
    p = s.page
    cbs = p.evaluate("""(scope) => Array.from(document.querySelectorAll(scope + ' input[type=checkbox]')).map((cb, i) => ({
        i,
        id: cb.id || null,
        name: cb.name || '',
        label: (cb.labels && cb.labels[0] ? cb.labels[0].innerText : '').trim().slice(0, 200),
        checked: !!cb.checked
    })).filter(cb => /privacy|terms|consent|agree|acknowledge|ccpa|nondisclosure|non-disclosure|\\bnda\\b/i.test((cb.id || '') + ' ' + cb.name + ' ' + cb.label) && !/newsletter|marketing|promo/i.test((cb.id || '') + ' ' + cb.name + ' ' + cb.label))""", scope)
    for cb in cbs:
        if cb.get("checked"):
            continue
        sel = f"#{cb['id']}" if cb.get("id") else (f'[name="{cb["name"]}"]' if cb.get("name") else None)
        if not sel:
            continue
        loc = p.locator(sel).first
        try:
            loc.check(timeout=1500)
        except Exception:
            try:
                loc.evaluate("e => { e.click(); if (!e.checked) { e.checked = true; e.dispatchEvent(new Event('change', {bubbles: true})); } }")
            except Exception as e:
                res["unresolved"].append(f"consent checkbox {sel}: {str(e)[:120]}")
                continue
        try:
            if loc.is_checked(timeout=1000):
                res["answers_used"][f"consent:{cb.get('name') or cb.get('id')}"] = True
        except Exception:
            pass


def h_breezy(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(2.5)
    res = result()
    if p.locator("input[name=cName]").count() == 0:
        p.get_by_text("Apply To Position", exact=True).first.click(timeout=8000)
        s.settle(2)
    p.wait_for_selector("input[name=cName]", timeout=20000)
    # resume upload -> parser fills work history / education
    p.locator("#main-attachment").set_input_files(s.resume_pdf)
    res["answers_used"]["resume"] = Path(s.resume_pdf).name
    time.sleep(6)
    for sel, val, key in (
        ("input[name=cName]", f"{FIRST_NAME} {LAST_NAME}", "cName"),
        ("input[name=cEmail]", EMAIL, "cEmail"),
        ("input[name=cPhoneNumber]", PHONE, "cPhoneNumber"),
    ):
        set_input(p, sel, val)
        res["answers_used"][key] = val
    # ---- clean parsed rows. Breezy renders BOTH work history and education as li.experience.
    try:
        kinds = p.evaluate("() => Array.from(document.querySelectorAll('form li.experience')).map(li => li.querySelector('input[placeholder=School]') ? 'edu' : ((li.querySelector('input[placeholder=Company]') && li.querySelector('input[placeholder=Title]')) ? 'work' : 'other'))")
        res["notes"].append(f"Breezy parser produced rows: {kinds}")
        work_seen = 0
        for i in range(len(kinds) - 1, -1, -1):
            if kinds[i] != "work":
                continue
            work_seen += 1
        # delete all work rows except the first one (original order first = most recent)
        first_work_idx = kinds.index("work") if "work" in kinds else None
        for i in range(len(kinds) - 1, -1, -1):
            if kinds[i] == "work" and i != first_work_idx:
                p.locator("form li.experience").nth(i).locator("a.del-pos").click()
                time.sleep(0.4)
        if first_work_idx is not None:
            row = p.locator("form li.experience").nth(0)
            _set_ng(row.locator('input[placeholder="Company"]'), CURRENT_COMPANY)
            _set_ng(row.locator('input[placeholder="Title"]'), CURRENT_TITLE)
            _set_ng(row.locator('input[type="date"]').nth(0), EXPERIENCE_START_DATE)
            _set_ng(row.locator('input[type="date"]').nth(1), "")
        # education rows now follow the work row
        edu_rows = p.locator("form li.experience").filter(has=p.locator('input[placeholder="School"]'))
        n = edu_rows.count()
        res["notes"].append(f"Education rows after cleanup: {n}")
        if n >= 1:
            r0 = edu_rows.nth(0)
            _set_ng(r0.locator('input[placeholder="School"]'), COLLEGE)
            _set_ng(r0.locator('input[placeholder="Field of Study"]'), FIELD_OF_STUDY)
            _set_ng(r0.locator('input[type="date"]').nth(0), EDUCATION_START)
            _set_ng(r0.locator('input[type="date"]').nth(1), EDUCATION_END)
        if n >= 2:
            r1 = edu_rows.nth(1)
            _set_ng(r1.locator('input[placeholder="School"]'), EDUCATION2_COLLEGE)
            _set_ng(r1.locator('input[placeholder="Field of Study"]'), FIELD_OF_STUDY_2)
            _set_ng(r1.locator('input[type="date"]').nth(0), EDUCATION2_START)
            _set_ng(r1.locator('input[type="date"]').nth(1), EDUCATION2_END)
    except Exception as e:
        res["unresolved"].append(f"work/education cleanup: {str(e)[:200]}")
    # ---- remaining custom questions (any select / radio / extra text inputs with labels)
    qr = fill_questions(s, job, jdir, skip_ids={"cName", "cEmail", "cPhoneNumber", "main-attachment"},
                         skip_regex=r"^(hp_|form_token)$")
    res["answers_used"].update(qr["filled"])
    for u in qr["unmatched"]:
        res["unresolved"].append(f"{u['selector']}: {u['question']}" + (f" [{u.get('why')}]" if u.get("why") else ""))
    # ---- privacy/CCPA consent checkboxes (custom-styled ones often reject check())
    tick_consent_checkboxes(s, res)
    # ---- audit: also check work/education fields
    time.sleep(0.5)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unmapped/invalid required fields: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    hit = submit_with_captcha(p, selectors=["button:has-text('Submit Application')"],
                               texts=["Submit Application"], timeout=30000)
    time.sleep(1.2)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


def _set_ng(loc, value):
    loc.first.scroll_into_view_if_needed(timeout=5000)
    loc.first.fill(value)
    loc.first.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
    time.sleep(0.15)


HANDLERS["breezyhr"] = h_breezy


# ============================================================================
# ASHBY (jobs.ashbyhq.com)
# ============================================================================
from qa import resolve_yesno, pick_option, pick_preferred_or_decline  # noqa: E402


def _ashby_entries(p):
    return p.evaluate("""() => Array.from(document.querySelectorAll('.ashby-application-form-field-entry')).map((el, i) => ({
        i,
        q: ((el.querySelector('label') || {}).innerText || '').trim(),
        buttons: Array.from(el.querySelectorAll('button')).map(b => b.innerText.trim()).filter(Boolean),
        checkboxes: Array.from(el.querySelectorAll('input[type=checkbox]')).map(cb => ({id: cb.id, label: (cb.labels && cb.labels[0] ? cb.labels[0].innerText : '').trim().slice(0,160), checked: cb.checked})),
        selects: Array.from(el.querySelectorAll('select')).map(x => ({id: x.id, options: Array.from(x.options).map(o => o.textContent.trim())})),
        hasFile: !!el.querySelector('input[type=file]'),
        inputs: Array.from(el.querySelectorAll('input:not([type=checkbox]):not([type=file]), textarea')).map(x => ({id: x.id, type: x.type, value: (x.value || '').slice(0,80)}))
    }))""")


def h_ashby(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(3.0)
    res = result()
    overrides = job.get("custom_answers") or {}
    if p.locator("#_systemfield_name").count() == 0:
        clicked = False
        for loc in (p.get_by_role("button", name=re.compile("Apply for this Job", re.I)),
                    p.get_by_role("link", name=re.compile("Apply for this Job", re.I)),
                    p.get_by_role("button", name=re.compile("Apply", re.I))):
            try:
                if loc.count() and loc.first.is_visible(timeout=800):
                    loc.first.click(timeout=5000); clicked = True; break
            except Exception:
                continue
        if not clicked:
            res["blocked_reason"] = "could not find Apply button"
            return res
        p.wait_for_selector("#_systemfield_name", timeout=20000)
    time.sleep(1.0)
    # resume (required systemfield)
    try:
        if p.locator("#_systemfield_resume").count():
            p.locator("#_systemfield_resume").set_input_files(s.resume_pdf)
        else:
            upload_resume_file(s, index=-1)
        res["answers_used"]["resume"] = Path(s.resume_pdf).name
        time.sleep(1.5)
    except Exception as e:
        res["unresolved"].append(f"resume: {e}")
    # system fields: _systemfield_name is normally "Name" (full name), but some boards
    # relabel it to "First Name" and add a separate Last Name field.
    try:
        name_label = p.evaluate("""() => {
            const e = document.getElementById('_systemfield_name');
            if (!e) return '';
            const l = e.closest('.ashby-application-form-field-entry');
            const lab = l ? l.querySelector('label') : (e.labels && e.labels[0]);
            return lab ? (lab.innerText || '').trim().toLowerCase() : '';
        }""")
    except Exception:
        name_label = ""
    name_val = FIRST_NAME if name_label.startswith("first") else f"{FIRST_NAME} {LAST_NAME}"
    if name_label.startswith("first"):
        res["notes"].append("_systemfield_name is labelled 'First Name' on this board; filled first name only")
    for sel, val, key in (("#_systemfield_name", name_val, "name"),
                           ("#_systemfield_email", EMAIL, "email")):
        set_input(p, sel, val)
        res["answers_used"][key] = val
    try:
        tel = p.locator("input[type=tel]").first
        if tel.count():
            tel.fill(PHONE)
            tel.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
            res["answers_used"]["phone"] = PHONE
    except Exception as e:
        res["unresolved"].append(f"phone: {e}")
    # generic text/textarea/select fields (skip systemfields)
    qr = fill_questions(s, job, jdir, skip_regex=r"^_systemfield_")
    res["answers_used"].update(qr["filled"])
    for u in qr["unmatched"]:
        res["unresolved"].append(f"{u['selector']}: {u['question']}" + (f" [{u.get('why')}]" if u.get("why") else ""))
    time.sleep(0.5)
    # special widgets without ids: location autocomplete and date picker
    try:
        loc_entries = p.evaluate("""() => Array.from(document.querySelectorAll('.ashby-application-form-field-entry')).map((el, i) => ({
            i, q: ((el.querySelector('label') || {}).innerText || '').trim(),
            ph: (el.querySelector('input') || {}).placeholder || '', type: (el.querySelector('input') || {}).type || ''
        }))""")
        for ent in loc_entries:
            q = ent["q"].lower(); ph = (ent["ph"] or "").lower()
            if ("located" in q or "location" in q) and "start typing" in ph and not re.search(r"country and city", q):
                inp = p.locator(".ashby-application-form-field-entry").nth(ent["i"]).locator("input").first
                inp.scroll_into_view_if_needed(timeout=3000)
                inp.click()
                inp.fill(CITY)
                time.sleep(1.5)
                picked = p.evaluate("""(city) => {
                    const opts = Array.from(document.querySelectorAll('[role=option]')).filter(e => e.getBoundingClientRect().width > 0);
                    const target = (city || '').toLowerCase();
                    const o = opts.find(e => (e.innerText || '').toLowerCase().includes(target));
                    if (!o) return null;
                    const text = (o.innerText || '').trim();
                    o.click();
                    return text;
                }""", CITY)
                if picked:
                    res["answers_used"][f"Q:{ent['q'][:50]}"] = picked
                else:
                    inp.fill(CITY_FULL)
                    res["answers_used"][f"Q:{ent['q'][:50]}"] = CITY_FULL
                p.keyboard.press("Escape")
                time.sleep(0.3)
            elif "pick date" in ph or ent["type"] == "date":
                inp = p.locator(".ashby-application-form-field-entry").nth(ent["i"]).locator("input").first
                inp.scroll_into_view_if_needed(timeout=3000)
                inp.click()
                wanted = start_date_quoted()
                got = ""
                for fmt in (wanted, wanted[5:7] + "/" + wanted[8:10] + "/" + wanted[:4], wanted[8:10] + "/" + wanted[5:7] + "/" + wanted[:4]):
                    inp.fill(fmt)
                    inp.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
                    time.sleep(0.4)
                    p.keyboard.press("Enter")
                    time.sleep(0.3)
                    p.keyboard.press("Escape")
                    time.sleep(0.2)
                    try:
                        got = inp.input_value()
                    except Exception:
                        got = ""
                    if got:
                        break
                res["answers_used"][f"Q:{ent['q'][:50]}"] = got or wanted
                if not got:
                    res["unresolved"].append(f"date field not set: {ent['q']}")
                time.sleep(0.2)
    except Exception as e:
        res["unresolved"].append(f"special widgets: {str(e)[:200]}")
    # Yes/No / single-select button groups and checkbox groups
    entries = _ashby_entries(p)
    for ent in entries:
        q = ent["q"]
        if not q:
            continue
        # checkbox group (multi-select)
        if ent["checkboxes"] and not ent["buttons"]:
            labels = [c["label"] for c in ent["checkboxes"]]
            # LLM provider question or generic multi-select
            if re.search(r"llm\s*providers?|model\s*providers?", q, re.I):
                wants = job.get("llm_providers") or ["OpenAI", "Llama"]
            else:
                ans = qa_resolve(q, "checkbox", labels, job, job_overrides=overrides)
                wants = []
                if ans["kind"] == "decline":
                    o = pick_preferred_or_decline(labels, ans.get("value"), ans.get("fallback"))
                    wants = [o] if o else []
                elif ans["value"] in ("Yes", "Yes") and len(labels) <= 2:
                    wants = [labels[0]]
                elif ans["value"]:
                    o = pick_option(labels, ans["value"], "option")
                    wants = [o] if o else []
            for want in wants:
                for c in ent["checkboxes"]:
                    if want and (c["label"].strip().lower() == want.strip().lower() or want.strip().lower() in c["label"].strip().lower()):
                        if not c["checked"]:
                            p.evaluate("""(id) => { const cb = document.getElementById(id); if (cb && !cb.checked) { cb.click(); } }""", c["id"])
                            res["answers_used"][f"Q:{q[:60]}"] = c["label"][:80]
                        break
                time.sleep(0.15)
            continue
        # button groups
        if ent["buttons"]:
            if "Replace" in ent["buttons"] or q.strip().lower() == "resume" or ent.get("hasFile"):
                continue
            btns_lower = [b.lower() for b in ent["buttons"]]
            if "yes" in btns_lower and "no" in btns_lower:
                ans = resolve_yesno(q, job, job_overrides=overrides)
                if ans is None:
                    g = qa_resolve(q, "radio", ent["buttons"], job, job_overrides=overrides)
                    if g["kind"] == "yesno" and g["value"] in ("Yes", "No"):
                        ans = g["value"]
                if ans is None:
                    res["unresolved"].append(f"unanswered question (Yes/No): {q}")
                    continue
                ok = p.evaluate("""([i, ans]) => { const el = document.querySelectorAll('.ashby-application-form-field-entry')[i]; const b = Array.from(el.querySelectorAll('button')).find(b => b.innerText.trim().toLowerCase() === ans.toLowerCase()); if (b) { b.click(); return true; } return false; }""", [ent["i"], ans])
                res["answers_used"][f"Q:{q[:70]}"] = ans
                time.sleep(0.2)
            elif all(b in ("UPLOAD FILE", "UPLOAD FILE ", "Upload file") for b in ent["buttons"]):
                continue
            else:
                # single-select custom options
                ans = qa_resolve(q, "radio", ent["buttons"], job, job_overrides=overrides)
                chosen = None
                if ans["value"]:
                    if ans["kind"] == "decline":
                        chosen = pick_preferred_or_decline(ent["buttons"], ans.get("value"), ans.get("fallback"))
                    else:
                        chosen = pick_option(ent["buttons"], ans["value"], ans["kind"] if ans["kind"] in ("yesno", "number") else "option")
                if not chosen:
                    res["unresolved"].append(f"unanswered question (options {ent['buttons']}): {q}")
                    continue
                p.evaluate("""([i, ans]) => { const el = document.querySelectorAll('.ashby-application-form-field-entry')[i]; const b = Array.from(el.querySelectorAll('button')).find(b => b.innerText.trim() === ans); if (b) { b.click(); return true; } return false; }""", [ent["i"], chosen])
                res["answers_used"][f"Q:{q[:70]}"] = chosen
                time.sleep(0.2)
    # checkbox-group fieldsets (Ashby renders multi-select questions as fieldsets)
    fieldsets = p.evaluate("""() => Array.from(document.querySelectorAll('fieldset.ashby-application-form-input-checkbox-group')).map((fs, i) => ({
        i,
        q: ((fs.querySelector('label') || {}).innerText || '').trim(),
        options: Array.from(fs.querySelectorAll('input[type=checkbox]')).map(cb => ({id: cb.id, label: (cb.labels && cb.labels[0] ? cb.labels[0].innerText : '').trim(), checked: cb.checked}))
    }))""")
    for fs in fieldsets:
        q = fs["q"]
        if not q:
            # consent-style checkbox with no question label. Only check when the fieldset is
            # marked required (otherwise leave unchecked).
            req = p.evaluate("""(i) => { const fs = document.querySelectorAll('fieldset.ashby-application-form-input-checkbox-group')[i]; if (!fs) return false; const lab = fs.querySelector('label'); return !!(lab && /_required_/.test(lab.className)); }""", fs["i"])
            if req:
                for o in fs["options"]:
                    if not o["checked"]:
                        p.evaluate("""(id) => { const cb = document.getElementById(id); if (cb && !cb.checked) cb.click(); }""", o["id"])
                        res["answers_used"]["consent_required"] = o["label"][:120]
                        res["notes"].append("checked required consent checkbox: " + o["label"][:200])
                        time.sleep(0.2)
            continue
        labels = [o["label"] for o in fs["options"]]
        is_req_fs = p.evaluate("""(i) => { const fs = document.querySelectorAll('fieldset.ashby-application-form-input-checkbox-group')[i]; const lab = fs ? fs.querySelector('label') : null; return !!(lab && /_required_/.test(lab.className)); }""", fs["i"])
        if re.search(r"llm\s*providers?|model\s*providers?", q, re.I):
            wants = job.get("llm_providers") or ["OpenAI", "Llama"]
        elif re.search(r"tools\s*and\s*technologies|technologies\s*(you|and\s*tools)|tech\s*stack|technologies\s*do\s*you", q, re.I):
            wants = job.get("tech_stack") or ["Azure", "Docker", "SQL", "DBMS"]
        elif len(labels) == 1 and is_req_fs and re.search(r"agree|acknowledge|consent|privacy|terms|read|confirm", labels[0] + " " + q, re.I):
            wants = labels
            res["notes"].append(f"ticked required checkbox '{labels[0][:120]}' for question '{q[:120]}'")
        else:
            ans = qa_resolve(q, "checkbox", labels, job, job_overrides=overrides)
            if ans["kind"] == "decline":
                o = pick_preferred_or_decline(labels, ans.get("value"), ans.get("fallback"))
                wants = [o] if o else []
            elif ans["value"] not in (None, ""):
                o = pick_option(labels, ans["value"], "option")
                wants = [o] if o else []
            else:
                wants = []
                res["unresolved"].append(f"unanswered checkbox question: {q} (options {labels})")
                continue
        for want in wants:
            clicked = p.evaluate("""(label) => { const cbs = Array.from(document.querySelectorAll('fieldset.ashby-application-form-input-checkbox-group input[type=checkbox]')); const cb = cbs.find(c => (c.labels && c.labels[0] ? c.labels[0].innerText : '').trim().toLowerCase() === label.toLowerCase()); if (cb) { if (!cb.checked) cb.click(); return cb.checked; } return null; }""", want)
            if clicked:
                res["answers_used"][f"Q:{q[:60]}"] = want
            else:
                res["unresolved"].append(f"could not tick option {want!r} for: {q}")
            time.sleep(0.25)
    # radio-group fieldsets
    try:
        rgroups = p.evaluate("""() => Array.from(document.querySelectorAll('fieldset.ashby-application-form-input-radio-group')).map((fs, i) => ({
            i,
            q: ((fs.innerText || '').trim().split('\\n')[0] || '').trim(),
            required: !!fs.querySelector('label[class*="_required_"]'),
            options: Array.from(fs.querySelectorAll('input[type=radio]')).map(r => ({id: r.id, label: (r.labels && r.labels[0] ? r.labels[0].innerText : '').trim(), checked: r.checked}))
        }))""")
        eeo_like = re.compile(r"^(gender|race|race/ethnicity|veteran status|disability status|pronouns|hispanic|ethnicity)\b", re.I)
        for g in rgroups:
            q = g["q"]
            labels = [o["label"] for o in g["options"]]
            if not labels:
                continue
            if eeo_like.match(q.strip()):
                if not g.get("required"):
                    continue  # voluntary EEO: leave blank per answer-bank default
                _eeo_ans = qa_resolve(q, "radio", labels, job, job_overrides=overrides)
                want = pick_preferred_or_decline(labels, _eeo_ans.get("value"), _eeo_ans.get("fallback"))
            else:
                ans = qa_resolve(q, "radio", labels, job, job_overrides=overrides)
                if ans["kind"] == "decline":
                    want = pick_preferred_or_decline(labels, ans.get("value"), ans.get("fallback"))
                elif ans["value"] not in (None, ""):
                    kind = ans["kind"] if ans["kind"] in ("yesno", "number", "option") else "option"
                    want = pick_option(labels, ans["value"], kind)
                    if want is None and str(ans["value"]).lower() in ("yes", "no"):
                        want = pick_option(labels, ans["value"], "yesno")
                else:
                    want = None
                if not want and g.get("required"):
                    res["unresolved"].append(f"unanswered radio question: {q} (options {labels})")
                    continue
                if not want:
                    continue
            for o in g["options"]:
                if o["label"].strip().lower() == want.strip().lower():
                    if not o["checked"]:
                        p.evaluate("""(id) => { const r = document.getElementById(id); if (r && !r.checked) r.click(); }""", o["id"])
                    res["answers_used"][f"Q:{q[:70]}"] = o["label"]
                    time.sleep(0.15)
                    break
    except Exception as e:
        res["unresolved"].append(f"radio groups: {str(e)[:200]}")
    time.sleep(0.5)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unanswered questions: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    hit = submit_with_captcha(p, selectors=["button:has-text('Submit Application')"], texts=["Submit Application"],
                               extra_texts=["application was submitted", "thank you for applying", "your application has been submitted"], timeout=30000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    res["audit"] = s.audit()
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["ashby"] = h_ashby


# ============================================================================
# SMARTRECRUITERS oneclick-ui (jobs.smartrecruiters.com)
# ============================================================================
def _sr_screening_questions(p):
    """Parse SmartRecruiters screening questions from the shadow page. Returns [{id, type, label, required}]."""
    data = p.evaluate("""() => {
        const host = document.querySelector('sr-screening-questions-form');
        if (!host) return null;
        const root = host.shadowRoot || host;
        const banner = root.querySelector('sr-question-form-ai-banner');
        if (!banner) return null;
        const def = banner.getAttribute('definition');
        if (!def) return null;
        const inputs = Array.from(root.querySelectorAll('[id^="question_"]')).map(e => ({id: e.id, tag: e.tagName.toLowerCase(), type: e.getAttribute('type')}));
        return {definition: def, inputs};
    }""")
    if not data:
        return []
    try:
        definition = json.loads(data["definition"])
    except Exception:
        return []
    conditional_ids = set()
    for rule in ((definition.get("conditionalConfiguration") or {}).get("rules") or []):
        for qid in (rule.get("conditionalQuestionIds") or []):
            conditional_ids.add(qid)
    out = []
    for q in definition.get("questions") or []:
        opts = []
        for fld in (q.get("fields") or []):
            for v in (fld.get("questionsFieldValues") or fld.get("values") or []):
                lab = v.get("label")
                if lab not in (None, ""):
                    opts.append(str(lab))
            if opts:
                break
        out.append({"id": q.get("id"), "type": q.get("type"), "label": q.get("label") or "",
                    "required": bool(q.get("required")), "options": opts,
                    "conditional": q.get("id") in conditional_ids})
    return out


def _sr_fill_screening(s, job, jdir, res):
    p = s.page
    overrides = job.get("custom_answers") or {}
    qs = _sr_screening_questions(p)
    res["notes"].append(f"SmartRecruiters screening questions: {[q['label'] for q in qs]}")
    # radio-group questions first (rendered as spl-radio-group in order)
    radio_qs = [q for q in qs if (q.get("type") or "").lower() == "radio"]
    if radio_qs:
        groups = p.locator("spl-radio-group")
        n_groups = groups.count()
        for idx, q in enumerate(radio_qs):
            if idx >= n_groups:
                if q.get("required") and not q.get("conditional"):
                    res["unresolved"].append(f"{q['label']} (radio group missing)")
                continue
            grp = groups.nth(idx)
            opts = grp.locator("spl-radio")
            labels = []
            for i in range(opts.count()):
                labels.append(opts.nth(i).get_attribute("label") or "")
            ans = qa_resolve(q["label"], "radio", labels, job, job_overrides=overrides)
            if ans["kind"] == "unknown" or ans["value"] in (None, ""):
                if q.get("required"):
                    res["unresolved"].append(f"{q['label']}")
                continue
            picked = pick_preferred_or_decline(labels, ans.get("value"), ans.get("fallback")) if ans["kind"] == "decline" else pick_option(labels, ans["value"], ans["kind"] if ans["kind"] in ("yesno", "number", "option") else "option")
            if picked is None:
                if q.get("required"):
                    res["unresolved"].append(f"{q['label']} (no radio option {ans['value']!r} in {labels})")
                continue
            want = str(picked).strip().lower()
            chosen = None
            for i in range(opts.count()):
                lab = opts.nth(i).get_attribute("label") or ""
                if lab.strip().lower() == want or (len(lab) == 1 and lab.strip().lower() == want):
                    opts.nth(i).scroll_into_view_if_needed(timeout=3000)
                    opts.nth(i).click(timeout=5000)
                    chosen = lab
                    break
            if chosen is None:
                if q.get("required"):
                    res["unresolved"].append(f"{q['label']} (no radio option {ans['value']!r} in {labels})")
            else:
                res["answers_used"][f"Q:{q['label'][:60]}"] = chosen
                time.sleep(0.2)

    for q in qs:
        qtype = (q.get("type") or "").lower()
        if qtype == "radio":
            continue
        if not q.get("id"):
            continue
        options = q.get("options") or []
        ans = qa_resolve(q["label"], qtype or "text", options or None, job, job_overrides=overrides)
        # select-style question rendered as spl-autocomplete?
        ac_host = p.locator(f'spl-autocomplete[id="question_{q["id"]}"]')
        if ac_host.count() or qtype in ("select", "autocomplete"):
            if ac_host.count() == 0 or not ac_host.is_visible():
                if q.get("required") and not q.get("conditional"):
                    res["unresolved"].append(f"question_{q['id']}: {q['label']} (autocomplete control not found)")
                continue
            if ans["kind"] == "unknown" or ans["value"] in (None, ""):
                if q.get("required"):
                    res["unresolved"].append(f"question_{q['id']}: {q['label']}")
                continue
            try:
                inp = ac_host.locator("input").first
                inp.scroll_into_view_if_needed(timeout=5000)
                inp.click(timeout=5000)
                time.sleep(0.8)
                if ans["kind"] == "decline":
                    want = pick_preferred_or_decline(options, ans.get("value"), ans.get("fallback"))
                else:
                    want = pick_option(options, ans["value"], ans["kind"] if ans["kind"] in ("yesno", "number", "option") else "option")
                    if want is None:
                        want = pick_option(options, ans["value"], "yesno")
                if want is None:
                    want = ans["value"]
                picked = None
                opts_loc = p.locator("spl-select-option")
                n = opts_loc.count()
                for i in range(n):
                    try:
                        o = opts_loc.nth(i)
                        if not o.is_visible():
                            continue
                        t = (o.inner_text() or "").strip()
                    except Exception:
                        continue
                    tl = t.lower(); wl = str(want).strip().lower()
                    if tl == wl:
                        o.click(timeout=4000)
                        picked = t
                        break
                if picked:
                    res["answers_used"][f"Q:{q['label'][:60]}"] = picked
                    time.sleep(0.3)
                else:
                    res["unresolved"].append(f"question_{q['id']}: {q['label']} (no option {want!r} in {n} options)")
                    p.keyboard.press("Escape")
                continue
            except Exception as e:
                res["unresolved"].append(f"question_{q['id']}: {q['label']} [autocomplete error {str(e)[:150]}]")
                continue
        sel = f'input[id="question_{q["id"]}"], textarea[id="question_{q["id"]}"]'
        loc = p.locator(sel)
        if loc.count() == 0:
            loc = p.locator(f'[id="question_{q["id"]}"]')
        if loc.count() == 0 or not loc.last.is_visible():
            # Conditional question not rendered/visible (e.g. 'Please specify' only when 'Other' is
            # selected, or a former-employee user ID only when 'Yes' is selected). The controlling
            # select was already answered above, so treat the hidden branch as satisfied.
            continue
        target = loc.last
        if ans["kind"] == "unknown" or ans["value"] in (None, ""):
            if q.get("required"):
                res["unresolved"].append(f"question_{q['id']}: {q['label']}")
            continue
        try:
            target.scroll_into_view_if_needed(timeout=5000)
            target.fill(str(ans["value"]))
            target.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
            res["answers_used"][f"Q:{q['label'][:60]}"] = ans["value"]
            time.sleep(0.15)
        except Exception as e:
            if q.get("required"):
                res["unresolved"].append(f"question_{q['id']}: {q['label']} [fill error {str(e)[:120]}]")


def h_smartrecruiters(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(3.0)
    res = result()
    if p.locator("input#first-name-input").count() == 0:
        clicked = False
        for loc in (p.get_by_role("button", name=re.compile("I'm interested", re.I)),
                    p.get_by_text("I'm interested", exact=True),
                    p.locator("#st-apply"),
                    p.get_by_role("button", name=re.compile("Apply", re.I))):
            try:
                if loc.count() and loc.first.is_visible(timeout=800):
                    loc.first.click(timeout=5000); clicked = True; break
            except Exception:
                continue
        if not clicked:
            res["blocked_reason"] = "could not find Apply button"
            return res
    p.wait_for_selector("input#first-name-input", timeout=20000)
    time.sleep(1.5)
    # Optional SmartRecruiters autofill dropzone (usually spl-dropzone-file-input-2): parses the
    # resume into the Experience/Education sections. Without it, boards that require at least one
    # experience/education entry block on Next with "Please provide at least one work experience entry".
    try:
        files = p.locator("input[type=file]")
        autofill = None
        for i in range(files.count()):
            fid = files.nth(i).get_attribute("id") or ""
            if fid.endswith("-2"):
                autofill = files.nth(i)
                break
        if autofill is not None:
            autofill.scroll_into_view_if_needed(timeout=3000)
            autofill.set_input_files(s.resume_pdf)
            res["notes"].append("uploaded resume to SmartRecruiters autofill dropzone (Experience/Education)")
            for _ in range(30):
                time.sleep(0.5)
                try:
                    if CURRENT_COMPANY and CURRENT_COMPANY in (s.body_text() or ""):
                        break
                except Exception:
                    pass
            time.sleep(2.0)
    except Exception as e:
        res["notes"].append(f"autofill dropzone not used: {str(e)[:150]}")
    # native inputs (Playwright pierces shadow DOM)
    for sel, val, key in (
        ("input#first-name-input", FIRST_NAME, "first_name"),
        ("input#last-name-input", LAST_NAME, "last_name"),
        ("input#email-input", EMAIL, "email"),
        ("input#confirm-email-input", EMAIL, "confirm_email"),
        ("input#linkedin-input", LINKEDIN, "linkedin"),
    ):
        try:
            loc = p.locator(sel).last
            if loc.count():
                loc.scroll_into_view_if_needed(timeout=5000)
                loc.fill(val)
                loc.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
                res["answers_used"][key] = val
        except Exception as e:
            res["unresolved"].append(f"{sel}: {str(e)[:150]}")
    time.sleep(0.5)
    # city autocomplete (first spl-autocomplete input, else id)
    try:
        city = p.locator("spl-autocomplete input").first
        if city.count() == 0:
            city = p.locator("input#spl-form-element_10").last
        if city.count():
            city.scroll_into_view_if_needed(timeout=5000)
            city.click()
            city.fill(CITY)
            time.sleep(1.5)
            opts_loc = p.locator("spl-select-option, [role=option]")
            clicked = False
            n = opts_loc.count()
            for i in range(n):
                try:
                    t = (opts_loc.nth(i).inner_text() or "").strip()
                except Exception:
                    continue
                if CITY.lower() in t.lower():
                    opts_loc.nth(i).click()
                    clicked = True
                    res["answers_used"]["city"] = t
                    break
            if not clicked:
                opts2 = p.locator("spl-select-option")
                for i in range(opts2.count()):
                    try:
                        val = opts2.nth(i).get_attribute("value") or ""
                        txt = (opts2.nth(i).inner_text() or "").strip()
                    except Exception:
                        continue
                    if CITY.lower() in val.lower() or CITY.lower() in txt.lower():
                        opts2.nth(i).click()
                        res["answers_used"]["city"] = txt or CITY
                        clicked = True
                        break
            if not clicked:
                res["unresolved"].append(f"city: no option matching {CITY!r} found ({n} options)")
            time.sleep(0.5)
    except Exception as e:
        res["unresolved"].append(f"city: {str(e)[:200]}")
    # phone
    try:
        phone = p.locator("spl-phone-field input[type=tel]").last
        if phone.count() == 0:
            phone = p.locator("input#spl-form-element_5").last
        if phone.count():
            phone.scroll_into_view_if_needed(timeout=5000)
            phone.fill(PHONE_NATIONAL)
            phone.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
            res["answers_used"]["phone"] = PHONE_NATIONAL
    except Exception as e:
        res["unresolved"].append(f"phone: {str(e)[:150]}")
    # resume upload: spl-dropzone-file-input-1 is the Resume section (2 is autofill)
    try:
        files = p.locator("input[type=file]")
        chosen = None
        for i in range(files.count() - 1, -1, -1):
            fid = files.nth(i).get_attribute("id") or ""
            if fid.endswith("-1"):
                chosen = files.nth(i)
                break
        if chosen is None:
            chosen = files.last
        chosen.set_input_files(s.resume_pdf)
        res["answers_used"]["resume"] = Path(s.resume_pdf).name
        time.sleep(2.5)
    except Exception as e:
        res["unresolved"].append(f"resume: {str(e)[:200]}")
    # required privacy checkbox on page 1 (if present)
    try:
        cb = p.locator("spl-checkbox#noPolicy input[type=checkbox]").first
        if cb.count() and not cb.is_checked():
            cb.check(force=True)
            res["answers_used"]["noPolicy"] = "checked"
            res["notes"].append("checked required SmartRecruiters data-processing notice (noPolicy)")
        time.sleep(0.3)
    except Exception as e:
        res["unresolved"].append(f"noPolicy checkbox: {str(e)[:200]}")
    # next step?
    next_btn = p.locator("spl-button:has-text('Next')")
    if next_btn.count():
        next_btn.first.scroll_into_view_if_needed(timeout=5000)
        next_btn.first.click(timeout=8000)
        time.sleep(4)
    # screening questions page
    try:
        if p.locator("sr-screening-questions-form").count():
            _sr_fill_screening(s, job, jdir, res)
            # consent checkbox on screening page (id noPolicy / spl-form-element_14 / spl-form-element_10 ...)
            cbs = p.locator("spl-checkbox")
            for i in range(cbs.count()):
                el = cbs.nth(i)
                try:
                    txt = (el.inner_text() or "").strip()
                    if not re.search(r"privacy|declare|agree|consent|terms|acknowledge", txt, re.I):
                        continue
                    inner = el.locator("input[type=checkbox]")
                    if inner.count() and not inner.first.is_checked():
                        inner.first.check(force=True)
                        res["answers_used"]["screening_consent"] = "checked"
                        res["notes"].append(f"checked required declaration on screening page: {txt[:120]}")
                    time.sleep(0.3)
                except Exception as e:
                    res["notes"].append(f"checkbox handling error: {str(e)[:120]}")
    except Exception as e:
        res["unresolved"].append(f"screening: {str(e)[:200]}")
    # other custom questions / textareas on the current page
    time.sleep(0.5)
    qr = fill_questions(s, job, jdir, skip_ids={"first-name-input", "last-name-input", "email-input", "confirm-email-input", "spl-form-element_10", "spl-form-element_5", "linkedin-input", "facebook-input", "twitter-input", "website-input", "hiring-manager-message-input"},
                         skip_regex=r"^question_")
    res["answers_used"].update(qr["filled"])
    for u in qr["unmatched"]:
        res["unresolved"].append(f"{u['selector']}: {u['question']}" + (f" [{u.get('why')}]" if u.get("why") else ""))
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unmapped/invalid required fields: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    hit = submit_with_captcha(p, selectors=["spl-button:has-text('Submit')", "button:has-text('Submit')", "spl-button:has-text('Apply')"], texts=["Submit"],
                               extra_texts=["your application was submitted", "thanks for applying", "application submitted", "we've received your application", "thank you for applying", "success"], timeout=30000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    res["audit"] = s.audit()
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"url": p.url, "body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["smartrecruiters"] = h_smartrecruiters


# ============================================================================
# GREENHOUSE (job-boards.greenhouse.io / job-boards.eu.greenhouse.io / boards.greenhouse.io)
# ============================================================================
from lib import react_select  # noqa: E402


def _try_react(p, sel, text, exact=None):
    try:
        if p.locator(sel).count() == 0:
            return None
        return react_select(p, sel, text, exact=exact)
    except Exception as e:
        return None


def _greenhouse_questions(s, job, jdir, res):
    """Fill Greenhouse custom questions (#question_*), including react-selects & checkboxes."""
    p = s.page
    overrides = job.get("custom_answers") or {}
    ext = s.extract()
    for c in ext.get("controls", []):
        cid = c.get("id") or ""
        tag = c.get("tag"); ctype = (c.get("type") or "").lower()
        if not cid:
            continue
        q = question_of(c)
        qc = q.lower()
        looks_eeo = bool(re.search(r"\b(gender|race|ethnicity|veteran|disability|pronoun|hispanic|latino)\b", qc)) and not cid.startswith("question_")
        if not (cid.startswith("question_") or cid in ("gender", "hispanic_ethnicity", "veteran_status", "disability_status") or looks_eeo):
            continue
        if str(c.get("value") or "").strip():
            continue
        sel = f"#{cid}" if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", cid) else f'[id="{cid}"]'
        is_eeo = cid in ("gender", "hispanic_ethnicity", "veteran_status", "disability_status") or looks_eeo
        options = [o["text"] for o in c.get("options", [])] if tag == "select" else None
        if is_eeo:
            # voluntary EEO -> configured preferred option, else decline if possible, else skip
            if tag == "select":
                _eeo_ans = qa_resolve(q, "select", options or [], job, job_overrides=overrides)
                opt = pick_preferred_or_decline(options or [], _eeo_ans.get("value"), _eeo_ans.get("fallback"))
                if opt:
                    select_native(p, sel, label=opt)
                    res["answers_used"][f"#{cid}"] = opt
            else:
                # react-select EEO
                opts = []
                try:
                    p.locator(sel).first.click()
                    time.sleep(0.4)
                    opts = p.evaluate("() => Array.from(document.querySelectorAll('[role=option]')).filter(e=>e.getBoundingClientRect().width>0).map(e=>e.innerText.trim())")
                    p.keyboard.press("Escape")
                except Exception:
                    pass
                _eeo_ans = qa_resolve(q, "text", opts, job, job_overrides=overrides)
                opt = pick_preferred_or_decline(opts, _eeo_ans.get("value"), _eeo_ans.get("fallback"))
                if opt:
                    got = _try_react(p, sel, opt, exact=opt)
                    if got:
                        res["answers_used"][f"#{cid}"] = got
            continue
        ans = qa_resolve(q, ctype or tag, options, job, job_overrides=overrides)
        if ans["kind"] == "unknown" or ans["value"] in (None, ""):
            if c.get("required"):
                res["unresolved"].append(f"#{cid}: {q}")
            continue
        try:
            if tag == "select":
                chosen = fill_native_select(p, sel, ans, options or [])
                if chosen is None:
                    if c.get("required"):
                        res["unresolved"].append(f"#{cid}: {q} (no option for {ans['value']!r})")
                    continue
                res["answers_used"][f"#{cid}"] = chosen
            elif tag == "input" and c.get("role") == "combobox":
                got = _try_react(p, sel, str(ans["value"]))
                if got is None:
                    if c.get("required"):
                        res["unresolved"].append(f"#{cid}: {q} (react-select failed for {ans['value']!r})")
                    continue
                res["answers_used"][f"#{cid}"] = got
            else:
                set_input(p, sel, ans["value"])
                res["answers_used"][f"#{cid}"] = ans["value"]
        except Exception as e:
            if c.get("required"):
                res["unresolved"].append(f"#{cid}: {q} [fill error: {str(e)[:150]}]")
    # checkboxes groups (name=question_xxx[])
    try:
        groups = p.evaluate("""() => {
            const map = {};
            document.querySelectorAll('input[type=checkbox][name^="question_"]').forEach(cb => {
                const k = cb.name;
                const lab = cb.labels && cb.labels[0] ? cb.labels[0].innerText.trim() : '';
                (map[k] = map[k] || []).push({id: cb.id, label: lab, checked: cb.checked, required: !!(cb.required || cb.getAttribute('aria-required') === 'true')});
            });
            return map;
        }""")
        for name, opts in groups.items():
            # find the question text: nearest legend/label
            q = p.evaluate("""(name) => {
                const cb = document.querySelector(`input[type=checkbox][name="${name}"]`);
                if (!cb) return '';
                const fs = cb.closest('fieldset');
                if (fs) { const lg = fs.querySelector('legend, .label, label'); if (lg) return lg.innerText.trim(); }
                const el = cb.closest('.field, .question, [class*=question]');
                return el ? el.innerText.split('\\n')[0].slice(0,200) : '';
            }""", name)
            labels = [o["label"] for o in opts]
            required = any(o.get("required") for o in opts)
            is_eeo = bool(re.search(r"race|ethnic|gender|lgbtq|transgender|disab|veteran|pronoun|hispanic", q, re.I))
            wants = []
            if is_eeo and not required:
                continue
            if re.search(r"database|sql|nosql", q, re.I) and not is_eeo:
                wants = job.get("db_skills") or ["Relational (SQL)", "MySQL", "PostgreSQL", "SQLite", "NoSQL", "Redis"]
            else:
                ans = qa_resolve(q, "checkbox", labels, job, job_overrides=overrides)
                if ans["kind"] == "decline":
                    o = pick_preferred_or_decline(labels, ans.get("value"), ans.get("fallback"))
                    wants = [o] if o else []
                elif isinstance(ans["value"], list):
                    wants = []
                    for v in ans["value"]:
                        o = pick_option(labels, str(v), "option")
                        wants.append(o if o else str(v))
                elif ans["value"] not in (None, ""):
                    o = pick_option(labels, ans["value"], "option")
                    wants = [o] if o else []
            if not wants:
                if required:
                    res["unresolved"].append(f"checkbox group {name}: {q} (options {labels})")
                continue
            for w in wants:
                for o in opts:
                    if o["label"].strip().lower() == w.strip().lower():
                        if not o["checked"]:
                            p.evaluate("""(id) => { const cb = document.getElementById(id); if (cb && !cb.checked) cb.click(); }""", o["id"])
                        res["answers_used"][f"cb:{name}={w}"] = w
                        break
                time.sleep(0.1)
    except Exception as e:
        res["unresolved"].append(f"checkbox groups: {str(e)[:150]}")
    return res


def h_greenhouse(s, job, jdir, opts):
    p = s.page
    s.goto(job.get("apply_url") or job["url"])
    s.settle(2.5)
    res = result()
    if p.locator("#first_name").count() == 0:
        # embedded Greenhouse iframe (e.g. Databricks)? read its src and open it right away
        try:
            emb = p.evaluate("() => { const fr = Array.from(document.querySelectorAll('iframe')).find(f => /greenhouse[.]io/.test(f.src || '')); return fr ? fr.src : null; }")
            if emb:
                res["notes"].append(f"following embedded Greenhouse iframe: {emb[:160]}...")
                s.goto(emb)
                s.settle(3.0)
        except Exception as e:
            res["notes"].append(f"iframe lookup error: {e}")
    if p.locator("#first_name").count() == 0:
        for loc in (p.get_by_role("button", name=re.compile("^Apply", re.I)),
                    p.get_by_text("Apply for this job", exact=True),
                    p.get_by_role("link", name=re.compile("^Apply", re.I))):
            try:
                if loc.count() and loc.first.is_visible(timeout=800):
                    loc.first.click(timeout=5000)
                    break
            except Exception:
                continue
        time.sleep(2)
    if p.locator("#first_name").count() == 0:
        res["blocked_reason"] = "could not find Greenhouse application form (Apply button/form not found)"
        return res
    # basic fields
    for sel, val, key in (("#first_name", FIRST_NAME, "first_name"), ("#last_name", LAST_NAME, "last_name"),
                           ("#preferred_name", PREFERRED_NAME, "preferred_name"), ("#email", EMAIL, "email")):
        try:
            if p.locator(sel).count():
                set_input(p, sel, val)
                res["answers_used"][key] = val
        except Exception as e:
            res["unresolved"].append(f"{sel}: {str(e)[:120]}")
    # country react-select
    if p.locator("#country").count():
        country_exact = f"{COUNTRY} {PHONE_DIAL_CODE}".strip()
        got = _try_react(p, "#country", COUNTRY, exact=country_exact)
        if got:
            res["answers_used"]["country"] = got
        else:
            res["unresolved"].append(f"#country: could not select {country_exact}")
    # phone
    try:
        if p.locator("#phone").count():
            set_input(p, "#phone", PHONE_NATIONAL)
            res["answers_used"]["phone"] = PHONE_NATIONAL
    except Exception as e:
        res["unresolved"].append(f"#phone: {str(e)[:120]}")
    # location autocomplete
    if p.locator("#candidate-location").count():
        got = _try_react(p, "#candidate-location", CITY, exact=CITY_FULL)
        if got:
            res["answers_used"]["candidate-location"] = got
        else:
            res["unresolved"].append(f"#candidate-location: could not select {CITY_FULL}")
    # resume upload
    try:
        p.locator("#resume").set_input_files(s.resume_pdf, timeout=15000)
        res["answers_used"]["resume"] = Path(s.resume_pdf).name
        time.sleep(1.5)
    except Exception as e:
        res["unresolved"].append(f"#resume: {str(e)[:150]}")
    time.sleep(0.5)
    # custom questions + EEO
    _greenhouse_questions(s, job, jdir, res)
    # education section (some boards require it: #school--0, #degree--0, #discipline--0, #end-year--0)
    try:
        if p.locator("#school--0").count():
            school_val = job.get("school_select_value") or COLLEGE
            deg_val = job.get("degree_select_value") or "Bachelor's Degree"
            disc_val = job.get("discipline_select_value") or FIELD_OF_STUDY
            if school_val:
                got = _try_react(p, "#school--0", school_val, exact=school_val)
                if got:
                    res["answers_used"]["school--0"] = got
            got = _try_react(p, "#degree--0", deg_val, exact=deg_val)
            if got:
                res["answers_used"]["degree--0"] = got
            if disc_val:
                got = _try_react(p, "#discipline--0", disc_val, exact=disc_val)
                if got:
                    res["answers_used"]["discipline--0"] = got
            end_year = job.get("education_end_year") or (EDUCATION_END[:4] if EDUCATION_END else "")
            if p.locator("#end-year--0").count() and end_year:
                set_input(p, "#end-year--0", end_year)
                res["answers_used"]["end-year--0"] = end_year
            res["notes"].append("filled required Greenhouse education section (school/degree/discipline/end year)")
    except Exception as e:
        res["notes"].append(f"education section error: {str(e)[:200]}")
    time.sleep(0.5)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unanswered/invalid required fields: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    click_submit_with_captcha(p, selectors=["button:has-text('Submit application')", "button[type=submit]"], texts=["Submit application"])
    time.sleep(2.5)
    # optional email security code
    try:
        if p.locator("#security-input-0").count():
            otp = fetch_otp(query='from:greenhouse ("security code" OR "verification code") newer_than:1h', tries=5, delay=4)
            if not otp:
                res["blocked_reason"] = "Greenhouse email security code required but not found in Gmail"
                return res
            res["notes"].append(f"Greenhouse 8-char security code {otp['code']} fetched from Gmail")
            code = otp["code"]
            for i, ch in enumerate(code[:8]):
                loc = p.locator(f"#security-input-{i}")
                if loc.count():
                    loc.first.click(timeout=3000)
                    loc.first.fill(ch)
                    time.sleep(0.1)
            time.sleep(0.5)
            click_submit_with_captcha(p, selectors=["button:has-text('Submit application')", "button[type=submit]", "button:has-text('Verify')", "button:has-text('Continue')"], texts=["Submit application", "Verify", "Continue"])
            time.sleep(2)
    except Exception as e:
        res["notes"].append(f"security code handling error: {e}")
    hit = wait_confirmation(p, extra_texts=["application submitted", "thank you for applying", "your application has been submitted", "thank you for your application"], timeout=30000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    res["audit"] = s.audit()
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"url": p.url, "body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["greenhouse"] = h_greenhouse


# ============================================================================
# RECRUITERFLOW (recruiterflow.com/<...>/jobs/<id>)
# ============================================================================
def h_recruiterflow(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(3.0)
    res = result()
    if p.locator("#fileInput").count() == 0:
        for loc in (p.locator("#job-details-apply-now-button"), p.get_by_role("button", name=re.compile("Apply To Job", re.I))):
            try:
                if loc.count() and loc.first.is_visible(timeout=800):
                    loc.first.click(timeout=5000)
                    break
            except Exception:
                continue
        time.sleep(2)
    # resume
    try:
        p.locator("#fileInput").set_input_files(s.resume_pdf, timeout=15000)
        res["answers_used"]["resume"] = Path(s.resume_pdf).name
        time.sleep(3)
    except Exception as e:
        res["unresolved"].append(f"resume: {str(e)[:150]}")
    # basic fields
    for sel, val, key in (
        ("#rf-application-form-first-name", FIRST_NAME, "first_name"),
        ("#rf-application-form-last-name", LAST_NAME, "last_name"),
        ("#rf-application-form-email", EMAIL, "email"),
        ("#user-phone", PHONE_NATIONAL, "phone"),
        ("#rf-application-form-company", CURRENT_COMPANY, "company"),
        ("#rf-application-form-title", CURRENT_TITLE, "title"),
    ):
        try:
            loc = p.locator(sel).first
            if loc.count():
                loc.fill(val)
                loc.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
                res["answers_used"][key] = val
        except Exception as e:
            res["unresolved"].append(f"{sel}: {str(e)[:120]}")
    # currently working in this role
    try:
        cb = p.locator("#data-policy").first
        if cb.count() and not cb.is_checked():
            cb.check(force=True)
            res["answers_used"]["currently_working"] = True
    except Exception as e:
        res["unresolved"].append(f"data-policy: {str(e)[:120]}")
    # start date
    try:
        sd = p.locator(".start-date-picker").first
        if sd.count():
            sd.scroll_into_view_if_needed(timeout=5000)
            sd.click()
            sd.fill(EXPERIENCE_START_DATE)
            sd.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
            time.sleep(0.5)
            val = sd.input_value()
            res["answers_used"]["start_date"] = val or EXPERIENCE_START_DATE
            res["notes"].append(f"start date field value after fill: {val!r}")
    except Exception as e:
        res["unresolved"].append(f"start date: {str(e)[:150]}")
    # any privacy/consent checkbox at bottom
    try:
        consents = p.evaluate("""() => Array.from(document.querySelectorAll('input[type=checkbox]')).filter(cb => cb.id !== 'data-policy').map(cb => ({id: cb.id, name: cb.name, label: (cb.labels && cb.labels[0] ? cb.labels[0].innerText : '').trim().slice(0,200), checked: cb.checked}))""")
        for c in consents:
            if c["id"] and re.search(r"policy|consent|privacy|agree|terms", (c["id"] + " " + c["name"] + " " + c["label"]), re.I):
                if not c["checked"]:
                    p.locator("#" + c["id"]).check(force=True)
                    res["answers_used"][c["id"]] = "checked"
    except Exception:
        pass
    time.sleep(0.5)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unmapped/invalid required fields: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    _solve_around(p, lambda: p.locator("#submit-application-button").first.click(timeout=8000))
    hit = wait_confirmation(p, extra_texts=["application submitted", "thank you for applying", "your application has been submitted", "success"], timeout=30000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"url": p.url, "body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["recruiterflow"] = h_recruiterflow


# ============================================================================
# LEVER (jobs.lever.co)
# ============================================================================
def _lever_questions(p):
    return p.evaluate("""() => Array.from(document.querySelectorAll('.application-question')).map((el, i) => {
        const clone = el.cloneNode(true);
        clone.querySelectorAll('select, input, textarea, button, .dropdown-location, option, .postings-question-tooltip').forEach(n => n.remove());
        let t = (clone.innerText || clone.textContent || '').replace(/✱/g, '').replace(/\\s+/g, ' ').trim();
        const inputs = Array.from(el.querySelectorAll('input:not([type=hidden]), select, textarea')).map(n => ({
            tag: n.tagName.toLowerCase(), type: n.type || '', name: n.name || '', id: n.id || '', req: !!n.required,
            ph: n.placeholder || '', value: n.value || '',
            options: n.tagName === 'SELECT' ? Array.from(n.options).map(o => o.textContent.trim()) : null
        }));
        return {i, text: t.slice(0, 300), cls: el.className, inputs};
    })""")


def h_lever(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(3.0)
    res = result()
    overrides = job.get("custom_answers") or {}
    if p.locator("input[name=name]").count() == 0:
        clicked = False
        for loc in (p.get_by_text("APPLY FOR THIS JOB", exact=False),
                    p.get_by_text("Apply for this job", exact=False),
                    p.locator("a.postings-btn")):
            try:
                if loc.count() and loc.first.is_visible(timeout=800):
                    loc.first.click(timeout=5000); clicked = True; break
            except Exception:
                continue
        if not clicked:
            res["blocked_reason"] = "could not find APPLY FOR THIS JOB"
            return res
        p.wait_for_selector("input[name=name]", timeout=20000)
    time.sleep(1.5)
    # resume
    try:
        rloc = p.locator("input#resume-upload-input, input[type=file][name=resume]").first
        if rloc.count():
            rloc.set_input_files(s.resume_pdf, timeout=15000)
            res["answers_used"]["resume"] = Path(s.resume_pdf).name
            time.sleep(2.5)
    except Exception as e:
        res["unresolved"].append(f"resume: {str(e)[:150]}")
    # standard fields
    for sel, val, key in (
        ("input[name=name]", f"{FIRST_NAME} {LAST_NAME}", "name"),
        ("input[name=email]", EMAIL, "email"),
        ("input[name=phone]", PHONE, "phone"),
        ("input[name=org]", CURRENT_COMPANY, "org"),
        ("input[name='urls[LinkedIn]']", LINKEDIN, "linkedin"),
        ("input[name='urls[Github]']", GITHUB, "github"),
    ):
        try:
            loc = p.locator(sel).first
            if loc.count():
                loc.fill(val)
                loc.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
                res["answers_used"][key] = val
        except Exception as e:
            res["unresolved"].append(f"{sel}: {str(e)[:120]}")
    # location autocomplete
    try:
        locin = p.locator("input#location-input, input[name=location]").first
        if locin.count():
            locin.click(); locin.fill("")
            locin.type(CITY, delay=40)
            time.sleep(2.5)
            # suggestion dropdown: pick the first matching city option with a real click
            opt = p.locator(".dropdown-location").filter(has_text=re.compile(re.escape(CITY), re.I)).first
            if opt.count():
                picked = (opt.inner_text() or "").strip()
                opt.click(timeout=5000)
                time.sleep(1.2)
                res["answers_used"]["location"] = picked
            else:
                res["answers_used"]["location"] = locin.input_value() or CITY
                res["unresolved"].append(f"location suggestion not selected (typed {locin.input_value()!r})")
    except Exception as e:
        res["unresolved"].append(f"location: {str(e)[:150]}")
    # opportunityLocationId select -> first real option
    try:
        sel = p.locator("select[name=opportunityLocationId]").first
        if sel.count():
            opts_list = sel.evaluate("e => Array.from(e.options).map(o => o.textContent.trim())")
            pick = next((o for o in opts_list if o and not o.lower().startswith("select")), None)
            if pick:
                sel.select_option(label=pick)
                res["answers_used"]["opportunityLocationId"] = pick
    except Exception as e:
        res["unresolved"].append(f"opportunityLocationId: {str(e)[:120]}")
    # custom questions
    try:
        qs = _lever_questions(p)
        for q in qs:
            cls = q["cls"] or ""
            if "custom-question" not in cls and not any(x["req"] for x in q["inputs"]):
                continue
            if any("surveysResponses" in (x["name"] or "") for x in q["inputs"]):
                continue  # voluntary demographic survey: leave blank
            qtext = q["text"]
            for inp in q["inputs"]:
                if inp["type"] in ("radio", "checkbox"):
                    continue
                if inp["value"]:
                    continue
                if inp["type"] == "file":
                    continue
                ans = qa_resolve(qtext, inp["type"] or inp["tag"], inp.get("options"), job, job_overrides=overrides)
                if ans["kind"] == "unknown" or ans["value"] in (None, ""):
                    if inp["req"] or "custom-question" in cls:
                        res["unresolved"].append(f"{qtext[:80]} -> {inp['name'] or inp['id']}")
                    continue
                try:
                    if inp["tag"] == "select":
                        chosen = fill_native_select(p, f"select[name='{inp['name']}']", ans, inp.get("options") or [])
                        if chosen is None:
                            res["unresolved"].append(f"{qtext[:80]} -> no option for {ans['value']!r}")
                            continue
                        res["answers_used"][f"Q:{qtext[:60]}"] = chosen
                    else:
                        set_input(p, f"input[name='{inp['name']}'], textarea[name='{inp['name']}']", ans["value"])
                        res["answers_used"][f"Q:{qtext[:60]}"] = ans["value"]
                except Exception as e:
                    res["unresolved"].append(f"{qtext[:80]}: fill error {str(e)[:120]}")
    except Exception as e:
        res["unresolved"].append(f"questions: {str(e)[:200]}")
    time.sleep(0.5)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unanswered/invalid required fields: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    click_submit_with_captcha(p, selectors=["#btn-submit", "button:has-text('SUBMIT APPLICATION')"], texts=["SUBMIT APPLICATION"])
    time.sleep(3)
    hit = wait_confirmation(p, extra_texts=["thanks for applying", "thank you for applying", "your application has been submitted", "application submitted"], timeout=25000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"url": p.url, "body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["lever"] = h_lever


# ============================================================================
# Generic radio group filler (plain inputs, wrappers, shadow DOM)
# ============================================================================
def fill_radio_groups(s, job, skip_names=(), overrides=None, log_prefix="Q"):
    """Fill radio groups (plain inputs, MUI, wrapper roles). Returns (filled, unmatched)."""
    p = s.page
    overrides = overrides if overrides is not None else (job.get("custom_answers") or {})
    groups = p.evaluate(r"""() => {
        const map = {};
        document.querySelectorAll('input[type=radio]').forEach(r => {
            const nm = r.name || '';
            if (!nm || nm.startsWith('surveysResponses')) return;
            let q = '';
            const lab = document.getElementById(nm + '_label') || document.getElementById(nm + '-label');
            if (lab) q = (lab.innerText || lab.textContent || '').trim();
            if (!q) { const fs = r.closest('fieldset'); if (fs) { const lg = fs.querySelector('legend'); if (lg) q = (lg.innerText || '').trim(); } }
            if (!q) { const cont = r.closest('.application-question, .field, [class*=question], [class*=Question]'); if (cont) q = (cont.innerText || '').split('\n')[0].trim().slice(0, 250); }
            if (!q) {
                let n = r;
                for (let i = 0; i < 7 && n; i++) {
                    n = n.parentElement;
                    if (!n) break;
                    const lines = (n.innerText || '').split('\n').map(x => x.trim()).filter(x => x && x !== '*' && x.toLowerCase() !== 'yes' && x.toLowerCase() !== 'no');
                    if (lines.length && lines[0].length > 18) { q = lines[0].slice(0, 250); break; }
                }
            }
            const wrapper = r.closest('[role=radio], label');
            let optText = '';
            if (wrapper) optText = (wrapper.innerText || '').trim();
            if (!optText && r.labels && r.labels[0]) optText = (r.labels[0].innerText || '').trim();
            const fsReq = r.closest('fieldset[required], [aria-required="true"]');
            const qReq = !!(r.required || r.getAttribute('aria-required') === 'true' || fsReq || /\*\s*$/.test(q));
            if (!map[nm]) map[nm] = {name: nm, q: q, options: [], required: qReq};
            else if (qReq) map[nm].required = true;
            map[nm].options.push({id: r.id || null, value: r.value, label: optText.slice(0, 150), wrapperId: wrapper && wrapper.id ? wrapper.id : null, checked: !!r.checked});
        });
        return Object.values(map);
    }""")
    filled, unmatched = {}, []
    for g in groups:
        nm = g["name"]
        if nm in skip_names:
            continue
        q = g["q"]
        labels = [o["label"] for o in g["options"]]
        if not any(labels):
            continue
        cl = [l.strip().lower() for l in labels]
        wants = None
        if set(cl) <= {"yes", "no"} and cl:
            yn = resolve_yesno(q, job, job_overrides=overrides)
            if yn is None:
                ans = qa_resolve(q, "radio", labels, job, job_overrides=overrides)
                if ans["value"] in ("Yes", "No"):
                    yn = ans["value"]
            wants = yn
        if wants is None:
            ans = qa_resolve(q, "radio", labels, job, job_overrides=overrides)
            if ans["kind"] == "decline":
                wants = pick_preferred_or_decline(labels, ans.get("value"), ans.get("fallback"))
            elif ans["value"] not in (None, ""):
                wants = pick_option(labels, ans["value"], ans["kind"] if ans["kind"] in ("yesno", "number", "option") else "option")
                if wants is None and str(ans["value"]).lower() in ("yes", "no"):
                    wants = pick_option(labels, ans["value"], "yesno")
        if not wants:
            if len(labels) and any(o["checked"] for o in g["options"]):
                continue
            if g.get("required"):
                unmatched.append({"name": nm, "question": q, "options": labels})
            continue
        clicked = None
        for o in g["options"]:
            if (o["label"] or "").strip().lower() == str(wants).strip().lower():
                ok = p.evaluate(r"""([nm, label]) => {
                    const inputs = Array.from(document.querySelectorAll('input[type=radio]')).filter(r => r.name === nm);
                    const target = inputs.find(r => {
                        const l = r.labels && r.labels[0] ? r.labels[0].innerText.trim() : (r.closest('label') ? r.closest('label').innerText.trim() : '');
                        return l.toLowerCase() === label.toLowerCase();
                    });
                    if (!target) return false;
                    target.click();
                    return true;
                }""", [nm, o["label"]])
                if not ok and (o["wrapperId"] or o["id"]):
                    p.evaluate("""(id) => { const e = document.getElementById(id); if (e) e.click(); }""", o["wrapperId"] or o["id"])
                    ok = True
                if ok:
                    clicked = o["label"]
                break
        if clicked:
            filled[f"{log_prefix}:{q[:60]}"] = clicked
            time.sleep(0.15)
        else:
            unmatched.append({"name": nm, "question": q, "options": labels, "why": "click failed"})
    return filled, unmatched


# ============================================================================
# AWSM Job Openings / WP Job Openings plugin (e.g. gravitas.ai, esuccess.ai)
# ============================================================================
def h_awsm(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(3.0)
    res = result()
    if p.locator("#awsm-applicant-name").count() == 0:
        res["blocked_reason"] = "application form (#awsm-applicant-name) not found on page"
        return res
    overrides = job.get("custom_answers") or {}
    bio = None
    for pat, val in overrides.items():
        if pat in ("bio", "cover_letter") and isinstance(val, dict):
            bio = val.get("value")
    if bio is None:
        bio = BIO
    for sel, val, key in (
        ("#awsm-applicant-name", f"{FIRST_NAME} {LAST_NAME}", "name"),
        ("#awsm-applicant-email", EMAIL, "email"),
        ("#awsm-applicant-phone", PHONE, "phone"),
        ("#awsm-cover-letter", bio, "bio"),
    ):
        try:
            loc = p.locator(sel).first
            if loc.count():
                loc.fill(val)
                loc.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
                res["answers_used"][key] = (val[:80] + "...") if len(val) > 80 else val
        except Exception as e:
            res["unresolved"].append(f"{sel}: {str(e)[:120]}")
    try:
        p.locator("#awsm-application-file").set_input_files(s.resume_pdf, timeout=15000)
        res["answers_used"]["resume"] = Path(s.resume_pdf).name
        time.sleep(1.5)
    except Exception as e:
        res["unresolved"].append(f"resume: {str(e)[:150]}")
    try:
        cb = p.locator("#awsm_form_privacy_policy").first
        if cb.count() and not cb.is_checked():
            cb.check(force=True)
            res["answers_used"]["privacy_policy"] = "checked"
            res["notes"].append("checked required privacy-policy agreement checkbox")
    except Exception as e:
        res["unresolved"].append(f"privacy checkbox: {str(e)[:150]}")
    time.sleep(0.5)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unmapped/invalid required fields: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    hit = submit_with_captcha(p, selectors=["#awsm-application-submit-btn", "button:has-text('Submit')", "input[type=submit]"], texts=["Submit"],
                               extra_texts=["thank you for your application", "application submitted", "successfully submitted", "thank you for submitting your application"], timeout=30000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"url": p.url, "body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["wpjobopenings"] = h_awsm


# ============================================================================
# TRAKSTAR HIRE (*.hire.trakstar.com)
# ============================================================================
def h_trakstar(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(3.0)
    res = result()
    try:
        needs_open = p.locator("#id_candidate_first_name").count() == 0 or not p.locator("#id_candidate_first_name").first.is_visible(timeout=500)
    except Exception:
        needs_open = True
    if needs_open:
        for loc in (p.locator("a.btn-apply").filter(has_text=re.compile("Apply", re.I)),
                    p.get_by_text("Apply for this Job", exact=False), p.get_by_text("Apply", exact=True),
                    p.get_by_role("button", name=re.compile("Apply", re.I))):
            try:
                if loc.count() and loc.first.is_visible(timeout=800):
                    loc.first.click(timeout=5000)
                    break
            except Exception:
                continue
        time.sleep(3)
    if p.locator("#id_candidate_first_name").count() == 0:
        res["blocked_reason"] = "Trakstar application form not found"
        return res
    for sel, val, key in (
        ("#id_candidate_first_name", FIRST_NAME, "first_name"),
        ("#id_candidate_last_name", LAST_NAME, "last_name"),
        ("#id_candidate_email", EMAIL, "email"),
        ("#id_candidate_phone", PHONE, "phone"),
        ("#id_linkedin_profile", LINKEDIN, "linkedin"),
        ("#id_github_profile", GITHUB, "github"),
    ):
        try:
            loc = p.locator(sel).first
            if loc.count():
                loc.fill(val)
                loc.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
                res["answers_used"][key] = val
        except Exception as e:
            res["unresolved"].append(f"{sel}: {str(e)[:120]}")
    try:
        p.locator("#id_resume").set_input_files(s.resume_pdf, timeout=15000)
        res["answers_used"]["resume"] = Path(s.resume_pdf).name
        time.sleep(1.5)
    except Exception as e:
        res["unresolved"].append(f"resume: {str(e)[:150]}")
    # custom questions
    qr = fill_questions(s, job, jdir, skip_ids={"id_candidate_first_name", "id_candidate_last_name", "id_candidate_email", "id_candidate_phone", "id_linkedin_profile", "id_github_profile"})
    res["answers_used"].update(qr["filled"])
    for u in qr["unmatched"]:
        res["unresolved"].append(f"{u['selector']}: {u['question']}")
    rf, ru = fill_radio_groups(s, job)
    res["answers_used"].update(rf)
    for u in ru:
        res["unresolved"].append(f"radio {u['name']}: {u['question']}")
    time.sleep(0.5)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unmapped/invalid required fields: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    hit = submit_with_captcha(p, selectors=["#input_application_form_submit", "input[type=submit]", "button:has-text('Submit')"], texts=["Submit"],
                               extra_texts=["application has been submitted successfully", "application submitted", "thank you for applying"], timeout=30000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"url": p.url, "body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["trakstar"] = h_trakstar


# ============================================================================
# MANATAL (careers-page.com)
# ============================================================================
def _fill_ph(p, ph_substr, value, used, tag="input"):
    loc = p.locator(f'{tag}[placeholder*="{ph_substr}"]').first
    if loc.count() == 0:
        return False
    loc.scroll_into_view_if_needed(timeout=5000)
    loc.click(timeout=5000)
    loc.fill("")
    loc.fill(str(value))
    loc.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
    used[ph_substr] = str(value)[:100]
    time.sleep(0.15)
    return True


def h_manatal(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(3.0)
    res = result()
    overrides = job.get("custom_answers") or {}
    if p.locator("#submit-id-submit").count() == 0:
        loc = p.get_by_role("button", name=re.compile("Apply for Position", re.I))
        if loc.count():
            loc.first.click(timeout=5000)
            time.sleep(3)
        else:
            res["blocked_reason"] = "Apply for Position button not found"
            return res
    used = res["answers_used"]
    _fill_ph(p, "Full Name", f"{FIRST_NAME} {LAST_NAME}", used)
    _fill_ph(p, "Email", EMAIL, used)
    _fill_ph(p, "Phone", PHONE, used)
    _fill_ph(p, "Current Job Location", f"{CITY}, {STATE}, {COUNTRY}", used)
    _fill_ph(p, "Current Location", f"{CITY}, {STATE}, {COUNTRY}", used)
    if LOCATION_PREFERENCE:
        _fill_ph(p, "Location Preference", LOCATION_PREFERENCE, used)
    _fill_ph(p, "Linkedin Profile URL", LINKEDIN, used)
    _fill_ph(p, "Highest Qualification", DEGREE, used)
    _fill_ph(p, "Job Title", CURRENT_TITLE, used)
    _fill_ph(p, "Experience in Years", TOTAL_EXPERIENCE_YEARS, used)
    _fill_ph(p, "Notice Period", f"{NOTICE_DAYS} days", used)
    _fill_ph(p, "Current CTC", CURRENT_CTC, used)
    _fill_ph(p, "Fixed Component of Current CTC", CURRENT_CTC, used)
    _fill_ph(p, "Expected CTC", EXPECTED_CTC, used)
    _fill_ph(p, "Fixed Component of Expected CTC", EXPECTED_CTC, used)
    _fill_ph(p, "Date of Birth", DOB, used)
    if SKILLS_SUMMARY:
        _fill_ph(p, "Skills", SKILLS_SUMMARY, used, tag="textarea")
    # select-based fields (Experience dropdown, Notice period, currencies, frequency)
    try:
        opts_used = p.evaluate("""() => {
            const out = {};
            document.querySelectorAll('form select').forEach(sel => {
                const key = sel.id || sel.name;
                const first = (sel.options[0] || {}).textContent || '';
                out[key] = {options: Array.from(sel.options).map(o => o.textContent.trim()), selected: sel.options[sel.selectedIndex] ? sel.options[sel.selectedIndex].textContent.trim() : '', ph: first};
            });
            return out;
        }""")
        for key, info in opts_used.items():
            options = info["options"]
            cur = info["selected"]
            target = None
            if re.search(r"experience", info["ph"] + " " + key, re.I) or "Year" in info["ph"]:
                target = pick_option(options, TOTAL_EXPERIENCE_YEARS, "number") or (f"{TOTAL_EXPERIENCE_YEARS}+ year" if f"{TOTAL_EXPERIENCE_YEARS}+ year" in options else None)
            elif re.search(r"notice", info["ph"] + " " + key, re.I) or any(f"{NOTICE_DAYS} days" in o for o in options):
                if any(f"{NOTICE_DAYS} days" == o for o in options):
                    target = f"{NOTICE_DAYS} days"
                elif any(str(NOTICE_DAYS) in o and "day" in o.lower() for o in options):
                    target = next(o for o in options if str(NOTICE_DAYS) in o and "day" in o.lower())
            elif "currency" in key.lower() or any(CURRENCY_NAME == o for o in options):
                if CURRENCY_NAME in options:
                    target = CURRENCY_NAME
            elif "frequency" in key.lower() or any(o == "Yearly" for o in options):
                if "Yearly" in options:
                    target = "Yearly"
            if target and target != cur:
                p.locator(f'select#{key}' if p.locator(f'select#{key}').count() else f'select[name="{key}"]').first.select_option(label=target)
                res["answers_used"][f"select:{key}"] = target
                time.sleep(0.15)
    except Exception as e:
        res["unresolved"].append(f"selects: {str(e)[:200]}")
    # radio groups (question text comes from the preceding label in the Manatal form)
    try:
        rinfo = p.evaluate("""() => {
            const groups = {};
            document.querySelectorAll('input[type=radio]').forEach(r => {
                const nm = r.name;
                if (!groups[nm]) {
                    // find question text: nearest text label before the options
                    let cont = r.closest('div');
                    let n = cont;
                    for (let i = 0; i < 5 && n; i++) {
                        const t = (n.innerText || '').trim();
                        if (t.length > 20 && !/^Yes$/i.test(t)) break;
                        n = n.parentElement;
                    }
                    const txt = n ? (n.innerText || '').split('\\n')[0].trim() : '';
                    groups[nm] = {name: nm, q: txt, options: []};
                }
                const lab = r.labels && r.labels[0] ? r.labels[0].innerText.trim() : (r.closest('label') ? r.closest('label').innerText.trim() : r.value);
                groups[nm].options.push({value: r.value, label: lab, id: r.id || null, checked: r.checked});
            });
            return Object.values(groups);
        }""")
        for g in rinfo:
            q = g["q"]
            labels = [o["label"] for o in g["options"]]
            ans = qa_resolve(q, "radio", labels, job, job_overrides=overrides)
            want = pick_preferred_or_decline(labels, ans.get("value"), ans.get("fallback")) if ans["kind"] == "decline" else None
            if want is None and ans["kind"] != "unknown" and ans["value"] not in (None, ""):
                want = pick_option(labels, ans["value"], ans["kind"] if ans["kind"] in ("yesno", "number", "option") else "option")
            if want is None:
                res["unresolved"].append(f"radio: {q[:120]} (options {labels})")
                continue
            for o in g["options"]:
                if (o["label"] or "").strip().lower() == want.strip().lower():
                    if not o["checked"]:
                        p.evaluate("""(id) => { const e = document.getElementById(id); if (e) e.click(); }""", o["id"])
                    res["answers_used"][f"radio:{q[:60]}"] = o["label"]
                    time.sleep(0.15)
                    break
    except Exception as e:
        res["unresolved"].append(f"radios: {str(e)[:200]}")
    # resume upload
    try:
        fin = p.locator('input[type=file]').first
        fin.set_input_files(s.resume_pdf, timeout=15000)
        res["answers_used"]["resume"] = Path(s.resume_pdf).name
        time.sleep(1.5)
    except Exception as e:
        res["unresolved"].append(f"resume: {str(e)[:150]}")
    # terms checkbox (default checked; ensure)
    try:
        cb = p.locator('input[name="terms_and_condition"]').first
        if cb.count() and not cb.is_checked():
            cb.check(force=True)
        res["answers_used"]["terms"] = "checked"
    except Exception as e:
        res["unresolved"].append(f"terms: {str(e)[:120]}")
    # required-field validation using the form's own '*' list (Manatal has no html required attrs)
    time.sleep(0.5)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unanswered: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    hit = submit_with_captcha(p, selectors=["#submit-id-submit", "button:has-text('Apply')"], texts=["Apply"],
                               extra_texts=["your application has been submitted", "thank you for applying", "application submitted", "your application was successfully submitted"], timeout=30000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"url": p.url, "body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["manatal"] = h_manatal


# ============================================================================
# GREYTHR (*.greythr.com)
# ============================================================================
def h_greythr(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(4.0)
    res = result()
    def vv(name):
        return f'input[data-vv-as="{name}"]'
    for name, val, key in (
        ("First Name", FIRST_NAME, "First Name"),
        ("Last Name", LAST_NAME, "Last Name"),
        ("Email ID", EMAIL, "Email ID"),
        ("Experience", TOTAL_EXPERIENCE_YEARS, "Experience"),
        ("Phone Number", PHONE_NATIONAL, "Phone Number"),
        ("Current CTC?", CURRENT_CTC, "Current CTC?"),
        ("Expected CTC?", EXPECTED_CTC, "Expected CTC?"),
    ):
        try:
            loc = p.locator(vv(name)).first
            if loc.count():
                loc.scroll_into_view_if_needed(timeout=5000)
                loc.fill(val)
                loc.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
                res["answers_used"][key] = val
        except Exception as e:
            res["unresolved"].append(f"{name}: {str(e)[:120]}")
    # current city dropdown
    try:
        search = p.locator("input.search").first
        if search.count():
            search.scroll_into_view_if_needed(timeout=5000)
            search.click()
            search.type(CITY, delay=40)
            time.sleep(1.8)
            opt = p.locator(".dropdown.location .menu .item, .menu .item").filter(has_text=re.compile("^" + CITY + r"$", re.I)).first
            if opt.count():
                opt.click(timeout=5000)
                res["answers_used"]["Current City"] = CITY
            else:
                res["unresolved"].append(f"Current City: no {CITY} option")
            time.sleep(0.5)
    except Exception as e:
        res["unresolved"].append(f"Current City: {str(e)[:150]}")
    # resume
    try:
        fin = p.locator('input[type=file][data-vv-as="Resume"]')
        if fin.count() == 0:
            fin = p.locator("form input[type=file]").first
        fin.set_input_files(s.resume_pdf, timeout=15000)
        res["answers_used"]["resume"] = Path(s.resume_pdf).name
        time.sleep(1.5)
    except Exception as e:
        res["unresolved"].append(f"resume: {str(e)[:150]}")
    # terms checkbox (hidden native input)
    try:
        checked = p.evaluate("""() => { const cb = document.querySelector('input[name=tnc]'); if (!cb) return null; if (!cb.checked) cb.click(); return cb.checked; }""")
        if checked:
            res["answers_used"]["tnc"] = "checked"
    except Exception as e:
        res["unresolved"].append(f"tnc: {str(e)[:120]}")
    # academic scores (from profile/answer-bank.json -> academic_scores)
    for name, val in (("What is your 10th score?", SSC_SCORE), ("What is your 12th score?", HSC_SCORE),
                       ("What is your Graduation score?", GRADUATION_SCORE)):
        loc = p.locator(vv(name)).first
        if loc.count():
            cur = loc.input_value()
            if not str(cur).strip():
                if val:
                    try:
                        loc.scroll_into_view_if_needed(timeout=5000)
                        loc.fill(val)
                        loc.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
                        res["answers_used"][name] = val
                    except Exception as e:
                        res["unresolved"].append(f"{name}: {str(e)[:120]}")
                elif pending_score_is_required(job, name):
                    res["unresolved"].append(f"required academic score missing from answer bank: {name}")
                else:
                    res["notes"].append(f"left optional field blank: {name}")
    time.sleep(0.5)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unanswered: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    hit = submit_with_captcha(p, selectors=["button:has-text('Submit Application')", "button[type=submit]"], texts=["Submit Application"],
                               extra_texts=["application submitted", "thank you for applying", "thank you for your application", "successfully submitted"], timeout=30000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"url": p.url, "body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        errs = []
        try:
            errs = p.evaluate("() => Array.from(document.querySelectorAll('.error, [class*=error], .help-block, [class*=validation]')).filter(e => e.offsetParent !== null).map(e => (e.innerText || '').trim()).filter(Boolean).slice(0, 20)")
        except Exception:
            pass
        res["blocked_reason"] = "submitted but no confirmation text detected" + (("; validation errors: " + "; ".join(errs)) if errs else "")
    return res


def pending_score_is_required(job, name):
    # GreytHR marks required fields server-side; can be overridden per job to test the form
    return bool(job.get("greythr_scores_required", True))


HANDLERS["greythr"] = h_greythr


# ============================================================================
# RECRUITEE (careers.<company>.com/o/<job-slug>, /c/new is the form)
# ============================================================================
def h_recruitee(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(3.0)
    res = result()
    overrides = job.get("custom_answers") or {}
    # cookies: agree to necessary only
    for t in ("Agree to necessary", "Accept necessary", "Agree to all"):
        loc = p.get_by_role("button", name=t, exact=True)
        try:
            if loc.count() and loc.first.is_visible(timeout=500):
                loc.first.click(timeout=3000)
                time.sleep(1)
                break
        except Exception:
            pass
    def _form_visible():
        try:
            loc = p.locator('input[name="candidate.name"]')
            return loc.count() > 0 and loc.first.is_visible(timeout=500)
        except Exception:
            return False
    if not _form_visible():
        # Recruitee serves the form at <job url>/c/new
        base = (job.get("apply_url") or job["url"]).rstrip("/")
        try:
            s.goto(base + "/c/new")
            s.settle(2.5)
        except Exception:
            pass
    if not _form_visible():
        for loc in (p.get_by_role("button", name=re.compile("^Apply$", re.I)),
                    p.get_by_role("link", name=re.compile("^Apply$", re.I)),
                    p.get_by_text("Apply for this job", exact=False)):
            try:
                if loc.count() and loc.first.is_visible(timeout=800):
                    loc.first.click(timeout=5000)
                    time.sleep(3)
                    break
            except Exception:
                continue
    if not _form_visible():
        res["blocked_reason"] = "Recruitee application form not found"
        return res
    # fixed fields
    for sel, val, key in (
        ('input[name="candidate.name"]', f"{FIRST_NAME} {LAST_NAME}", "name"),
        ('input[name="candidate.email"]', EMAIL, "email"),
        ('input[name="candidate.phone"]', PHONE, "phone"),
    ):
        try:
            set_input(p, sel, val)
            res["answers_used"][key] = val
        except Exception as e:
            res["unresolved"].append(f"{sel}: {str(e)[:120]}")
    # resume
    try:
        p.locator('input[name="candidate.cv"]').set_input_files(s.resume_pdf, timeout=15000)
        res["answers_used"]["resume"] = Path(s.resume_pdf).name
        time.sleep(1.5)
    except Exception as e:
        res["unresolved"].append(f"resume: {str(e)[:150]}")
    # custom text questions (candidate.openQuestionAnswers.*)
    try:
        qs = p.evaluate(r"""() => Array.from(document.querySelectorAll('input[type=text], textarea')).filter(e => (e.name || '').startsWith('candidate.openQuestionAnswers.')).map(e => {
            let lab = '';
            if (e.id) { const l = document.querySelector(`label[for="${e.id}"]`); if (l) lab = l.innerText.trim(); }
            if (!lab) { const l = e.closest('label'); if (l) lab = l.innerText.trim(); }
            return {name: e.name, id: e.id, type: e.type, req: e.required, label: lab.replace(/\u00a0/g, ' ').trim().slice(0, 300)};
        })""")
        for q in qs:
            if not q["req"] and not q["label"]:
                continue
            ans = qa_resolve(q["label"], q["type"], None, job, job_overrides=overrides)
            if ans["kind"] == "unknown" or ans["value"] in (None, ""):
                if q["req"]:
                    res["unresolved"].append(f'{q["label"]} -> {q["name"]}')
                continue
            try:
                set_input(p, f'[name="{q["name"]}"]', ans["value"])
                res["answers_used"][f"Q:{q['label'][:60]}"] = ans["value"]
            except Exception as e:
                res["unresolved"].append(f'{q["label"]}: {str(e)[:120]}')
    except Exception as e:
        res["unresolved"].append(f"custom questions: {str(e)[:200]}")
    # radio questions
    rf, ru = fill_radio_groups(s, job)
    res["answers_used"].update(rf)
    for u in ru:
        res["unresolved"].append(f"radio {u['name']}: {u['question']} (options {u['options']})")
    # privacy consent checkbox (often a visually hidden native input + custom label)
    try:
        checked = p.evaluate("""() => {
            const cb = document.querySelector('input[name="candidate.agreements.0.consent"]');
            if (!cb) return null;
            if (!cb.checked) cb.click();
            return cb.checked;
        }""")
        if checked is False:
            lab = p.locator('label:has-text("I agree to the Privacy Policy")').first
            if lab.count():
                lab.click(timeout=3000)
                checked = True
        if checked:
            res["answers_used"]["privacy_consent"] = "checked"
            res["notes"].append("ticked required 'I agree to the Privacy Policy' checkbox")
        else:
            res["unresolved"].append("privacy consent checkbox could not be ticked")
    except Exception as e:
        res["unresolved"].append(f"privacy consent: {str(e)[:120]}")
    time.sleep(0.5)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unresolved: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    hit = submit_with_captcha(p, selectors=["button[type=submit]:has-text('Send')", "button:has-text('Send')", "button[type=submit]"], texts=["Send"],
                               extra_texts=["thank you for your application", "application has been sent", "your application has been submitted", "application sent", "thank you for applying"], timeout=30000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"url": p.url, "body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["recruitee"] = h_recruitee


# ============================================================================
# TEAMTAILOR (careers.<company>.com/jobs/<id>, modal application form)
# ============================================================================
def h_teamtailor(s, job, jdir, opts):
    p = s.page
    s.goto(job["url"])
    s.settle(3.0)
    res = result()
    for t in ("Decline all non-necessary cookies", "Decline all cookies", "Accept all cookies"):
        loc = p.get_by_role("button", name=t)
        try:
            if loc.count() and loc.first.is_visible(timeout=500):
                loc.first.click(timeout=2500)
                time.sleep(0.8)
                break
        except Exception:
            pass
    if p.locator("#candidate_first_name").count() == 0:
        loc = p.get_by_text("Apply for this job", exact=True)
        if loc.count() == 0:
            loc = p.get_by_role("button", name=re.compile("Apply for this job", re.I))
        if loc.count() == 0:
            res["blocked_reason"] = "Apply for this job button not found"
            return res
        loc.first.click(timeout=5000)
        p.wait_for_selector("#candidate_first_name", state="attached", timeout=15000)
        time.sleep(1.5)
    for sel, val, key in (
        ("#candidate_first_name", FIRST_NAME, "first_name"),
        ("#candidate_last_name", LAST_NAME, "last_name"),
        ("#candidate_email", EMAIL, "email"),
    ):
        try:
            set_input(p, sel, val)
            res["answers_used"][key] = val
        except Exception as e:
            res["unresolved"].append(f"{sel}: {str(e)[:150]}")
    try:
        ph = p.locator("#candidate_phone").first
        ph.scroll_into_view_if_needed(timeout=4000)
        ph.fill(PHONE_NATIONAL)
        ph.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
        res["answers_used"]["phone"] = PHONE_NATIONAL
    except Exception as e:
        res["unresolved"].append(f"phone: {str(e)[:150]}")
    try:
        p.locator("#candidate_resume_remote_url").set_input_files(s.resume_pdf, timeout=15000)
        res["answers_used"]["resume"] = Path(s.resume_pdf).name
        time.sleep(2.0)
    except Exception as e:
        res["unresolved"].append(f"resume: {str(e)[:200]}")
    # optional cover letter text
    cl = job.get("cover_letter_text")
    if cl:
        try:
            set_input(p, "#candidate_job_applications_attributes_0_cover_letter", cl)
            res["answers_used"]["cover_letter"] = cl[:80]
        except Exception:
            pass
    # custom questions
    qr = fill_questions(s, job, jdir, skip_ids={"candidate_first_name", "candidate_last_name", "candidate_email", "candidate_phone", "candidate_job_applications_attributes_0_cover_letter"})
    res["answers_used"].update(qr["filled"])
    for u in qr["unmatched"]:
        res["unresolved"].append(f"{u['selector']}: {u['question']}")
    rf, ru = fill_radio_groups(s, job)
    res["answers_used"].update(rf)
    for u in ru:
        res["unresolved"].append(f"radio {u['name']}: {u['question']}")
    time.sleep(0.5)
    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    res["ready"] = len(res["unresolved"]) == 0
    if not res["ready"]:
        res["blocked_reason"] = "unresolved: " + "; ".join(res["unresolved"])
        return res
    if not opts.get("submit"):
        return res
    hit = submit_with_captcha(p, selectors=["input[name=commit]", "input[type=submit]"], texts=["Submit application", "Send"],
                               extra_texts=["thank you for your application", "application submitted", "thank you for applying", "your application has been received"], timeout=30000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"url": p.url, "body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["teamtailor"] = h_teamtailor


# ============================================================================
# NAUKRI (www.naukri.com)
# ============================================================================
def _naukri_job_id(url, jobapi=None):
    if isinstance(jobapi, dict):
        jd = jobapi.get("jobDetails") or {}
        if jd.get("jobId"):
            return str(jd["jobId"])
    m = re.search(r"-(\d{8,14})(?:[/?#]|$)", str(url or ""))
    if m:
        return m.group(1)
    m = re.search(r"[?&]jobId=(\d+)", str(url or ""), re.I)
    return m.group(1) if m else None


def _naukri_parse_save_apply_resp(url, job_id=None):
    """Parse multiApplyResp JSON from a /myapply/saveApply redirect URL."""
    from urllib.parse import urlsplit, parse_qs
    raw = None
    try:
        qs = parse_qs(urlsplit(str(url or "")).query)
        vals = qs.get("multiApplyResp") or []
        if vals:
            raw = json.loads(vals[0])
    except Exception:
        return None, None
    if not isinstance(raw, dict):
        return None, raw
    if job_id is not None and str(job_id) in raw:
        return raw[str(job_id)], raw
    if len(raw) == 1:
        return next(iter(raw.values())), raw
    return None, raw


def _naukri_gate_from_state(url, body, jobapi=None, jobapi_status=None, has_apply=False,
                            has_company_site=False, has_already_applied=False,
                            apply_text="", has_recaptcha_iframe=False):
    """Pure gate classifier for Naukri job pages (testable without a browser)."""
    bl = (body or "").lower()
    if (
        "let us know you're human" in bl
        or "recaptcha required" in bl
        or has_recaptcha_iframe
        or (jobapi_status == 406 and ("recaptcha" in bl or (isinstance(jobapi, dict) and "recaptcha" in str(jobapi.get("message") or "").lower())))
    ):
        return f"Naukri reCAPTCHA gate at {url}"
    if any(m in bl for m in (
        "this job has expired", "job you are looking for is not available",
        "no longer accepting applications", "this job is closed",
    )):
        return f"Naukri job expired/closed at {url}"
    if has_already_applied or (has_apply and (apply_text or "").strip().lower() == "applied"):
        return f"already applied on Naukri at {url}"
    if (isinstance(jobapi, dict) and jobapi.get("loggedIn") is False) or (
        not has_apply and any(m in bl for m in ("login to apply", "register to apply"))
    ):
        return f"Naukri sign-in required at {url}"
    if has_company_site and not has_apply:
        return f"external company site apply required on Naukri at {url}"
    if not has_apply:
        if isinstance(jobapi, dict) and (jobapi.get("jobDetails") or {}).get("hideApplyButton"):
            return f"Naukri apply button hidden at {url}"
        return f"Naukri #apply-button not found at {url}"
    return None


def _naukri_page_state(p):
    return p.evaluate(r"""() => {
      const vis = el => {
        if (!el) return false;
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
      };
      const applyBtns = Array.from(document.querySelectorAll('#apply-button, button.apply-button')).filter(vis);
      const compBtns = Array.from(document.querySelectorAll('#company-site-button, button[id*="company-site" i]')).filter(vis);
      const already = Array.from(document.querySelectorAll('#already-applied')).filter(vis);
      const recaptcha = Array.from(document.querySelectorAll('iframe[src*="recaptcha"], iframe[title*="recaptcha" i]')).some(vis);
      const loginBtns = Array.from(document.querySelectorAll('#login-apply-button, button[id*="login-apply" i]')).filter(vis);
      return {
        has_apply: applyBtns.length > 0,
        apply_text: applyBtns.length ? (applyBtns[0].innerText || '').trim() : '',
        has_company_site: compBtns.length > 0,
        company_site_href: compBtns.length ? (compBtns[0].getAttribute('href') || compBtns[0].getAttribute('data-url') || '') : '',
        has_already_applied: already.length > 0,
        has_login_btn: loginBtns.length > 0,
        has_recaptcha_iframe: recaptcha,
        body: document.body ? document.body.innerText : '',
      };
    }""")


def _naukri_drawer_visible(p):
    return p.evaluate(r"""() => {
      const els = Array.from(document.querySelectorAll('.chatbot_DrawerContentWrapper, .chatbot_Drawer, ._chatBotContainer'));
      return els.some(el => {
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
      });
    }""")


def _naukri_drawer_turn(p):
    """Inspect the latest question and input widget inside the Naukri chatbot drawer."""
    return p.evaluate(r"""() => {
      const root = document.querySelector('.chatbot_DrawerContentWrapper') || document.querySelector('._chatBotContainer');
      if (!root) return null;
      const botNodes = Array.from(root.querySelectorAll('.botMsg, .botItem, [class*="botMsg"]'))
        .map(el => (el.innerText || '').trim())
        .filter(t => t
          && !/^hi\b.*thank you for showing interest/i.test(t)
          && !/kindly answer all the recruiter'?s questions/i.test(t)
          && !/^thank(s| you)\b/i.test(t));
      const question = botNodes.length ? botNodes[botNodes.length - 1] : '';
      const radios = Array.from(root.querySelectorAll('input.ssrc__radio, input[type="radio"]')).map(el => {
        let label = '';
        if (el.id) {
          const lab = root.querySelector('label[for="' + el.id.replace(/"/g, '\\"') + '"]');
          if (lab) label = (lab.innerText || '').trim();
        }
        if (!label && el.labels && el.labels[0]) label = (el.labels[0].innerText || '').trim();
        if (!label) label = (el.value || '').trim();
        return {id: el.id || '', value: el.value || '', label: label, checked: !!el.checked};
      });
      const checkboxes = Array.from(root.querySelectorAll('input[type="checkbox"]')).map(el => {
        let label = '';
        if (el.id) {
          const lab = root.querySelector('label[for="' + el.id.replace(/"/g, '\\"') + '"]');
          if (lab) label = (lab.innerText || '').trim();
        }
        if (!label && el.labels && el.labels[0]) label = (el.labels[0].innerText || '').trim();
        if (!label) label = (el.value || '').trim();
        return {id: el.id || '', value: el.value || '', label: label, checked: !!el.checked};
      });
      const textEl = root.querySelector('div[id^="userInput__"], [contenteditable="true"], textarea, input[type="text"]');
      const skipBtn = Array.from(root.querySelectorAll('button, a, span')).find(el => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && /^skip(\s+this\s+question)?$/i.test((el.innerText || '').trim());
      });
      const sendBtn = root.querySelector('.sendMsg');
      return {
        question: question,
        bot_count: botNodes.length,
        radios: radios,
        checkboxes: checkboxes,
        has_text: !!textEl,
        text_id: textEl ? (textEl.id || '') : '',
        has_skip: !!skipBtn,
        has_send: !!sendBtn,
        send_disabled: sendBtn ? (sendBtn.className || '').includes('disabled') : true,
      };
    }""")


def _naukri_click_send(p):
    btn = p.locator('.chatbot_DrawerContentWrapper .sendMsg, ._chatBotContainer .sendMsg').first
    if not btn.count():
        return False
    for _ in range(15):
        cls = btn.get_attribute("class") or ""
        if "disabled" not in cls:
            break
        time.sleep(0.2)
    if "disabled" in (btn.get_attribute("class") or ""):
        return False
    try:
        btn.click(timeout=5000)
    except Exception:
        btn.evaluate("el => el.click()")
    return True


def _naukri_handle_chatbot(s, job, jdir, res, max_turns=16):
    """Answer Naukri's pre-apply chatbot drawer honestly using qa.py + custom_answers."""
    p = s.page
    overrides = job.get("custom_answers") or {}
    seen = set()
    qa_log = []
    for _ in range(max_turns):
        if not _naukri_drawer_visible(p):
            break
        if "/myapply/saveapply" in (p.url or "").lower():
            break
        turn = _naukri_drawer_turn(p)
        if not turn:
            break
        q = (turn.get("question") or "").strip()
        if not q:
            # The drawer can render the greeting before the first question arrives.
            for _ in range(12):
                time.sleep(0.6)
                turn = _naukri_drawer_turn(p)
                q = (turn.get("question") or "").strip() if turn else ""
                if q:
                    break
            if not q:
                return True, qa_log
        turn_key = (turn.get("bot_count"), q)
        if turn_key in seen:
            time.sleep(0.8)
            turn = _naukri_drawer_turn(p)
            q = (turn.get("question") or "").strip() if turn else ""
            if not q or (turn.get("bot_count"), q) in seen:
                break
            turn_key = (turn.get("bot_count"), q)
        seen.add(turn_key)

        radios = turn.get("radios") or []
        checkboxes = turn.get("checkboxes") or []
        if radios:
            opts = [r["label"] for r in radios if r.get("label")]
            cl = [o.strip().lower() for o in opts]
            chosen = None
            if set(cl) <= {"yes", "no", "skip"} and {"yes", "no"} <= set(cl):
                yn = resolve_yesno(q, job, job_overrides=overrides)
                if yn:
                    chosen = pick_option(opts, yn, "yesno")
            if chosen is None:
                ans = qa_resolve(q, "radio", opts, job, job_overrides=overrides)
                if ans["kind"] == "decline":
                    chosen = pick_preferred_or_decline(opts, ans.get("value"), ans.get("fallback"))
                elif ans["value"] not in (None, ""):
                    chosen = pick_option(opts, ans["value"], ans["kind"] if ans["kind"] in ("yesno", "number", "option") else "option")
            if chosen is None:
                if any(o.strip().lower() == "skip" for o in opts) or turn.get("has_skip"):
                    skip_r = next((r for r in radios if r["label"].strip().lower() == "skip"), None)
                    if skip_r and skip_r.get("id"):
                        p.evaluate("""(id) => { const el = document.getElementById(id); if (el) el.click(); }""", skip_r["id"])
                        _naukri_click_send(p)
                    else:
                        p.evaluate(r"""() => {
                          const root = document.querySelector('.chatbot_DrawerContentWrapper, ._chatBotContainer');
                          const b = root && Array.from(root.querySelectorAll('button, a, span')).find(el => /^skip(\s+this\s+question)?$/i.test((el.innerText || '').trim()));
                          if (b) b.click();
                        }""")
                    res["notes"].append(f"Naukri chatbot skipped optional question: {q}")
                    qa_log.append({"question": q, "answer": "SKIP", "options": opts})
                    time.sleep(1.0)
                    continue
                res["unresolved"].append(f"Naukri chatbot radio: {q} (options={opts})")
                res["blocked_reason"] = f"Naukri chatbot unanswered required question: {q}"
                return False, qa_log
            target = next((r for r in radios if r["label"] == chosen), None)
            if not target:
                res["unresolved"].append(f"Naukri chatbot radio click target missing: {q} -> {chosen}")
                res["blocked_reason"] = f"Naukri chatbot option click failed: {q}"
                return False, qa_log
            # Naukri places radio inputs far offscreen; click via JS instead of .check().
            p.evaluate("""([id, val]) => {
              const root = document.querySelector('.chatbot_DrawerContentWrapper, ._chatBotContainer');
              if (!root) return false;
              let el = id ? root.querySelector('[id="' + id.replace(/"/g, '\\"') + '"]') : null;
              if (!el) el = Array.from(root.querySelectorAll('input[type="radio"]')).find(r => r.value === val);
              if (el) { el.click(); return true; }
              return false;
            }""", [target.get("id") or "", target.get("value") or ""])
            time.sleep(0.25)
            _naukri_click_send(p)
            res["answers_used"][f"chatbot:{q[:60]}"] = chosen
            qa_log.append({"question": q, "answer": chosen, "options": opts})
            time.sleep(1.2)
            continue

        if checkboxes:
            opts = [c["label"] for c in checkboxes if c.get("label")]
            cl = [o.strip().lower() for o in opts]
            wants = []
            if set(cl) <= {"yes", "no", "skip"} and {"yes", "no"} <= set(cl):
                yn = resolve_yesno(q, job, job_overrides=overrides)
                if yn:
                    wants = [yn]
            if not wants:
                ans = qa_resolve(q, "checkbox", opts, job, job_overrides=overrides)
                wants = ans["value"] if isinstance(ans["value"], list) else ([ans["value"]] if ans["value"] not in (None, "") else [])
            matched = []
            for w in wants:
                o = pick_option(opts, w, "option")
                if o and o not in matched:
                    matched.append(o)
            if not matched:
                if turn.get("has_skip"):
                    p.evaluate(r"""() => {
                      const root = document.querySelector('.chatbot_DrawerContentWrapper, ._chatBotContainer');
                      const b = root && Array.from(root.querySelectorAll('button, a, span')).find(el => /^skip(\s+this\s+question)?$/i.test((el.innerText || '').trim()));
                      if (b) b.click();
                    }""")
                    res["notes"].append(f"Naukri chatbot skipped optional checkbox question: {q}")
                    qa_log.append({"question": q, "answer": "SKIP", "options": opts})
                    time.sleep(1.0)
                    continue
                res["unresolved"].append(f"Naukri chatbot checkbox: {q} (options={opts})")
                res["blocked_reason"] = f"Naukri chatbot unanswered required question: {q}"
                return False, qa_log
            for m in matched:
                target = next((c for c in checkboxes if c["label"] == m), None)
                if target and target.get("id"):
                    p.evaluate("""(id) => { const el = document.getElementById(id); if (el && !el.checked) el.click(); }""", target["id"])
            time.sleep(0.25)
            _naukri_click_send(p)
            res["answers_used"][f"chatbot:{q[:60]}"] = matched
            qa_log.append({"question": q, "answer": matched, "options": opts})
            time.sleep(1.2)
            continue

        if turn.get("has_text"):
            ans = qa_resolve(q, "text", None, job, job_overrides=overrides)
            if ans["kind"] == "unknown" or ans["value"] in (None, ""):
                if turn.get("has_skip"):
                    p.evaluate(r"""() => {
                      const root = document.querySelector('.chatbot_DrawerContentWrapper, ._chatBotContainer');
                      const b = root && Array.from(root.querySelectorAll('button, a, span')).find(el => /^skip(\s+this\s+question)?$/i.test((el.innerText || '').trim()));
                      if (b) b.click();
                    }""")
                    res["notes"].append(f"Naukri chatbot skipped optional text question: {q}")
                    qa_log.append({"question": q, "answer": "SKIP"})
                    time.sleep(1.0)
                    continue
                res["unresolved"].append(f"Naukri chatbot text: {q}")
                res["blocked_reason"] = f"Naukri chatbot unanswered required question: {q}"
                return False, qa_log
            val = str(ans["value"])
            inp = p.locator('.chatbot_DrawerContentWrapper div[id^="userInput__"], .chatbot_DrawerContentWrapper [contenteditable="true"], ._chatBotContainer div[id^="userInput__"], ._chatBotContainer textarea, ._chatBotContainer input[type="text"]').first
            inp.click(timeout=5000)
            p.keyboard.press("Control+A")
            p.keyboard.press("Backspace")
            p.keyboard.type(val, delay=25)
            time.sleep(0.25)
            if not _naukri_click_send(p):
                res["unresolved"].append(f"Naukri chatbot send disabled after typing for: {q}")
                res["blocked_reason"] = f"Naukri chatbot could not submit answer for: {q}"
                return False, qa_log
            res["answers_used"][f"chatbot:{q[:60]}"] = val
            qa_log.append({"question": q, "answer": val})
            time.sleep(1.2)
            continue

        time.sleep(0.8)
    return True, qa_log


def h_naukri(s, job, jdir, opts):
    """Apply handler for Naukri (www.naukri.com).

    Safety invariant: Naukri one-click apply submits IMMEDIATELY with the signed-in
    profile's saved resume (there is no per-job PDF upload). Therefore when
    opts["submit"] is False, this handler NEVER clicks #apply-button.
    """
    p = s.page
    res = result()
    captured = {"jobapi": None, "jobapi_status": None, "save_apply_url": None, "save_apply_body": None}

    def _on_resp(resp):
        u = resp.url or ""
        if "/jobapi/v4/job/" in u and "simjobs" not in u and "matchscore" not in u:
            captured["jobapi_status"] = resp.status
            try:
                if "json" in (resp.headers.get("content-type") or ""):
                    captured["jobapi"] = resp.json()
            except Exception:
                pass
        elif "/myapply/saveapply" in u.lower():
            captured["save_apply_url"] = u
            try:
                captured["save_apply_body"] = resp.text()[:2000]
            except Exception:
                pass

    p.on("response", _on_resp)
    s.goto(job["url"])
    s.settle(3.5)

    job_id = _naukri_job_id(p.url or job["url"], captured.get("jobapi"))
    if job_id:
        res["answers_used"]["naukri_job_id"] = job_id
    state = _naukri_page_state(p)
    gate = _naukri_gate_from_state(
        p.url, state.get("body"), jobapi=captured.get("jobapi"),
        jobapi_status=captured.get("jobapi_status"),
        has_apply=state.get("has_apply") and not state.get("has_login_btn"),
        has_company_site=state.get("has_company_site"),
        has_already_applied=state.get("has_already_applied"),
        apply_text=state.get("apply_text"),
        has_recaptcha_iframe=state.get("has_recaptcha_iframe"),
    )
    if state.get("company_site_href"):
        res["notes"].append(f"Naukri external company site URL: {state['company_site_href']}")
    if gate and "company site" in gate.lower() and opts.get("resolve_external") and state.get("has_company_site"):
        try:
            with p.expect_popup(timeout=8000) as pop_info:
                p.locator("#company-site-button:visible, button[id*='company-site' i]:visible").first.click(timeout=5000)
            pop = pop_info.value
            pop.wait_for_load_state("domcontentloaded", timeout=15000)
            ext_url = pop.url
            pop.close()
            gate = f"external company site apply required: {ext_url}"
            res["notes"].append(f"resolved external company site URL: {ext_url}")
        except Exception as e:
            res["notes"].append(f"external company site probe failed: {str(e)[:150]}")

    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit")
    res["screenshot"] = art.get("screenshot")
    if gate:
        res["blocked_reason"] = gate
        return res

    res["notes"].append(
        "Naukri uses the signed-in profile's saved resume (no per-job tailored PDF upload in direct apply)."
    )
    res["ready"] = True
    if not opts.get("submit"):
        res["notes"].append(
            "Dry-run stopped BEFORE clicking #apply-button because one-click Naukri postings submit immediately."
        )
        return res

    # Submit mode (approval.py must already have authorized this exact job).
    captcha_solver.solve_if_present(p, job_dir=_CAPTCHA_JOB_DIR, stage="pre_submit")
    pages_before = set(s.context.pages)
    popups = []
    p.on("popup", lambda pg: popups.append(pg))
    checked_popups = set()
    apply_btn = p.locator("#apply-button:visible, button.apply-button:visible").first
    apply_btn.scroll_into_view_if_needed(timeout=5000)
    # Click EXACTLY ONCE; a second empty apply on Naukri returns 406.
    apply_btn.click(timeout=8000)

    qa_log = []
    end = time.time() + 25.0
    while time.time() < end:
        time.sleep(0.8)
        try:
            drawer_visible = _naukri_drawer_visible(p)
        except Exception as e:
            # A post-apply navigation can destroy the execution context mid-evaluate.
            if "execution context was destroyed" in str(e).lower() or "navigation" in str(e).lower():
                try:
                    p.wait_for_load_state("domcontentloaded", timeout=8000)
                except Exception:
                    pass
                time.sleep(0.8)
                continue
            raise
        if drawer_visible:
            ok, qa_log = _naukri_handle_chatbot(s, job, jdir, res)
            if not ok:
                res["screenshot_after"] = s.screenshot(str(Path(jdir) / "form.png"))
                (Path(jdir) / "post_submit.json").write_text(
                    json.dumps({"url": p.url, "job_id": job_id, "chatbot_qa": qa_log, "blocked_reason": res["blocked_reason"]}, indent=1, ensure_ascii=False),
                    encoding="utf-8",
                )
                return res
            time.sleep(1.5)
            continue
        new_pages = [pg for pg in popups if not pg.is_closed() and pg not in checked_popups]
        if new_pages:
            ext = new_pages[-1]
            checked_popups.add(ext)
            # Ignore blank/transient popups (Naukri can open about:blank while the
            # in-page chatbot drawer is starting); give them a moment to navigate.
            ext_url = ext.url
            if not ext_url or ext_url == "about:blank":
                time.sleep(1.5)
                ext_url = ext.url
            if ext_url and ext_url != "about:blank" and "naukri.com" not in ext_url.lower():
                try:
                    ext.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:
                    pass
                res["blocked_reason"] = f"Naukri redirected to external site: {ext_url}"
                res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
                return res
        cur_url = p.url or ""
        if "/myapply/saveapply" in cur_url.lower():
            break
        try:
            cur_state = _naukri_page_state(p)
        except Exception as e:
            if "execution context was destroyed" in str(e).lower() or "navigation" in str(e).lower():
                try:
                    p.wait_for_load_state("domcontentloaded", timeout=8000)
                except Exception:
                    pass
                time.sleep(0.8)
                continue
            raise
        if cur_state.get("has_already_applied") or (cur_state.get("apply_text") or "").strip().lower() == "applied":
            break
        bl = (cur_state.get("body") or "").lower()
        if "applied to" in bl or "successfully applied" in bl:
            break
        if "let us know you're human" in bl or cur_state.get("has_recaptcha_iframe"):
            cap = captcha_solver.solve_if_present(p, job_dir=_CAPTCHA_JOB_DIR, stage="post_submit")
            if not cap.get("solved"):
                res["blocked_reason"] = f"Naukri reCAPTCHA gate after clicking Apply at {cur_url}"
                res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
                return res
        if "oops! your application was not accepted" in bl:
            res["blocked_reason"] = "Naukri returned incomplete-application 406 message"
            res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
            return res

    # Verify per-job multiApplyResp status when present (concurrent calls can batch multiple jobs).
    try:
        p.wait_for_load_state("domcontentloaded", timeout=8000)
    except Exception:
        pass
    save_url = p.url if "/myapply/saveapply" in (p.url or "").lower() else (captured.get("save_apply_url") or "")
    resp_code, raw_multi = _naukri_parse_save_apply_resp(save_url, job_id)
    for _attempt in range(5):
        try:
            cur_state = _naukri_page_state(p)
            break
        except Exception as e:
            if "execution context was destroyed" in str(e).lower() or "navigation" in str(e).lower():
                time.sleep(1.0)
                try:
                    p.wait_for_load_state("domcontentloaded", timeout=8000)
                except Exception:
                    pass
                continue
            raise
    else:
        cur_state = {}
    body_after = cur_state.get("body") or ""
    confirmed_text = None
    m_app = re.search(r'Applied to\s+"[^"]+"', body_after)
    if m_app:
        confirmed_text = m_app.group(0)
    elif cur_state.get("has_already_applied") or (cur_state.get("apply_text") or "").strip().lower() == "applied":
        confirmed_text = 'Apply button changed to "Applied"'
    elif "successfully applied" in body_after.lower():
        confirmed_text = "successfully applied"

    resp_code_int = None
    if resp_code is not None:
        try:
            resp_code_int = int(resp_code)
        except (TypeError, ValueError):
            resp_code_int = None
    if resp_code is not None and resp_code_int != 200:
        res["submitted"] = False
        res["blocked_reason"] = f"Naukri saveApply returned {resp_code} for job {job_id}"
    elif resp_code_int == 200 or confirmed_text:
        res["submitted"] = True
        res["confirmation"] = confirmed_text or f"multiApplyResp[{job_id}]=200"
    else:
        res["submitted"] = False
        res["blocked_reason"] = f"Naukri apply clicked but no confirmation/multiApplyResp=200 detected at {p.url}"

    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    (Path(jdir) / "post_submit.json").write_text(
        json.dumps({
            "url": p.url, "save_apply_url": save_url, "job_id": job_id,
            "multi_apply_code": resp_code, "multi_apply_resp": raw_multi,
            "confirmation": res["confirmation"], "chatbot_qa": qa_log,
            "body": body_after[:3000],
        }, indent=1, ensure_ascii=False),
        encoding="utf-8",
    )
    return res


HANDLERS["naukri"] = h_naukri


# ============================================================================
# INDEED (*.indeed.com / smartapply.indeed.com)
# ============================================================================
def _indeed_gate_from_state(url, title, body, has_turnstile=False, has_recaptcha_challenge=False,
                            has_smartapply_link=False):
    """Pure gate classifier for Indeed viewjob and SmartApply pages."""
    ul = (url or "").lower()
    tl = (title or "").lower()
    bl = (body or "").lower()
    if (
        "just a moment" in tl
        or "just a moment" in bl[:400]
        or "humans only" in bl[:600]
        or "verify you are human" in bl
        or "complete the security check" in bl
        or has_turnstile
        or has_recaptcha_challenge
    ):
        return f"Indeed Cloudflare/anti-bot gate at {url}"
    if any(m in bl for m in (
        "this job has expired", "job has expired", "no longer accepting applications",
        "the job you are looking for was not found",
    )):
        return f"Indeed job expired/closed at {url}"
    if "viewjob" in ul and any(m in bl for m in ("you applied to this job", "applied on ")) and not has_smartapply_link:
        return f"already applied on Indeed at {url}"
    if ("secure.indeed.com/auth" in ul or "/account/login" in ul or "/auth?" in ul) or (
        not has_smartapply_link and any(m in bl for m in ("sign in to apply", "create an account to apply"))
    ):
        return f"Indeed sign-in required at {url}"
    return None


def _indeed_step_kind(url, body=""):
    ul = (url or "").lower()
    bl = (body or "").lower()
    if "/post-apply" in ul or "/confirmation" in ul or any(m in bl for m in ("your application has been submitted", "application submitted")):
        return "confirmation"
    if "/review-module" in ul or "/review" in ul or "preparing review" in bl or "review your application" in bl:
        return "review"
    if "/profile-location" in ul or "add your location" in bl:
        return "location"
    if "/contact-info" in ul or "/profile-contact" in ul:
        return "contact"
    if "/resume-selection" in ul or "/resume" in ul:
        return "resume"
    if "/questions-module" in ul or "/questions" in ul or "answer these questions from the employer" in bl:
        return "questions"
    if any(k in ul for k in ("/relevant-experience", "/work-experience", "/qualifications", "/additional-documents", "/cover-letter")):
        return "experience"
    return "unknown"


def _indeed_page_state(p):
    return p.evaluate(r"""() => {
      const vis = el => {
        if (!el) return false;
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
      };
      // Ignore hidden invisible reCAPTCHA Enterprise badges/textareas; only flag visible challenges.
      const hasTurnstile = Array.from(document.querySelectorAll('iframe[src*="challenges.cloudflare.com"], #cf-turnstile, .cf-turnstile')).some(vis);
      const hasRecapChallenge = Array.from(document.querySelectorAll('iframe[src*="recaptcha/api2/bframe"], iframe[src*="recaptcha/enterprise/bframe"]')).some(el => {
        const r = el.getBoundingClientRect();
        return r.width > 100 && r.height > 100 && vis(el);
      });
      const saLinks = Array.from(document.querySelectorAll('[data-testid="viewjob-indeed-apply"], a[href*="smartapply.indeed.com"]')).filter(vis);
      const extLinks = Array.from(document.querySelectorAll('[data-testid*="company-site" i], [data-testid*="apply-on-company" i], a[href], button')).filter(el => {
        if (!vis(el)) return false;
        const txt = (el.innerText || el.getAttribute('aria-label') || '').trim();
        return /apply on company site|apply directly on company/i.test(txt);
      });
      const extHref = extLinks.length ? (extLinks[0].getAttribute('href') || '') : '';
      return {
        url: location.href,
        title: document.title,
        body: document.body ? document.body.innerText : '',
        has_turnstile: hasTurnstile,
        has_recaptcha_challenge: hasRecapChallenge,
        has_smartapply: saLinks.length > 0,
        smartapply_href: saLinks.length ? (saLinks[0].getAttribute('href') || '') : '',
        has_external: extLinks.length > 0,
        external_href: extHref,
      };
    }""")


def _indeed_dismiss_cookies(p):
    try:
        rej = p.get_by_role("button", name=re.compile(r"^reject all$", re.I))
        if rej.count() and rej.first.is_visible(timeout=800):
            rej.first.click(timeout=3000)
            time.sleep(0.3)
    except Exception:
        pass


def _indeed_click_continue(p):
    selectors = [
        'button[data-testid="continue-button"]',
        'button:has-text("Continue")',
    ]
    # Indeed briefly disables Continue after each input event while it validates; poll for up to 6s.
    end = time.time() + 6.0
    while time.time() < end:
        for sel in selectors:
            loc = p.locator(sel).first
            try:
                if loc.count() and loc.is_visible(timeout=500) and not loc.is_disabled(timeout=500):
                    loc.scroll_into_view_if_needed(timeout=3000)
                    loc.click(timeout=8000)
                    return True
            except Exception:
                continue
        btn = p.get_by_role("button", name=re.compile(r"^continue$", re.I)).first
        try:
            if btn.count() and btn.is_visible(timeout=500) and not btn.is_disabled(timeout=500):
                btn.scroll_into_view_if_needed(timeout=3000)
                btn.click(timeout=8000)
                return True
        except Exception:
            pass
        time.sleep(0.4)
    return False


def _indeed_fill_location(p, res):
    fields = [
        ("#location-fields-postal-code-input", POSTAL, "postal_code"),
        ("#location-fields-locality-input", ", ".join(x for x in (CITY, STATE) if x) or CITY, "locality"),
    ]
    for sel, val, key in fields:
        if not val:
            continue
        loc = p.locator(sel)
        if loc.count():
            try:
                cur = (loc.first.input_value(timeout=1500) or "").strip()
                if not cur:
                    set_input(p, sel, val)
                    res["answers_used"][key] = val
            except Exception as e:
                res["unresolved"].append(f"{sel}: {str(e)[:120]}")
    addr = p.locator("#location-fields-address-input")
    if addr.count() and ADDRESS:
        try:
            req = addr.first.get_attribute("required") is not None or addr.first.get_attribute("aria-required") == "true"
            if req and not (addr.first.input_value(timeout=1000) or "").strip():
                set_input(p, "#location-fields-address-input", ADDRESS)
                res["answers_used"]["address"] = ADDRESS
        except Exception:
            pass


def _indeed_handle_resume(s, job, res, opts):
    p = s.page
    card_radio = p.locator('input[data-testid="resume-selection-file-resume-radio-card-input"]').first
    already_selected = False
    try:
        already_selected = card_radio.count() > 0 and card_radio.is_checked(timeout=1500)
    except Exception:
        already_selected = False
    should_upload = bool(opts.get("submit") or opts.get("upload_resume") or job.get("upload_resume") or not already_selected)
    if should_upload:
        fi = p.locator('input[type="file"][data-testid="resume-selection-file-resume-radio-card-file-input"]')
        if fi.count() == 0:
            fi = p.locator('input[type="file"]')
        if fi.count():
            fi.first.set_input_files(s.resume_pdf, timeout=15000)
            time.sleep(2.5)
            res["answers_used"]["resume"] = Path(s.resume_pdf).name
        elif not already_selected:
            res["unresolved"].append("Indeed resume file input not found and no saved resume selected")
            return False
    else:
        res["notes"].append(
            "Indeed dry-run kept the already-selected saved resume card to avoid overwriting the profile resume."
        )
    if card_radio.count():
        try:
            if not card_radio.is_checked(timeout=1500):
                card_radio.evaluate("el => el.click()")
                time.sleep(0.3)
        except Exception:
            pass
    return True


def _indeed_wait_review_ready(p, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        bt = (p.evaluate("() => document.body ? document.body.innerText : ''") or "").lower()
        btn = p.locator('button[data-testid="submit-application-button"], button:has-text("Submit your application")').first
        try:
            if "preparing review" not in bt and btn.count() and btn.is_visible(timeout=500):
                return btn
        except Exception:
            pass
        time.sleep(0.7)
    return None


def _indeed_unfilled_required(p):
    return p.evaluate(r"""() => {
      const vis = el => {
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
      };
      const out = [];
      for (const el of document.querySelectorAll('input, textarea, select')) {
        if (['hidden', 'submit', 'button', 'file', 'radio', 'checkbox'].includes((el.type || '').toLowerCase())) continue;
        if (!vis(el)) continue;
        const req = el.required || el.getAttribute('aria-required') === 'true';
        if (req && !(el.value || '').trim()) {
          const lab = (el.labels && el.labels[0] ? el.labels[0].innerText : el.getAttribute('aria-label') || el.name || el.id || '').trim();
          out.push(lab.slice(0, 140));
        }
      }
      return out;
    }""")


def h_indeed(s, job, jdir, opts):
    """Apply handler for Indeed viewjob + SmartApply (smartapply.indeed.com).

    Stops on /review-module when opts["submit"] is False. Never solves Cloudflare/
    Turnstile or creates accounts; parks gates cleanly as blocked_question.
    """
    p = s.page
    res = result()
    popups_opened = []
    try:
        s.goto(job["url"])
        s.settle(3.0)
        _indeed_dismiss_cookies(p)
        state = _indeed_page_state(p)
        gate = _indeed_gate_from_state(
            state["url"], state["title"], state["body"],
            has_turnstile=state["has_turnstile"],
            has_recaptcha_challenge=state["has_recaptcha_challenge"],
            has_smartapply_link=state["has_smartapply"],
        )
        if gate:
            art = save_artifacts(s, job, jdir)
            res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
            res["blocked_reason"] = gate
            return res

        # If starting on a viewjob page, route into SmartApply or report external apply.
        if "smartapply.indeed.com" not in (state["url"] or "").lower():
            if state["has_smartapply"]:
                href = state.get("smartapply_href") or ""
                if href.startswith("http") and "smartapply.indeed.com" in href.lower():
                    s.goto(href)
                    s.settle(3.0)
                else:
                    pages_before = set(s.context.pages)
                    popup_holder = []
                    p.on("popup", lambda pg: popup_holder.append(pg))
                    p.locator('[data-testid="viewjob-indeed-apply"]').first.click(timeout=8000)
                    time.sleep(3.5)
                    new_pages = [pg for pg in popup_holder if not pg.is_closed()]
                    if not new_pages:
                        # Only accept new Indeed/SmartApply tabs; other lanes share this browser.
                        new_pages = [
                            pg for pg in s.context.pages
                            if pg not in pages_before and "indeed.com" in (pg.url or "").lower()
                        ]
                    if new_pages:
                        pop = new_pages[-1]
                        popups_opened.append(pop)
                        p = pop
                        s.page = pop
                        s.settle(2.5)
            elif state["has_external"]:
                art = save_artifacts(s, job, jdir)
                res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
                ext_url = state.get("external_href") or ""
                res["blocked_reason"] = f"external company apply required: {ext_url or state['url']}"
                if ext_url:
                    res["notes"].append(f"Indeed external apply href: {ext_url}")
                return res
            else:
                art = save_artifacts(s, job, jdir)
                res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
                res["blocked_reason"] = f"no Apply with Indeed or external apply link found at {state['url']}"
                return res

        steps_seen = []
        last_sig = None
        stalled = 0
        for _ in range(12):
            # Indeed can show a "you don't meet these employer requirements" intervention page
            # with an "Apply anyway" button; continue through it.
            try:
                anyway = p.get_by_role("button", name=re.compile(r"^Apply anyway$", re.I)).first
                if anyway.count() and anyway.is_visible(timeout=500) and not anyway.is_disabled(timeout=500):
                    anyway.click(timeout=8000)
                    time.sleep(2.0)
                    continue
            except Exception:
                pass
            st = _indeed_page_state(p)
            gate = _indeed_gate_from_state(
                st["url"], st["title"], st["body"],
                has_turnstile=st["has_turnstile"],
                has_recaptcha_challenge=st["has_recaptcha_challenge"],
                has_smartapply_link=True,
            )
            if gate:
                art = save_artifacts(s, job, jdir)
                res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
                res["blocked_reason"] = gate
                return res

            kind = _indeed_step_kind(st["url"], st["body"])
            steps_seen.append(kind)
            sig = (st["url"], kind)
            if sig == last_sig:
                stalled += 1
                if stalled >= 2:
                    art = save_artifacts(s, job, jdir)
                    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
                    res["blocked_reason"] = f"Indeed SmartApply stalled on {kind} at {st['url']}"
                    return res
            else:
                stalled = 0
                last_sig = sig

            if kind == "confirmation":
                res["submitted"] = True
                res["ready"] = True
                res["confirmation"] = "application submitted"
                res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
                return res

            if kind == "review":
                submit_btn = _indeed_wait_review_ready(p, timeout=30.0)
                art = save_artifacts(s, job, jdir)
                res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
                res["notes"].append(f"Indeed SmartApply steps traversed: {' -> '.join(steps_seen)}")
                if submit_btn is None:
                    res["blocked_reason"] = f"Indeed review page did not finish loading Submit button at {p.url}"
                    return res
                res["ready"] = len(res["unresolved"]) == 0
                if not res["ready"]:
                    res["blocked_reason"] = "unresolved: " + "; ".join(res["unresolved"])
                    return res
                if not opts.get("submit"):
                    return res
                hit = submit_with_captcha(
                    p,
                    selectors=['button[data-testid="submit-application-button"]', "button:has-text('Submit your application')"],
                    texts=["Submit your application"],
                    extra_texts=["your application has been submitted", "application submitted"],
                    timeout=35000,
                )
                time.sleep(1.5)
                res["submitted"] = bool(hit)
                res["confirmation"] = hit
                res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
                (Path(jdir) / "post_submit.json").write_text(
                    json.dumps({"url": p.url, "confirmation": hit, "steps": steps_seen, "body": s.body_text()[:3000]}, indent=1, ensure_ascii=False),
                    encoding="utf-8",
                )
                if not hit:
                    res["blocked_reason"] = "submitted on Indeed but no confirmation text detected"
                return res

            if kind == "location":
                _indeed_fill_location(p, res)
            elif kind == "resume":
                if not _indeed_handle_resume(s, job, res, opts):
                    art = save_artifacts(s, job, jdir)
                    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
                    res["blocked_reason"] = "unresolved: " + "; ".join(res["unresolved"])
                    return res
            elif kind in ("contact", "questions", "experience", "unknown"):
                qr = fill_questions(s, job, jdir)
                res["answers_used"].update(qr["filled"])
                for u in qr["unmatched"]:
                    res["unresolved"].append(f"{u['selector']}: {u['question']}")
                rf, ru = fill_radio_groups(s, job)
                res["answers_used"].update(rf)
                for u in ru:
                    res["unresolved"].append(f"radio {u['name']}: {u['question']}")
                cf, cu = fill_checkbox_groups(s, job)
                res["answers_used"].update(cf)
                for u in cu:
                    res["unresolved"].append(f"checkbox: {u['question']}")
                extra_empty = _indeed_unfilled_required(p)
                norm_existing = [re.sub(r"\s+", " ", x).strip().lower() for x in res["unresolved"]]
                for label in extra_empty:
                    norm_label = re.sub(r"\s+", " ", label or "").strip()
                    if norm_label and not any(norm_label.lower() in x for x in norm_existing):
                        res["unresolved"].append(f"required empty: {norm_label}")
                        norm_existing.append(norm_label.lower())
                if res["unresolved"]:
                    art = save_artifacts(s, job, jdir)
                    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
                    res["notes"].append(f"Indeed SmartApply steps traversed: {' -> '.join(steps_seen)}")
                    res["blocked_reason"] = "unresolved required questions: " + "; ".join(res["unresolved"])
                    return res

            if not _indeed_click_continue(p):
                art = save_artifacts(s, job, jdir)
                res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
                res["blocked_reason"] = f"Indeed Continue button not found/enabled on {kind} at {p.url}"
                return res
            s.settle(2.5)

        art = save_artifacts(s, job, jdir)
        res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
        res["blocked_reason"] = f"Indeed SmartApply exceeded step limit ({' -> '.join(steps_seen)})"
        return res
    finally:
        for pop in popups_opened:
            try:
                if pop and not pop.is_closed():
                    pop.close()
            except Exception:
                pass


HANDLERS["indeed"] = h_indeed


# ============================================================================
# WORKDAY (guest apply; account-gated tenants are reported as blocked)
# ============================================================================
def _wd_current_step(p):
    try:
        body = p.inner_text("body") or ""
    except Exception:
        return None
    m = re.search(r"current\s+step\s+(\d+)\s+of\s+(\d+)", body, re.I)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _wd_fill_field(s, sel, value):
    if value in (None, ""):
        return None
    p = s.page
    try:
        loc = p.locator(sel).first
        if not loc.count() or not loc.is_visible():
            return None
        loc.evaluate("e => e.scrollIntoView({block:'center'})")
        time.sleep(0.05)
        loc.fill(str(value))
        loc.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
        time.sleep(0.1)
        return str(value)
    except Exception:
        return None


def _wd_visible_options(s):
    opts = s.page.locator('[role="option"]')
    out = []
    for i in range(opts.count()):
        try:
            o = opts.nth(i)
            if o.is_visible():
                t = (o.inner_text() or "").strip()
                if t:
                    out.append((t, o))
        except Exception:
            continue
    return out


def _wd_open_options(s, loc):
    p = s.page
    try:
        loc.evaluate("e => e.scrollIntoView({block:'center'})")
        time.sleep(0.05)
        loc.click(timeout=4000)
        time.sleep(0.5)
        return _wd_visible_options(s)
    except Exception:
        return []


def _wd_choose_option(s, opts, want):
    if not want:
        return None
    wl = str(want).strip().lower()
    for t, o in opts:
        if t.lower() == wl:
            try:
                o.click(timeout=4000); time.sleep(0.3)
                return t
            except Exception:
                continue
    return None


def _wd_pick_dropdown(s, sel, value):
    p = s.page
    if not value:
        return None
    try:
        loc = p.locator(sel).first
        if not loc.count() or not loc.is_visible():
            return None
        tag = loc.evaluate("e => e.tagName.toLowerCase()")
        if tag == "select":
            try:
                loc.select_option(label=value)
                return value
            except Exception:
                return None
        opts = _wd_open_options(s, loc)
        return _wd_choose_option(s, opts, value)
    except Exception:
        return None


def _wd_pick_answer(s, btn_sel, question, res, job):
    p = s.page
    btn = p.locator(btn_sel).first
    if not btn.count() or not btn.is_visible():
        return None
    opts = _wd_open_options(s, btn)
    if not opts:
        return None
    texts = [t for t, _ in opts if t.strip().lower() not in ("select one", "-none-", "none")]
    overrides = job.get("custom_answers") or {}
    want = None
    if texts and {x.lower() for x in texts} <= {"yes", "no"}:
        want = resolve_yesno(question, job, job_overrides=overrides)
    if want is None:
        a = qa_resolve(question, "radio", texts, job, job_overrides=overrides)
        if a["kind"] == "decline":
            want = pick_preferred_or_decline(texts, a.get("value"), a.get("fallback"))
        elif a["value"] not in (None, ""):
            want = pick_option(texts, a["value"], a["kind"] if a["kind"] in ("yesno", "number", "option") else "option")
            if want is None:
                want = pick_option(texts, a["value"], "option")
    picked = _wd_choose_option(s, opts, want)
    if picked:
        res["answers_used"][f"Q:{question[:60]}"] = picked
    else:
        try:
            p.keyboard.press("Escape")
        except Exception:
            pass
    return picked


def _wd_wait_step(p, timeout=15.0):
    """Wait until the current Workday apply step has rendered its fields and footer button."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            cur = _wd_current_step(p)
            if cur is not None:
                for sel in (
                    '#name--legalName--firstName',
                    '[data-automation-id="legalNameSection_firstName"]',
                    'input[id^="workExperience-"][id$="--jobTitle"]',
                    'button[id^="primaryQuestionnaire--"]',
                    'button[id^="personalInfoPerson--"]',
                    '#termsAndConditions--acceptTermsAndAgreements',
                    '[data-automation-id="pageFooterNextButton"]',
                    'button:has-text("Submit")',
                ):
                    loc = p.locator(sel).first
                    if loc.count() and loc.is_visible():
                        time.sleep(0.4)
                        return True
        except Exception:
            pass
        time.sleep(0.4)
    return False


def _wd_detect_account_gate(p):
    try:
        body = p.inner_text("body") or ""
    except Exception:
        body = ""
    n_pw = p.locator('input[type="password"]').count()
    n_create = p.locator('[data-automation-id="createAccountSubmitButton"]').count()
    n_google = p.locator('[data-automation-id="GoogleSignInButton"]').count()
    n_signin_email = p.locator('[data-automation-id="SignInWithEmailButton"]').count()
    has_form = (
        p.locator('[data-automation-id="legalNameSection_firstName"]').count() > 0
        or p.locator('#name--legalName--firstName').count() > 0
        or p.locator('[data-automation-id="email"]').count() > 0
    )
    if n_pw or n_create or n_google or n_signin_email:
        return True, (
            f"workday account/sign-in required (password_inputs={n_pw}, "
            f"create_account_button={n_create}, google_signin={n_google}, signin_with_email={n_signin_email})"
        )
    if re.search(r"create\s+account", body, re.I) and re.search(r"sign\s+in", body, re.I) and not has_form:
        return True, "workday step 1 is Create Account/Sign In (no guest form detected)"
    return False, ""


def _wd_fill_known_fields(s, job, res):
    p = s.page
    street = (PERSONAL.get("postal_address") or {}).get("street") or ADDRESS
    pairs = [
        ('input[id="name--legalName--firstName"], input[data-automation-id="legalNameSection_firstName"]', FIRST_NAME, "first_name"),
        ('input[id="name--legalName--lastName"], input[data-automation-id="legalNameSection_lastName"]', LAST_NAME, "last_name"),
        ('input[id="emailAddress--emailAddress"], input[data-automation-id="email"]', EMAIL, "email"),
        ('input[id="address--addressLine1"], input[data-automation-id="addressSection_addressLine1"]', street, "address"),
        ('input[id="address--city"], input[data-automation-id="addressSection_city"]', CITY, "city"),
        ('input[id="address--postalCode"], input[data-automation-id="addressSection_postalCode"]', POSTAL, "postal"),
        ('input[id="phoneNumber--phoneNumber"], input[data-automation-id="phone-number"]', PHONE_NATIONAL, "phone"),
    ]
    for sel, val, key in pairs:
        got = _wd_fill_field(s, sel, val)
        if got:
            res["answers_used"][key] = got

    source = JOB_DEFAULTS.get("how_did_you_hear_about_us")
    if source and _wd_pick_dropdown(s, "#source--source", source):
        res["answers_used"]["how_did_you_hear"] = source

    # Country if not preselected
    for sel in ('#country--country', '[data-automation-id="countryRegion"]', '[data-automation-id="addressSection_countryRegion"]'):
        loc = p.locator(sel).first
        if loc.count() and loc.is_visible():
            tag = loc.evaluate("e => e.tagName.toLowerCase()")
            if tag == "select":
                picked = _wd_pick_dropdown(s, sel, COUNTRY)
            else:
                txt = (loc.inner_text() or '').strip()
                if txt.lower() in ("", "select one"):
                    picked = _wd_pick_dropdown(s, sel, COUNTRY)
                else:
                    picked = None
            if picked:
                res["answers_used"]["country"] = picked
            break

    # Phone device type
    phone_type = str(JOB_DEFAULTS.get("phone_device_type") or "Mobile")
    pt = p.locator('#phoneNumber--phoneType').first
    if pt.count() and pt.is_visible() and (pt.inner_text() or '').strip().lower() not in ("mobile", "fax", "landline", "pager"):
        picked = _wd_pick_dropdown(s, '#phoneNumber--phoneType', phone_type)
        if picked:
            res["answers_used"]["phone_device_type"] = picked

    # Optional state/province dropdown
    picked = _wd_pick_dropdown(s, '[data-automation-id="addressSection_stateProvince"]', STATE)
    if picked:
        res["answers_used"]["state"] = picked

    # Resume upload (Workday uses file-upload-input-ref)
    try:
        files = p.locator('input[type="file"][id*="resume" i], input[type="file"][name*="resume" i], [data-automation-id*="resume" i] input[type="file"]')
        if files.count() == 1:
            target = files.first
            target.set_input_files(s.resume_pdf)
            res["answers_used"]["resume"] = Path(s.resume_pdf).name
            time.sleep(1.5)
    except Exception as e:
        res["notes"].append(f"workday resume upload: {str(e)[:120]}")


def _wd_fill_experience_education(s, job, res):
    p = s.page
    # Work experience entry
    title = p.locator('input[id^="workExperience-"][id$="--jobTitle"]').first
    if CURRENT_TITLE and CURRENT_COMPANY and title.count() and title.is_visible() and not title.input_value():
        _wd_fill_field(s, 'input[id^="workExperience-"][id$="--jobTitle"]', CURRENT_TITLE)
        _wd_fill_field(s, 'input[id^="workExperience-"][id$="--companyName"]', CURRENT_COMPANY)
        start = str(EXPERIENCE_START_DATE or "")
        parts = start.split("-")
        if len(parts) >= 2:
            _wd_fill_field(s, 'input[id^="workExperience-"][id$="--startDate-dateSectionMonth-input"]', parts[1])
            _wd_fill_field(s, 'input[id^="workExperience-"][id$="--startDate-dateSectionYear-input"]', parts[0])
        cb = p.locator('input[id^="workExperience-"][id$="--currentlyWorkHere"]').first
        if cb.count() and cb.is_visible() and not cb.is_checked():
            try:
                cb.check(force=True)
                time.sleep(0.3)
            except Exception:
                pass
        res["answers_used"]["workday_experience"] = f"{CURRENT_TITLE} @ {CURRENT_COMPANY} from {start}"

    # Education entry
    school = p.locator('input[id^="education-"][id$="--schoolName"]').first
    if COLLEGE and school.count() and school.is_visible() and not school.input_value():
        _wd_fill_field(s, 'input[id^="education-"][id$="--schoolName"]', COLLEGE)
        deg_btn_sel = 'button[id^="education-"][id$="--degree"]'
        deg_btn = p.locator(deg_btn_sel).first
        if deg_btn.count() and deg_btn.is_visible():
            dl = (DEGREE or "").lower()
            if "bachelor" in dl or "b.tech" in dl:
                want_deg = "Bachelor's Degree"
            elif "master" in dl:
                want_deg = "Masters Degree"
            elif "doctor" in dl or "phd" in dl:
                want_deg = "Doctorate Degree"
            elif "mba" in dl:
                want_deg = "MBA"
            else:
                want_deg = None
            if want_deg:
                opts = _wd_open_options(s, deg_btn)
                picked = _wd_choose_option(s, opts, want_deg)
                if picked:
                    res["answers_used"]["workday_degree"] = picked
        fos = p.locator('input[id^="education-"][id$="--fieldOfStudy"]').first
        if fos.count() and fos.is_visible():
            try:
                fos.evaluate("e => e.scrollIntoView({block:'center'})")
                fos.fill(FIELD_OF_STUDY)
                time.sleep(0.7)
                opts = p.locator('[role="option"]')
                for i in range(opts.count()):
                    if opts.nth(i).is_visible() and (opts.nth(i).inner_text() or "").strip().lower() == FIELD_OF_STUDY.lower():
                        opts.nth(i).click()
                        break
            except Exception:
                pass
        res["answers_used"]["workday_education"] = f"{COLLEGE} | {DEGREE} | {FIELD_OF_STUDY}"


def _wd_fill_questions(s, job, jdir, res):
    """Fill Workday radio/checkbox groups, questionnaire dropdowns and labeled inputs."""
    p = s.page
    overrides = job.get("custom_answers") or {}

    # Workday primary questionnaire dropdown buttons
    try:
        qbtns = p.locator('button[id^="primaryQuestionnaire--"]:visible')
        for i in range(min(qbtns.count(), 80)):
            btn = qbtns.nth(i)
            bid = btn.get_attribute("id")
            if not bid:
                continue
            try:
                context = btn.evaluate("""e => { let n=e; for(let k=0;k<7 && n;k++){ const t=(n.innerText||'').trim(); if(t.length>30 && t.length<1500) return t; n=n.parentElement; } return e.getAttribute('aria-label')||''; }""")
            except Exception:
                context = ""
            question = context.split("Select One")[0]
            question = re.sub(r"\s+", " ", question).strip()
            question = re.sub(r"\*\s*$", "", question).strip()
            picked = _wd_pick_answer(s, f'#{bid}', question, res, job)
            if picked is None:
                al = (btn.get_attribute("aria-label") or "").lower()
                if "required" in al or btn.get_attribute("aria-required") == "true" or "*" in context:
                    res["unresolved"].append(f"workday dropdown question: {question[:120]}")
    except Exception as e:
        res["notes"].append(f"workday questionnaire dropdowns: {str(e)[:120]}")

    # Workday voluntary disclosure dropdowns (EEO)
    try:
        for field_id, question in (
            ("personalInfoPerson--gender", "Gender"),
            ("personalInfoPerson--ethnicity", "Race/Ethnicity"),
            ("personalInfoPerson--nationality", "Nationality"),
        ):
            loc = p.locator(f'#{field_id}')
            if not loc.count() or not loc.first.is_visible():
                continue
            btn = loc.first
            cur = (btn.inner_text() or "").strip().lower()
            if cur not in ("", "select one"):
                continue
            opts = _wd_open_options(s, btn)
            if not opts:
                continue
            texts = [t for t, _ in opts if t.lower() not in ("select one", "-none-", "none")]
            if field_id == "personalInfoPerson--nationality":
                picked = _wd_choose_option(s, opts, PERSONAL.get("nationality"))
                if picked:
                    res["answers_used"]["nationality"] = picked
                else:
                    p.keyboard.press("Escape")
                continue
            a = qa_resolve(question, "radio", texts, job, job_overrides=overrides)
            want = None
            if a["kind"] == "decline":
                want = pick_preferred_or_decline(texts, a.get("value"), a.get("fallback"))
            elif a["value"] not in (None, ""):
                want = pick_option(texts, a["value"], a["kind"] if a["kind"] in ("yesno", "number", "option") else "option")
                if want is None:
                    want = pick_option(texts, a["value"], "option")
            picked = _wd_choose_option(s, opts, want)
            if picked is None:
                for alt in ("Decline to self-identify", "Decline to Self-Identify", "Prefer not to say", "Not specified"):
                    picked = _wd_choose_option(s, opts, alt)
                    if picked:
                        break
            if picked:
                res["answers_used"][f"Q:{question}"] = picked
                time.sleep(0.2)
    except Exception as e:
        res["notes"].append(f"workday disclosure dropdowns: {str(e)[:120]}")

    # Fieldsets: radio groups only. Leave consent checkboxes for review.
    try:
        fieldsets = p.locator("fieldset:visible")
        for i in range(min(fieldsets.count(), 80)):
            fs = fieldsets.nth(i)
            try:
                legend = (fs.locator("legend").first.inner_text() or "").strip() if fs.locator("legend").count() else ""
                q = legend or re.sub(r"\s+", " ", (fs.inner_text() or "").strip())[:300]
            except Exception:
                continue
            if not q:
                continue
            radios = fs.locator('input[type="radio"]')
            if radios.count():
                labels = radios.evaluate_all("els => els.map(e => { const l=e.labels && e.labels[0] ? e.labels[0].innerText : (e.getAttribute('aria-label')||''); return (l||'').trim(); })")
                if not any(labels):
                    continue
                if {l.lower() for l in labels} <= {"yes", "no"}:
                    want = resolve_yesno(q, job, job_overrides=overrides)
                    if want is None:
                        a = qa_resolve(q, "radio", labels, job, job_overrides=overrides)
                        want = pick_preferred_or_decline(labels, a.get("value"), a.get("fallback")) if a["kind"] == "decline" else pick_option(labels, a["value"], "option")
                else:
                    a = qa_resolve(q, "radio", labels, job, job_overrides=overrides)
                    want = pick_preferred_or_decline(labels, a.get("value"), a.get("fallback")) if a["kind"] == "decline" else pick_option(labels, a["value"], a["kind"] if a["kind"] in ("yesno", "number", "option") else "option")
                if want:
                    for j in range(radios.count()):
                        lab = (radios.nth(j).evaluate("e => e.labels && e.labels[0] ? e.labels[0].innerText : (e.getAttribute('aria-label')||'')") or "").strip()
                        if lab.lower() == str(want).strip().lower():
                            radios.nth(j).check(force=True)
                            res["answers_used"][f"Q:{q[:60]}"] = lab
                            break
                continue
    except Exception as e:
        res["notes"].append(f"workday fieldsets: {str(e)[:120]}")

    terms = p.locator('#termsAndConditions--acceptTermsAndAgreements').first
    if terms.count() and not terms.is_checked():
        res["unresolved"].append("Workday terms and agreements require review")

    # Remaining labeled text / textarea / select controls
    try:
        ctrls = p.locator('input:visible, textarea:visible, select:visible')
        for i in range(min(ctrls.count(), 150)):
            el = ctrls.nth(i)
            try:
                typ = (el.get_attribute("type") or "text").lower()
                if typ in ("password", "hidden", "submit", "button", "file", "radio", "checkbox"):
                    continue
                eid = el.get_attribute("id") or ""
                if re.match(r"^(?:name--legalName--|phoneNumber--|address--|emailAddress--|source--)", eid):
                    continue
                is_req = el.evaluate("e => !!(e.required || e.getAttribute('aria-required') === 'true')")
                if not is_req:
                    continue
                tag_name = el.evaluate("e => e.tagName.toLowerCase()")
                if (el.input_value() or "").strip() and tag_name != "select":
                    continue
                lab = el.evaluate("""e => {
                    const al = e.getAttribute('aria-label'); if (al) return al.trim();
                    const lb = e.getAttribute('aria-labelledby');
                    if (lb) { const l = document.getElementById(lb); if (l) return (l.innerText||'').trim(); }
                    const fs = e.closest('fieldset');
                    if (fs) { const lg = fs.querySelector('legend'); if (lg) return (lg.innerText||'').trim(); }
                    const ff = e.closest('[data-automation-id^="formField"]');
                    if (ff) { const l = ff.querySelector('label'); if (l) return (l.innerText||'').trim(); }
                    if (e.labels && e.labels[0]) return (e.labels[0].innerText||'').trim();
                    return '';
                }""") or ""
                if not lab:
                    res["unresolved"].append(f"Workday required field: {eid}")
                    continue
                opts = None
                if tag_name == "select":
                    opts = el.locator("option").all_inner_texts()
                a = qa_resolve(lab, typ, opts, job, job_overrides=overrides)
                if a["kind"] == "unknown" or a["value"] in (None, ""):
                    res["unresolved"].append(lab)
                    continue
                if opts is not None:
                    want = pick_preferred_or_decline(opts, a.get("value"), a.get("fallback")) if a["kind"] == "decline" else pick_option(opts, a["value"], a["kind"] if a["kind"] in ("yesno", "number", "option") else "option")
                    if want:
                        el.select_option(label=want)
                        res["answers_used"][f"Q:{lab[:60]}"] = want
                else:
                    el.evaluate("e => e.scrollIntoView({block:'center'})")
                    el.fill(str(a["value"]))
                    el.evaluate("e => { e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})); e.dispatchEvent(new Event('blur',{bubbles:true})); }")
                    res["answers_used"][f"Q:{lab[:60]}"] = a["value"]
            except Exception:
                continue
    except Exception as e:
        res["notes"].append(f"workday generic fields: {str(e)[:120]}")


def h_workday(s, job, jdir, opts):
    p = s.page
    res = result()
    s.goto(job["url"])
    s.settle(3.0)
    # Wait for job content (Workday often shows 'Loading' first)
    for _ in range(25):
        try:
            body = p.inner_text("body") or ""
        except Exception:
            body = ""
        if body.strip() and "Loading" not in body:
            break
        time.sleep(0.5)
    # Click Apply (job page) if not already on an apply URL
    if "/apply" not in (p.url or "").lower():
        clicked = False
        for sel in ('a[data-automation-id="applyButton"]', 'a[href$="/apply"]'):
            loc = p.locator(sel).first
            try:
                if loc.count() and loc.is_visible():
                    loc.click(timeout=8000)
                    clicked = True
                    break
            except Exception:
                continue
        if not clicked:
            try:
                loc = p.get_by_role("link", name=re.compile(r"^\s*Apply\s*$", re.I)).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=8000)
                    clicked = True
            except Exception:
                pass
        if not clicked:
            res["blocked_reason"] = "could not find Workday Apply button"
            art = save_artifacts(s, job, jdir)
            res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
            return res
        time.sleep(2)
    # Apply Manually / Autofill with Resume
    for label in ("Apply Manually", "Autofill with Resume"):
        try:
            loc = p.locator("a,button,[role=button]").filter(has_text=re.compile(rf"^\s*{re.escape(label)}\s*$", re.I))
            if loc.count() and loc.first.is_visible():
                loc.first.click(timeout=5000)
                time.sleep(2)
                break
        except Exception:
            continue
    # Wait for either the guest form or an account/sign-in gate to render
    for _ in range(30):
        if p.locator('#name--legalName--firstName, [data-automation-id="legalNameSection_firstName"], [data-automation-id="createAccountSubmitButton"], [data-automation-id="GoogleSignInButton"], [data-automation-id="SignInWithEmailButton"], input[type="password"]').count():
            break
        time.sleep(0.5)
    time.sleep(1.0)

    # Account gate check (never create an account or type a password)
    gated, why = _wd_detect_account_gate(p)
    if gated:
        res["ready"] = False
        res["blocked_reason"] = f"workday_account_gate: {why}"
        art = save_artifacts(s, job, jdir)
        res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
        return res

    # Guest form: iterate steps (My Information -> My Experience -> Application Questions -> Voluntary Disclosures -> Review)
    reached_submit = submitted_attempt = False
    for step in range(8):
        gated, why = _wd_detect_account_gate(p)
        if gated:
            res["blocked_reason"] = f"workday_account_gate: {why}"
            break
        if not _wd_wait_step(p):
            res["blocked_reason"] = f"workday: step did not finish loading before fill (step {step + 1})"
            break
        step_before = _wd_current_step(p)
        _wd_fill_known_fields(s, job, res)
        _wd_fill_experience_education(s, job, res)
        _wd_fill_questions(s, job, jdir, res)
        time.sleep(0.4)
        # Find the next / submit control (even if still disabled while loading).
        btn = p.locator('[data-automation-id="pageFooterNextButton"]').first
        if not (btn.count() and btn.is_visible()):
            btn = None
            for t in ("Save and Continue", "Continue", "Next", "Review", "Submit"):
                loc = p.get_by_role("button", name=re.compile(rf"^\s*{t}\s*$", re.I))
                if loc.count() and loc.first.is_visible():
                    btn = loc.first
                    break
        if btn is None:
            res["blocked_reason"] = f"workday: no next button found at step {step_before}"
            break
        # Wait briefly for Workday validation to enable the next button after filling fields.
        for _ in range(50):
            try:
                if not btn.is_disabled():
                    break
            except Exception:
                break
            time.sleep(0.3)
        if btn.is_disabled():
            res["blocked_reason"] = f"workday: next/submit button stayed disabled at step {step_before}"
            break
        txt = (btn.inner_text() or "").strip()
        if res["unresolved"]:
            res["blocked_reason"] = "workday: unresolved questions require review"
            break
        if re.fullmatch(r"submit(?: application)?", txt, re.I):
            reached_submit = True
            if not opts.get("submit"):
                res["notes"].append("workday: reached submit/review step; not submitted (submit=False)")
                break
            btn.click(timeout=8000)
            submitted_attempt = True
            time.sleep(2)
            break
        if not re.fullmatch(r"Save and Continue|Continue|Next|Review", txt, re.I):
            res["blocked_reason"] = f"workday: unexpected action {txt!r}"
            break
        btn.click(timeout=8000)
        time.sleep(1.0)
        _wd_wait_step(p)
        time.sleep(0.5)
        step_after = _wd_current_step(p)
        if step_before is not None and step_after == step_before:
            res["blocked_reason"] = f"workday: next click did not advance from step {step_before}"
            break

    art = save_artifacts(s, job, jdir)
    res["audit"] = art.get("audit"); res["screenshot"] = art.get("screenshot")
    if not reached_submit and not res.get("blocked_reason"):
        res["blocked_reason"] = "workday: step limit reached before review"
    res["ready"] = not res.get("blocked_reason")
    if res.get("blocked_reason"):
        return res
    if not opts.get("submit"):
        return res
    if not submitted_attempt:
        res["blocked_reason"] = "workday: did not reach a Submit control"
        return res
    hit = wait_confirmation(p, extra_texts=["application submitted", "thank you for applying", "your application has been submitted", "application received", "thank you for your application"], timeout=30000)
    time.sleep(1.5)
    res["submitted"] = bool(hit)
    res["confirmation"] = hit
    res["screenshot_after"] = s.screenshot(str(Path(jdir) / "confirmation.png"))
    (Path(jdir) / "post_submit.json").write_text(json.dumps({"url": p.url, "body": s.body_text()[:3000], "confirmation": hit}, indent=1, ensure_ascii=False), encoding="utf-8")
    if not hit:
        res["blocked_reason"] = "submitted but no confirmation text detected"
    return res


HANDLERS["workday"] = h_workday
