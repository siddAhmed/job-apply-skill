---
description: Run zero-credit job discovery, hard filtering, and in-context screening, then stop for chat approval before applying
argument-hint: "[--discover] [--count 25]"
---
Run the autonomous 4-phase job-application workflow (Phases 1–2 only; **do NOT apply until the user explicitly confirms in chat**). Arguments:
$@

Follow these steps from `<workspace_root>` (using `PY=.venv/Scripts/python.exe` on Windows or `.venv/bin/python` on macOS/Linux, else `python`; and `SKILL_DIR` pointing to the installed `job-apply` folder):

1. Parse arguments:
   - `--discover`: force a fresh run of `"$SKILL_DIR/scripts/discover_jobs.py"` before rebuilding the pool (also run discovery automatically if `jobs/search/disc-*.json` are missing or stale).
   - `--count N`: target number of proposed candidates to present (default `25`, split across Bullseye and Adjacent).

2. Read `<skill_dir>/SKILL.md` (especially §2), plus any workspace files present (`AGENTS.md`, `profile/job-preferences.json`, `profile/candidate-profile.md`).

3. **Hard guardrails:**
   - Zero Firecrawl / Alexandria / Hirebase calls (`--allow-paid-hirebase` stays disabled).
   - No Gmail/email-alert discovery, no Crawl4AI.
   - Never kill Chrome, call `browser_start.sh stop`, or touch the user's everyday Chrome profile.
   - Do NOT call `setup_job.py` or `apply.py --submit` during `/job-run` — stop at the approval gate.

4. **Phase 1 — Discover & Hard-Filter:**
   Run with `PYTHONIOENCODING=utf-8`:
   - If `--discover` was passed or `jobs/search/disc-*.json` are missing/stale:
     `"$PY" "$SKILL_DIR/scripts/discover_jobs.py" --target-new 50 --summary`
   - Rebuild the canonical URL-deduped pool (skips stale legacy `hb*.json` / `web*.json` by default):
     `"$PY" "$SKILL_DIR/scripts/harness/pool.py"`
   - Run deterministic hard filtering against `profile/job-preferences.json`:
     `"$PY" "$SKILL_DIR/scripts/hard_filter.py" --show 60`

5. **Phase 2 — In-Context Screening & Approval Gate:**
   - Read the first 40–60 URLs in `screening_order` from `jobs/filtered_candidates.json` and look up candidate records by URL. This alternates groups of five passes and five review items. Continue in pages until the requested number qualify or the pool is exhausted. Inspect `jobs/filter_audit.json` and report pass, review and rejection counts with the main reasons.
   - Check `reconsider_skips` in the audit for changed preferences, verify availability and get fresh approval. Check remote hiring eligibility and sponsorship for any required move. Keep eligible jobs on supported and manual portals, parking account steps for the user.
   - Resolve each `hard_filter.review_reasons` flag against the full posting before proposing it. Fetch missing or truncated descriptions from the employer or a permitted source. Keep unavailable details pending and continue. Verify country eligibility, sponsorship, posting date, salary provenance, experience alternatives and mandatory stack. Compare similar URLs with requisition IDs, location, team and tracker history. Never submit a known duplicate. Do not relax a hard preference to fill the batch.
   - Inspect each candidate's **full job description** to catch disguised excluded stacks, hidden seniority/language gates, or location/pay mismatches.
   - Write `jobs/active_batch.json` with `approval_status: "pending_approval"` on every item (up to `--count` best matches, split into `"bullseye"` and `"adjacent"` buckets).
   - Present two numbered markdown tables in chat — **Bullseye Matches** and **Adjacent / Wiggle-Room Matches** — with columns:
     `| # | Fit | Age | Company | Role | Primary Stack | Location/Pay | One-line why + risks |`
   - **HARD STOP:** Do not proceed to Phase 3–4 until the user replies. Close with a concise **What do you want to do next?** prompt:
     1. Confirm picks (e.g., `"approve 1-10, drop 4"`)
     2. Blacklist a company or tech stack (e.g., `"blacklist company X / tech Y"`)
     3. Inspect the full JD for a specific row or check workspace status (`scripts/status.py`)
     4. Add optional search API keys (`TINYFISH_API_KEY`, `EXA_API_KEY`, `BRAVE_API_KEY`) via `setup_prereqs.py --set-keys` if search was skipped for missing keys, or enable optional self-hosted CAPTCHA solving via `setup_prereqs.py --setup-captcha`
