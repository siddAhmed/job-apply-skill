---
name: job-apply
description: Apply to a job posting with the default code-first Playwright-over-CDP loop (1 DOM extractor / 1 answer-bank map / 1 batched fill+upload / 1 audit+screenshot) on the persistent headed Chrome profile. Use when applying to jobs, filling ATS application forms, uploading the resume, handling shadow-DOM/Select2/react-select widgets, reading a Gmail OTP/verification code, solving CAPTCHAs (optionally with the self-hosted CaptchaKraken solver), verifying a submission, checking status, or logging an application.
---

# Job Apply — Code-first Playwright-over-CDP (DEFAULT)

**Path convention:** `<skill_dir>` is the folder containing this `SKILL.md` (with `scripts/`, `references/`, `templates/`). `<workspace_root>` is the user's current working directory, or `$JOB_AUTOMATION_ROOT`. All user-specific files (`profile/`, `build/`, `jobs/`, `.venv/`, `.browser-profile/`, `.env`, `main.tex`) live under `<workspace_root>`. Run commands from `<workspace_root>` using `$PY` (`.venv/Scripts/python.exe` on Windows, `.venv/bin/python` on macOS/Linux, else `python`).

**References (read when needed):**
- First-run setup, optional API keys, starter configs & smoke test: [references/setup-guide.md](references/setup-guide.md)
- Optional self-hosted CAPTCHA solving (CaptchaKraken): [references/captcha-setup.md](references/captcha-setup.md)
- Per-ATS selectors, upload quirks & `agent_browser` fallbacks: [references/ats-notes.md](references/ats-notes.md)

**Core loop (benchmark winner: 0 API credits, ~122s total, 3.4 calls/job):**
Against the persistent **headed** Chrome on `http://127.0.0.1:9222` (`<workspace_root>/.browser-profile`):
1. **ONE DOM extractor** — visible form controls only, including open shadow roots.
2. **ONE map** — map every control to `profile/answer-bank.json` in one reasoning step.
3. **ONE batched fill/upload script** — set all fields, handle widgets, upload resume via `set_input_files`, stop before final Submit.
4. **ONE validation audit + ONE 1280x800 screenshot** — verify no empty/invalid required fields and resume attached.

Never fabricate answers. If a required field is missing from `profile/answer-bank.json`, stop and ask the user.

---

## FIRST: First-run setup & optional API keys

Run whenever setting up a new machine or when files/details may be missing (idempotent):

```bash
if [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe; elif [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY=python; fi
PYTHONIOENCODING=utf-8 "$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --check --json
```

1. **Prerequisites & personal details:** If `missing_prereqs` or `missing_details` is non-empty, follow [references/setup-guide.md](references/setup-guide.md) (or run `setup_prereqs.py --interactive`, which walks through grouped sections `[1/5]`–`[5/5]`). Prefer `uv` + `.venv`; if `uv` is missing, ask the user before installing.
2. **Optional-but-recommended search API keys (`.env`):** Check `optional_api_keys` in the check output. If any of `TINYFISH_API_KEY` (TinyFish), `EXA_API_KEY` (Exa), or `BRAVE_API_KEY` (Brave Search) are missing, **politely offer to add them** — clearly labeled *optional, recommended for broader ATS-board discovery & URL resolution*. Never block setup if skipped.
   - Store them in `<workspace_root>/.env` via `setup_prereqs.py --set-keys` (auto-loaded by `search_fetch_router.py` and `resolve_apply_url.py`; ensures `.env` is in `.gitignore`).
   - **Never store API keys in `profile/answer-bank.json`, never echo pasted keys back in chat, never commit `.env`.**
3. **Starter configs (optional):** If `workspace_configs` shows missing `profile/job-preferences.json` or `profile/discovery-config.json`, offer `setup_prereqs.py --init-configs`.
4. **Optional self-hosted CAPTCHA solving (off by default):** Check `captcha` in the check output. If not enabled, politely offer it: `"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --interactive` (or `setup_prereqs.py --setup-captcha`). It detects the machine's specs, recommends the best model that fits, asks for confirmation before downloading anything, and only enables it if the user says yes. Never enable it silently. Details: [references/captcha-setup.md](references/captcha-setup.md).
5. **Always end setup with the Next-Step Prompt** (see §UX below).

---

## Guided Next-Step Prompts (UX rule — ALWAYS do this)

After **every** major command or phase completes, print a one-line status summary followed by 2–4 concise numbered choices so the user always knows what to do next:

- **After setup check (`ready: true`):**
  1. Run a quick dry-run smoke test (`discover_jobs.py --dry-run --limit 5 --summary`)
  2. Discover & screen matching jobs (`/job-run --discover`)
  3. Paste a single job URL to apply right now
  4. Add optional search API keys (`TINYFISH_API_KEY` / `EXA_API_KEY` / `BRAVE_API_KEY`) or enable optional self-hosted CAPTCHA solving (`setup_prereqs.py --setup-captcha`) if missing
- **After discovery / hard filter:**
  1. Review & screen the top matches into an approval batch
  2. Broaden `profile/job-preferences.json` or force search fallback (`--force-search`) if pool is thin
  3. Add missing search API keys (`setup_prereqs.py --set-keys`) if search was skipped for missing keys
- **After Phase 2 approval gate (`active_batch.json`):**
  1. Approve/drop rows in plain language (e.g. `"approve 1-10, drop 4"`)
  2. Blacklist a company or tech stack (persists to `profile/job-preferences.json`)
  3. Inspect the full JD for a specific row
- **After Phase 4 apply batch:**
  1. Unblock pending items (list exact missing question / CAPTCHA / OTP per job)
  2. Run `status.py` for the full tracker summary
  3. Discover more jobs (`/job-run --discover`)
- **After `status.py` or a single-job apply:**
  1. Handle the top suggested blocker / next item from `status.py`
  2. Paste another job URL or run `/job-run --discover`

---

## 0. Non-negotiable rules

