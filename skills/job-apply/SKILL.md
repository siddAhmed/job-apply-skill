---
name: job-apply
description: Apply to a job posting with the default code-first Playwright-over-CDP loop (1 DOM extractor / 1 answer-bank map / 1 batched fill+upload / 1 audit+screenshot) on the persistent headed Chrome profile. Use when applying to jobs, filling ATS application forms, uploading the resume, handling shadow-DOM/Select2/react-select widgets, reading a Gmail OTP/verification code, verifying a submission, or logging an application.
---

# Job Apply — Code-first Playwright-over-CDP (DEFAULT)

**Path convention:** `<skill_dir>` is the folder containing this `SKILL.md` (with its bundled
`scripts/` subfolder). `<workspace_root>` is the user's current working directory, or
`$JOB_AUTOMATION_ROOT` when that environment variable is set. All user-specific files
(`profile/`, `build/`, `jobs/`, `.venv/`, `.browser-profile/`, `.agent-browser-profile/`,
`main.tex`) live under `<workspace_root>`; the skill's own scripts and `SKILL.md` live under
`<skill_dir>`. Run commands from `<workspace_root>` and invoke scripts by their full path
(`"$PY" "$SKILL_DIR/scripts/..."`) so workspace files resolve correctly.

**Default method (code-first CDP, benchmark winner):**
For every job, run a **single Python Playwright-over-CDP script** against the persistent **headed**
Chrome on `http://127.0.0.1:9222` (profile `<workspace_root>/.browser-profile`), doing:

1. **ONE DOM extractor** — visible form controls only, including shadow roots.
2. **ONE map** — map every extracted control to `profile/answer-bank.json` in one reasoning step.
3. **ONE batched fill/upload script** — set all fields, handle dropdowns/widgets, upload the resume,
   stop immediately before the final Submit/Apply button.
4. **ONE validation audit + ONE 1280x800 screenshot** — verify no empty/invalid required fields and
   the resume is attached before stopping.

A ready-made implementation of this loop, plus answer-bank-driven ATS handlers and helpers, is
bundled in `<skill_dir>/scripts/harness/` (optional; see §1.7).

This replaces the per-field `agent_browser` ref loop as the default. The native `agent_browser`
tool is still available for quick ad-hoc inspection/debugging (Appendix A) and as a headed-CDP fallback
(Appendix B), but do **not** use it as the primary form filler.

Benchmark takeaway (5-application ATS benchmark):
- Code-first CDP: 3/5 ready-to-submit (all standard/shadow-DOM/parser ATS), ~122s total,
  3.4 calls/job, 0 API credits.
- Headless `agent_browser`: DataDome/Cloudflare 403 on SmartRecruiters, Rippling and Mercor.
- Hosted browser-cloud automation: 44 credits, ~878s, cap breaches, no auth, only 2/5 ready.
- Pure headed Playwright (fallback) is the strongest alternative: 3/5 ready, ~407s, 3.8 calls/job.

Read `profile/answer-bank.json` before filling anything. Never fabricate an answer; if a required
answer is not in the answer bank, stop and ask the user.

## FIRST: First-run setup on a new machine (ask the user and store their details)

Do this whenever the skill runs on a machine that has not been set up before (missing scripts,
Python package, browser, resume, or `profile/answer-bank.json`). It is safe to run repeatedly.
Paths below are relative to `<workspace_root>` (the user's working directory, or
`$JOB_AUTOMATION_ROOT`); the skill's own files live under `<skill_dir>` (the folder containing this
`SKILL.md`).

1. Select the workspace `.venv` Python if it exists (otherwise `python`), then run the setup check:
   ```bash
   if [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe; elif [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY=python; fi
   SKILL_DIR="$(cd "$(dirname "$SKILL_MD_PATH")" && pwd)"   # or the installed skill folder containing SKILL.md
   PYTHONIOENCODING=utf-8 "$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --check --json
   ```
   (Use `python3` if `python` is not found.)
   - Exit code `0` and `"ready": true` = everything needed is present.
   - Exit code `1` = something is missing; the JSON lists `missing_details`, `missing_prereqs`,
     `next_steps`, `runtime` (uv, `.venv`, preferred Python), plus detected `chrome`, `cdp`,
     `resume` and `optional_tools`, and `workspace_root`.
   - The check never changes `profile/answer-bank.json`; it writes a machine snapshot to
     `profile/setup-state.json` with a local ISO-8601 `checked_at` timestamp.

2. **Python environment: prefer `uv` + a workspace `.venv` created by uv.**
   - If `uv --version` works, create/repair `.venv` and install Playwright into it:
     ```bash
     uv venv .venv
     uv pip install playwright --python .venv
     ```
     (or run `PYTHONIOENCODING=utf-8 "$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --setup-env`,
     which uses uv when available). Re-select `PY` as in step 1 and use that `.venv` Python for
     **every** command and script in this skill (setup check, `--from-json`, `gmail_otp.py`, and every
     per-job extractor/fill/audit script).
   - If `uv` is **not** installed: **ask the user whether they want to install `uv`** (recommended;
     it creates an isolated `.venv` quickly). If they agree, install it:
     - Windows: `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`
     - macOS/Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`
     - or: `python -m pip install uv`
     Then verify `uv --version` and run `uv venv .venv` + `uv pip install playwright --python .venv`.
     If the user declines, fall back to a stdlib venv (`python -m venv .venv`, then
     `.venv/Scripts/python.exe -m pip install playwright` on Windows or
     `.venv/bin/python -m pip install playwright` elsewhere) or system Python
     (`python -m pip install playwright`).
   - Never delete or recreate an existing `.venv` without asking the user first (it may contain
     their other packages).

3. **If `missing_details` is non-empty: ask the user for each missing detail and store it.**
   Never guess or invent personal facts.
   - Use each item's `question` field to ask the user in chat (or run
     `"$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --questions-json` to list only the missing
     questions).
   - Store the answers by merging a JSON object into `profile/answer-bank.json` (only missing/empty
     fields are filled by default; if the user wants to change an existing value, confirm with them
     and add `--overwrite-existing`):
     ```bash
     PYTHONIOENCODING=utf-8 "$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --from-json - <<'EOF'
     {
       "personal": {"first_name": "...", "last_name": "...", "full_name": "...", "email": "...", "phone": "+91..."},
       "links": {"linkedin": "...", "github": "..."}
     }
     EOF
     ```
     Any nested subset is fine; existing values are preserved unless `--overwrite-existing` is passed.
     `personal.full_name` is derived from `first_name` + `last_name` if omitted.
   - Or, if the user prefers to type answers in the terminal themselves:
     `"$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --interactive`.
   - All personal details live in `profile/answer-bank.json` — the source of truth for every form.
     **Never store passwords, OTP codes or login secrets there.**

