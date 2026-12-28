#!/usr/bin/env python3
"""Check and set up the prerequisites for the job-apply skill on a new PC.

This script is safe and idempotent:
- `--check` (default) only reads files / probes the browser and writes a machine snapshot to
  `profile/setup-state.json` (unless `--no-save-state`). It never changes answer-bank.json.
- `--setup-env` creates/repairs the repo `.venv` (prefers `uv venv` when uv is installed) and
  installs playwright into it with `uv pip install` (or pip fallback).
- `--install-uv` installs uv using the official installer (call only after the user agrees).
- `--interactive` asks for missing personal details in grouped sections (offers uv/.venv setup,
  optional search API keys, and starter config files), writes personal details to
  `profile/answer-bank.json` and API keys to `.env`, then runs the check.
- `--set-keys` prompts interactively for optional-but-recommended search API keys (TinyFish,
  Exa, Brave) and writes them to `<workspace_root>/.env` (never to `answer-bank.json`).
- `--init-configs` copies starter `profile/job-preferences.json` and `profile/discovery-config.json`
  from `templates/` if missing (never overwrites existing files).
- `--from-json <path|->` merges details from JSON into `profile/answer-bank.json`, then checks.
- `--questions-json` prints the missing personal details as questions for an agent to ask.
- `--resume <path>` copies a resume PDF to the expected `build/<Full_Name>_Resume.pdf` path.

The skill prefers `uv` + a repo `.venv` when uv is installed; if uv is missing, the skill asks
whether the user wants to install uv before falling back to system Python / `python -m venv`.

Exit code: 0 when `ready` is true, 1 when required prerequisites/details are missing.

Personal details stored here are ONLY application-form facts (name, contact, links, work
authorization, availability, compensation, education, EEO defaults). Never store passwords,
OTP codes or login secrets in answer-bank.json.
"""
from __future__ import annotations

import argparse
import datetime
import getpass
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SKILL_DIR = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = Path(os.environ.get("JOB_AUTOMATION_ROOT") or str(Path.cwd())).resolve()
CDP_DEFAULT = os.environ.get("CDP_URL", "http://127.0.0.1:9222")
STATE_REL = "profile/setup-state.json"
ANSWER_BANK_REL = "profile/answer-bank.json"
CAPTCHA_CONFIG_REL = "profile/captcha-config.json"
VENV_DIR_NAME = ".venv"


def now_local() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Personal details that the skill needs (path, label, question, type, required, default)
# ---------------------------------------------------------------------------
DETAIL_SPECS = [
    {"path": "personal.first_name", "label": "First name", "question": "What is your first name (as shown on your resume)?", "type": "str", "required": True},
    {"path": "personal.last_name", "label": "Last name", "question": "What is your last name?", "type": "str", "required": True},
    {"path": "personal.full_name", "label": "Full name", "question": "What is your full name?", "type": "str", "required": True},
    {"path": "personal.email", "label": "Email", "question": "What email address should applications use?", "type": "str", "required": True},
    {"path": "personal.phone", "label": "Phone", "question": "What phone number should applications use (with country code, e.g. +919876543210)?", "type": "str", "required": True},
    {"path": "personal.current_location.city", "label": "Current city", "question": "Which city are you currently located in?", "type": "str", "required": True},
    {"path": "personal.current_location.state", "label": "Current state/region", "question": "Which state/region are you currently located in?", "type": "str", "required": True},
    {"path": "personal.current_location.country", "label": "Current country", "question": "Which country are you currently located in?", "type": "str", "required": True},
    {"path": "personal.postal_address.street", "label": "Street address", "question": "What is your street address?", "type": "str", "required": True},
    {"path": "personal.postal_address.postal_code", "label": "Postal/ZIP code", "question": "What is your postal/ZIP code?", "type": "str", "required": True},
    {"path": "links.linkedin", "label": "LinkedIn URL", "question": "What is your LinkedIn profile URL?", "type": "str", "required": True},
    {"path": "links.github", "label": "GitHub URL", "question": "What is your GitHub profile URL? (optional)", "type": "str", "required": False},
    {"path": "work_authorization.citizenship", "label": "Citizenship", "question": "What is your citizenship (country)?", "type": "str", "required": True},
    {"path": "work_authorization.requires_sponsorship", "label": "Requires visa sponsorship?", "question": "Do you require visa sponsorship to work outside your citizenship country? (true/false)", "type": "bool", "required": True, "default": True},
    {"path": "availability.notice_period_quoted_days", "label": "Notice period quoted (days)", "question": "How many days notice period should be quoted on applications? (usually 30)", "type": "int", "required": True, "default": 30},
    {"path": "availability.notice_period_negotiable", "label": "Notice period negotiable?", "question": "Is your notice period negotiable / buyout possible? (true/false)", "type": "bool", "required": True, "default": True},
    {"path": "compensation.current_ctc", "label": "Current annual CTC", "question": "What is your current annual CTC? (numeric, in your local currency)", "type": "int", "required": True},
    {"path": "compensation.expected_ctc_numeric", "label": "Expected annual CTC", "question": "What is your expected annual CTC? (numeric, in your local currency)", "type": "int", "required": True},
    {"path": "compensation.salary_floor_annual", "label": "Minimum acceptable annual CTC", "question": "What is your minimum acceptable annual CTC (salary floor)? (numeric)", "type": "int", "required": True},
    {"path": "experience_summary.current_title", "label": "Current job title", "question": "What is your current job title?", "type": "str", "required": True},
    {"path": "experience_summary.current_company", "label": "Current employer", "question": "Who is your current employer?", "type": "str", "required": True},
    {"path": "experience_summary.current_location", "label": "Current work location", "question": "Where do you currently work? (city, country)", "type": "str", "required": True},
    {"path": "experience_summary.years_experience", "label": "Years of experience", "question": "How many years of work experience do you have? (e.g. 2)", "type": "float", "required": True},
    {"path": "experience_summary.started", "label": "Current role start date", "question": "When did you start your current role? (YYYY-MM)", "type": "str", "required": True},
    {"path": "education[0].institution", "label": "Education institution", "question": "Which college/university did you attend?", "type": "str", "required": True},
    {"path": "education[0].degree", "label": "Degree", "question": "What degree did you complete?", "type": "str", "required": True},
    {"path": "education[0].dates", "label": "Education dates", "question": "What are your education dates? (e.g. Jan 2020 - Jul 2024)", "type": "str", "required": True},
    {"path": "eeo_and_demographics.gender", "label": "Gender (for forms)", "question": "What gender should be entered on application forms?", "type": "str", "required": True},
    {"path": "eeo_and_demographics.date_of_birth", "label": "Date of birth (for forms)", "question": "What is your date of birth? (YYYY-MM-DD)", "type": "str", "required": True},
    {"path": "application_question_defaults.why_leaving_current_role", "label": "Why leaving current role", "question": "Why are you leaving your current role? (free-text answer for forms)", "type": "str", "required": True},
    {"path": "application_question_defaults.willing_to_relocate", "label": "Willing to relocate?", "question": "Are you willing to relocate? (yes/no or short text)", "type": "str", "required": True},
]