- **Resume PDF:** `build/<Full_Name_With_Underscores>_Resume.pdf` (derived from `profile/answer-bank.json`).
- **Source of truth:** `profile/answer-bank.json` (plus optional `profile/candidate-profile.md`). Always read the JSON; never hardcode personal facts.
- **Tracker:** `jobs/applications.jsonl` — append-only via `scripts/log_event.py` (never rewrite/delete history). Status values: `discovered`, `shortlisted`, `skipped`, `blocked_question`, `applied`, `interview`, `rejected`, `offer`, `withdrawn`.
- **Notice period & start date:** always quote `availability.notice_period_quoted_days`; compute earliest start date as `application_date + notice_period_quoted_days` (ISO format).
- **EEO, screening & notification defaults:** use `eeo_and_demographics` (configured preferred self-identification option when offered, else decline/prefer not to answer). Compliance, work-authorization, background/consent and SMS/marketing defaults come from `profile/answer-bank.json` (`application_screening_defaults` + `application_question_defaults`); decline SMS/marketing consent when unset. Honor inverted sponsorship phrasing (e.g. "without sponsorship").
- **Technology-specific years questions:** `qa.resolve` answers "How many years of experience do you have in <technology>?" from `application_question_defaults.years_of_experience_by_technology` (a per-technology map in the answer bank). When several documented technologies match, the smallest documented value is used; an undocumented technology stays `unknown` (never fall back to total experience) and parks the job until the user supplies the value.
- **Portfolio / cover letter:** if `links.portfolio` is null and required, use `links.github` and note it. Cover letters only if required (2–3 factual sentences).
- **Browser safety:** use visible persistent Chrome on CDP `9222` (`<workspace_root>/.browser-profile`). **Never** touch the user's everyday Chrome profile, kill Chrome, or call `browser_start.sh stop`. Per job: `context.new_page()`, viewport `1280x800`, close **only that page**.
- **LinkedIn Easy Apply:** allowed when the user has explicitly authorized LinkedIn Easy Apply (or LinkedIn automation). Use the persistent signed-in Chrome session and fill the Easy Apply steps with `profile/answer-bank.json` values exactly as for any other form; still never create accounts, type passwords, or solve CAPTCHAs outside the application tab. Without explicit user authorization, prefer the employer's direct apply URL.
- **CAPTCHA handling (best effort):** always make a best-effort attempt to solve CAPTCHAs on the job application page. If the optional self-hosted solver is enabled (`profile/captcha-config.json` has `"enabled": true`), use `scripts/solve_captcha.py --cdp $CDP_URL --url-contains "<current tab url/path>" --json` (the bundled harness also does this automatically around submit). If the solver is disabled or cannot solve a plain picture/text CAPTCHA (e.g. Keka `#imgCaptcha`), screenshot the CAPTCHA image, read it with vision, fill the input, submit, and retry on `Invalid captcha` refreshes. Only involve the user when the best-effort attempt fails: leave the form filled, keep the tab open, take a screenshot, record `blocked_question` with the exact URL/error, and ask the user to solve it. Never create accounts or type passwords; never solve CAPTCHAs outside the job application tab. Do **not** use Gmail for job discovery. `scripts/gmail_otp.py` is strictly for authorized application OTP codes.
- **Zero-credit rule:** never use Firecrawl Cloud (`firecrawl scrape` / `firecrawl interact`) for applications. Respect `firecrawl_credits_budget: 0` in workspace discovery configs.
- **Timeouts:** 180s hard budget per job (wrap in ~200–210s subprocess timeout); max 2–3 concurrent browser agents.

---

## 1. Per-job loop & bundled harness (`scripts/harness/`)

Preconditions:
```bash
PYTHONIOENCODING=utf-8 "$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --check --json
bash "$SKILL_DIR/scripts/browser_start.sh"
curl -s --max-time 5 http://127.0.0.1:9222/json/version
```

Typical commands (run from `<workspace_root>`):

```bash
# Check workspace status, pending approvals & grouped blockers
"$PY" "$SKILL_DIR/scripts/status.py"

# Zero-credit discovery (concise summary + next steps)
"$PY" "$SKILL_DIR/scripts/discover_jobs.py" --target-new 50 --summary
"$PY" "$SKILL_DIR/scripts/harness/pool.py"
"$PY" "$SKILL_DIR/scripts/hard_filter.py" --show 40

# Separately approved single job with jobs/single_approval.json (see section 3.1)
"$PY" "$SKILL_DIR/scripts/harness/setup_job.py" --single --url "https://board.example/job/123"

# Fill + audit + stop before submit (--submit only after user approval)
"$PY" "$SKILL_DIR/scripts/harness/apply.py" --single --id <job-id>

# Inspect a form without filling
"$PY" "$SKILL_DIR/scripts/harness/probe.py" --url "https://board.example/job/123" --shot artifacts/form.png

# Resolve HiringCafe/aggregator redirect URL before setup_job.py
"$PY" "$SKILL_DIR/scripts/resolve_apply_url.py" "<aggregator-url>"

# Confirm and log a manual submission
"$PY" "$SKILL_DIR/scripts/harness/mark_applied.py" --id <job-id> --confirmation "Thank you for applying"

# Authorized application OTP lookup (reads visible Chrome Gmail tab)
"$PY" "$SKILL_DIR/scripts/gmail_otp.py" --json

# Solve the CAPTCHA in the running Chrome tab (optional self-hosted solver)
"$PY" "$SKILL_DIR/scripts/solve_captcha.py" --cdp http://127.0.0.1:9222 --url-contains "<part of url>" --json

# Optional: enable/configure the self-hosted CAPTCHA solver interactively
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --interactive
```

**Harness modules:** `apply.py`, `setup_job.py`, `tailor.py`, `qa.py`, `lib.py`, `handlers.py` (17 ATS: `ashby`, `breezyhr`, `dover`, `eightfold`, `greenhouse`, `greythr`, `indeed`, `lever`, `manatal`, `naukri`, `recruitee`, `recruiterflow`, `smartrecruiters`, `teamtailor`, `trakstar`, `workable`, `wpjobopenings`), `captcha.py` (optional CAPTCHA solver hook), `probe.py`, `survey.py`, `pool.py`, `screen.py`, `mark_applied.py`, `extract.js`, `audit.js`.

**Fallback rule:** if any required control remains empty/invalid or a widget errors after one pass, switch immediately to a targeted Playwright-over-CDP script on the same tab (re-extract failing region, drive widget with direct locators + `input`/`change`/`blur` events, re-audit + 1280x800 screenshot). See [references/ats-notes.md](references/ats-notes.md) for per-ATS selectors and `agent_browser` debugging.

- **Verification gate before/after submit:**
  - Confirm all required fields filled/valid, resume filename attached, screening answers match `profile/answer-bank.json`, EEO matches the configured answer or is blank, zero validation errors, 1280x800 screenshot saved.
  - After authorized submission, **never close the tab while a submit button is disabled/spinning** — poll up to 25–30s for confirmation text or URL change, then log via `scripts/log_event.py` (harness `apply.py` appends automatically in a `finally` block). If the timeout expires mid-POST, leave the tab open and ask the user to verify rather than closing it.