4. **If `missing_prereqs` is non-empty: walk the user through each fix in order** (the check output
   includes an exact `fix` string for every item):
   - `python>=3.10` — install Python 3.10+ from https://www.python.org/downloads/ and ensure
     `python` is on PATH.
   - `uv` (recommended) — if uv is missing, ask the user if they want to install it (see step 2),
     then run `"$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --setup-env` (or
     `uv venv .venv && uv pip install playwright --python .venv`).
   - `uv-venv` — run `"$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --setup-env` (prefers uv; falls
     back to `python -m venv`).
   - `playwright-python` — run `"$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --setup-env`
     (equivalent to `uv pip install playwright --python .venv` when uv is available, else
     `python -m pip install playwright`). The default loop uses system Chrome/Edge over CDP, so
     `playwright install chromium` is only needed for the optional headless fallback.
   - `chrome-or-edge` — install Google Chrome or Microsoft Edge.
     `"$SKILL_DIR/scripts/browser_start.sh"` auto-detects standard paths; set
     `CHROME_BIN=/path/to/browser` if it is installed elsewhere.
   - `repo-files` — reinstall the skill or restore any missing files inside `<skill_dir>` (keep the
     `skills/job-apply/` structure intact).
   - `resume-pdf` — copy an existing resume PDF into the workspace:
     `"$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --resume "<path-to-resume.pdf>"` (copies to
     `build/<Full_Name_With_Underscores>_Resume.pdf`), or build it from `main.tex` with
     `bash "$SKILL_DIR/scripts/build_resume.sh"` (requires MiKTeX/pdflatex).
   - `tracker-file` — create an empty tracker if missing:
     `mkdir -p jobs && touch jobs/applications.jsonl`.
   - `cdp-9222` — start the visible persistent Chrome:
     ```bash
     bash "$SKILL_DIR/scripts/browser_start.sh"
     curl -s --max-time 5 http://127.0.0.1:9222/json/version
     ```
     Never point it at the user's everyday Chrome profile.

5. **One-time browser logins (the user does these, never the agent):** in the visible Chrome window,
   ask the user to sign in themselves to Gmail (needed only for reading OTP codes via
   `"$SKILL_DIR/scripts/gmail_otp.py"`) and to any job portals that use Google sign-in. Never ask
   for or type their password, never create accounts. Optional check:
   `"$PY" "$SKILL_DIR/scripts/gmail_otp.py" --json`.

6. Re-run `"$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --check --json` and continue with §1 only
   when `"ready": true` (or the user explicitly accepts the remaining warnings).

On subsequent runs, just re-run `--check`; it is idempotent and shows the stored setup state.

## 0. Non-negotiable facts

- **Resume PDF:** `build/<Full_Name_With_Underscores>_Resume.pdf` under `<workspace_root>`
  (derived from `personal.full_name` in `profile/answer-bank.json`). The setup script detects it or
  copies it via `--resume`; rebuild from `main.tex` with
  `bash "$SKILL_DIR/scripts/build_resume.sh"` if needed.
- **Profile / answers:** `profile/answer-bank.json` (source of truth), plus optional
  `profile/candidate-profile.md`.
- **Tracker:** `jobs/applications.jsonl` — append-only via
  `"$PY" "$SKILL_DIR/scripts/log_event.py" '<json>'`; never rewrite or delete history.
- **Earliest start date to quote:** application date +
  `availability.notice_period_quoted_days` from `profile/answer-bank.json` (typically 30 days; e.g.
  applied 2026-12-23 with 30 days -> `2027-01-22`).
- **Browser for the default loop:** the visible, persistent Chrome started by
  `bash "$SKILL_DIR/scripts/browser_start.sh"` on CDP port **9222**, using profile
  `<workspace_root>/.browser-profile`.
  - **NEVER** touch the user's everyday Chrome profile.
  - **NEVER** run `taskkill //IM chrome.exe //F` or `"$SKILL_DIR/scripts/browser_start.sh" stop`.
  - Per job: `context.new_page()`, set viewport 1280x800, and at the end close **only that page**
    (`page.close()`). Never call `browser.close()` or `context.close()`.
- **Other browser profile:** `<workspace_root>/.agent-browser-profile` is the dedicated "jobs"
  profile used by native `agent_browser` sessions. Do not confuse it with `.browser-profile`.
- **Never use Firecrawl Cloud (`firecrawl scrape` / `firecrawl interact`) for applications**:
  it burns credits and is much slower. If the workspace declares a zero-credit discovery
  policy (for example `scripts/discovery/config.json` with `firecrawl_credits_budget: 0`),
  do **not** call Firecrawl or Alexandria at all; consume the local/free discovery outputs instead.

### Answer bank fields (always read from `profile/answer-bank.json`)

The answer bank holds the user's facts for every form. Typical structure:

- `personal`: `first_name`, `middle_name`, `last_name`, `full_name`, `preferred_name`, `email`,
  `phone`, `phone_display`, optional `phone_country_code` (e.g. `+91`; otherwise derived from
  `phone_display`), `current_location` (`city`, `state`, `country`, `country_code`),
  `postal_address` (`street`, `city`, `state`, `postal_code`, `country`), `relocation`
- `links`: `linkedin`, `github`, `portfolio`, `projects`
- `work_authorization`: `citizenship`, `requires_sponsorship`, `willing_to_relocate`,
  `target_locations`
- `availability`: `notice_period_days`, `notice_period_quoted_days`, `notice_period_negotiable`,
  `earliest_start_date_rule`
- `compensation`: `currency`, optional `currency_name`, `salary_floor_annual`,
  `expected_ctc_numeric`, `current_ctc`, `expected_ctc_display`, `current_ctc_display`,
  optional `current_ctc_lpa` / `expected_ctc_lpa`,
  `current_ctc_breakup_fixed_variable_esops`
- `experience_summary`: `years_experience`, `current_title`, `current_company`, `current_location`,
  `started`
- `education`: list of `{institution, location, degree, dates}` (optional `field_of_study`)
- `certifications`, `target_roles`, `skills` (optional `skills_summary` string)
- `eeo_and_demographics`: `gender`, `date_of_birth`, EEO defaults
- `application_question_defaults`: `why_leaving_current_role`, `willing_to_relocate`,
  `sms_consent`, `cover_letter` guidance, optional `bio`, `skills_summary`,
  `location_preference`, `employment_agreements_or_post_employment_restrictions`,
  `relatives_at_company`

Rules:
- Always read the JSON; never hardcode any value in a script or message.
- **Notice period:** quote `availability.notice_period_quoted_days` (never the actual
  `notice_period_days` if they differ). For notice-period range selects choose the range that
  contains the quoted days.
- **Earliest start date:** compute per application as
  `application_date + notice_period_quoted_days` and format as ISO date.
