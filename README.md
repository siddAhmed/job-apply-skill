# job-apply

An agent skill for **semi-automated ATS job applications via Playwright over CDP**. It drives a
visible, persistent Chrome/Edge window, fills application forms from your own answer bank, uploads
your resume, reads Gmail OTP/verification codes when a form requires them, and **stops before the
final Submit button** so you stay in control.

Works with any agent that supports skills, including agents using the
[Vercel Skills CLI](https://skills.sh) (`npx skills add`), or via a plain `git clone`.

## How it works

The default loop is **code-first Playwright over CDP** on a headed, persistent browser
(`http://127.0.0.1:9222`, profile `<workspace_root>/.browser-profile`):

1. **ONE DOM extractor** — collects visible form controls, including open shadow roots, and
   filters out nav/header/footer noise.
2. **ONE answer-bank map** — maps every extracted control to `profile/answer-bank.json` in a
   single reasoning step. Missing answers stop the run and are asked from the user — never guessed.
3. **ONE batched fill/upload script** — sets all fields, handles react-select / Select2 / shadow-DOM
   widgets, and uploads the resume via `set_input_files()` on the hidden file input (never opening
   the OS file picker).
4. **ONE validation audit + ONE 1280×800 screenshot** — verifies required fields are filled and
   valid, the resume is attached, and no visible validation errors remain.
5. **Stop before submit** — the agent reports the audit summary and screenshot; the final Submit
   click is the user's decision.

A targeted Playwright-over-CDP fallback handles widgets the first pass misses, and the native
`agent_browser` tool is documented as an optional inspection/vision aid.

A working implementation of this loop — including answer-bank-driven ATS handlers, a DOM
extractor/auditor, a resume tailor and per-job runners — is bundled in
`skills/job-apply/scripts/harness/` (see the "Optional harness" section below).

## Installation

### Option A — Vercel Skills CLI (`skills.sh`)

```bash
npx skills add siddAhmed/job-apply-skill
```

This installs `skills/job-apply/` (including `SKILL.md` and all bundled `scripts/`) into your
agent's skills directory.

### Option B — `git clone`

```bash
git clone https://github.com/siddAhmed/job-apply-skill.git
```

Point your agent at `job-apply-skill/skills/job-apply/SKILL.md` (or copy the
`skills/job-apply/` folder into your agent's skills directory).

## Prerequisites

- **Python 3.10+**
- **[uv](https://docs.astral.sh/uv/)** (optional, recommended — used to create the workspace `.venv`
  and install Playwright)
- **Google Chrome or Microsoft Edge** (used over CDP; set `CHROME_BIN` if installed in a
  non-standard location)
- **Playwright for Python** (installed into the workspace `.venv` by the setup script)

## First-run setup

Run these from your workspace directory (or set `JOB_AUTOMATION_ROOT` to point elsewhere). The
skill's scripts live wherever the skill was installed (`<skill_dir>/scripts/`).

```bash
# 1. Check prerequisites and personal details (writes profile/setup-state.json)
python <skill_dir>/scripts/setup_prereqs.py --check

# 2. Create/repair .venv (uses uv when available) and install Playwright
python <skill_dir>/scripts/setup_prereqs.py --setup-env

# 3a. Fill missing personal details interactively
python <skill_dir>/scripts/setup_prereqs.py --interactive

# 3b. …or merge details from a JSON file (or '-' for stdin)
python <skill_dir>/scripts/setup_prereqs.py --from-json details.json

# 4. Copy an existing resume PDF to build/<Full_Name>_Resume.pdf
python <skill_dir>/scripts/setup_prereqs.py --resume "/path/to/Resume.pdf"

# 5. Start the visible, persistent Chrome on CDP port 9222
bash <skill_dir>/scripts/browser_start.sh

# 6. Re-check — ready: true means you're set
python <skill_dir>/scripts/setup_prereqs.py --check --json
```

Then sign in to Gmail (and any job portals that use Google sign-in) yourself in the visible Chrome
window. Optional check for the OTP reader:

```bash
python <skill_dir>/scripts/gmail_otp.py --json
```

### Environment variables

| Variable | Purpose | Default |
|---|---|---|
| `JOB_AUTOMATION_ROOT` | Workspace root for user files (`profile/`, `build/`, `jobs/`, `.venv/`, `.browser-profile/`, `main.tex`) | current working directory |
| `CDP_URL` | Chrome DevTools Protocol endpoint | `http://127.0.0.1:9222` |
| `CDP_PORT` | Port used by `browser_start.sh` | `9222` |
| `BROWSER_PROFILE` | Browser profile directory for `browser_start.sh` | `<workspace_root>/.browser-profile` |
| `CHROME_BIN` | Explicit Chrome/Edge executable path | auto-detected |
| `RESUME_PDF` | Override resume PDF path | `build/<Full_Name>_Resume.pdf` |

## Workspace files created on first run

All user-specific files live in your workspace root (current working directory, or
`JOB_AUTOMATION_ROOT`), never inside the skill directory:

| Path | What it is |
|---|---|
| `profile/answer-bank.json` | Your application facts (name, contact, links, work authorization, availability, compensation, education, EEO defaults). Source of truth for every form. |
| `profile/setup-state.json` | Machine snapshot written by `setup_prereqs.py --check` (environment checks, runtime, CDP status, missing details). |
| `profile/candidate-profile.md` | Optional longer candidate profile used for cover letters / extra context. |
| `jobs/applications.jsonl` | Append-only application tracker (one JSON object per line, written via `scripts/log_event.py`). |
| `build/<Full_Name>_Resume.pdf` | Resume PDF uploaded to forms (copied via `--resume` or built from `main.tex` with `scripts/build_resume.sh`). |
| `.browser-profile/` | Persistent, visible Chrome profile for the job browser (never your everyday Chrome profile). |
| `.venv/` | Isolated Python environment created by `setup_prereqs.py --setup-env`. |

`main.tex` (optional) is your LaTeX resume source; if present, `scripts/build_resume.sh` can
compile it to `build/main.pdf` with `pdflatex`/MiKTeX.

## Optional harness (`scripts/harness/`)

The bundled harness is a reference implementation of the code-first loop. It reads every personal
fact from `<workspace_root>/profile/answer-bank.json`, locates sibling files via its own path, and
writes user files (`profile/`, `build/`, `jobs/`, `resumes/`) under `<workspace_root>` (current
working directory, or `JOB_AUTOMATION_ROOT`).

| Script | Purpose |
|---|---|
| `setup_job.py` | Create a per-job workspace under `resumes/<id>-<slug>/`, log `shortlisted`, tailor + compile the resume |
| `apply.py` | Run one job via its ATS handler (`--id <id>`): fill → audit → stop before submit; `--submit` only after user approval |
| `tailor.py` | Reorder only true `main.tex` content, verify no new claims, compile via `build_resume.sh`, verify text extraction |
| `qa.py` | Answer-bank-driven free-form question resolution (returns unknown instead of inventing facts) |
| `lib.py` | Shared CDP `Session`, field helpers, and derived answer-bank constants |
| `probe.py` / `survey.py` | Inspect a job form and print controls/required fields without filling |
| `pool.py` / `screen.py` | Build and score `jobs/candidates.json` from search results |
| `mark_applied.py` | Promote a job to `applied` in `job.json` + tracker after a confirmed submission |
| `extract.js` / `audit.js` | DOM extractor and pre-submit validation audit |

Example (run from your workspace root, with `PY` the `.venv` Python and `SKILL_DIR` the folder
containing `SKILL.md`):

```bash
"$PY" "$SKILL_DIR/scripts/harness/setup_job.py" --url "https://board.example/job/123"
"$PY" "$SKILL_DIR/scripts/harness/apply.py" --id <job-id>
"$PY" "$SKILL_DIR/scripts/harness/probe.py" --url "https://board.example/job/123" --shot artifacts/form.png
"$PY" "$SKILL_DIR/scripts/harness/mark_applied.py" --id <job-id> --confirmation "Thank you for applying"
```

Optional answer-bank fields used by the harness: `personal.phone_country_code`,
`compensation.currency_name`, `compensation.current_ctc_lpa`, `compensation.expected_ctc_lpa`,
`education[0].field_of_study`, and under `application_question_defaults`: `bio`, `skills_summary`,
`location_preference`.

## Supported ATS platforms

The skill includes field selectors, upload selectors, and step-by-step notes for:

- **Greenhouse** (`job-boards.greenhouse.io`) — standard form, react-select dropdowns, custom
  `#question_<id>` fields, optional email security code.
- **SmartRecruiters** (`jobs.smartrecruiters.com`, oneclick-ui) — shadow DOM Angular web components.
- **Rippling** (`ats.rippling.com`) — resume parser, location combobox, custom `#field-*` questions.
- **HARMAN Avature** (`jobsearch.harman.com`) — multi-step wizard, Select2/AJAX fields (stops at
  account-creation/password screens).
- **Lever** (`jobs.lever.co`) — standard form; hCaptcha on submit is handed to the user.
- **Mercor** (`careers-page.com`) — WorkOS sign-in wall (handed to the user).
- **Apple / Deloitte / other account-gated portals** — detected and handed off to the user.
- **Harness handlers also cover:** Ashby, Breezy HR, Dover, Eightfold, GreytHR, Manatal,
  Recruiterflow, Trakstar, Workable, WP Job Openings/AWSM.
- Generic forms using native inputs, react-select, Select2/AJAX dropdowns, and shadow-DOM widgets.

## Safety rules

- **Never stores passwords, OTP codes, or login secrets.** `profile/answer-bank.json` holds only
  application-form facts; logins happen in the visible browser window and are done by you.
- **Never solves CAPTCHAs or creates accounts.** On a CAPTCHA, sign-in wall, email verification, or
  account-creation screen the skill stops and reports `blocked_question` with exactly what is needed.
- **Never clicks the final Submit button without user approval.** It fills, uploads, audits, takes a
  screenshot, and stops for your review.
- **Never fabricates answers.** Missing details are asked from the user, never guessed.
- **Never touches your everyday Chrome profile** and never force-closes Chrome.
- **Logs every event** to `jobs/applications.jsonl` (append-only; history is never rewritten).

## Repository layout

```text
job-apply-skill/
├── README.md
├── LICENSE
├── .gitignore
└── skills/
    └── job-apply/
        ├── SKILL.md
        └── scripts/
            ├── setup_prereqs.py
            ├── browser.py
            ├── browser_start.sh
            ├── log_event.py
            ├── gmail_otp.py
            ├── build_resume.sh
            └── harness/
                ├── lib.py
                ├── qa.py
                ├── handlers.py
                ├── apply.py
                ├── setup_job.py
                ├── tailor.py
                ├── probe.py
                ├── survey.py
                ├── pool.py
                ├── screen.py
                ├── mark_applied.py
                ├── extract.js
                └── audit.js
```

## License

MIT — see [LICENSE](LICENSE).