---

## 2. Autonomous 4-phase chat workflow (`/job-run`)

1. **Phase 1 — Discover & Hard-Filter:** run `discover_jobs.py --summary` (if requested or stale) → `pool.py` → `hard_filter.py`. Respect zero-credit policy.
2. **Phase 2 — Agent In-Context Screening & Approval Gate:** inspect **full job descriptions** in `screening_order`, starting with 40–60 and continuing until the target qualifies or the list ends (catch disguised excluded stacks, hidden YOE/language gates, expired postings, location/pay mismatches). Write `jobs/active_batch.json` (`approval_status: "pending_approval"`). Present two numbered tables — **Bullseye Matches** and **Adjacent / Wiggle-Room Matches**:
   `| # | Fit | Age | Company | Role | Primary Stack | Location/Pay | One-line why + risks |`
   **HARD STOP:** never run `setup_job.py` or `apply.py --submit` until the user explicitly confirms in chat. Offer the Phase 2 Next-Step Prompt.
3. **Phase 3 — Conversational Approval & Preference Learning:** parse natural-language confirmation (e.g., `"approve 1-10, drop 4, blacklist company X / tech Y"`), flip confirmed items to `"approved"`, persist any new blacklists into `profile/job-preferences.json`.
4. **Phase 4 — Autonomous Bulk Apply & Ambiguity Handling:** for each approved job (one at a time, 180s budget):
   - Resolve redirect URLs first (`resolve_apply_url.py`) if `board == "hiringcafe"` or aggregator.
   - Save the verified destination in `resolved_url` on the approved row. Run `setup_job.py --url "<resolved-url>"`, save the assigned `job_id` on that same row, then run `apply.py --id <job-id> --submit`.
   - If `blocked_question` or unresolved fields occur, inspect `extract.json`, `audit.json`, `form.png`. Resolve only if clearly answerable from `profile/answer-bank.json` / `profile/candidate-profile.md`; otherwise park as `blocked_question`, close only that tab, and continue.
   - Update `jobs/active_batch.json` after each job; finish with a digest grouped into **Applied**, **Blocked** (exact missing questions/links), and **Closed/Failed**, followed by the Phase 4 Next-Step Prompt.

---

## 3. Upstreamed learnings & pitfalls (generic)

### 3.1 Approval gate & batch hygiene
- **Never run `setup_job.py` or `apply.py` for a row before the user explicitly approves that row in chat.** `setup_job.py` allocates an id and writes a `shortlisted` event to the tracker; if the row is later rejected, append a `skipped` event (never delete history).
- Before Phase 4, reconcile `jobs/active_batch.json` against the latest tracker row per id and against `resumes/*/job.json`:
  - check canonical URLs and employer requisition IDs. Company and role similarity requires verification. Reuse existing shortlisted job folders.
  - verify every `resolved_url` from an earlier run still points at the same company, exact role and location;
  - drop duplicates before calling the harness.
- When a direct ATS URL is not in `jobs/candidates.json`, call `setup_job.py` with `--company`, `--role`, `--location`, `--board` and `--description-file`. Otherwise the tracker row gets empty `company`/`role` and the folder is named `<id>-company`.
- Update `active_batch.json` after every job (`status`, `job_id`).
- Every blocked/closed job must get a tracker row with the exact URL and reason so the user can unblock or retry from one place.

For a separately authorized single job, write one object to `jobs/single_approval.json` with `approval_status` set to `approved`, the exact `url` and any verified `resolved_url`. Use `--single` for both setup and apply. Save the assigned `job_id` before submission. Only set `submit_approved` to true after explicit submission authorization. Preparation alone does not authorize submission.

Only retry a skipped or blocked application after explicit renewed permission for that job. Clear the old outcome on the new approval, record an ISO `approved_at` later than the decision, and list the specific prior record IDs in `retry_event_ids`. Completed applications cannot be retried. Reconcile the job file, employer, title, location and final URL first.

### 3.2 Discovery & screening
- Review `reconsider_skips` in the filter audit when preferences change. Verify the current listing and request a new approval. Never restore an old approval or overwrite tracker history. Record machine pay skips with `salary_max_annual` in the configured currency and board skips with `skip_reason` set to `blocked_board`.
- Use `boards.blocked` only for explicit exclusions. Keep eligible listings even when a site lacks a handler. Park sign-in and account gates. For international roles verify sponsorship before relocation. For worldwide remote, verify the candidate can work from their country or obtain sponsored authorization for the required location.
- Read the first 40–60 URLs in `screening_order` from `jobs/filtered_candidates.json` and look up candidate records by URL. This alternates groups of five passes and five review items. Continue in pages until the requested number qualify or the pool is exhausted. Inspect `jobs/filter_audit.json` and report pass, review and rejection counts with the main reasons.
- Resolve each `hard_filter.review_reasons` flag against the full posting before proposing it. Fetch missing or truncated descriptions from the employer or a permitted source. Keep unavailable details pending and continue. Verify country eligibility, sponsorship, posting date, salary provenance, experience alternatives and mandatory stack. Compare similar URLs with requisition IDs, location, team and tracker history. Never submit a known duplicate. Do not relax a hard preference to fill the batch.
- Aggregators frequently truncate job descriptions to ~200-260 characters. Treat any description under ~300 characters as **unverified**: open the employer posting (or resolve the ATS URL) and read the full JD before approving or tailoring. Truncated feeds hide years-of-experience gates, seniority, expired or walk-in-only postings, and primary stacks.
- Add common non-fit title patterns to the hard filter / title review: `software engineer in test`, `quality assurance`, `qa engineer`, `sdet`, `test engineer`, `product owner`; also treat `senior`/`staff`/`principal`/`lead`/`manager` titles as seniority risk when the posting does not state a junior range.
- Resolve aggregator URLs to the actual ATS board **before** the approval gate. Aggregator rows whose real destination is an account-gated or down portal waste approval slots.
- A full city x role HiringCafe sweep is slow (several minutes) and the hard filter drops the vast majority of raw results. Cover each enabled provider once. Use the distinct new pass count for additional budgeted JobSpy rounds.