- **EEO / demographics:** use `eeo_and_demographics` defaults ("Prefer not to answer" /
  "Decline to self-identify" if offered); else leave blank.
- **SMS consent:** default to declining ("No - I do not consent to receiving text messages") unless
  the user says otherwise.
- **Portfolio/website:** if `links.portfolio` is null and a field is required, use `links.github`
  and note it.
- **Cover letter:** only if required; write 2-3 factual sentences from
  `profile/answer-bank.json` / `profile/candidate-profile.md`. Never invent experience.

## 1. Default per-job loop (code-first — do this first)

### 1.0 Preconditions

In every command block, `$PY` is the workspace `.venv` Python if it exists, else `python`:

```bash
cd "<workspace_root>"                         # or set JOB_AUTOMATION_ROOT
if [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe; elif [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY=python; fi
SKILL_DIR="<path-to-installed-skill-dir>"      # folder containing SKILL.md
PYTHONIOENCODING=utf-8 "$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --check --json   # must show ready: true
bash "$SKILL_DIR/scripts/browser_start.sh"   # idempotent; starts headed Chrome on CDP 9222 if needed
curl -s --max-time 5 http://127.0.0.1:9222/json/version   # must return Browser/V8/ws URL
```
If `setup_prereqs.py` reports missing details or prerequisites, complete the **First-run setup**
section above before opening any job page.
- Process one job at a time in its own script process. Use `PYTHONIOENCODING=utf-8` for Python.
- Run every Python command and per-job script with the workspace `.venv` Python (`$PY`) when it
  exists; create the `.venv` with `uv` as described in the First-run setup section if it does not
  exist.
- Keep the run under a **180-second hard watchdog** per job (see §3.5).
- Write logs/artifacts per job (e.g. `resumes/<id>/` or a temp dir); do not modify `profile/`,
  `main.tex` or `jobs/applications.jsonl` except by appending via
  `"$SKILL_DIR/scripts/log_event.py"`.

### 1.1 Connect and open a dedicated page

Use the `"$SKILL_DIR/scripts/browser.py"` pattern (it never closes the browser) or the equivalent
inline code:

```python
import json, os, time
from pathlib import Path
from playwright.sync_api import sync_playwright

# Run from the workspace root (or set JOB_AUTOMATION_ROOT).
ROOT = Path(os.environ.get("JOB_AUTOMATION_ROOT") or Path.cwd())
ANSWER_BANK = json.loads((ROOT / "profile/answer-bank.json").read_text(encoding="utf-8"))
_full_name = (ANSWER_BANK.get("personal", {}).get("full_name") or "").strip()
if not _full_name:
    _p = ANSWER_BANK.get("personal", {})
    _full_name = f"{_p.get('first_name', '').strip()} {_p.get('last_name', '').strip()}".strip()
_resume_name = "_".join(_full_name.split()) + "_Resume.pdf" if _full_name else "Resume.pdf"
RESUME = os.environ.get("RESUME_PDF") or str(ROOT / "build" / _resume_name)
CDP_URL = os.environ.get("CDP_URL", "http://127.0.0.1:9222")

def connect():
    pw = sync_playwright().start()
    browser = pw.chromium.connect_over_cdp(CDP_URL)
    context = browser.contexts[0]
    page = context.new_page()
    page.set_viewport_size({"width": 1280, "height": 800})
    page.set_default_timeout(15000)
    # Safety net: never let a click open the native Windows file picker.
    page.on("filechooser", lambda fc: fc.set_files(RESUME))
    return pw, page

def close(pw, page):
    try:
        page.close()          # close ONLY our page
    finally:
        pw.stop()             # disconnect; NEVER close the shared browser
```

