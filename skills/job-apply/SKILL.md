---
name: job-apply
description: Apply to a job posting with the default code-first Playwright-over-CDP loop (1 DOM extractor / 1 answer-bank map / 1 batched fill+upload / 1 audit+screenshot) on the persistent headed Chrome profile. Use when applying to jobs, filling ATS application forms, uploading the resume, handling shadow-DOM/Select2/react-select widgets, reading a Gmail OTP/verification code, verifying a submission, checking status, or logging an application.
---

# Job Apply — Code-first Playwright-over-CDP (DEFAULT)

**Path convention:** `<skill_dir>` is the folder containing this `SKILL.md` (with `scripts/`, `references/`, `templates/`). `<workspace_root>` is the user's current working directory, or `$JOB_AUTOMATION_ROOT`. All user-specific files (`profile/`, `build/`, `jobs/`, `.venv/`, `.browser-profile/`, `.env`, `main.tex`) live under `<workspace_root>`. Run commands from `<workspace_root>` using `$PY` (`.venv/Scripts/python.exe` on Windows, `.venv/bin/python` on macOS/Linux, else `python`).

**References (read when needed):**
- First-run setup, optional API keys, starter configs & smoke test: [references/setup-guide.md](references/setup-guide.md)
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
4. **Always end setup with the Next-Step Prompt** (see §UX below).

---

## Guided Next-Step Prompts (UX rule — ALWAYS do this)

After **every** major command or phase completes, print a one-line status summary followed by 2–4 concise numbered choices so the user always knows what to do next:

- **After setup check (`ready: true`):**
  1. Run a quick dry-run smoke test (`discover_jobs.py --dry-run --limit 5 --summary`)
  2. Discover & screen matching jobs (`/job-run --discover`)
  3. Paste a single job URL to apply right now
  4. Add optional search API keys (`TINYFISH_API_KEY` / `EXA_API_KEY` / `BRAVE_API_KEY`) if any are missing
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
- **Portfolio / cover letter:** if `links.portfolio` is null and required, use `links.github` and note it. Cover letters only if required (2–3 factual sentences).
- **Browser safety:** use visible persistent Chrome on CDP `9222` (`<workspace_root>/.browser-profile`). **Never** touch the user's everyday Chrome profile, kill Chrome, or call `browser_start.sh stop`. Per job: `context.new_page()`, viewport `1280x800`, close **only that page**.
- **Auth / CAPTCHA / OTP boundaries:** never create accounts or type passwords. If it is a picture based CAPTCHA, take a screenshot of the image or save the image and use your vision abilities to solve it. If you are not able to solve it or if the captcha is more complex, take a note of it and notify the user to solve it. Do **not** use Gmail for job discovery. `scripts/gmail_otp.py` is strictly for authorized application OTP codes.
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

# Single job: create folder, log shortlisted, tailor resume
"$PY" "$SKILL_DIR/scripts/harness/setup_job.py" --url "https://board.example/job/123"

# Fill + audit + stop before submit (--submit only after user approval)
"$PY" "$SKILL_DIR/scripts/harness/apply.py" --id <job-id>

# Inspect a form without filling
"$PY" "$SKILL_DIR/scripts/harness/probe.py" --url "https://board.example/job/123" --shot artifacts/form.png

# Resolve HiringCafe/aggregator redirect URL before setup_job.py
"$PY" "$SKILL_DIR/scripts/resolve_apply_url.py" "<aggregator-url>"

# Confirm and log a manual submission
"$PY" "$SKILL_DIR/scripts/harness/mark_applied.py" --id <job-id> --confirmation "Thank you for applying"

# Authorized application OTP lookup (reads visible Chrome Gmail tab)
"$PY" "$SKILL_DIR/scripts/gmail_otp.py" --json
```

**Harness modules:** `apply.py`, `setup_job.py`, `tailor.py`, `qa.py`, `lib.py`, `handlers.py` (15 ATS: `ashby`, `breezyhr`, `dover`, `eightfold`, `greenhouse`, `greythr`, `lever`, `manatal`, `recruitee`, `recruiterflow`, `smartrecruiters`, `teamtailor`, `trakstar`, `workable`, `wpjobopenings`), `probe.py`, `survey.py`, `pool.py`, `screen.py`, `mark_applied.py`, `extract.js`, `audit.js`.

**Fallback rule:** if any required control remains empty/invalid or a widget errors after one pass, switch immediately to a targeted Playwright-over-CDP script on the same tab (re-extract failing region, drive widget with direct locators + `input`/`change`/`blur` events, re-audit + 1280x800 screenshot). See [references/ats-notes.md](references/ats-notes.md) for per-ATS selectors and `agent_browser` debugging.

- **Verification gate before/after submit:**
  - Confirm all required fields filled/valid, resume filename attached, screening answers match `profile/answer-bank.json`, EEO matches the configured answer or is blank, zero validation errors, 1280x800 screenshot saved.
  - After authorized submission, **never close the tab while a submit button is disabled/spinning** — poll up to 25–30s for confirmation text or URL change, then log via `scripts/log_event.py` (harness `apply.py` appends automatically in a `finally` block). If the timeout expires mid-POST, leave the tab open and ask the user to verify rather than closing it.

---

## 2. Autonomous 4-phase chat workflow (`/job-run`)

1. **Phase 1 — Discover & Hard-Filter:** run `discover_jobs.py --summary` (if requested or stale) → `pool.py` → `hard_filter.py`. Respect zero-credit policy.
2. **Phase 2 — Agent In-Context Screening & Approval Gate:** inspect **full job descriptions** for top 40–60 survivors (catch disguised excluded stacks, hidden YOE/language gates, expired postings, location/pay mismatches). Write `jobs/active_batch.json` (`approval_status: "pending_approval"`). Present two numbered tables — **Bullseye Matches** and **Adjacent / Wiggle-Room Matches**:
   `| # | Fit | Age | Company | Role | Primary Stack | Location/Pay | One-line why + risks |`
   **HARD STOP:** never run `setup_job.py` or `apply.py --submit` until the user explicitly confirms in chat. Offer the Phase 2 Next-Step Prompt.
3. **Phase 3 — Conversational Approval & Preference Learning:** parse natural-language confirmation (e.g., `"approve 1-10, drop 4, blacklist company X / tech Y"`), flip confirmed items to `"approved"`, persist any new blacklists into `profile/job-preferences.json`.
4. **Phase 4 — Autonomous Bulk Apply & Ambiguity Handling:** for each approved job (one at a time, 180s budget):
   - Resolve redirect URLs first (`resolve_apply_url.py`) if `board == "hiringcafe"` or aggregator.
   - Run `setup_job.py --url "<resolved-url>"` → `apply.py --id <job-id> --submit`.
   - If `blocked_question` or unresolved fields occur, inspect `extract.json`, `audit.json`, `form.png`. Resolve only if clearly answerable from `profile/answer-bank.json` / `profile/candidate-profile.md`; otherwise park as `blocked_question`, close only that tab, and continue.
   - Update `jobs/active_batch.json` after each job; finish with a digest grouped into **Applied**, **Blocked** (exact missing questions/links), and **Closed/Failed**, followed by the Phase 4 Next-Step Prompt.
