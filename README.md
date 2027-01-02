# job-apply

An agent skill for **semi-automated ATS job applications via Playwright over CDP**. It drives a
visible, persistent Chrome/Edge window, fills forms from your local `profile/answer-bank.json`,
uploads your resume, reads Gmail OTP codes when needed, and **stops for your approval before
submitting**.

Works with any skill-compatible agent via [skills.sh](https://skills.sh) or `git clone`.

## Quick start

### 1. Install

```bash
npx skills add siddAhmed/job-apply-skill
# or: git clone https://github.com/siddAhmed/job-apply-skill.git
```

### 2. One-time setup (run from your workspace root)

Requires **Python 3.10+** and **Google Chrome or Microsoft Edge** ([uv](https://docs.astral.sh/uv/)
recommended). Replace `<skill_dir>` with the folder containing `SKILL.md`:

```bash
python <skill_dir>/scripts/setup_prereqs.py --check          # check prereqs, profile & optional keys
python <skill_dir>/scripts/setup_prereqs.py --setup-env      # create .venv + install playwright
python <skill_dir>/scripts/setup_prereqs.py --interactive    # grouped wizard: profile, configs & optional API keys
python <skill_dir>/scripts/setup_prereqs.py --init-configs   # copy starter job-preferences & discovery configs
python <skill_dir>/scripts/setup_prereqs.py --set-keys       # optional: add TinyFish/Exa/Brave keys to .env
python <skill_dir>/scripts/setup_prereqs.py --resume /path/to/Resume.pdf
bash   <skill_dir>/scripts/browser_start.sh                  # start visible Chrome on CDP 9222
python <skill_dir>/scripts/captcha_setup.py --interactive    # optional: self-hosted CAPTCHA solver (off by default)
```

Sign in once in the visible Chrome window to Gmail (for OTP codes only) and any portals that use
Google sign-in.

### Optional: self-hosted CAPTCHA solving (off by default)

The skill can solve CAPTCHA widgets (reCAPTCHA, hCaptcha, Cloudflare Turnstile, GeeTest, NetEase
Yidun, ...) on job application pages with a local [CaptchaKraken](https://github.com/CaptchaKraken/CaptchaKraken)
pointer model. Enable it interactively:

```bash
python <skill_dir>/scripts/captcha_setup.py --interactive
```

It detects your OS, Python, Node/npx, NVIDIA GPU/VRAM/compute capability, Vulkan support and free
disk space, recommends the best model that fits (Midnight V2 4B Q4 on 8 GB+ GPUs, Twilight V2 2B
Q4 for smaller GPUs, or CaptchaKraken's official vLLM `fetch` on Linux + NVIDIA), asks for
confirmation before downloading anything, and sets up a local server on `127.0.0.1:8000`.
Board images stay on this PC in local mode. It is stored in `~/.captchakraken/selfhost.json` and
`profile/captcha-config.json`; the official `captchakraken fetch` currently refuses on Windows, so
the installer builds llama.cpp's `pointer_states` helper natively instead. Full details:
`skills/job-apply/references/captcha-setup.md`.

If you skip this, the agent still makes a best-effort attempt to solve CAPTCHAs (e.g. by reading a
picture CAPTCHA with vision) and only asks you when it cannot solve it.

### 3. Run the skill

**In chat (recommended):** ask your agent to load `job-apply`, then either:
- **Single job:** *"Use `job-apply` to fill `<job-url>` and stop before submitting."*
- **End-to-end batch (4-phase loop):** *"Use `job-apply` to discover and screen jobs, then show me
  a shortlist to approve."* (Copy `<skill_dir>/prompts/job-run.md` to `.pi/prompts/job-run.md` for
  a `/job-run` slash command.)
  1. **Discover & filter** — runs `discover_jobs.py` → `harness/pool.py` → `hard_filter.py`.
  2. **Screen & gate** — reads full JDs into `jobs/active_batch.json` and shows numbered
     **Bullseye** vs **Adjacent** tables. **Stops before applying.**
  3. **Approve in chat** — reply naturally (e.g. `"approve 1-10, drop 4, blacklist company X"`).
     New blacklists persist to `profile/job-preferences.json`.
  4. **Apply & escalate** — resolves aggregator links via `resolve_apply_url.py`, tailors the
     resume, runs `apply.py --submit` for approved items, resolves answerable custom widgets over
     CDP, parks genuine blockers as `blocked_question`, and prints a digest.

**Directly from the CLI** (`.venv` Python as `$PY`, `<skill_dir>` = folder containing `SKILL.md`):

```bash
# Optional: scaffold starter configs once (never overwrites existing files)
"$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --init-configs

# Status summary, pending approvals, grouped blockers & next steps
"$PY" "$SKILL_DIR/scripts/status.py"

# Discovery, pool & hard filter (zero-credit)
"$PY" "$SKILL_DIR/scripts/sync_ats_boards.py" --top 20           # seed scripts/ats_boards.csv
"$PY" "$SKILL_DIR/scripts/discover_jobs.py" --target-new 50 --summary  # HiringCafe + 12 ATS + JobSpy + search router
"$PY" "$SKILL_DIR/scripts/harness/pool.py"                       # build jobs/candidates.json
"$PY" "$SKILL_DIR/scripts/hard_filter.py" --show 25              # write jobs/filtered_candidates.json

# Resolve the link and record explicit authorization in jobs/single_approval.json first
"$PY" "$SKILL_DIR/scripts/resolve_apply_url.py" "<job-url>"
"$PY" "$SKILL_DIR/scripts/harness/setup_job.py" --single --url "<direct-url>"
"$PY" "$SKILL_DIR/scripts/harness/apply.py" --single --id <job-id>        # add --submit only if approved
"$PY" "$SKILL_DIR/scripts/harness/probe.py" --url "<direct-url>" --shot form.png
"$PY" "$SKILL_DIR/scripts/harness/mark_applied.py" --id <job-id> --confirmation "Thank you for applying"
```

## Screening and approvals

`--target-new` counts distinct new passes. Each selected, enabled provider gets a turn. JobSpy rotates through term and location combinations across runs. `max_queries_per_site` limits each round and `max_rounds` bounds total rounds. Query coverage is recorded in `jobs/search/run-coverage.json`.

Configure `locations.country`, `country_codes`, `home_regions` and `aliases` (canonical name to list of variants) in the workspace preferences. Ambiguous locations, uncertain compensation, conflicting experience, similar openings and incomplete descriptions stay available for review. Use `screening_order` in `jobs/filtered_candidates.json` for balanced pages and `jobs/filter_audit.json` for exclusions and merge evidence.

The default board exclusion list is empty. Account requirements affect submission, not discovery. Set `locations.allow_remote_global` for worldwide remote and `locations.review_international` with `foreign_regions` to review foreign eligibility. Configure `experience.start_month` (YYYY-MM) for continuous employment and `notice_days` for start constraints. Review `reconsider_skips` when preferences change. Previously skipped or blocked rows need separate renewed approval as described in the skill.

Setup requires one approved row in `jobs/active_batch.json`. Record the verified `resolved_url` before setup if the destination differs from the listing. Save the assigned `job_id` on that row before submitting. The harness checks the destination and completed history before opening a submission session.

For a separately authorized single job, write one object to `jobs/single_approval.json` with `approval_status` set to `approved`, the exact `url` and any verified `resolved_url`. Use `--single` for both setup and apply. Save the assigned `job_id` before submission. Only set `submit_approved` to true after explicit submission authorization. Preparation alone does not authorize submission.

Run offline regression tests from the repository root with `python -m unittest discover -s skills/job-apply/tests`.

## How the per-job loop works

1. **Extract** visible form controls once (including open shadow roots).
2. **Map** every control to `profile/answer-bank.json` (never guesses missing answers).
3. **Fill & upload** in one batched Playwright-over-CDP pass (`set_input_files()`, never opens the
   OS file picker).
4. **Audit & screenshot** (1280×800), then stop for review unless approved to submit.

`apply.py` always appends the matching status event to `jobs/applications.jsonl` in a `finally`
block so tracker state and `job.json` stay in sync. `pool.py` strips tracking query parameters
(`utm_*`, `gh_src`, `gh_jid`, `ref`, `source`, etc.), checks `url`/`apply_url`/`source_url` against
tracked jobs, and skips legacy `hb*.json`/`web*.json` older than 14 days (configurable via
`freshness.ignore_legacy_snapshots_older_than_days`) unless `--include-legacy` is passed.

## Supported ATS platforms

- **Bundled harness handlers:** Ashby, Breezy HR, Dover, Eightfold, Greenhouse, GreytHR, Indeed,
  Lever, Manatal, Naukri, Recruitee, Recruiterflow, SmartRecruiters, Teamtailor, Trakstar,
  Workable, WP Job Openings / AWSM.
- **Documented guidance & fallback:** Rippling, HARMAN Avature, Mercor, account-gated portals
  (handed to the user), and generic forms with react-select, Select2/AJAX, or shadow-DOM widgets.

## Workspace files & env vars

All personal data lives in your workspace root (`$JOB_AUTOMATION_ROOT`, default `cwd`), never in
the skill repo: `profile/answer-bank.json`, `profile/job-preferences.json` (optional),
`profile/candidate-profile.md` (optional), `profile/setup-state.json`, `jobs/applications.jsonl`,
`build/<Full_Name>_Resume.pdf`, `main.tex` (optional), `.browser-profile/`, and `.venv/`.

| Env var | Default | Purpose |
|---|---|---|
| `JOB_AUTOMATION_ROOT` | `cwd` | Workspace directory for user files |
| `CDP_URL` / `CDP_PORT` | `http://127.0.0.1:9222` / `9222` | Persistent Chrome CDP endpoint |
| `BROWSER_PROFILE` | `<workspace>/.browser-profile` | Isolated Chrome profile |
| `CHROME_BIN` | auto-detected | Chrome/Edge executable path |
| `RESUME_PDF` | `build/<Full_Name>_Resume.pdf` | Resume PDF override |
| `TINYFISH_API_KEY` | optional (`.env`) | Recommended: TinyFish TinySearch / TinyFetch fallback |
| `EXA_API_KEY` | optional (`.env`) | Recommended: Exa semantic ATS-board discovery fallback |
| `BRAVE_API_KEY` | optional (`.env`) | Recommended: Brave web search & aggregator URL resolution |
| `CAPTCHA_KRAKEN_STATE_DIR` | `~/.captchakraken` | Optional CAPTCHA solver machine config/state (`selfhost.json`, models, launcher) |
| `CAPTCHA_KRAKEN_PYTHON` | auto-detected | Optional Python interpreter with the `captchakraken` client/server package |

`search_fetch_router.py` and `resolve_apply_url.py` automatically load keys from
`<workspace_root>/.env`. Add or rotate them anytime with `setup_prereqs.py --set-keys` (hidden
input, auto-adds `.env` to `.gitignore`, never stored in `profile/answer-bank.json`).

## Safety rules

- Never stores passwords, OTP codes, or secrets; never creates accounts.
- Makes a best-effort attempt to solve CAPTCHAs on the job application page (using the optional,
  user-enabled self-hosted CaptchaKraken solver when configured, otherwise vision/manual best
  effort) and involves the user only when it cannot solve one.
- Never fabricates answers or clicks final Submit without explicit user approval.
- Never touches your everyday Chrome profile or force-closes Chrome.
- Respects zero-credit discovery configs; Gmail is strictly for application OTPs, never discovery.
- Logs all actions append-only to `jobs/applications.jsonl`.

## Layout

```text
skills/job-apply/
├── SKILL.md
├── references/      # setup-guide.md, captcha-setup.md, ats-notes.md
├── prompts/job-run.md
├── templates/       # job-preferences.example.json, discovery-config.example.json
└── scripts/
    ├── setup_prereqs.py, status.py, browser.py, browser_start.sh, log_event.py, gmail_otp.py, build_resume.sh
    ├── captcha_setup.py, solve_captcha.py, captchakraken_server.py
    ├── discover_jobs.py, ats_poller.py, jobspy_provider.py, search_fetch_router.py, discovery_common.py
    ├── sync_ats_boards.py, hard_filter.py, resolve_apply_url.py
    ├── discovery/   # hiringcafe_source.py, mcp_client.py, normalize.py, policy.py
    └── harness/     # apply, setup_job, tailor, qa, lib, handlers, captcha, pool, screen, probe, survey, mark_applied, extract.js, audit.js
```

## License

MIT — see [LICENSE](LICENSE).