`scripts/browser.py` exposes the same connection as a context manager (`from browser import Browser`
when the script's directory is on `sys.path`); if you use it, create your own page
(`page = b.context.new_page()` or `b.new_tab(url)`) and close only that page.

### 1.2 ONE extractor (JS)

Run this once after reaching the form; save the full JSON to a log file and read the compact summary
(`controls`, `required_controls`, `buttons`, `errors`). It filters out header/nav/footer noise and
returns only visible controls, including open shadow roots.

```javascript
() => {
  const SEL = 'input, select, textarea, [role="combobox"], [role="listbox"], [role="radio"], [role="checkbox"], [role="button"], spl-input, spl-select, spl-checkbox, spl-button, spl-dropzone, spl-textarea, spl-autocomplete, spl-phone-field, button';
  const NOISE = new Set(['NAV', 'FOOTER', 'HEADER']);
  const vis = el => {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return false;
    const cs = getComputedStyle(el);
    return cs.display !== 'none' && cs.visibility !== 'hidden' && cs.opacity !== '0';
  };
  const noisy = el => {
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) if (NOISE.has(n.tagName)) return true;
    return false;
  };
  const deep = (root, sel, acc = []) => {
    root.querySelectorAll(sel).forEach(e => acc.push(e));
    root.querySelectorAll('*').forEach(e => { if (e.shadowRoot) deep(e.shadowRoot, sel, acc); });
    return acc;
  };
  const labelFor = el => {
    const parts = [];
    try { if (el.labels) for (const l of el.labels) parts.push(l.innerText.trim()); } catch (e) {}
    const aria = el.getAttribute('aria-label'); if (aria) parts.push(aria.trim());
    const ph = el.getAttribute('placeholder'); if (ph) parts.push('placeholder:' + ph.trim());
    if ((el.tagName || '').toLowerCase().startsWith('spl-') && el.getAttribute('label')) parts.push(el.getAttribute('label').trim());
    return parts.filter(Boolean).join(' | ').replace(/\s+/g, ' ').slice(0, 200);
  };
  const items = deep(document, SEL).filter(el => vis(el) && !noisy(el)).map(el => {
    const tag = el.tagName.toLowerCase();
    const isBtn = tag === 'button' || tag === 'spl-button' || el.getAttribute('role') === 'button';
    const item = {
      tag,
      type: el.getAttribute('type') || '',
      id: el.id || null,
      name: el.getAttribute('name') || null,
      required: !!(el.required || el.getAttribute('required') !== null || el.getAttribute('aria-required') === 'true'),
      disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
      value: (el.value === undefined || el.value === null) ? '' : String(el.value).slice(0, 200),
      label: labelFor(el),
      text: isBtn ? (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 100) : null,
      shadow: (() => {
        const path = []; let n = el;
        while (n) { const r = n.getRootNode && n.getRootNode(); if (r && r.host) { path.unshift(r.host.tagName.toLowerCase() + (r.host.id ? '#' + r.host.id : '')); n = r.host; } else break; }
        return path;
      })()
    };
    if (tag === 'select') item.options = Array.from(el.options).map(o => ({ value: o.value, text: o.textContent.trim(), selected: o.selected }));
    return item;
  });
  const errors = deep(document, '[role="alert"], .error, [class*="error"], [class*="invalid"], .field-validation-error, spl-helper-text')
    .filter(vis).map(e => (e.innerText || '').trim()).filter(t => t && t.length < 200);
  return {
    url: location.href, title: document.title, viewport: [innerWidth, innerHeight],
    totals: { controls: items.filter(x => !x.text).length, required_controls: items.filter(x => !x.text && x.required).length, buttons: items.filter(x => x.text).length },
    controls: items.filter(x => !x.text), buttons: items.filter(x => x.text), errors: [...new Set(errors)].slice(0, 40)
  };
}
```

Also capture the URL/title of the form and all visible button texts. If the URL is a sign-in wall,
stop and classify `blocked_question` / `blocked_auth` (see §3.4).

### 1.3 ONE map

Map every control returned by the extractor against `profile/answer-bank.json` using the fields in
§0. For each control decide: value, selector (prefer unique id/name; for shadow DOM use the
documented `input#id` / `spl-*` selectors), and whether it is required, optional, or a forbidden
account-creation field. Never guess a missing personal answer.

### 1.4 ONE batched fill/upload script

Reach the application form first (Apply / I'm interested / Apply now / APPLY / Next), then set all
fields in one pass. Always stop before the final Submit/Apply button.

- Use `locator.fill()` for text/textarea, `locator.select_option()` for native selects,
  `locator.check()/uncheck()` for checkboxes/radios, `locator.set_input_files(RESUME)` for files.
- After programmatic value changes on React/Select2-style widgets, explicitly dispatch events:
```python
def set_value(page, selector, value):
    loc = page.locator(selector).first
    loc.scroll_into_view_if_needed(timeout=5000)
    loc.fill(str(value))
    loc.evaluate("""el => {
      el.dispatchEvent(new Event('input',  { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      el.dispatchEvent(new Event('blur',   { bubbles: true }));
    }""")
```
  For inputs that ignore `fill()`, set via the native value setter + dispatch `input`/`change`/`blur`.
- For react-select: click the control, type/fill the option text, click
  `.select__menu [role="option"]` with matching text (or keyboard ArrowDown + Enter).
- For Select2/AJAX dropdowns: click the dropdown container, wait for the option list, then click the
  matching option and re-extract because dependent options may change.
- For SmartRecruiters shadow DOM: Playwright CSS pierces shadow roots, but qualify `input#...` so you
  hit the native inner input, not the `spl-input` host.
- **Resume upload:** call `locator.set_input_files(RESUME)` directly on the hidden file input. **Never
  click** "Upload From Computer", `#methodButton--file`, or any upload trigger that opens the native
  Windows file picker. See §3.1 for per-ATS file selectors.
- **Stop before submit:** do not click the final Submit / Apply / Submit Application button, even if
  the button is enabled. The final step is the user's decision.

### 1.5 ONE audit + screenshot

Run a single validation audit and one viewport screenshot (1280x800, `full_page=False`) before stopping:

```javascript
() => {
  const vis = el => {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return false;
    const cs = getComputedStyle(el);
    return cs.display !== 'none' && cs.visibility !== 'hidden';
  };
  const deep = (root, sel, acc = []) => {
    root.querySelectorAll(sel).forEach(e => acc.push(e));
    root.querySelectorAll('*').forEach(e => { if (e.shadowRoot) deep(e.shadowRoot, sel, acc); });
    return acc;
  };
  const req = deep(document, 'input, select, textarea').filter(el => {
    const t = (el.getAttribute('type') || '').toLowerCase();
    if (['hidden', 'submit', 'button'].includes(t)) return false;
    if (!vis(el)) return false;
    if (!(el.required || el.getAttribute('aria-required') === 'true')) return false;
    return true;
  }).map(el => ({
    tag: el.tagName.toLowerCase(), id: el.id || null,
    value: el.type === 'checkbox' ? (el.checked ? 'checked' : '') : (el.value || ''),
    valid: el.checkValidity(), msg: el.validationMessage || ''
  }));
  return {
    url: location.href, title: document.title, viewport: [innerWidth, innerHeight],
    required_total: req.length,
    required_empty: req.filter(x => !x.value).map(x => x.id || x.tag),
    required_invalid: req.filter(x => !x.valid).map(x => ({ id: x.id, msg: x.msg })),
    files: deep(document, 'input[type=file]').map(el => ({ id: el.id || null, testid: el.getAttribute('data-testid'), files: Array.from(el.files || []).map(f => f.name) })),
    visible_errors: [...new Set(deep(document, '[role="alert"], .error, [class*="error"], [class*="invalid"], .field-validation-error, spl-helper-text')
      .filter(vis).map(e => (e.innerText || '').trim()).filter(t => t && t.length < 200))].slice(0, 30),
    body_mentions_resume: /_Resume\.pdf|uploaded successfully/i.test(document.body ? document.body.innerText : ''),
    buttons: deep(document, 'button, spl-button, input[type=submit]').filter(vis)
      .map(e => ({ text: (e.innerText || '').trim().slice(0, 80), disabled: !!e.disabled || e.getAttribute('aria-disabled') === 'true' })).slice(0, 40)
  };
}
```

- A file input often clears after upload (e.g. Greenhouse/SmartRecruiters); treat a previously
  succeeded upload plus `body_mentions_resume` / the visible file chip as attached.
- Treat a job as ready only when every required field is filled and valid, the resume is attached,
  and no visible validation error remains.
- Take the screenshot at 1280x800 (`page.screenshot(path=..., full_page=False)`). Keep a copy under the
  job's artifacts dir. Do not use `--full`.

### 1.6 Stop / classify

- Ready to submit: stop, report to the user with the audit summary and screenshot path.
- Missing answer / CAPTCHA / login / account creation / assessment / payment -> stop, mark
  `blocked_question` (or `blocked_auth`, `blocked_captcha` in benchmark-style logs), and tell the user
  exactly what is needed.
- Only after the user confirms (or per their explicit policy in the current run), click the final
  Submit, then wait for the confirmation text and log via
  `"$SKILL_DIR/scripts/log_event.py"`.

### 1.7 Optional bundled harness (`scripts/harness/`)

`<skill_dir>/scripts/harness/` bundles a working implementation of this loop. All harness scripts
read personal facts from `<workspace_root>/profile/answer-bank.json`, find sibling files via their
own location, and use `<workspace_root>` (or `$JOB_AUTOMATION_ROOT`) for `profile/`, `build/`,
`jobs/` and `resumes/`. Use the workspace `.venv` Python (`$PY`).

| Script | Purpose |
|---|---|
| `setup_job.py` | Create a per-job workspace from `jobs/candidates.json` (or `--url`), append a `shortlisted` tracker event, and tailor/compile the resume. |
| `apply.py` | Run one job end-to-end via its ATS handler (`--id <id>`): fill → audit → stop before submit; `--submit` only after user approval; logs to `jobs/applications.jsonl`. |
| `tailor.py` | Reorder only true `main.tex` content for a job description, verify no claims were added, compile with `build_resume.sh`, and verify ATS text extraction. |
| `qa.py` | Answer a free-form form question from the answer bank (`resolve`, `resolve_yesno`, `pick_option`); unknown answers return `None` and are never invented. |
| `lib.py` | Shared `Session` (Playwright over CDP, one tab, never closes the shared browser), field helpers (`set_input`, `select_native`, `set_by_label`, `wait_text`, `react_select`), and all answer-bank-derived constants. |
| `probe.py` | Open a job or URL in the headed browser and print the extractor summary (`python .../probe.py --id <id>` or `--url <url> --click "Apply" --shot out.png`). |
| `survey.py` | Open job URLs, click common Apply buttons, and print required/optional controls without filling anything. |
| `pool.py` / `screen.py` | Build `jobs/candidates.json` from legacy `hb*.json` / `web*.json` and normalized `disc*.json` discovery files, then score/rank candidates. |
| `mark_applied.py` | Manually promote a job to `applied` in `job.json` + tracker after a confirmed submission (`--id <id> --confirmation "..."`). |
| `extract.js` / `audit.js` | The DOM extractor and pre-submit audit used by `lib.Session.extract()` / `Session.audit()`. |

Typical harness commands (run from `<workspace_root>`):

```bash
# create a per-job folder, log it as shortlisted, tailor the resume
"$PY" "$SKILL_DIR/scripts/harness/setup_job.py" --url "https://board.example/job/123"

# fill + audit + stop before submit (never passes --submit without the user's okay)
"$PY" "$SKILL_DIR/scripts/harness/apply.py" --id <job-id>

# inspect a form without filling it
"$PY" "$SKILL_DIR/scripts/harness/probe.py" --url "https://board.example/job/123" --shot artifacts/form.png

# after the user submits and you confirm the confirmation text
"$PY" "$SKILL_DIR/scripts/harness/mark_applied.py" --id <job-id> --confirmation "Thank you for applying"
```

Bundled ATS handlers: `ashby`, `breezyhr`, `dover`, `eightfold`, `greenhouse`, `greythr`, `lever`,
`manatal`, `recruitee`, `recruiterflow`, `smartrecruiters`, `teamtailor`, `trakstar`, `workable`,
`wpjobopenings`. If no handler exists for an ATS, fall back to the inline loop in §1 (extractor →
map → batched fill → audit) and add a handler if useful. Handler code is a reference: always verify
against the live form with the audit and screenshot before stopping.

### 1.8 Free discovery inputs (bundled)

Zero-credit discovery, filtering, and redirect resolution are bundled in `<skill_dir>/scripts/`
(`discover_jobs.py`, `ats_poller.py`, `jobspy_provider.py`, `search_fetch_router.py`,
`discovery_common.py`, `sync_ats_boards.py`, `hard_filter.py`, `resolve_apply_url.py`, and
`discovery/{hiringcafe_source,mcp_client,normalize,policy}.py`). Starter templates live in
`<skill_dir>/templates/` (`job-preferences.example.json`, `discovery-config.example.json`) and a
slash-command prompt template lives at `<skill_dir>/prompts/job-run.md`.

All user data stays under `<workspace_root>` (`profile/job-preferences.json`,
`profile/discovery-config.json` or `scripts/discovery/config.json`, `scripts/ats_boards.csv`,
`scripts/discovery_usage.json`, `.env`, `jobs/`). Run:

```bash
"$PY" "$SKILL_DIR/scripts/discover_jobs.py" --target-new 50
"$PY" "$SKILL_DIR/scripts/harness/pool.py"
"$PY" "$SKILL_DIR/scripts/hard_filter.py" --show 40
```

`pool.py` builds `jobs/candidates.json` from normalized `jobs/search/disc*.json` files (and recent
legacy `hb*.json` / `web*.json` files within `freshness.ignore_legacy_snapshots_older_than_days`,
default 14 days, unless `--include-legacy` is passed), canonicalizing URLs and skipping any
candidate whose `url`, `apply_url`, or `source_url` is already tracked.

### 1.9 Autonomous 4-phase chat workflow (recommended)

When a user wants end-to-end chat-driven job search and applying without manual CLI steps or
external LLM API scripts, run this 4-phase loop:

1. **Phase 1 — Discover & Hard-Filter:**
   - Run `"$PY" "$SKILL_DIR/scripts/discover_jobs.py"` (when discovery is requested or the pool is
     stale) → `"$PY" "$SKILL_DIR/scripts/harness/pool.py"` →
     `"$PY" "$SKILL_DIR/scripts/hard_filter.py"` (enforces `profile/job-preferences.json` hard
     blacklists, pay floor, locations, YOE ceiling, freshness, and cross-platform dedupe).
   - Respect any zero-credit discovery policy declared in workspace config (no paid search/scrape
     calls when budget is 0).

2. **Phase 2 — Agent In-Context Screening & Approval Gate:**
   - Read `profile/job-preferences.json` (if present), `profile/candidate-profile.md` (if present),
     and the top 40–60 survivors from `jobs/filtered_candidates.json` (or `jobs/candidates.json`).
   - Inspect **full job descriptions** in-context to catch disguised blacklisted stacks (for
     example, a generic title whose JD centers on an excluded stack), hidden YOE/language gates
     inside body text that contradict header metadata, explicit posting expiration dates (such as
     `Job Posting End Date` at the bottom of the JD), or location/pay mismatches.
   - Write `jobs/active_batch.json` with each proposed candidate carrying a sequential `#`,
     `bucket` (`"bullseye"` or `"adjacent"`), `fit_score`, `age`, `company`, `role`,
     `primary_stack`, `location`, `pay`, `board`, `url`, `why_and_risks`, and
     `"approval_status": "pending_approval"`.
   - Present a numbered markdown table split into **Bullseye Matches** and
     **Adjacent / Wiggle-Room Matches**:
     `| # | Fit | Age | Company | Role | Primary Stack | Location/Pay | One-line why + risks |`
   - **HARD STOP:** NEVER run `setup_job.py` or `apply.py --submit` for a new batch until the user
     explicitly confirms which items to apply to in chat.

3. **Phase 3 — Conversational Approval & Preference Learning:**
   - Parse the user's natural-language confirmation (for example:
     `"approve 1-10, drop 4, blacklist company X / tech Y"`).
   - Flip only confirmed items in `jobs/active_batch.json` to `"approval_status": "approved"`
     (mark dropped items `"rejected"` or `"skipped"`).
   - Persist any newly requested company or tech-stack blacklists directly into
     `profile/job-preferences.json` (`companies.blacklist`, `roles.hard_blacklist_title_terms`,
     `tech_stack.hard_blacklist_primary_stack`) so future runs enforce them deterministically.

4. **Phase 4 — Autonomous Bulk Apply & Ambiguity Handling:**
   - For each item in `jobs/active_batch.json` with `"approval_status": "approved"` (one job at a
     time, under the §3.5 per-job timeout):
     1. If `board == "hiringcafe"` (or the URL points to an aggregator redirect page), run
        `"$PY" "$SKILL_DIR/scripts/resolve_apply_url.py" "<url>"` first so the direct ATS URL and
        real board are passed to `setup_job.py` and the matching ATS handler fires.
     2. Run `setup_job.py --url "<resolved-url>"` (creates `resumes/<id>-<slug>/`, logs
        `shortlisted`, and invokes `tailor.py` to reorder true resume content only), then run
        `apply.py --id <job-id> --submit` (only for explicitly approved items).
     3. **Ambiguity escalation:** If `apply.py` returns `blocked_question` or non-empty
        `unresolved` fields, inspect `resumes/<id>-*/extract.json`, `audit.json`, and `form.png`.
        If a missing field is clearly answerable from `profile/answer-bank.json` or
        `profile/candidate-profile.md` (just phrased differently or rendered via a custom widget),
        resolve it directly via Playwright over CDP or a per-job `custom_answers` override and
        submit. Never guess unknown personal facts, never solve CAPTCHAs, never create accounts or
        accept registration privacy consents — park genuine blockers as `blocked_question`, close
        only that job's tab, and continue to the next approved job.
     4. Update `jobs/active_batch.json` after each job (`status`, `job_id`, `confirmation`,
        `blocked_reason`, `updated_at`) — `apply.py` also appends the matching event to
        `jobs/applications.jsonl` in a `finally` block so disk state and tracker never drift.
   - Finish with a concise digest grouped into **Applied**, **Blocked** (with exact missing
     questions/links so the user can answer in one reply), and **Closed/Failed**.

## 2. Fallback rule (targeted Playwright over CDP)

If after the first code-first pass any required control is still empty/invalid, or the extractor
misses a custom widget, or a widget errors once (Select2/AJAX/shadow-DOM/datepicker), **do not loop
native `agent_browser` refs**. Switch immediately to a targeted Playwright-over-CDP script on the
same tab/profile:

1. Re-extract just the failing region (element details, labels, options, DOM/shadow path).
2. Fix that widget with direct Playwright locators (`get_by_label`, `get_by_role`, `locator(...)`,
   keyboard navigation, or `evaluate` clicks), with explicit `input`/`change`/`blur` events.
3. Re-run the validation audit (§1.5), take the 1280x800 screenshot, and stop before submit.

This pure headed-Playwright approach achieved the same 3/5 ready-to-submit as the code-first loop in
the benchmark and is the proven fallback when a generic extractor/fill pass is insufficient.

If a widget still cannot be driven, use the native `agent_browser` vision fallback in Appendix A
for diagnosis only; do not leave a real application half-submitted.

## 3. Hard-won rules and ATS specifics

### 3.1 File upload must not open the Windows picker

- Always `page.locator("<file input>").set_input_files(RESUME)` on the hidden input even if it is
  not visible.
- Never click an element that triggers the OS file dialog in headed Chrome ("Upload From Computer",
  `#methodButton--file`, "Attach", etc.). This can block a run repeatedly with the Windows file
  picker.
- Register `page.on("filechooser", lambda fc: fc.set_files(RESUME))` as a safety net.

File-input selectors verified in the benchmark:

| ATS | File input / upload note |
|---|---|
| Greenhouse | `#resume` (input disappears after upload; verify filename text in page) |
| SmartRecruiters oneclick-ui | `input#spl-dropzone-file-input-1` (inside shadow `spl-dropzone`; `input#` qualifier required) |
| Rippling | first `input[type=file]` / `input[data-testid="input-resume"]`; upload FIRST, wait ~4-5s for parser, then reset names |
| HARMAN Avature | hidden `#resumeFile` via `set_input_files`; reveal `#methodButton--fileFieldSetContainer` (`display:block`), then click `#uploadFileResume` (Continue) to reach `ApplicationForm`. Never click `Upload From Computer` / `#methodButton--file`. |

### 3.2 Dynamic fields and parser garbage

- After a dependent select (e.g., phone country selection), re-extract/re-audit: the phone
  field can change id and new required fields can appear (e.g., "Local Name").
- Resume parsers overwrite facts wrongly: Rippling and HARMAN split the full name wrongly (e.g.
  `First=<first word>`, `Last=<remaining words>`) and can invent a bogus work row or an old
  education row. Always reset First name / Last name to the values in `profile/answer-bank.json`,
  and remove/correct bogus rows.
- Re-extract after every navigation/Next/modal; shadow-DOM hosts can be matched instead of their
  inner inputs.

### 3.3 ATS-specific quick reference

- **Greenhouse** (`job-boards.greenhouse.io/...`): click the `Apply` button to expand the inline
  form. Fields: `#first_name`, `#last_name`, `#preferred_name`, `#email`, `#country` (react-select;
  choose the country code from the answer bank), `#phone`, `#candidate-location` (autocomplete; type
  the city from `answer-bank.json` and click the matching suggestion), `#resume`, custom
  `#question_<id>` react-selects. Submit button text: `Submit application` (DO NOT CLICK). Common
  required question: "Are you legally permitted to work in the country where the job is located?"
  -> answer from `work_authorization` in the answer bank.
- **SmartRecruiters oneclick-ui** (`jobs.smartrecruiters.com/...`): click `I'm interested` (or
  `#st-apply`) -> URL becomes `.../oneclick-ui/company/...`. Shadow DOM selectors:
  `input#first-name-input`, `input#last-name-input`, `input#email-input`,
  `input#confirm-email-input`, `input#spl-form-element_10` (city autocomplete ->
  `spl-select-option[value=...]`), `input#spl-form-element_5` (phone; country code select),
  `input#linkedin-input`, `input#spl-dropzone-file-input-1` (resume). For required Experience
  entries: `Title*` (`spl-autocomplete`) clears on blur unless you click a `spl-select-option`;
  avoid hardcoding `spl-form-element_N` IDs (they regenerate on reopen). The `From*` month picker
  is a **flatpickr** inside `spl-date-field.shadowRoot` -> `spl-date-picker` — calling `.fill()`
  directly defaults the year to the current year; instead click
  `span.flatpickr-prev-month[aria-label="Previous year"]` until
  `span.flatpickr-monthSelect-month[aria-label="Month 1, YYYY"]` appears, click it, and verify
  `input_value()` matches `YYYY-MM-01`. After clicking `spl-button:has-text("Next")`, wait for
  `/screening` **and** `spl-radio` count > 0 before answering questions inside shadow roots.
  Stop before `Submit`.
- **Pinpoint HQ** (`*.pinpointhq.com`): single-page form. Click `.react-select__placeholder`
  with `force=True` rather than the covered combobox `<input>`, then type and click
  `.react-select__option`. Confirmation lands on `/applications/thanks?...` with text
  `"Your application was received successfully."`
- **Comeet** (`www.comeet.co/jobs/.../apply?...`): often embedded inside an `<iframe>` on a
  company careers page — extract the `comeet.co/.../apply` iframe `src` and open it directly.
  Standard IDs: `#inputFirstName`, `#inputLastName`, `#inputEmail`, `#inputTel`, `#inputNote`,
  `input[type=file]#cv`. Do not tick optional extended-retention `#gdprConsent`.
- **Phenom guest apply** (`careers.<company>.com/.../apply?jobSeqNo=...`): many enterprises that
  also use Workday expose a **login-free guest Phenom wizard** (`personalInformation` ->
  `workAndEducation` -> `jobSpecificQuestions` -> `applicationQuestionnaire` ->
  `applicationReview`). Wait for spinner overlays + `step=` URL change after clicking `Next`.
  On step 2, truncate parsed `experienceData[0].description` to <=1900 chars if validation fails
  and fill missing `educationData[i].degree`. Prefer `"Career Site"` / `"Company Website"` /
  `"Other"` over `"LinkedIn"` for `applicantSource`. Stop at any anti-bot human-verification
  question (e.g. "select the word 'human'") and hand off to the user. Confirmation URL contains
  `applythankyou?status=success`.
- **Zoho Recruit** (`*.zohorecruit.com` / `.in`): wait for the resume-autofill spinner to finish
  before reading or filling fields, reset `First Name` / `Last Name` (parser often keeps only the
  first word) and any malformed LinkedIn URL, and prefer `data-zcqa` attributes
  (`manual_First_Name`, `rec_City`, `manual_Current_Salary`, `manual_Expected_Salary`, etc.) as
  stable selectors. Leave the tab open at `data-zcqa="rec_$Captcha"` for manual CAPTCHA + submit.
- **Aggregator URL resolution caveat:** when an aggregator page fails to expose an apply link in
  CDP (common on JS-heavy aggregators), search via Brave Search API (`BRAVE_API_KEY`) or query
  public ATS board APIs directly (e.g. `api.ashbyhq.com/posting-api/job-board/<org>`,
  `boards-api.greenhouse.io/v1/boards/<org>/jobs`). Always verify the resolved posting's
  **location and exact role title** match the original listing before applying.
- **Rippling** (`ats.rippling.com/...`): click `Apply now` ->
  `/apply?...&step=application`. Upload resume first; wait for parser; reset names. Fill the
  `#field-*` inputs (First, Last, Email, Current company, Phone, Location combobox — type the city
  and click the matching `li[role=option]`) and all required `#field-*` custom questions using the
  answer bank (total experience, GenAI experience, office location, notice period and last working
  day, present CTC, expected CTC). SMS consent:
  `input[name=sms_opt_in][value=false]`. Stop before `button[type=submit]` `Apply`.
- **HARMAN Avature** (`jobsearch.harman.com/.../JobDetail/...`): click `APPLY`
  (`a.button--primary`) -> `ApplicationMethods?jobId=...`. Do the resume upload as in §3.1, then
  reach `ApplicationForm?jobId=...` (3-step wizard: UPLOAD YOUR RESUME -> PERSONAL INFORMATION ->
  REVIEW). It is a very large form (34+ required controls, Select2/AJAX, dynamic IDs). Fill all
  normal fields, then stop at required `Password*` / `Password Confirmation*` and the registration
  privacy consent checkbox: never create an account, never check that consent, never click final
  submit. Report as partial (`blocked_question` for password/consent) with what was filled.
- **Mercor** (`careers-page.com/...`): redirects to WorkOS sign-in (Email / Continue with email /
  Continue with Google / Continue with Apple) and can land on an onboarding profile page with a
  biometric/privacy consent checkbox. Record `blocked_auth` / `blocked_question`; do not create an
  account, do not accept consent, do not upload a resume at the sign-in wall.
- **Lever** (`jobs.lever.co/.../apply`): form is straightforward; hCaptcha on submit must be solved
  by the user -> stop before submit and hand off.
- **Apple / Deloitte / other portals** requiring account sign-in: stop and hand off to the user.

Additional ATS flows covered by the optional harness handlers (§1.7): **Dover** (`jobs.dover.com`),
**Workable**, **Eightfold**, **Breezy HR** (`*.breezy.hr`), **Ashby**, **Recruiterflow**,
**Trakstar** (`*.hire.trakstar.com`), **WP Job Openings / AWSM** (`#awsm-applicant-name`),
**Manatal** (`careers-page.com`), and **GreytHR** (`*.greythr.com`). The same safety rules apply:
stop before submit, never create accounts, never solve CAPTCHAs or fill unknown facts.

### 3.4 Auth / CAPTCHA / OTP boundaries

- Never create accounts, never verify emails, never complete CAPTCHAs on the user's behalf.
- Do **not** use Gmail for job discovery or email alerts; the Gmail fetcher in this skill is only
  for application OTP / verification codes when the user authorizes it.
- Headed `.browser-profile` may have existing Gmail and LinkedIn sessions and gets past DataDome /
  Cloudflare that block headless/fresh sessions. It does NOT mean a sign-in is authorized: stop at
  any sign-up, onboarding consent, or password-creation screen.
- If a CAPTCHA/login blocks the run, record it (`blocked_question`) and ask the user to sign in /
  solve the CAPTCHA themselves in the visible Chrome window (or open a login URL there); never ask
  for their password.
- Gmail OTP fetcher (only when an OTP is actually needed and the user asks/authorizes):

```bash
bash "$SKILL_DIR/scripts/browser_start.sh"
"$PY" "$SKILL_DIR/scripts/gmail_otp.py"
"$PY" "$SKILL_DIR/scripts/gmail_otp.py" --json
"$PY" "$SKILL_DIR/scripts/gmail_otp.py" --query 'from:greenhouse subject:"Security code" newer_than:1d'
"$PY" "$SKILL_DIR/scripts/gmail_otp.py" --query 'newer_than:1d' --all
```
(With `PY` set to `.venv/Scripts/python.exe` on Windows or `.venv/bin/python` on macOS/Linux, else `python`.)
  It reads Gmail via the visible CDP Chrome (`.browser-profile`, where the user is signed in) in a
  temp tab. Output: `{found, code, subject, sender, snippet, links, query, url, matches}`.
  Greenhouse 8-char codes go into `#security-input-0` ... `#security-input-7`, one character each.
  If no rows, ask the user to check the Chrome login or provide the code.

### 3.5 Timeouts and concurrency

- Hard budget: **180 seconds per job** for Playwright/CDP jobs. Run the job script under an
  external subprocess timeout (~200-210s) so a stuck Playwright call cannot hang the run; on timeout,
  attempt a screenshot of the current state, close only your page, and hand off.
- On a typical desktop machine, run at most **2-3 browser agents concurrently**.
- Close every page/tab you opened; verify `curl http://127.0.0.1:9222/json/version` still works.
  Never run `taskkill` or close the user's other tabs.

## 4. Verification and safety gate before/after submit

**Before clicking the final Submit / Apply button**, run the §1.5 audit and verify:

- all required fields are filled (no validation errors, no empty required fields);
- the uploaded resume filename is the correct one (`<Full_Name_With_Underscores>_Resume.pdf` or a
  per-job copy);
- custom screening answers (CTC, notice, start date, visa, relocation, etc.) match
  `profile/answer-bank.json`;
- EEO/voluntary fields are either "Decline to self-identify" / "I don't wish to answer" or left blank;
- never submit with a guessed answer for a required personal question -> stop and ask the user.

Take one 1280x800 screenshot of the filled form before stopping/handoff.

**After the user authorizes/handles submission**, verify the confirmation text (e.g.
`page.get_by_text("Thank you for applying")` or URL `/confirmation`), then log immediately:

```bash
"$PY" "$SKILL_DIR/scripts/log_event.py" '{"id":"<YYYY-MM-DD-NNN>","status":"applied","applied_at":"<local ISO-8601 timestamp>","start_date_quoted":"<application_date + notice days>","artifacts":["build/<Full_Name_With_Underscores>_Resume.pdf"],"notes":"<ATS, answers, exact confirmation text>"}'
```

`log_event.py` writes to `<workspace_root>/jobs/applications.jsonl` (creating `jobs/` if needed)
and fills `updated_at` with the current local ISO-8601 timestamp when omitted (use
`datetime.datetime.now().astimezone().isoformat(timespec="seconds")`).

Status values: `discovered`, `shortlisted`, `skipped`, `blocked_question`, `applied`, `interview`,
`rejected`, `offer`, `withdrawn`. Use `blocked_question` when the user must provide an answer, a
CAPTCHA, an email code or a login.

## 5. Standard per-job checklist (default loop)

1. Read `jobs/applications.jsonl` to get/verify the job id and avoid duplicates (never apply twice).
2. Ensure headed Chrome CDP 9222 is up (`bash "$SKILL_DIR/scripts/browser_start.sh"`), open a
   dedicated page at 1280x800, register the `filechooser` safety net.
3. Navigate to the apply URL, click the Apply/Interested/Next controls, and run **ONE extractor**
   (§1.2). Save full JSON; read compact summary.
4. Map every control to `profile/answer-bank.json` (§0/§1.3).
5. Run **ONE batched fill/upload script** (§1.4): all fields, selects, controls, resume via
   `set_input_files`. Never click final Submit.
6. Run **ONE audit + screenshot** (§1.5). If any required field is empty/invalid or a widget was
   missed -> apply the fallback rule (§2) once.
7. Stop before submit. If blocked by login/account/CAPTCHA/missing answer -> report and mark
   `blocked_question` (never guess/create account/solve CAPTCHA).
8. Only after submission is authorized/completed: confirm success text, log via
   `"$SKILL_DIR/scripts/log_event.py"`, and report company, role, URL, local time (ISO-8601),
   status, confirmation text.

---

## Appendix A — Native `agent_browser` tool (inspection/debugging only)

Use the native `agent_browser` tool for quick ad-hoc inspection, or when you need Set-of-Marks vision
on a page.

- Call the native tool with an `args` array: `{ "args": ["open", "https://..."] }`.
- Explicit session: `{ "args": ["--session", "inspect", "open", "https://..."] }` (always pass the
  same session on every call; close with `["--session","inspect","close"]`).
- For `batch --bail`, put the JSON array of command arrays in `stdin`:
  `{ "args": ["batch", "--bail"], "stdin": "[[\"fill\",\"@e3\",\"value\"],[\"select\",\"@e9\",\"India\"]]" }`.
- **Never pass `--json` in `args`** — the wrapper injects it.
- Viewport first: `{ "args": ["set", "viewport", "1280", "800"] }`.
  Never use `screenshot --full` for inspection (tall pages get downscaled/unreadable).
- `snapshot -i` returns compact `@eN` refs and penetrates open shadow roots and iframes. Refs become
  stale after any navigation, modal open/close, or re-render -> re-snapshot.
- Upload: `{ "args": ["upload", "@e4", "<workspace_root>/build/<Full_Name_With_Underscores>_Resume.pdf"] }`.
- Vision fallback: `["screenshot", "--annotate", "<workspace_root>/.artifacts/<name>.png"]`, read
  the PNG, map badge `[N]` to `@eN`, then act. Suppress cookie banners/modals first. If refs fail,
  try `["find","role","button","click","--name","Submit"]`, `["find","label","Email","fill","..."]`,
  `["scrollintoview","@eN"]`, or explicit `["frame","@eN"]` / `["frame","main"]`.
- **Do not use headless `agent_browser` for external ATS applications**: in the benchmark it was
  blocked by DataDome / Cloudflare on SmartRecruiters, Rippling and Mercor, and its snapshot/ref
  loop needed 12.6 calls/job. Use the headed CDP loop in §1 instead.

## Appendix B — Attaching native `agent_browser` to the headed CDP browser (fallback/debug)

For interactive debugging against the same logged-in Chrome:

```json
{ "args": ["--session", "debug", "--cdp", "9222", "--pin-tab", "set", "viewport", "1280", "800"] }
{ "args": ["--session", "debug", "--cdp", "9222", "--pin-tab", "open", "https://..."] }
{ "args": ["--session", "debug", "--cdp", "9222", "--pin-tab", "snapshot", "-i"] }
```

- `--pin-tab` keeps the session bound to its own tab; `open` creates a tab with its own `targetId`.
- Closing the session may leave the tab open; close ONLY your own tab with
  `curl -s http://127.0.0.1:9222/json/close/<targetId>` (never close other tabs or the browser).
- If you switch between `agent_browser` and Playwright on the same tab, tag the page with a marker
  (e.g. `window.__AUTOMATION_ARM = '...'`) and find it among `context.pages` by evaluating the marker.
- This hybrid was useful but slower (6.8 calls/job, ~495s total in the benchmark) and is not the
  default.