# Grouped view of DETAIL_SPECS for a friendlier interactive wizard.
DETAIL_GROUPS = [
    ("Contact & Links", ("personal.first_name", "personal.last_name", "personal.full_name", "personal.email", "personal.phone", "links.linkedin", "links.github")),
    ("Location & Work Authorization", ("personal.current_location.city", "personal.current_location.state", "personal.current_location.country", "personal.postal_address.street", "personal.postal_address.postal_code", "work_authorization.citizenship", "work_authorization.requires_sponsorship")),
    ("Compensation & Notice Period", ("availability.notice_period_quoted_days", "availability.notice_period_negotiable", "compensation.current_ctc", "compensation.expected_ctc_numeric", "compensation.salary_floor_annual")),
    ("Experience, Education & Defaults", ("experience_summary.current_title", "experience_summary.current_company", "experience_summary.current_location", "experience_summary.years_experience", "experience_summary.started", "education[0].institution", "education[0].degree", "education[0].dates", "eeo_and_demographics.gender", "eeo_and_demographics.date_of_birth", "application_question_defaults.why_leaving_current_role", "application_question_defaults.willing_to_relocate")),
]

# Optional-but-recommended search API keys (stored in <workspace_root>/.env, NEVER in answer-bank.json).
OPTIONAL_API_KEYS = [
    {
        "env": "TINYFISH_API_KEY",
        "label": "TinyFish",
        "recommended": True,
        "purpose": "Primary ATS-board search & page fetch fallback (TinySearch / TinyFetch)",
        "signup_hint": "https://tinyfish.ai (free/hobby tier available)",
    },
    {
        "env": "EXA_API_KEY",
        "label": "Exa",
        "recommended": True,
        "purpose": "Semantic ATS-board discovery fallback (capped at $9/month in config)",
        "signup_hint": "https://exa.ai",
    },
    {
        "env": "BRAVE_API_KEY",
        "label": "Brave Search",
        "recommended": True,
        "purpose": "Web search fallback & aggregator URL resolution (capped at 900 req/month in config)",
        "signup_hint": "https://brave.com/search/api/",
    },
]

CONFIG_TEMPLATES = [
    ("profile/job-preferences.json", "templates/job-preferences.example.json", "Job filters, blacklists, pay floor, freshness"),
    ("profile/discovery-config.json", "templates/discovery-config.example.json", "Zero-credit discovery provider configuration"),
]

# Required skill files, resolved relative to SKILL_DIR (the installed skill folder).
REPO_FILES = [
    "SKILL.md",
    "scripts/setup_prereqs.py",
    "scripts/browser.py",
    "scripts/browser_start.sh",
    "scripts/log_event.py",
    "scripts/gmail_otp.py",
]

# Optional skill files, resolved relative to SKILL_DIR.
OPTIONAL_SKILL_FILES = [
    "scripts/build_resume.sh",
    "scripts/captcha_setup.py",
    "scripts/solve_captcha.py",
    "scripts/captchakraken_server.py",
    "scripts/harness/captcha.py",
    "scripts/harness/lib.py",
    "scripts/harness/qa.py",
    "scripts/harness/handlers.py",
    "scripts/harness/apply.py",
    "scripts/harness/setup_job.py",
    "scripts/harness/tailor.py",
    "scripts/harness/probe.py",
    "scripts/harness/survey.py",
    "scripts/harness/pool.py",
    "scripts/harness/screen.py",
    "scripts/harness/mark_applied.py",
    "scripts/harness/extract.js",
    "scripts/harness/audit.js",
]

# Optional workspace files, resolved relative to WORKSPACE_ROOT.
OPTIONAL_WORKSPACE_FILES = [
    "main.tex",
    "profile/candidate-profile.md",
]

OPTIONAL_TOOLS = [
    ("node", ["--version"], "Node.js (optional; needed for agent-browser / Firecrawl CLI)"),
    ("agent-browser", ["--version"], "agent-browser (optional; inspection / vision fallback, Appendix A)"),
    ("firecrawl", ["--version"], "Firecrawl CLI (optional; job discovery only, never for applications)"),
    ("pdflatex", ["--version"], "pdflatex / MiKTeX (optional; only needed to rebuild the resume from main.tex)"),
    ("pdftotext", ["-v"], "pdftotext (optional; verify ATS text extraction)"),
]


# ---------------------------------------------------------------------------
# Nested get/set helpers
# ---------------------------------------------------------------------------
def split_path(path: str):
    return [p for p in re.findall(r"[^.\[\]]+", path) if p != ""]


def get_path(data, path, default=None):
    cur = data
    for part in split_path(path):
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (IndexError, ValueError):
                return default
        elif isinstance(cur, dict):
            if part not in cur:
                return default
            cur = cur[part]
        else:
            return default
    return cur


def set_path(data, path, value):
    parts = split_path(path)
    cur = data
    for i, part in enumerate(parts[:-1]):
        nxt = parts[i + 1]
        if isinstance(cur, list):
            idx = int(part)
            while len(cur) <= idx:
                cur.append({})
            if cur[idx] is None:
                cur[idx] = {} if not nxt.isdigit() else []
            cur = cur[idx]
        else:
            if part not in cur or cur[part] is None:
                cur[part] = [] if nxt.isdigit() else {}
            cur = cur[part]
    last = parts[-1]
    if isinstance(cur, list):
        idx = int(last)
        while len(cur) <= idx:
            cur.append(None)
        cur[idx] = value
    else:
        cur[last] = value


def parse_value(raw: str, typ: str):
    raw = (raw or "").strip()
    if typ == "bool":
        return raw.lower() in ("1", "true", "yes", "y")
    if typ == "int":
        return int(float(raw))
    if typ == "float":
        return float(raw)
    return raw


def is_empty(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, (list, dict)) and len(v) == 0)


def effective_value(answer_bank: dict, spec: dict):
    val = get_path(answer_bank, spec["path"])
    if spec["path"] == "personal.full_name" and is_empty(val):
        fn = get_path(answer_bank, "personal.first_name") or ""
        ln = get_path(answer_bank, "personal.last_name") or ""
        if fn.strip() and ln.strip():
            return f"{fn.strip()} {ln.strip()}"
    return val


def missing_details(answer_bank: dict):
    missing = []
    for spec in DETAIL_SPECS:
        if not spec.get("required", True):
            continue
        if is_empty(effective_value(answer_bank, spec)):
            missing.append({k: spec[k] for k in ("path", "label", "question", "type") if k in spec})
    return missing


def deep_merge(dst, src, overwrite_existing: bool):
    if isinstance(dst, dict) and isinstance(src, dict):
        for k, v in src.items():
            if isinstance(v, dict) and isinstance(dst.get(k), dict):
                deep_merge(dst[k], v, overwrite_existing)
            elif isinstance(v, list) and isinstance(dst.get(k), list):
                for i, item in enumerate(v):
                    if i < len(dst[k]):
                        if isinstance(item, dict) and isinstance(dst[k][i], dict):
                            deep_merge(dst[k][i], item, overwrite_existing)
                        elif overwrite_existing or is_empty(dst[k][i]):
                            dst[k][i] = item
                    else:
                        dst[k].append(item)
            else:
                if overwrite_existing or is_empty(dst.get(k)):
                    dst[k] = v
        return dst
    return src


def load_answer_bank(path: Path):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "schema_version": 1,
        "updated": "",
        "source": "Created by scripts/setup_prereqs.py",
    }