### 3.3 Resolving aggregator URLs
- `resolve_apply_url.py` can return `{"resolved": false, "method": "cdp_not_found"}` on JS-heavy aggregators. Prefer probing the employer's public ATS posting API by company slug (fast, exact, zero UI):
  - Ashby: `https://api.ashbyhq.com/posting-api/job-board/<org>` -> `jobs[].title`, `.location`, `.jobUrl`
  - Greenhouse: `https://boards-api.greenhouse.io/v1/boards/<org>/jobs` -> `jobs[].title`, `.location.name`, `.absolute_url`
  - Lever: `https://api.lever.co/v0/postings/<org>?mode=json`
  - Otherwise search the employer's careers site for the exact title.
- **Never trust a resolved URL without verifying company, exact role title, and location.** Known failure modes from earlier batches: resolution pointed to a completely different company, to a same-titled requisition in another country, or to a generic careers listing instead of the posting.
- Keep the verified direct URL in `active_batch.json` and pass it to `setup_job.py`.

### 3.4 Account walls, outages and CAPTCHA
- Never create accounts or type passwords. When the apply flow redirects to a sign-in/create-account page, record `blocked_question` with the exact URL/message and move on.
- Common account-gated patterns:
  - SAP SuccessFactors: `careerNN.sapsf.eu/careers?company=...` -> "Already have an account? ... Not a registered user yet? Create an account to apply".
  - Workday: tenants can redirect (`HTTP 302`) to `https://wd*.myworkday.com/wday/drs/outage` -> `static.community.workday.com/maintenance-page.html` ("Workday is currently unavailable"). Some tenants can be up while others are down. The Workday handler supports guest forms and stops for account gates or unaccepted terms. The file `profile/job-preferences.json` can list `workday` under `boards.blocked`, and known destination domains are also checked. Recheck any newly resolved destination before proposing the job.
  - Large vendor career portals that redirect to their own SSO/account flow: e.g. an `apply.careers.<company>.com/careers/apply?pid=...` page offering `Sign in using ...` or `Create an account`, or an `atoz-login.<company>.work/authenticate`-style candidate portal ("Log in or create account").
