# First-Run Setup & Optional API Keys Guide

Paths below are relative to `<workspace_root>` (current working directory, or `$JOB_AUTOMATION_ROOT`). Skill scripts live under `<skill_dir>`.

## 1. Check prerequisites

```bash
if [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe; elif [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY=python; fi
PYTHONIOENCODING=utf-8 "$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --check --json
```

- Exit code `0` and `"ready": true` = all required items are present. Optional warnings (such as missing search API keys or `uv`) never block `ready`.
- Exit code `1` = fix `missing_prereqs` and/or `missing_details` listed in the JSON output.
- The check writes a machine snapshot to `profile/setup-state.json` and never modifies `profile/answer-bank.json`.

## 2. Python environment (prefer `uv` + `.venv`)

- If `uv --version` works:
  ```bash
  uv venv .venv && uv pip install playwright --python .venv
  ```
  (or `"$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --setup-env`).
- If `uv` is not installed: **ask the user whether they want to install `uv`** (recommended).
  - Windows: `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`
  - macOS/Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`
  - Or decline and use `python -m venv .venv` + `pip install playwright`.
- Never delete or recreate an existing `.venv` without asking first.

## 3. Personal details (`profile/answer-bank.json`)

- Grouped interactive wizard (recommended for terminal users):
  ```bash
  "$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --interactive
  ```
  Sections: `[1/6] Contact & Links` -> `[2/6] Location & Work Authorization` -> `[3/6] Compensation & Notice Period` -> `[4/6] Experience, Education & Defaults` -> `[5/6] Optional Search API Keys (recommended)` -> `[6/6] Optional: self-hosted CAPTCHA solving (off by default)`.
- Or from chat: ask the user each item from `missing_details` (or `--questions-json`) and merge via `--from-json -` (existing values are preserved unless `--overwrite-existing` is passed).
- **Never store passwords, OTP codes, or API keys in `profile/answer-bank.json`.**

## 4. Optional-but-recommended search API keys (`.env`)

All three keys are **optional** (the skill works without them using HiringCafe MCP, public ATS APIs, and JobSpy), but **recommended** for broader ATS-board discovery and aggregator URL resolution:

| Key | Provider | What it unlocks | Default config cap |
|---|---|---|---|
| `TINYFISH_API_KEY` | TinyFish (`https://tinyfish.ai`) | Primary ATS-board search & page fetch fallback (TinySearch / TinyFetch) | Optional daily cap |
| `EXA_API_KEY` | Exa (`https://exa.ai`) | Semantic ATS-board discovery fallback | `$9.00 / month` |
| `BRAVE_API_KEY` | Brave Search (`https://brave.com/search/api/`) | Web search fallback & aggregator URL resolution | `900 req / month` |

Add or update keys anytime (prompts with hidden input, writes `<workspace_root>/.env`, ensures `.env` is in `.gitignore`):

```bash
"$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --set-keys
```

- `search_fetch_router.py` and `resolve_apply_url.py` automatically load `<workspace_root>/.env` when keys are not already set in the environment.
- **Agent security rule:** when asking in chat, clearly mark each key as optional-but-recommended and never echo pasted API keys back in replies or logs.

## 5. Optional CAPTCHA solving (off by default)

Self-hosted [CaptchaKraken](https://github.com/CaptchaKraken/CaptchaKraken) can solve CAPTCHA widgets (reCAPTCHA, hCaptcha, Turnstile, GeeTest, NetEase Yidun, ...) on job application pages. It is **off by default** and nothing is downloaded until the user says yes.

```bash
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --interactive
```

The wizard detects:
- OS/platform and Python version (needs 3.11+ for CaptchaKraken)
- Node/npx availability
- NVIDIA GPU name, VRAM and compute capability (`nvidia-smi`)
- Vulkan support (`vulkan-1.dll` / `vulkaninfo --summary`)
- Free disk space in the home directory

It then recommends the best fit:

| Machine | Path | Recommended model |
|---|---|---|
| Linux + NVIDIA (compute capability >= 7.5), 8 GB+ VRAM | Official `npx captchakraken fetch` (vLLM) | Midnight V2 4B Q4 (3.8 GB) |
| Windows / Linux + Vulkan GPU, 8 GB+ VRAM | Native llama.cpp Vulkan (`pointer_states` built locally) | Midnight V2 4B Q4 (2.7 GB + 0.67 GB + 37 MB) |
| Vulkan GPU with < 8 GB VRAM | Native llama.cpp Vulkan | Twilight V2 2B Q4 (1.27 GB + 0.67 GB + 29 MB) |
| No Vulkan GPU | llama.cpp CPU fallback (slow) | Twilight V2 2B Q4 |
| macOS | Not supported automatically | Use the hosted API manually |

It asks before downloading, writes machine config to `~/.captchakraken/selfhost.json` and workspace opt-in to `profile/captcha-config.json`, and starts a local server at `http://127.0.0.1:8000` (health: `/health`). Board images stay on the machine in local mode.

Manage it afterwards:

```bash
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --status
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --start
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --stop
"$PY" "$SKILL_DIR/scripts/captcha_setup.py" --disable
"$PY" "$SKILL_DIR/scripts/solve_captcha.py" --cdp http://127.0.0.1:9222 --url-contains "/apply" --json
```

If the solver is disabled, the agent still makes a best-effort attempt to solve CAPTCHAs (e.g. vision on a picture CAPTCHA) and asks the user only when it cannot. Full details and troubleshooting: [captcha-setup.md](captcha-setup.md).

## 6. Starter config files (optional)

Scaffold `profile/job-preferences.json` and `profile/discovery-config.json` from bundled templates without overwriting existing files:

```bash
"$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --init-configs
```

## 7. Resume, tracker, Chrome CDP, and logins

- Resume PDF: `"$PY" "$SKILL_DIR/scripts/setup_prereqs.py" --resume "<path-to-resume.pdf>"` (copies to `build/<Full_Name_With_Underscores>_Resume.pdf`), or build from `main.tex` via `bash "$SKILL_DIR/scripts/build_resume.sh"`.
- Tracker: `mkdir -p jobs && touch jobs/applications.jsonl`.
- Start persistent visible Chrome on CDP port `9222`:
  ```bash
  bash "$SKILL_DIR/scripts/browser_start.sh"
  curl -s --max-time 5 http://127.0.0.1:9222/json/version
  ```
- One-time logins (user does these manually in the visible Chrome window): Gmail (for OTP codes only via `gmail_otp.py`) and any portals using Google sign-in. Never ask for or type passwords.

## 8. Quick smoke test (recommended after first setup)

```bash
"$PY" "$SKILL_DIR/scripts/discover_jobs.py" --dry-run --limit 5 --summary
```

Re-run `setup_prereqs.py --check --json` and confirm `"ready": true` before applying.