def save_answer_bank(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    data["schema_version"] = data.get("schema_version", 1)
    data["updated"] = datetime.date.today().isoformat()
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# ---------------------------------------------------------------------------
# Optional API keys (.env) & workspace starter configs
# ---------------------------------------------------------------------------
def read_dotenv_map(root: Path) -> dict[str, str]:
    env_path = root / ".env"
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    try:
        for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            name, val = line.split("=", 1)
            name = name.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if name:
                values[name] = val
    except OSError:
        return {}
    return values


def check_api_keys(root: Path) -> dict:
    """Report presence (NEVER values) of optional search API keys."""
    file_env = read_dotenv_map(root)
    items = []
    missing = []
    for spec in OPTIONAL_API_KEYS:
        env_name = spec["env"]
        if (os.environ.get(env_name) or "").strip():
            source = "env"
            configured = True
        elif (file_env.get(env_name) or "").strip():
            source = ".env"
            configured = True
        else:
            source = None
            configured = False
            missing.append(env_name)
        items.append({
            "env": env_name,
            "label": spec["label"],
            "recommended": spec["recommended"],
            "configured": configured,
            "source": source,
            "purpose": spec["purpose"],
            "signup_hint": spec["signup_hint"],
        })
    return {
        "env_file": str((root / ".env").resolve()).replace("\\", "/"),
        "env_file_exists": (root / ".env").is_file(),
        "env_gitignored": is_env_gitignored(root),
        "keys": items,
        "configured_count": len(items) - len(missing),
        "total_count": len(items),
        "missing": missing,
    }


def is_env_gitignored(root: Path) -> bool | None:
    gi = root / ".gitignore"
    if not gi.is_file():
        return None if not (root / ".git").exists() else False
    try:
        for line in gi.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if s in (".env", "/.env", ".env*", "*.env"):
                return True
    except OSError:
        return None
    return False


def ensure_env_gitignored(root: Path) -> bool:
    """Append `.env` to .gitignore if the workspace is a git repo or already has .gitignore."""
    gi = root / ".gitignore"
    if is_env_gitignored(root) is True:
        return True
    if not gi.is_file() and not (root / ".git").exists():
        return False
    existing = gi.read_text(encoding="utf-8", errors="replace") if gi.is_file() else ""
    sep = "" if (not existing or existing.endswith("\n")) else "\n"
    gi.write_text(existing + sep + ".env\n", encoding="utf-8")
    return True


def upsert_dotenv_keys(root: Path, updates: dict[str, str]) -> Path:
    """Safely update/append KEY=VALUE entries in <workspace_root>/.env without printing secrets."""
    env_path = root / ".env"
    lines = env_path.read_text(encoding="utf-8", errors="replace").splitlines() if env_path.is_file() else []
    remaining = {k: v for k, v in updates.items() if v is not None and str(v).strip() != ""}
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        matched_key = None
        if stripped and not stripped.startswith("#") and "=" in stripped:
            cand = stripped[7:].strip() if stripped.startswith("export ") else stripped
            k = cand.split("=", 1)[0].strip()
            if k in remaining:
                matched_key = k
        if matched_key is not None:
            new_lines.append(f"{matched_key}={remaining.pop(matched_key)}")
        else:
            new_lines.append(line)
    if remaining:
        if new_lines and new_lines[-1].strip() != "":
            new_lines.append("")
        new_lines.append("# Optional search API keys for job-apply discovery (keep secret)")
        for k, v in remaining.items():
            new_lines.append(f"{k}={v}")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    ensure_env_gitignored(root)
    return env_path


def check_workspace_configs(root: Path) -> list[dict]:
    out = []
    for dst_rel, tpl_rel, desc in CONFIG_TEMPLATES:
        dst = root / dst_rel
        # Also accept legacy scripts/discovery/config.json for discovery-config.json
        alt_exists = (dst_rel == "profile/discovery-config.json" and (root / "scripts" / "discovery" / "config.json").is_file())
        out.append({
            "path": dst_rel,
            "template": tpl_rel,
            "description": desc,
            "exists": dst.is_file() or alt_exists,
            "template_available": (SKILL_DIR / tpl_rel).is_file(),
        })
    return out


def init_configs(root: Path) -> list[str]:
    created = []
    for dst_rel, tpl_rel, _desc in CONFIG_TEMPLATES:
        dst = root / dst_rel
        tpl = SKILL_DIR / tpl_rel
        if dst.is_file() or not tpl.is_file():
            continue
        if dst_rel == "profile/discovery-config.json" and (root / "scripts" / "discovery" / "config.json").is_file():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(str(tpl), str(dst))
        created.append(dst_rel)
    return created


def check_captcha_status(root: Path) -> dict:
    """Optional self-hosted CAPTCHA solver status (never required for ready=true)."""
    try:
        import captcha_setup
        return captcha_setup.check_status(root)
    except Exception as e:
        return {
            "enabled": False,
            "configured": False,
            "healthy": False,
            "message": f"CAPTCHA setup module unavailable or failed: {type(e).__name__}: {e}",
        }


def prompt_captcha_setup(root: Path, *, header: str = "Optional: self-hosted CAPTCHA solving") -> int:
    """Ask whether to enable the optional local CAPTCHA solver and run its wizard if yes."""
    print(f"\n{header}")
    print("Optional: solve CAPTCHA widgets (reCAPTCHA, hCaptcha, Turnstile, ...) on job application pages")
    print("with a local self-hosted CaptchaKraken model. OFF by default.")
    print("If enabled, it detects your system specs, recommends the best model that fits your GPU,")
    print("downloads it (a few GB) and runs it locally. Board images stay on this PC.")
    status = check_captcha_status(root)
    if status.get("enabled") and status.get("healthy"):
        print(f"  Current status: ENABLED and healthy at {status.get('health_url')}")
        ans = ask("Keep CAPTCHA solving enabled? (Y/n)", "y")
        if str(ans).strip().lower() in ("y", "yes", "true", "1"):
            return 0
    ans = ask("Enable optional CAPTCHA solving now? (y/N)", "n")
    if str(ans).strip().lower() not in ("y", "yes", "true", "1"):
        print("Skipped optional CAPTCHA solver (off by default). You can enable it later with: "
              "setup_prereqs.py --setup-captcha")
        return 0
    try:
        from captcha_setup import run_interactive as run_captcha_interactive
        rc = run_captcha_interactive(root, model_arg="auto", startup_arg=None, yes=True, show_header=False)
    except Exception as e:
        print(f"ERROR: CAPTCHA solver setup failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print("CAPTCHA solver setup " + ("succeeded." if rc == 0 else "did not complete; see messages above."))
    return rc


def prompt_optional_api_keys(root: Path, *, header: str = "Optional search API keys (recommended)") -> int:
    print(f"\n{header}")
    print("Stored locally in <workspace_root>/.env (never in profile/answer-bank.json).")
    print("Press Enter on any key to skip or keep the existing value.\n")
    status = check_api_keys(root)
    by_env = {k["env"]: k for k in status["keys"]}
    updates: dict[str, str] = {}
    for spec in OPTIONAL_API_KEYS:
        info = by_env[spec["env"]]
        state_lbl = f"already set via {info['source']}" if info["configured"] else "not set"
        print(f"  - {spec['label']} ({spec['env']}) — {state_lbl}")
        print(f"    {spec['purpose']} · {spec['signup_hint']}")
        try:
            raw = getpass.getpass(f"    Enter {spec['env']} (hidden, Enter to skip): ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        raw = (raw or "").strip()
        if raw:
            updates[spec["env"]] = raw
    if updates:
        env_path = upsert_dotenv_keys(root, updates)
        print(f"\nSaved {len(updates)} key(s) to {env_path} ({', '.join(updates.keys())}).")
        if is_env_gitignored(root) is True:
            print("Verified `.env` is listed in .gitignore.")
        elif is_env_gitignored(root) is False:
            print("WARNING: `.env` is NOT listed in .gitignore — add it before committing.")
    else:
        print("\nNo API keys updated. You can add them anytime with: setup_prereqs.py --set-keys")
    return len(updates)


# ---------------------------------------------------------------------------
# Environment checks
# ---------------------------------------------------------------------------
def find_chrome():
    candidates = []
    env = os.environ.get("CHROME_BIN")
    if env:
        candidates.append((env, "CHROME_BIN"))
    if sys.platform.startswith("win"):
        local = os.environ.get("LOCALAPPDATA")
        candidates += [
            (r"C:\Program Files\Google\Chrome\Application\chrome.exe", "standard_path"),
            (r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe", "standard_path"),
            (os.path.join(local, r"Google\Chrome\Application\chrome.exe") if local else None, "standard_path"),
            (r"C:\Program Files\Microsoft\Edge\Application\msedge.exe", "standard_path"),
            (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "standard_path"),
        ]
    elif sys.platform == "darwin":
        candidates += [
            ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "standard_path"),
            ("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "standard_path"),
        ]
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
            p = shutil.which(name)
            if p:
                candidates.append((p, "PATH"))
    for path, source in candidates:
        if path and Path(path).exists():
            return {"path": str(path), "source": source}
    return {"path": None, "source": None}


def check_cdp(url: str = CDP_DEFAULT, timeout: float = 3.0):
    u = url.rstrip("/") + "/json/version"
    try:
        with urllib.request.urlopen(u, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return {
            "url": url,
            "reachable": True,
            "browser": data.get("Browser"),
            "protocol_version": data.get("Protocol-Version"),
            "user_agent": data.get("User-Agent"),
        }
    except Exception as e:
        return {"url": url, "reachable": False, "error": f"{type(e).__name__}: {e}"}


def tool_version(name: str, args):
    path = shutil.which(name)
    if not path:
        return None
    try:
        r = subprocess.run([path, *args], capture_output=True, text=True, timeout=8,
                            encoding="utf-8", errors="replace")
        lines = ((r.stdout or "") + "\n" + (r.stderr or "")).strip().splitlines()
        return lines[0].strip() if lines else f"installed ({path})"
    except Exception:
        try:
            r = subprocess.run(f'"{path}" {" ".join(args)}', capture_output=True, text=True, timeout=8,
                                shell=True, encoding="utf-8", errors="replace")
            lines = ((r.stdout or "") + "\n" + (r.stderr or "")).strip().splitlines()
            return lines[0].strip() if lines else f"installed ({path})"
        except Exception:
            return f"installed ({path}; version check failed)"


def venv_python_path(root: Path):
    candidates = [
        root / VENV_DIR_NAME / "Scripts" / "python.exe",
        root / VENV_DIR_NAME / "bin" / "python",
        root / VENV_DIR_NAME / "bin" / "python3",
    ]
    for c in candidates:
        if c.exists():
            return c
    return None


def venv_created_by_uv(root: Path) -> bool:
    cfg = root / VENV_DIR_NAME / "pyvenv.cfg"
    if not cfg.exists():
        return False
    try:
        for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
            if re.match(r"^\s*uv\s*=", line.strip(), re.I):
                return True
    except Exception:
        return False
    return False


def probe_python(executable: str):
    """Return version + playwright version for a Python executable."""
    exe = str(executable or "")
    if not exe or not Path(exe).exists():
        return {"executable": exe, "exists": False, "version": None, "playwright": None,
                "has_playwright": False, "python_ok": False}
    code = (
        "import sys, json\n"
        "try:\n"
        " import importlib.metadata as m; pw = m.version('playwright')\n"
        "except Exception:\n"
        " pw = None\n"
        "print(json.dumps({'version': sys.version.split()[0], 'major': list(sys.version_info[:3]), 'playwright': pw}))\n"
    )
    try:
        r = subprocess.run([exe, "-c", code], capture_output=True, text=True, timeout=20,
                            encoding="utf-8", errors="replace")
        lines = (r.stdout or "").strip().splitlines()
        data = json.loads(lines[-1]) if lines else {}
    except Exception as e:
        data = {"error": f"{type(e).__name__}: {e}"}
    ver = data.get("version")
    major = tuple(data.get("major") or [])
    return {
        "executable": exe,
        "exists": True,
        "version": ver,
        "playwright": data.get("playwright"),
        "has_playwright": bool(data.get("playwright")),
        "python_ok": bool(major) and major >= (3, 10),
        "error": data.get("error"),
    }


def find_uv():
    path = shutil.which("uv")
    if not path:
        exe = "uv.exe" if sys.platform.startswith("win") else "uv"
        for cand in [Path.home() / ".local" / "bin" / exe, Path.home() / ".cargo" / "bin" / exe,
                     Path.home() / ".local" / "bin" / "uv"]:
            if cand.exists():
                path = str(cand)
                break
    if not path:
        return {"installed": False, "path": None, "version": None}
    ver = tool_version("uv", ["--version"])
    if not ver:
        try:
            r = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=8,
                                encoding="utf-8", errors="replace")
            ver = ((r.stdout or r.stderr or "").strip().splitlines() or ["uv"])[0]
        except Exception:
            ver = "uv (version unknown)"
    return {"installed": True, "path": path, "version": ver}


def runtime_info(root: Path):
    """Detect uv, the repo .venv, system Python, and which one the skill should use."""
    uv = find_uv()
    vpy = venv_python_path(root)
    venv = {
        "path": str(root / VENV_DIR_NAME).replace("\\", "/"),
        "exists": (root / VENV_DIR_NAME).exists(),
        "python": str(vpy) if vpy else None,
        "created_by_uv": venv_created_by_uv(root),
    }
    venv_probe = probe_python(str(vpy)) if vpy else None
    if venv_probe:
        venv.update(venv_probe)
    sys_py = sys.executable
    if vpy:
        try:
            if Path(sys.executable).resolve() == Path(vpy).resolve():
                cand = shutil.which("python") or shutil.which("python3")
                if cand and Path(cand).resolve() != Path(vpy).resolve():
                    sys_py = cand
        except Exception:
            pass
    system_python = probe_python(sys_py)
    if vpy:
        preferred = {"executable": str(vpy), "source": "uv-venv" if venv["created_by_uv"] else "venv"}
    else:
        preferred = {"executable": sys.executable, "source": "system-python"}
    return {
        "uv": uv,
        "venv": venv,
        "system_python": system_python,
        "preferred": preferred,
    }


def setup_env(root: Path):
    """Create/repair <repo>/.venv with uv when available and install playwright into it."""
    uv = find_uv()
    vdir = root / VENV_DIR_NAME
    if not vdir.exists():
        if uv["installed"]:
            cmd = [uv["path"], "venv", str(vdir)]
        else:
            cmd = [sys.executable, "-m", "venv", str(vdir)]
        print("Running:", " ".join(cmd), flush=True)
        r = subprocess.run(cmd)
        if r.returncode != 0:
            print(f"ERROR: failed to create venv ({r.returncode})", file=sys.stderr)
            return False
    vpy = venv_python_path(root)
    if not vpy:
        print("ERROR: could not find .venv Python after creation", file=sys.stderr)
        return False
    if uv["installed"]:
        cmd = [uv["path"], "pip", "install", "playwright", "--python", str(vpy)]
    else:
        cmd = [str(vpy), "-m", "pip", "install", "playwright"]
    print("Running:", " ".join(cmd), flush=True)
    r = subprocess.run(cmd)
    if r.returncode != 0:
        print(f"ERROR: failed to install playwright into .venv ({r.returncode})", file=sys.stderr)
        return False
    print(f"Environment ready: {vpy}", flush=True)
    return True


def install_uv():
    if find_uv()["installed"]:
        return True
    if sys.platform.startswith("win"):
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
               "irm https://astral.sh/uv/install.ps1 | iex"]
    else:
        cmd = ["sh", "-c", "curl -LsSf https://astral.sh/uv/install.sh | sh"]
    print("Running:", " ".join(cmd), flush=True)
    r = subprocess.run(cmd)
    return r.returncode == 0


def resume_candidates(root: Path, answer_bank: dict):
    cands = []
    env = os.environ.get("RESUME_PDF")
    if env:
        cands.append(Path(env))
    full = effective_value(answer_bank or {}, {"path": "personal.full_name"})
    expected = None
    if full and str(full).strip():
        expected = root / "build" / (re.sub(r"\s+", "_", str(full).strip()) + "_Resume.pdf")
        cands.append(expected)
    bdir = root / "build"
    if bdir.exists():
        cands.extend(sorted(bdir.glob("*Resume*.pdf")))
        cands.append(bdir / "main.pdf")
    seen = set()
    uniq = []
    for c in cands:
        s = str(c)
        if s not in seen:
            seen.add(s)
            uniq.append(c)
    return expected, uniq


def find_resume(root: Path, answer_bank: dict):
    expected, cands = resume_candidates(root, answer_bank)
    found = None
    for c in cands:
        if c.exists():
            found = c
            break
    return {
        "expected_path": str(expected) if expected else None,
        "found_path": str(found) if found else None,
        "exists": bool(found),
        "bytes": found.stat().st_size if found else 0,
        "using_fallback": bool(found and expected and found.resolve() != expected.resolve()),
    }


def rel(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
    except Exception:
        return str(path).replace("\\", "/")


def build_state(root: Path, cdp_url: str):
    answer_path = root / ANSWER_BANK_REL
    ab = {}
    ab_error = None
    if answer_path.exists():
        try:
            ab = json.loads(answer_path.read_text(encoding="utf-8"))
        except Exception as e:
            ab_error = f"{type(e).__name__}: {e}"

    miss_details = missing_details(ab) if ab_error is None else [
        {"path": "profile/answer-bank.json", "label": "answer-bank", "question": "Fix invalid profile/answer-bank.json", "type": "str"}
    ]

    checks = []
    missing_prereqs = []

    def add(name, ok, detail, fix=None, required=True, extra=None):
        item = {"name": name, "ok": bool(ok), "required": required, "detail": detail, "fix": fix}
        if extra:
            item.update(extra)
        checks.append(item)
        if required and not ok:
            missing_prereqs.append(name)
        return item

    runtime = runtime_info(root)
    uv = runtime["uv"]
    venv = runtime["venv"]
    preferred_py = runtime["preferred"]["executable"]
    preferred_source = runtime["preferred"]["source"]
    preferred_probe = probe_python(preferred_py)

    # Python (prefer repo .venv created by uv when present)
    py_ver = preferred_probe.get("version") or platform.python_version()
    add("python>=3.10", bool(preferred_probe.get("python_ok")),
        f"Python {py_ver} at {preferred_py} ({preferred_source})",
        "Install Python 3.10+ from https://www.python.org/downloads/ (check 'Add python.exe to PATH'), or create the venv with a supported Python: uv venv --python 3.12 .venv")

    # uv (recommended; if missing, ask the user whether they want to install it)
    add("uv", uv["installed"],
        (f"{uv['version']} at {uv['path']}" if uv["installed"] else "uv not installed (recommended for the repo .venv)"),
        "Ask the user whether they want to install uv (recommended). If yes: Windows: powershell -c \"irm https://astral.sh/uv/install.ps1 | iex\" ; macOS/Linux: curl -LsSf https://astral.sh/uv/install.sh | sh ; or: python -m pip install uv. Then run: python scripts/setup_prereqs.py --setup-env",
        required=False)

    # Repo venv (prefer a uv-created .venv)
    if venv.get("python"):
        vok = bool(venv.get("python_ok")) and bool(venv.get("has_playwright"))
        vdetail = (f"{venv['python']} (Python {venv.get('version')}, playwright {venv.get('playwright') or 'MISSING'}, "
                   f"{'created by uv' if venv.get('created_by_uv') else 'existing venv'})")
        if uv["installed"]:
            vfix = f"Run: uv pip install playwright --python \"{venv['python']}\"   (or: python scripts/setup_prereqs.py --setup-env)"
        else:
            vfix = f"Run: \"{venv['python']}\" -m pip install playwright   (or: python scripts/setup_prereqs.py --setup-env)"
        add("uv-venv", vok, vdetail, vfix, required=True)
    elif uv["installed"]:
        add("uv-venv", False, "uv is installed but repo .venv is missing",
            "Run: python scripts/setup_prereqs.py --setup-env   (equivalent: uv venv .venv && uv pip install playwright --python .venv)",
            required=True)
    else:
        sp = runtime["system_python"]
        ok = bool(sp.get("python_ok")) and bool(sp.get("has_playwright"))
        add("uv-venv", ok,
            "uv not installed and .venv missing; falling back to system Python "
            f"({sp.get('version')}, playwright {sp.get('playwright') or 'MISSING'})",
            "Ask the user whether they want to install uv. If yes install uv, then run: python scripts/setup_prereqs.py --setup-env. If no, ensure playwright is installed: python -m pip install playwright",
            required=True)

    # Playwright in the preferred runtime (venv if present, else system Python)
    pw_ok = bool(preferred_probe.get("has_playwright"))
    pw_ver = preferred_probe.get("playwright")
    add("playwright-python", pw_ok,
        (f"playwright {pw_ver} in {preferred_py} ({preferred_source})" if pw_ok
         else f"playwright Python package not installed in {preferred_py} ({preferred_source})"),
        ("Run: python scripts/setup_prereqs.py --setup-env   (or: uv pip install playwright --python .venv)"
         if uv["installed"] else "Run: python -m pip install playwright"))

    # Chrome/Edge
    chrome = find_chrome()
    add("chrome-or-edge", bool(chrome["path"]),
        chrome["path"] or "No Chrome/Edge found in standard paths and CHROME_BIN is not set",
        "Install Google Chrome or Microsoft Edge; if installed elsewhere set CHROME_BIN to its executable path.")

    # CDP
    cdp = check_cdp(cdp_url)
    add("cdp-9222", cdp["reachable"],
        f"{cdp_url} reachable ({cdp.get('browser')})" if cdp["reachable"] else f"{cdp_url} not reachable: {cdp.get('error')}",
        "Run: bash scripts/browser_start.sh   (then verify: curl -s http://127.0.0.1:9222/json/version)")

    # Browser profile dir
    bprof = root / ".browser-profile"
    add("browser-profile-dir", bprof.exists(), str(bprof) + (" (exists)" if bprof.exists() else " (missing; browser_start.sh creates it)"),
        "Run: bash scripts/browser_start.sh", required=False)

    # Skill files (required scripts/skill), resolved relative to SKILL_DIR
    missing_files = [f for f in REPO_FILES if not (SKILL_DIR / f).exists()]
    add("repo-files", not missing_files,
        "all required skill files present" if not missing_files else "missing: " + ", ".join(missing_files),
        "Reinstall the skill or restore the missing files inside the skill directory (keep the skills/job-apply/ structure intact).")

    # Optional files (candidate-specific / convenience)
    missing_optional = [f for f in OPTIONAL_SKILL_FILES if not (SKILL_DIR / f).exists()]
    missing_optional += [f for f in OPTIONAL_WORKSPACE_FILES if not (root / f).exists()]
    add("repo-optional-files", not missing_optional,
        "all optional files present" if not missing_optional else "missing optional: " + ", ".join(missing_optional),
        "Optional: add your own main.tex / profile/candidate-profile.md in the workspace (or scripts/build_resume.sh in the skill) if you want those features.",
        required=False)

    # Answer bank JSON
    add("answer-bank-valid", answer_path.exists() and ab_error is None,
        (f"{ANSWER_BANK_REL} valid" if answer_path.exists() and ab_error is None else
         (f"{ANSWER_BANK_REL} invalid: {ab_error}" if ab_error else f"{ANSWER_BANK_REL} missing")),
        "Create it by running: python scripts/setup_prereqs.py --interactive  (or provide details JSON with --from-json)")

    # Resume
    resume = find_resume(root, ab)
    add("resume-pdf", resume["exists"],
        (f"{resume['found_path']} ({resume['bytes']} bytes)" if resume["exists"] else
         f"Resume PDF not found (expected {resume['expected_path'] or 'build/<Full_Name>_Resume.pdf'})"),
        "Copy your resume PDF: python scripts/setup_prereqs.py --resume \"<path-to-resume.pdf>\"  (or build from main.tex: bash scripts/build_resume.sh)")

    # Tracker
    tracker = root / "jobs/applications.jsonl"
    tracker_lines = sum(1 for _ in open(tracker, encoding="utf-8", errors="replace")) if tracker.exists() else 0
    add("tracker-file", tracker.exists(), f"jobs/applications.jsonl ({tracker_lines} lines)" if tracker.exists() else "jobs/applications.jsonl missing",
        "Create it: mkdir -p jobs && touch jobs/applications.jsonl")

    # Optional tools (warnings only)
    optional = {}
    for name, args, desc in OPTIONAL_TOOLS:
        ver = tool_version(name, args)
        optional[name] = {"installed": ver is not None, "version": ver, "description": desc}

    # Missing details check (only if answer-bank is valid)
    add("personal-details", len(miss_details) == 0,
        "all required personal details present in profile/answer-bank.json" if not miss_details else
        "missing personal details: " + ", ".join(m["path"] for m in miss_details),
        "Ask the user for the missing details and run: python scripts/setup_prereqs.py --from-json - <<'EOF' ... EOF  (or run --interactive)")

    # Optional self-hosted CAPTCHA solver (never blocks ready=true)
    captcha = check_captcha_status(root)
    if captcha.get("enabled") and captcha.get("healthy"):
        add("optional-captcha-solver", True,
            f"enabled and healthy at {captcha.get('health_url')} ({captcha.get('model') or 'local model'})",
            required=False)
    elif captcha.get("enabled"):
        add("optional-captcha-solver", False,
            f"enabled but local server is not responding at {captcha.get('health_url')}",
            "Start it with: python scripts/captcha_setup.py --start (the solver also auto-starts it on demand)",
            required=False)
    elif captcha.get("healthy"):
        add("optional-captcha-solver", False,
            f"local CaptchaKraken server is running at {captcha.get('health_url')} but the solver is not enabled for this workspace",
            "Optional: enable with `python scripts/captcha_setup.py --install --yes` or `--interactive`",
            required=False)
    else:
        add("optional-captcha-solver", False,
            "not enabled (optional self-hosted CAPTCHA solving, off by default)",
            "Optional: run `python scripts/captcha_setup.py --interactive` to enable it (downloads a model, uses GPU/VRAM)",
            required=False)

    # Optional-but-recommended search API keys (never block ready=true)
    api_keys = check_api_keys(root)
    if api_keys["missing"]:
        add("optional-api-keys", False,
            f"{api_keys['configured_count']}/{api_keys['total_count']} set; missing: {', '.join(api_keys['missing'])} (optional, recommended for broader discovery)",
            "Optional: run `python scripts/setup_prereqs.py --set-keys` to add them to .env",
            required=False)
    else:
        add("optional-api-keys", True,
            f"all {api_keys['total_count']} optional search API keys configured (TinyFish, Exa, Brave)",
            required=False)

    # Optional workspace starter configs
    ws_configs = check_workspace_configs(root)
    missing_cfgs = [c["path"] for c in ws_configs if not c["exists"]]
    add("workspace-configs", not missing_cfgs,
        "starter configs present" if not missing_cfgs else f"missing optional: {', '.join(missing_cfgs)}",
        "Optional: run `python scripts/setup_prereqs.py --init-configs` to scaffold starter configs from templates/",
        required=False)

    next_steps = []
    if missing_prereqs:
        for c in checks:
            if c["required"] and not c["ok"] and c.get("fix"):
                next_steps.append(f"[{c['name']}] {c['fix']}")
    if miss_details:
        next_steps.append("Ask the user for the missing personal details (see `missing_details`), then store them with --from-json (or run --interactive).")
    if not uv["installed"]:
        next_steps.append("uv is not installed. Ask the user if they want to install uv (recommended for an isolated .venv). If yes, install it and run: python scripts/setup_prereqs.py --setup-env")
    if not cdp["reachable"] and chrome["path"]:
        next_steps.append("Start the headed browser: bash scripts/browser_start.sh")
    if cdp["reachable"]:
        next_steps.append("Optional one-time logins: in the visible Chrome window, ask the user to sign in to Gmail / LinkedIn themselves (never type their credentials).")
    if api_keys["missing"]:
        next_steps.append(f"Optional (recommended): add {', '.join(api_keys['missing'])} to .env for broader ATS-board discovery (`setup_prereqs.py --set-keys`).")
    if not captcha.get("enabled"):
        next_steps.append("Optional: enable self-hosted CAPTCHA solving (`setup_prereqs.py --setup-captcha` or `scripts/captcha_setup.py --interactive`) — asks first, detects your GPU, downloads the best fitting model.")
    elif not captcha.get("healthy"):
        next_steps.append("CAPTCHA solver is enabled but the local server is not responding; run `scripts/captcha_setup.py --start`.")
    if missing_cfgs:
        next_steps.append(f"Optional: scaffold starter configs ({', '.join(missing_cfgs)}) with `setup_prereqs.py --init-configs`.")

    ready = all(c["ok"] for c in checks if c["required"])
    if ready:
        next_steps.append("Ready! Run a quick smoke test (`discover_jobs.py --dry-run --limit 5`), start discovery (`/job-run --discover`), or paste a single job URL to apply.")

    state = {
        "schema_version": 1,
        "checked_at": now_local(),
        "ready": ready,
        "workspace_root": str(root).replace("\\", "/"),
        "platform": {"system": platform.system(), "release": platform.release(), "python": py_ver, "executable": sys.executable},
        "runtime": runtime,
        "cdp": cdp,
        "chrome": chrome,
        "answer_bank": {
            "path": ANSWER_BANK_REL,
            "exists": answer_path.exists(),
            "valid": answer_path.exists() and ab_error is None,
            "error": ab_error,
        },
        "resume": resume,
        "tracker": {"path": "jobs/applications.jsonl", "exists": tracker.exists(), "lines": tracker_lines},
        "personal_details": {
            "total_required": len([s for s in DETAIL_SPECS if s.get("required", True)]),
            "missing": miss_details,
        },
        "missing_details": miss_details,
        "captcha": captcha,
        "optional_api_keys": api_keys,
        "workspace_configs": ws_configs,
        "optional_tools": optional,
        "checks": checks,
        "missing_prereqs": missing_prereqs,
        "next_steps": next_steps,
    }
    return state


def save_state(root: Path, state: dict):
    p = root / STATE_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def print_human(state: dict):
    print(f"Job-apply setup check  (workspace: {state['workspace_root']})")
    print(f"Time: {state['checked_at']}")
    rt = state.get("runtime") or {}
    if rt:
        uv = rt.get("uv") or {}
        venv = rt.get("venv") or {}
        print(f"Runtime: uv={'yes (' + str(uv.get('version')) + ')' if uv.get('installed') else 'no'}; "
              f".venv={'yes (' + str(venv.get('version')) + ', playwright ' + str(venv.get('playwright')) + ')' if venv.get('python') else 'no'}; "
              f"preferred={rt.get('preferred', {}).get('executable')} ({rt.get('preferred', {}).get('source')})")
    for c in state["checks"]:
        tag = "PASS" if c["ok"] else ("FAIL" if c["required"] else "WARN")
        print(f"[{tag}] {c['name']}: {c['detail']}")
        if not c["ok"] and c.get("fix"):
            print(f"        fix: {c['fix']}")
    print("\nOptional tools:")
    for name, info in state["optional_tools"].items():
        print(f"  - {name}: {info['version'] if info['installed'] else 'not installed'}  ({info['description']})")
    ak = state.get("optional_api_keys") or {}
    if ak.get("keys"):
        print("\nOptional search API keys (recommended, stored in .env):")
        for k in ak["keys"]:
            status = f"SET ({k['source']})" if k["configured"] else "not set"
            print(f"  - {k['label']} ({k['env']}): {status}  — {k['purpose']}")
    cap = state.get("captcha") or {}
    if cap:
        print(f"\nOptional CAPTCHA solver: {'ENABLED' if cap.get('enabled') else 'disabled'} "
              f"({'healthy' if cap.get('healthy') else 'not running'})"
              + (f" — {cap.get('model')}" if cap.get('model') else "")
              + f"  ({cap.get('message') or ''})")
    print(f"\nREADY: {state['ready']}")
    if state["missing_details"]:
        print("\nMissing personal details to ask the user for:")
        for m in state["missing_details"]:
            print(f"  - {m['path']}: {m['question']}")
    if state["next_steps"]:
        print("\nNext steps:")
        for s in state["next_steps"]:
            print(f"  - {s}")


# ---------------------------------------------------------------------------
# Interactive / merge / resume modes
# ---------------------------------------------------------------------------
def ask(prompt: str, default=None):
    suffix = ""
    if default is not None and str(default) != "":
        suffix = f" [{default}]"
    try:
        raw = input(f"{prompt}{suffix}: ")
    except EOFError:
        return default
    raw = raw.strip()
    if raw == "":
        return default
    return raw


def run_interactive(root: Path, cdp_url: str):
    print("Interactive job-apply setup. Press Enter to keep the current/default value.")
    rt = runtime_info(root)
    if not rt["uv"]["installed"]:
        print("uv is NOT installed. uv is recommended to create an isolated repo .venv.")
        ans = ask("Do you want to install uv now? (y/N)", "n")
        if str(ans).strip().lower() in ("y", "yes", "true", "1"):
            if install_uv():
                print("uv installed:", find_uv().get("version"))
            else:
                print("uv install failed; continuing with system Python.")
    rt = runtime_info(root)
    need_env = (not rt["venv"].get("python")) or (not rt["venv"].get("has_playwright"))
    if need_env:
        if rt["uv"]["installed"]:
            q = "Create/repair the repo .venv with uv and install playwright now?"
        else:
            q = "Create/repair the repo .venv (python -m venv) and install playwright now?"
        ans = ask(q, "y")
        if str(ans).strip().lower() in ("y", "yes", "true", "1"):
            if setup_env(root):
                print("Environment ready.")
            else:
                print("Environment setup failed; check the messages above.")
    ab_path = root / ANSWER_BANK_REL
    ab = load_answer_bank(ab_path)
    specs_by_path = {s["path"]: s for s in DETAIL_SPECS}
    total_sections = len(DETAIL_GROUPS) + 2
    for idx, (group_name, paths) in enumerate(DETAIL_GROUPS, 1):
        print(f"\n[{idx}/{total_sections}] {group_name}")
        for p in paths:
            spec = specs_by_path.get(p)
            if not spec:
                continue
            current = effective_value(ab, spec)
            default = current if not is_empty(current) else spec.get("default")
            if spec["type"] == "bool" and default is not None:
                default = "true" if default else "false"
            label = spec["label"] + ("" if spec.get("required", True) else " (optional)")
            ans = ask(f"  {label} — {spec['question']}", default)
            if is_empty(ans):
                continue
            try:
                val = parse_value(ans, spec["type"])
            except Exception as e:
                print(f"    ! invalid value for {spec['path']}: {e} (skipped)")
                continue
            set_path(ab, spec["path"], val)
            if spec["path"] in ("personal.first_name", "personal.last_name"):
                fn = get_path(ab, "personal.first_name") or ""
                ln = get_path(ab, "personal.last_name") or ""
                if fn and ln and is_empty(get_path(ab, "personal.full_name")):
                    set_path(ab, "personal.full_name", f"{fn} {ln}")
    # full_name derived if still empty
    if is_empty(get_path(ab, "personal.full_name")):
        fn = get_path(ab, "personal.first_name") or ""
        ln = get_path(ab, "personal.last_name") or ""
        if fn and ln:
            set_path(ab, "personal.full_name", f"{fn} {ln}")
    save_answer_bank(ab_path, ab)
    print(f"\nSaved personal details to {ab_path}")

    # create tracker if missing
    tracker = root / "jobs/applications.jsonl"
    if not tracker.exists():
        tracker.parent.mkdir(parents=True, exist_ok=True)
        tracker.touch()
        print(f"Created empty tracker {tracker}")

    # scaffold optional starter configs if missing
    missing_cfgs = [c["path"] for c in check_workspace_configs(root) if not c["exists"]]
    if missing_cfgs:
        ans = ask(f"Create starter config files ({', '.join(missing_cfgs)})? (Y/n)", "y")
        if str(ans).strip().lower() in ("y", "yes", "true", "1"):
            created = init_configs(root)
            if created:
                print("Created starter config(s): " + ", ".join(created))

    # optional-but-recommended search API keys (stored in .env)
    prompt_optional_api_keys(root, header=f"[{total_sections - 1}/{total_sections}] Optional search API keys (recommended)")

    # optional self-hosted CAPTCHA solver (off by default; asks first)
    prompt_captcha_setup(root, header=f"[{total_sections}/{total_sections}] Optional: self-hosted CAPTCHA solving (off by default)")

    # resume copy if expected file is missing
    resume = find_resume(root, ab)
    if not resume["exists"]:
        ans = ask("Path to your resume PDF (leave blank to skip; you can also run bash scripts/build_resume.sh)", "")
        if ans and Path(str(ans)).exists():
            expected = resume["expected_path"] or str(root / "build" / "resume.pdf")
            Path(expected).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(ans), expected)
            print(f"Copied resume to {expected}")

    state = build_state(root, cdp_url)
    save_state(root, state)
    print()
    print_human(state)
    return 0 if state["ready"] else 1


def run_from_json(root: Path, json_arg: str, overwrite_existing: bool, cdp_url: str):
    if json_arg == "-":
        raw = sys.stdin.read()
    else:
        raw = Path(json_arg).read_text(encoding="utf-8")
    incoming = json.loads(raw)
    if not isinstance(incoming, dict):
        raise SystemExit("--from-json requires a JSON object")
    ab_path = root / ANSWER_BANK_REL
    ab = load_answer_bank(ab_path)
    deep_merge(ab, incoming, overwrite_existing)
    # derive full_name if still missing
    if is_empty(get_path(ab, "personal.full_name")):
        fn = get_path(ab, "personal.first_name") or ""
        ln = get_path(ab, "personal.last_name") or ""
        if fn and ln:
            set_path(ab, "personal.full_name", f"{fn} {ln}")
    save_answer_bank(ab_path, ab)
    tracker = root / "jobs/applications.jsonl"
    if not tracker.exists():
        tracker.parent.mkdir(parents=True, exist_ok=True)
        tracker.touch()
    state = build_state(root, cdp_url)
    save_state(root, state)
    return state


def run_resume_copy(root: Path, src: str):
    srcp = Path(src)
    if not srcp.exists():
        raise SystemExit(f"Resume file not found: {src}")
    ab_path = root / ANSWER_BANK_REL
    ab = load_answer_bank(ab_path) if ab_path.exists() else {}
    expected, _ = resume_candidates(root, ab)
    if not expected:
        raise SystemExit("Full name is not set in profile/answer-bank.json yet; run --interactive or --from-json first (or pass a details JSON with personal.full_name).")
    expected.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(str(srcp), str(expected))
    print(f"Copied resume: {src} -> {expected} ({expected.stat().st_size} bytes)")
    return str(expected)


def main():
    ap = argparse.ArgumentParser(description="Check/set up job-apply prerequisites on a new PC.")
    ap.add_argument("--root", default=os.environ.get("JOB_AUTOMATION_ROOT") or str(Path.cwd()),
                    help="Workspace root for user files (default: current working directory; env JOB_AUTOMATION_ROOT)")
    ap.add_argument("--check", action="store_true", help="Check prerequisites only (default)")
    ap.add_argument("--interactive", action="store_true", help="Ask for missing personal details and store them in profile/answer-bank.json")
    ap.add_argument("--set-keys", action="store_true", help="Prompt interactively for optional TinyFish/Exa/Brave API keys and store them in .env")
    ap.add_argument("--setup-captcha", action="store_true", help="Optional: interactively enable self-hosted CAPTCHA solving (detects GPU, picks model, installs)")
    ap.add_argument("--captcha-model", default="auto", choices=["auto", "midnight-4b-q4", "twilight-2b-q4"], help="With --setup-captcha: model choice (default auto)")
    ap.add_argument("--captcha-startup", choices=["on-demand", "login"], default=None, help="With --setup-captcha: when to start the local solver")
    ap.add_argument("--captcha-status", action="store_true", help="Print the optional CAPTCHA solver status and exit")
    ap.add_argument("--init-configs", action="store_true", help="Copy starter profile/job-preferences.json and profile/discovery-config.json if missing")
    ap.add_argument("--install-uv", action="store_true", help="Install uv with the official installer (only do this after the user agrees)")
    ap.add_argument("--setup-env", action="store_true", help="Create/repair the repo .venv (prefers uv) and install playwright into it")
    ap.add_argument("--from-json", metavar="PATH", help="Merge details from a JSON file (or '-' for stdin) into profile/answer-bank.json")
    ap.add_argument("--overwrite-existing", action="store_true", help="With --from-json: overwrite existing non-empty values")
    ap.add_argument("--questions-json", action="store_true", help="Print missing personal detail questions as JSON")
    ap.add_argument("--resume", metavar="PATH", help="Copy this resume PDF to build/<Full_Name>_Resume.pdf")
    ap.add_argument("--cdp-url", default=CDP_DEFAULT, help="CDP endpoint (default http://127.0.0.1:9222)")
    ap.add_argument("--json", action="store_true", help="Print machine-readable JSON instead of text")
    ap.add_argument("--yes", action="store_true", help="With --setup-captcha: accept defaults without asking")
    ap.add_argument("--no-save-state", action="store_true", help="Do not write profile/setup-state.json")
    args = ap.parse_args()

    root = Path(args.root).resolve()

    if args.install_uv:
        if not install_uv():
            print("ERROR: uv installation failed", file=sys.stderr)
            return 1
    if args.setup_env:
        if not setup_env(root):
            return 1

    if args.questions_json:
        ab_path = root / ANSWER_BANK_REL
        ab = load_answer_bank(ab_path) if ab_path.exists() else {}
        try:
            print(json.dumps(missing_details(ab), indent=2, ensure_ascii=False))
        except Exception as e:
            print(json.dumps({"error": f"{type(e).__name__}: {e}"}))
            return 1
        return 0

    if args.init_configs:
        created = init_configs(root)
        if created:
            print("Created starter config(s): " + ", ".join(created))
        else:
            print("All starter config files already exist (nothing overwritten).")
        if not (args.set_keys or args.interactive or args.from_json or args.resume or args.json):
            return 0
    if args.set_keys:
        prompt_optional_api_keys(root)
        if not (args.interactive or args.from_json or args.resume or args.json):
            return 0
    if args.captcha_status:
        st = check_captcha_status(root)
        print(json.dumps(st, indent=2, ensure_ascii=False))
        return 0
    if args.setup_captcha:
        try:
            from captcha_setup import run_interactive as run_captcha_interactive
            rc = run_captcha_interactive(root, model_arg=args.captcha_model,
                                          startup_arg=args.captcha_startup, yes=args.yes)
        except Exception as e:
            print(f"ERROR: CAPTCHA solver setup failed: {type(e).__name__}: {e}", file=sys.stderr)
            rc = 1
        if not (args.interactive or args.from_json or args.resume or args.json):
            return rc
    if args.resume:
        run_resume_copy(root, args.resume)
        # fall through to check
    if args.interactive:
        return run_interactive(root, args.cdp_url)
    if args.from_json:
        state = run_from_json(root, args.from_json, args.overwrite_existing, args.cdp_url)
        if args.json:
            print(json.dumps(state, indent=2, ensure_ascii=False))
        else:
            print_human(state)
        return 0 if state["ready"] else 1

    state = build_state(root, args.cdp_url)
    if not args.no_save_state:
        save_state(root, state)
    if args.json:
        print(json.dumps(state, indent=2, ensure_ascii=False))
    else:
        print_human(state)
    return 0 if state["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