- CAPTCHA on vendor widgets (reCAPTCHA, hCaptcha, Turnstile, GeeTest, ...): make a best-effort attempt. If the optional self-hosted solver is enabled, `scripts/solve_captcha.py` (or the harness's `submit_with_captcha`) solves it in the current CDP tab; it records `captcha-<stage>.json` and logs solved/not-solved in the tracker notes. If it is disabled or fails, do not loop: try the vision/manual fallback for plain picture CAPTCHAs, and only then involve the user (leave the form filled, keep the tab open, screenshot, mark `blocked_question` with the exact URL/error).
- Picture/text CAPTCHA (e.g. Keka `#imgCaptcha`): screenshot the CAPTCHA element, read it with vision, fill the input, and check the post-submit error text (a wrong code often returns "Invalid captcha" and refreshes the image). Retry a couple of times; if it still cannot be solved, leave the form filled, take a screenshot, keep the tab open, and mark `blocked_question` with the URL.

### 3.5 Eightfold (`eightfold` handler, fixed)
- `h_eightfold` no longer calls `fill_questions(..., skip_regex=r"^(input-\d+|Contact_Information_)")`. On Eightfold forms, custom dropdowns commonly have opaque ids like `input-11`, `input-14`, `input-17`; that skip regex caused every custom question to be ignored. The handler now calls `_eightfold_fill_questions()` and loops until the form is stable.
- Implementation details to preserve when editing `handlers.py`:
  - Locate controls by label from `aria-labelledby` (preferred), `aria-label`, or `el.labels`. Input ids change between loads; never map by id.
  - Eightfold dropdowns are `input[role=combobox]`, not native `<select>`. Click the input, read options from the listbox named by `aria-controls`, and click an exact option. Do not use `select_option`.
  - Long option lists are virtualized. If the target option is not in the initial list, type a search hint, poll up to ~3 s for the filtered list, then click the exact match. **Never use a loose substring fallback**: `"India"` is a substring of `"British Indian Ocean Territory"`, which caused the wrong phone-code selection in testing.
  - Selecting `Country` can reveal required fields (`Given Name(s)`, `Family Name`, `Country Phone Code`, `Phone Device Type`, `Phone Number`) and can overwrite `Contact_Information_firstname` with the resume parser value. Re-scan in multiple passes until no new fields appear, then reset contact fields at the end.
  - `PHONE_DIAL_CODE` in `lib.py` already includes the leading `+`. Format phone-code options as `f"{COUNTRY} ({PHONE_DIAL_CODE})"` (e.g. `India (+91)`), not `+(+91)`.
  - For Yes/No option sets, call `qa.resolve_yesno(...)` before generic `qa.resolve(...)`. A generic pattern such as `state` can match `"State-Owned Entities"` inside a long Government Official question and return the candidate's state instead of Yes/No.
  - Special-case labels that the generic rules miss: `previous employee / previously worked at the company`, `business interest or board role with a competitor` (answer-bank key `application_question_defaults.business_interest_or_board_role_with_competitor`), and `family relationship with an employee` (use `relatives_at_company`).
  - Optional gender: if the control is not required, pick a decline option (`not declared`, `prefer not`, `decline`, `don't wish`, etc.); if required with no decline option, use the factual gender.
  - "How did you hear about us?" can cascade into a required sub-question. If the configured/fallback answer is not in the option list, prefer an option matching `direct source` / `career site` / `company website`; then in the revealed radio group pick the option matching `career site` (e.g. `<Company> Career site`). Never pick a job board that was not actually used.
  - Date pickers (`placeholder="Select date"` or class containing `ocpicker`) accept `MM/DD/YYYY`; fill it, press Enter, then Escape.
  - Tick consent checkboxes whose id/name/label match `privacy|terms|consent|acknowledge|agree|nondisclosure|nda` (skip cookie/marketing checkboxes), and select EEO decline radios (`I don't wish to answer`, etc.). Privacy consent is controlled by `PRIVACY_CONSENT`.
  - `application_question_defaults.phone_device_type` (fallback `Mobile`) supplies the "Phone Device Type" answer.
- Regression testing without submitting: call `handlers.h_eightfold(session, job_dict, job_dir, {"submit": False})` on a temporary job folder. Do not re-run `apply.py` on an already-applied job (it rewrites `job.json` status).

### 3.6 Greenhouse (`greenhouse` handler)
- Multi-select checkbox groups: `custom_answers` may be a **list**; `_greenhouse_questions()` now selects every matching option. Previously only one option per group was supported.
- If a checkbox group's question text does not contain `database|sql|nosql` (the word may appear only in the options), the handler's database shortcut will not trigger; provide an explicit list in `custom_answers`.
- For react-select questions, supply the exact option text in `custom_answers` (e.g. a notice-period bucket like `"16-30 days"`, not `"30"`).
- Expected audit false positives (do not treat them as validation errors):
  - a react-select input's `.value` is empty even when the selected value is visibly rendered;
  - `:invalid` is reported for unchecked checkboxes in a required multi-select group;
  - `audit_visible_errors` includes benign aria-live/status text such as `"Required fields are indicated with *"`, `"File upload completed successfully"`, `"N matches found."`, `"option X, selected."`.
  Verify with the screenshot and the handler's `answers_used`.
- Greenhouse can require an 8-character email security code after submit; the handler fetches it with `scripts/gmail_otp.py`. Never guess codes or create an account.

### 3.7 Company-hosted forms & Keka
- Greenhouse-powered forms are not always on `greenhouse.io`. A company careers page can render the same Rails form (`application_form[application][first_name]`, `application_form[application][answers_attributes][0][boolean_answer]`, `#application_process_information` consent). `HANDLERS["greenhouse"]` is written for Greenhouse-hosted selectors, so these need a targeted Playwright script or a dedicated handler.
  - The country field can have a hidden native `<select>` and a visible react-select `<input>` with the same id; the placeholder intercepts pointer clicks; options may be `.react-select__option` instead of `[role=option]`.
  - After `set_input_files`, the file input is often replaced by a hidden input holding a signed blob id, so `e.files` becomes empty. Verify upload by checking the page text for the resume filename (case-insensitive), not by `e.files`.
  - Confirmation copy may not match `SUBMIT_TEXTS` (e.g. `/applications/thanks?token=...` with "Your application was received successfully."). If the URL/screenshot shows success, promote with `mark_applied.py --confirmation ...` instead of re-submitting.
  - Fill address fields directly and press Escape instead of using the address autocomplete widget.
- **Keka** (`*.keka.com/careers/jobdetails/<id>` -> `#apply-job` -> `/careers/applyjob/<id>`): no bundled handler.
  - Resume upload triggers autofill (name, email, experience years/months, experience & education rows). Verify and correct the values. The parser's month count can be off by one.
  - Required custom fields typically include gender, years/months of experience, current and expected salary, availability in days, location preference, skills, and consent.
  - Checking "Currently working here" disables `#dateOfRelieving_0`; call `is_enabled()` before trying to clear it.
  - Image CAPTCHA: `#imgCaptcha` (`/careers/Captcha`). Screenshot the element, read it with vision, fill `#captcha`. A wrong code returns `"Invalid captcha"` and refreshes the image; re-screenshot and retry (a couple of attempts are normal). The submit button can be enabled with an empty CAPTCHA, so button state is not a validation signal.
  - Success URL `/careers/success/<id>` with text "Application Submitted!" (matches `application submitted`).
- A direct apply flow may be underneath a second click ("Apply Now" / "Apply now") and a cookie banner. Re-extract after each navigation and dismiss only the cookie banner.

### 3.8 Browser / run reliability
- The persistent Chrome can disappear between tool calls or after an aborted/timed-out command. Before every browser step run `curl -s --max-time 5 http://127.0.0.1:9222/json/version`; if it fails (curl exit 7), start it with `bash "$SKILL_DIR/scripts/browser_start.sh"` (or `bash scripts/browser_start.sh` in the workspace). Never kill Chrome and never touch the user's everyday browser profile.
- `browser_start.sh` only checks whether CDP answers; it does not keep Chrome alive across a killed process group.
- If a browser command is aborted, re-check the CDP page list before continuing; `Session.close()` normally closes only its own tab, but an aborted process may leave one open.
- After every submit, wait for the confirmation text or `/success`/`/thanks` URL change before closing the tab. If the page stays on the form, search the full body text for validation errors (`"1 error found"`, `"Invalid captcha"`, `"Error: ..."`) and fix them before retrying.

### 3.9 Resume tailoring
- `tailor.py` only reorders lines already present in `main.tex` and verifies multiset equality. It does not read a performance/evidence tracker. If a fact should appear on the resume, it must already be in `main.tex` with evidence before tailoring.
- Review `job.json.resume_tailoring.jd_keywords_not_in_resume`. A missing keyword is only missing from the master resume; never add skills you cannot evidence.
- Ranking is per-line keyword overlap and can put `Certifications:` above a relevant `Cloud & DevOps:` line. Check `resume_tailoring.skills_order` / the generated `.tex` when the JD has a clear primary stack.

### 3.10 Token / multi-select inputs (Workday skills, tag widgets)
- Token inputs often keep the previous term in the input after a chip is added. Typing the next term without clearing produces concatenated searches like `MySQLAzure` and silently drops items. Clear before and after every term, type ONE term, wait for the option list, and click only an **exact normalized match** (no prefix/substring fallback — it can pick `Google Cloud Veo` for `Google Cloud`). Verify the chip appeared, remove malformed chips, then move on.
- Use the helper in `scripts/harness/lib.py` (`add_multiselect_option` / `add_multiselect_options`) with the widget's option selector, e.g. Workday `option_selector="[data-automation-id=activeListContainer] [role=option]"`. It returns `(added, skipped)` and never guesses. See `references/ats-notes.md` for the Workday example.

### 3.11 Logging & verification
- `apply.py` computes `check_consistency()` **after** `save_job()` and `log_event()`; if it sets `ready=False`/`blocked_reason`, the stored `job.json` and tracker row keep the earlier result. Manually verify any consistency warning before trusting the logged status.
- Append a tracker event for every outcome (`applied`, `blocked_question`, `skipped`) with exact evidence (confirmation text, redirect URL, missing question). Use `scripts/log_event.py` or `mark_applied.py`; never delete or rewrite history.
- If a submission fails silently (page stays on the form, "1 error found"), inspect the full page text and validation elements; do not close the tab until the outcome is known.
- Include the exact direct URL and blocker reason in `notes` so the user can retry or complete manually.

### 3.12 Parallel batch pitfalls (verified 2026-12-31)
- **Naukri direct apply is stateful and can batch concurrent jobs.** Clicking `#apply-button` on a signed-in job page may submit immediately with the profile's saved resume (`resId=...`) or open a pre-apply chatbot drawer. There is usually no per-job resume upload in this flow, so the tailored PDF cannot be attached even though the job folder has one. Always verify `multiApplyResp[<jobId>] == 200` (or the exact `Applied to "<role>"` confirmation), not just the aggregate page message. Multiple agents using the same signed-in profile can be bundled into one `/myapply/saveApply?strJobsarr=[id1, id2]` request with mixed results (e.g. one `200`, one `406`). Never click Apply twice: an empty second apply returns 406 (`Oops! Your application was not accepted due to incomplete information...`).
- **Naukri chatbot drawer:** the drawer (`.chatbot_DrawerContentWrapper` / `._chatBotContainer`) is not a form. Radio inputs are often far outside the viewport (`.check()` fails; click via `page.evaluate("el.click()")` or a label, then click `.sendMsg`). Free-text answers go into a contenteditable `div[id^=userInput__]`; type via `click()` + `keyboard.type()`, then wait for `.sendMsg` to lose `disabled`. To read the questionnaire JSON behind the drawer, attach a CDP session and use `Network.getResponseBody` for the `apply-workflow/v1/apply` request; a normal Playwright response listener may return an empty body. Only answer documented facts; if a required technology-years question is absent from the answer bank, stop and mark `blocked_question`.
- **LinkedIn Easy Apply:** after clicking Easy Apply the modal is `<dialog data-testid="dialog" open>` (not `div[role=dialog]`). The Resume step has no `input[type=file]`; use `expect_file_chooser()` on "Upload resume". Multiple prior uploads all show the same visible filename (`<Name>_Resume.pdf`), so verify the newly uploaded entry is selected. Yes/No radio labels are empty `<label for=...>` elements with visible text in a sibling `<p>`; locate by `aria-label` or fieldset index and verify `.checked`. LinkedIn often pre-checks "Can you start immediately?" with Yes — explicitly switch it to No when the quoted notice period is 30 days. Check whether a listing has Easy Apply at all; many only show "Apply on company website".
- **Eightfold sign-in walls:** after clicking Apply Now, some tenants redirect to a sign-in/create-account modal before rendering the form (`Sign in using ...`, `First time here? Create an account`). `h_eightfold` now detects this and returns `blocked_reason="sign-in/account required at <url>"` instead of waiting 20s for a file input. Never sign in or create an account for the candidate.
- **Oracle Cloud HCM guest apply:** the hidden legal-disclaimer checkbox may need `page.evaluate("document.querySelector('#legal-disclaimer-checkbox').click()")`; resume import via `#quickProfileImport` can populate the application; location fields are dependent custom comboboxes (`aria-controls="<id>-listbox"`) and state/city options load after the parent selection. Required personal facts that are not in the answer bank (e.g. marital status, passport, health-leave question) must block the application rather than be guessed.
- **CSoD / Cornerstone careers:** "Apply Now" may open a second tab at `/requisition/<id>/application?...` with an in-page hash wizard (`#1`..`#5`). Uploaded resume AI parsing creates editable Experience/Education/Certs/Skills rows including bogus rows (e.g. a school certificate as a certification, or education split over multiple rows); delete malformed rows and verify required fields before continuing. Styled radio/checkbox inputs are offscreen; click `label[for="<id>"]` and verify `is_checked()`. IDs are session-generated GUIDs, so match by visible label/position. Custom `p-input` date fields accept typed `MM/DD/YYYY` + Tab.
- **BambooHR:** the form can be inline behind an "Apply for This Job" button with Fabric/MUI field names (`streetAddress.value`, `city.value`, `countryId.value`, `customQuestionAnswers.*`). Ignore honeypot fields (e.g. `#nickname_hpcsaf` and hidden unlabeled textareas pre-filled with `x`). Upload via `input[type=file][aria-label='file-input']` and verify the filename; the hidden `resumeFileId` is populated. A visible reCAPTCHA v2 "I'm not a robot" anchor often passes with a single click on `#recaptcha-anchor` (no image challenge); solve only in the application tab and never loop.
- **JazzHR:** no bundled handler. Common selectors are `#resumator-firstname-value`, `#resumator-email-value`, `#resumator-phone-value`, `#resumator-address-value`, `#resumator-city-value`, `#resumator-state-value`, `#resumator-postal-value`, `#resumator-linkedin-value`, hidden `#resumator-resume-value`, questionnaire controls `#resumator-questionnaire-q*`; submit is an anchor `#resumator-submit-resume` and runs JS validation. reCAPTCHA v2 anchor click can pass without an image challenge; refresh the token immediately before submit if needed. Review selection-style questionnaire options (e.g. Docker/Kubernetes proficiency) against actual evidence — do not overclaim.
- **Ashby:** company-specific Yes/No button groups (`aria-pressed` + hidden checkbox) and a fieldset-based years-of-experience radio group (`.ashby-application-form-input-radio-group`) may be missed by the generic handler. Inspect the blocked page and fill in a targeted pass with exact labels. Confirm the actual checkbox/radio state after each click.
- **Company-hosted forms (custom React/Next/Node/PHP):**
  - Check that a visible apply form really exists before mapping it. Some pages keep a hidden `.apply-form` with misleading "No account needed" text; clicking the email apply link may redirect to a login/register wall.
  - Scope to the real application form when pages contain other forms (e.g. callback/newsletter forms with their own CAPTCHA).
  - A required marketing-email consent may be enforced only by JS on submit (`aria-invalid=true`, message like "Please accept the consent to continue") even without `required`/`*`. Honor the answer bank's marketing/notification preference; if it is No, stop and mark `blocked_question` instead of opting in.
  - Disabled `<select>` values are omitted from FormData. If a site's own JS appends the job title to a select and then disables it, re-enable it in-page while keeping the site-selected value before submitting.
  - Success UI can appear before/without a server response (fire-and-forget `fetch`). Verify the network response (e.g. via `performance.getEntriesByType('resource')` after the dialog) or confirmation API/status; do not trust a success popup alone.
  - Email-OTP gates may remove the hidden `email_verified=1` input when `#otpBox` is removed. Confirm the page shows "(Verified)"/read-only email, and inspect the actual POST if submit still succeeds. Use `scripts/gmail_otp.py` only for application OTPs.
  - CTC fields with an `oninput` suffix handler can turn a raw rupee value into an obviously wrong displayed value (`<number> LPA`). Read the visible value before submitting and prefer the unit the label expects; record any ambiguity.
  - Hidden file inputs with a readonly display mirror (`#uploadFile`) should be verified by both the display text and `input.files[0].name`.
- **Email-only applications:** if a page has no web form and only a `mailto:` link, prepare a draft in the job folder and record `blocked_question` unless the user has explicitly authorized sending email. Never send email as part of a batch without explicit permission.
- **Resume rebuilds:** `scripts/build_resume.sh` resolves relative input/output paths against the caller's cwd, so `bash scripts/build_resume.sh resumes/<job>/resume.tex resumes/<job>/<Full_Name_With_Underscores>_Resume.pdf` works from the workspace root. Always verify the rebuilt PDF is 2 pages and extractable with `pdftotext`. `tailor.py` now keeps `Programming Languages` first and `Certifications` last, but still review project order and primary-stack ordering against the JD and the evidence tracker; never add unsupported skills.

### 3.13 Apply gates & platform notes (verified 2026-12-31 evening)
- **Park gates, don't force them.** When a required login/account, CAPTCHA, email/SMS verification code, or undocumented personal fact blocks a job, leave the tab open, save the exact URL and gate text, record `blocked_question`, and continue with the next job. Never create accounts, type passwords, solve CAPTCHAs, or read/enter OTPs unless the user explicitly authorises that step for the run.
- **Naukri reCAPTCHA gate:** after repeated/concurrent page loads, Naukri can show `To continue your request please check the box to let us know you're human` (Google reCAPTCHA iframe) on every `/job-listings/...` page and return `{"message":"recaptcha required","statusCode":406}` from `jobapi/v4/job/<id>`. Do not attempt to solve it and do not open many Naukri tabs in parallel. Park each affected Naukri job as `blocked_question` with the exact gate text/URL; a cooldown may clear it later.
- **Oracle Cloud HCM guest apply:** `/apply/email` says "You don't need to have an account", but after entering the candidate email and clicking NEXT it can show `Confirm Your Identity` with six inputs `#pin-code-1`..`#pin-code-6` and a 6-digit email verification code. Park unless the user supplies the code or explicitly authorises Gmail OTP retrieval. Cookie buttons are `ACCEPT COOKIES`/`REJECT COOKIES`; `APPLY NOW` may have no id; the guest email input is commonly `#primary-email-0` (ignore `#honey-pot-0`/`#honey-pot-1`).
- **Taleo (enterprise career sites):** every id is session-prefixed (`et-ef-content-ftf-gp-...`); use suffix selectors (`input[id$="..."]`, `select[id$="..."]`) and select options by exact visible text. Residence selects are dependent (`Country -> State -> City`) and need waits between each. Resume parsing often leaves bogus education/work rows, missing graduation dates, unchecked `Current Job`, and blank required salary/reason-for-leaving fields. The eSignature id can use lowercase `esignature_FullName`. Some hidden selects (e.g. `Education Level Completed?` after choosing High School Diploma/GED) remain server-required; set via JS and dispatch `change`. Ignore hidden password-reconfirm dialogs that are `display:none`. The post-submit page often offers an optional Step 2 account creation — leave it untouched. When multiple pre-existing Taleo tabs exist, identify the correct requisition from the page line `Applying for: <role> (Job Number: N)` and never submit the wrong one.
- **Workday gates:** after `/apply` -> `applyManually` or `autofillWithResume`, the next page may be `Create Account` (`data-automation-id=createAccountSubmitButton`, `verifyPassword`, `signInLink`) with `Email Address*`, `Password*`, `Verify New Password*` and no guest option. Park as `blocked_question` without filling or creating an account. A Workday job URL that returns `The page you are looking for doesn't exist.` (CXS API 404/search total 0) may be a retired board: find the employer's current ATS posting (e.g. Avature) before concluding.
- **SuccessFactors:** `career*.successfactors.eu/careers?company=...` with `Career Opportunities: Sign In`, `Enter your email address and password`, `Not a registered user yet? Create an account to apply for our career opportunities.` has no guest apply — park. `/talentcommunity/apply/<id>` often redirects to this gate.
- **Avature (`*.avature.net/careersmarketplace`):** `ApplicationMethods` -> `Register?jobId=...` (`Register, step 2 of 4`) requires `Create a password *` and `Please type your password again *` plus Login username/password. Park as `blocked_question`; do not upload/fill further. The resume parser can split a full name into First=`<first>` / Last=`<remaining>` and create malformed rows.
- **Darwinbox (`*.darwinbox.in/ms/candidatev2/...`):** clicking Apply can redirect to `/ms/candidatev2/main/auth/login` with Sign In / Sign Up (Google/LinkedIn/email + password) and Cloudflare Turnstile. Park as `blocked_question` with the sign-in URL.
- **Glassdoor:** listings can show `Sign in to apply` with no guest option. If the employer's own site only exposes `mailto:` and other postings are aggregators, record the exact listing URL and blocker instead of attempting third-party apply flows. Never attempt to solve a Cloudflare "Humans only" interstitial.
- **LinkedIn without Easy Apply:** the listing may say `Responses managed off LinkedIn` with plain-text `Apply directly` and no `<a href>`. Resolve the employer's ATS by searching the exact JD/title, verify company/location/role, then apply on the employer site. If the listing shows `Not currently accepting applications`, park it.
- **Workable:** the apply control on the overview page can be `<a data-ui="apply-button">Apply for this job</a>` (not a `<button>`), so `h_workable` now also matches that anchor and falls back to `job_url + /apply/`. The `/apply/` form may have two unlabeled file inputs (Photo first, Resume second) — attach to the Resume input and verify `input.files[0].name`. The rendered filename can contain a visual space, so body-text filename checks may fail even when the upload succeeded.
- **BreezyHR:** resume parsing often turns projects into work-history rows; remove bogus rows via `form li.experience a.del-pos`, keep the real employer, and set dates with `input[type=date].fill('YYYY-MM-DD')` (clear the end date for the current role). Hidden custom-styled consent checkboxes such as `input[name=ccpaAgreement]` reject `locator.check()`; use `evaluate("e => e.click()")` and verify `is_checked()`. Some boards reveal dynamically-keyed `section_<qid>_question_0` controls only after clicking Continue — re-extract after each step. `h_breezy` now ticks hidden privacy/CCPA consent checkboxes.
- **Confirmation lag:** after clicking submit, some Workday-backed career sites take several seconds to show the posting-specific receipt. Recheck the post-submit URL/body before logging `blocked_question`; never retry submit blindly. Confirm the company, exact role, and requisition/job number in the receipt.
- **Pre-existing tabs:** when several tabs for the same tenant exist, identify each by its visible requisition/job number before acting.
- **Using CaptchaKraken when the user authorizes CAPTCHA solving:** enable `profile/captcha-config.json` (`enabled: true`, `server_url: http://127.0.0.1:8000/v1`, `client_python` pointing to a Python with `captchakraken`), verify the local server with `curl --noproxy "*" -s -m 3 http://127.0.0.1:8000/health`, then:
  - **Vendor widgets (reCAPTCHA, Turnstile, hCaptcha, etc.):** run `.venv/Scripts/python.exe .pi/skills/job-apply/scripts/solve_captcha.py --root . --cdp http://127.0.0.1:9222 --client-python "<python with captchakraken>" --no-start --url-contains "<unique tab URL substring>" --timeout 240 --json`, then interact with the now-unlocked page. Do not touch that tab while it is solving. A successful result includes `solved: true` and verdicts such as `{"vendor":"recaptcha","verdict":"accepted"}`.
  - **Plain image CAPTCHAs (e.g. Keka `#imgCaptcha`):** page-level attach returns `NoCaptchaFoundError` because it is not a vendor widget. Screenshot the CURRENT `#imgCaptcha` and run the image solver directly:
    ```bash
    export VLLM_BASE_URL="http://127.0.0.1:8000/v1"
    export CAPTCHA_KRAKEN_API_KEY="$(<python> -c "import json,os;print(json.load(open(os.path.expanduser('~/.captchakraken/selfhost.json')))['key'])")"
    CAPTCHA_KRAKEN_AUTOSTART=0 <path-to>/captchakraken.exe "resumes/<job_dir>/captcha.png"
    ```
    The JSON `actions[]` gives the text/actions to perform; `fallbacks[]` gives alternate readings. Fill the input and click submit once. If the site shows `Invalid captcha`, the image has refreshed: re-screenshot the current image and re-solve (retry a couple of times, never loop blindly). Keka CAPTCHAs may be case-sensitive. Never print the API key.
  - The harness detector (`scripts/harness/captcha.py`) also recognises the Naukri `let us know you're human` wording and `recaptcha required`.

### 3.14 Oracle Cloud HCM full guest form (verified 2027-01-01)
- **Guest entry + email OTP:** on `/apply/email`, tick the hidden legal-disclaimer checkbox via `evaluate("e => e.click()")` when `locator.check()` times out, enter the candidate email, and click Next. The next page is `Confirm Your Identity` with `#pin-code-1`..`#pin-code-6`; use `scripts/gmail_otp.py` only when the user explicitly authorises application-OTP retrieval. Verify the email sender/subject/timestamp, never log the code, and type one digit per input before clicking `VERIFY`.
- **Sections and common ids:** Contact (`lastName-*`, `firstName-*`, `middleNames-*`, `knownAs-*`, `email-*`, phone `input[type=tel]`, country `country-*`), Address (`addressLine1-*`, `city-*`, `postalCode-*`, State combobox `region2-*` with `#region2-*-listbox`), Application Questions, Work and Education History, Supporting Documents and URLs, Licenses and Certificates, Work Preferences, Languages, E-Signature (`fullName-*`), `SUBMIT`. IDs are tenant/session-specific — match by suffix/attribute, not the full id.
- **Legacy profile data can be prefilled:** remove/replace any stale non-tailored resume, stale middle name, stale job title/GPA/earliest-available date, and verify the final Resume attachment shows the tailored filename and `REMOVE RESUME`.
- **Multiple file inputs:** `attachment-upload-*` can refer to both `Upload Resume` and `Upload Cover Letter`. Scope by the nearby label/section text; never pick the last `input[type=file]` blindly. If the wrong one was used, click the corresponding REMOVE button and re-upload.
- **Yes/No questions are pill buttons** inside `.cx-select-pills-container` with `aria-checked`; click by question context and verify `aria-checked="true"` (not just visual styling).
- **Experience/education dialogs:** `ADD EXPERIENCE` → Employer Name, Job Title, Start month/year, End month/year, `Current Job` checkbox, Achievements, then `button.save-btn` labelled `ADD EXPERIENCE`. `ADD EDUCATION` → required Degree combobox (`contentItemId-*`, e.g. `Bachelor's Degree (±16 years)`), Major, School, Start/End month-year, GPA, then `button.save-btn` labelled `ADD EDUCATION`. Calendar fields are comboboxes; click the toggle and click the exact `#<id>-listbox` option.
- **Hidden required radio groups:** some questions (e.g. family/relative of a referring employee) have hidden `<input type=radio>` controls and only surface as `.input-row--invalid` after the first SUBMIT click (`You have 1 issue that needs to be fixed...`). Locate via `.input-row--invalid` / `aria-invalid=true`, answer from the answer bank (e.g. `Not Applicable` when not referred), then click SUBMIT again. The first rejected click did not create an application; only click again after fixing the listed issue.
- **Optional sections:** `Languages` (Reading/Writing/Speaking/Native/Able to Translate/Able to Teach/Evaluated On) and `Licenses and Certificates` are optional; skip them if the answer bank has no documented proficiency/licence details rather than guessing. Leave marketing-communications opt-in unchecked.
- **Confirmation:** Oracle Cloud redirects to `/hcmUI/CandidateExperience/en/sites/<site>/my-profile` -> My Applications. Verify the exact role, location, requisition number, status (`Under Consideration` / `New` / `Application Submitted`), and `Applied on <date>`; save `confirmation.png` and `post_submit.json`.
- **Google sign-in when the user explicitly authorizes account creation with Google:** the persistent Chrome already has the Google session. On portals that expose `Sign In with Google` / `Continue with Google` / `Sign in with Google`, click it, choose the signed-in account, and click Continue on Google's consent screen (never create a password account this way). Verified on a Darwinbox candidate portal (Google sign-in created/logged into the account and opened the application) and a Workday careers site (Workday's social sign-in created/logged in and advanced to the application steps). If a portal offers only email/password or LinkedIn, stop and ask the user; do not invent a password. Never browse the user's personal photo folders or use an existing photo for a required passport-photo upload — park the job and ask the user for a photo path. Required consents (photograph/video, AI-assisted evaluation) are user answers and must not be guessed.
- **Glassdoor + Indeed handoff:** after signing in to Glassdoor with Google, the post-sign-in onboarding modal asks employment status, job title, location, employer, and a job-alerts opt-in (leave the opt-in unchecked). Clicking `Easy Apply` can open an Indeed SmartApply tab (`smartapply.indeed.com/...`) in a new window. The bundled `indeed` handler (`h_indeed`) supports `viewjob` and `smartapply.indeed.com` end-to-end (stopping at `/review-module` when `submit=False`); keep parking and asking whenever project policy requires explicit authorization for Indeed automation.

