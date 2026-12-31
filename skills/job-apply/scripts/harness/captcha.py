"""Optional CAPTCHA detection + solving for the job-apply harness.

The solver is OFF unless the user opted in during setup (profile/captcha-config.json
`"enabled": true`, created by scripts/captcha_setup.py). When enabled, the harness asks the
local self-hosted CaptchaKraken pointer server to solve the CAPTCHA in the current tab via
`scripts/solve_captcha.py`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

HARNESS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = HARNESS_DIR.parent
SKILL_DIR = SCRIPTS_DIR.parent
ROOT = Path(os.environ.get("JOB_AUTOMATION_ROOT") or str(Path.cwd())).resolve()
CDP_URL = os.environ.get("CDP_URL", "http://127.0.0.1:9222")
SOLVE_SCRIPT = SCRIPTS_DIR / "solve_captcha.py"
CONFIG_PATH = ROOT / "profile" / "captcha-config.json"

_EVENTS = []


def reset_events() -> None:
    _EVENTS.clear()


def events() -> list[dict]:
    return list(_EVENTS)


def config() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def is_enabled() -> bool:
    return bool(config().get("enabled"))


DETECT_JS = r"""() => {
  const sels = [
    'iframe[src*="recaptcha"]', 'iframe[src*="hcaptcha"]', 'iframe[src*="challenges.cloudflare.com"]',
    'iframe[title*="recaptcha" i]', 'iframe[title*="hcaptcha" i]', 'iframe[title*="challenge" i]',
    '#cf-turnstile', '.cf-turnstile', '.h-captcha', '.g-recaptcha', '[data-sitekey]',
    'iframe[src*="geetest"]', 'iframe[src*="yidun"]', 'iframe[src*="captcha"]',
    '#imgCaptcha', 'img#imgCaptcha'
  ];
  const hits = [];
  for (const sel of sels) {
    try {
      for (const el of document.querySelectorAll(sel)) {
        const r = el.getBoundingClientRect();
        if (r.width > 0 && r.height > 0) hits.push(sel);
      }
    } catch (e) {}
  }
  const text = ((document.body && document.body.innerText) || '').toLowerCase();
  const strongText = [
    'verify you are human', "i'm not a robot", 'i am not a robot', 'invalid captcha',
    'please complete the captcha', 'complete the security check', 'are you a robot',
    "let us know you're human", 'recaptcha required'
  ].filter(t => text.includes(t));
  return {
    present: hits.length > 0 || strongText.length > 0,
    selectors: Array.from(new Set(hits)),
    text: strongText,
  };
}"""


def detect(page) -> dict:
    try:
        res = page.evaluate(DETECT_JS)
        return res if isinstance(res, dict) else {"present": False, "selectors": [], "text": []}
    except Exception as e:
        return {"present": False, "selectors": [], "text": [], "error": f"{type(e).__name__}: {e}"}


def tab_hint(page) -> str | None:
    try:
        parts = urlsplit(page.url or "")
        if not parts.scheme or not parts.netloc:
            return None
        full = urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
        if len(full) <= 220:
            return full
        return parts.path or parts.netloc
    except Exception:
        return None


def solve(page, *, job_dir: str | Path | None = None, stage: str = "captcha",
          timeout: int = 300, force: bool = False) -> dict:
    """Detect and (if enabled + present) solve the CAPTCHA in `page`.

    Returns a dict; `attempted` is False when the solver is disabled or no CAPTCHA was found.
    """
    t0 = time.time()
    if not is_enabled() and not force:
        return {"attempted": False, "enabled": False, "solved": False,
                "reason": "CAPTCHA solver disabled (optional; enable with scripts/captcha_setup.py --interactive)"}
    evidence = detect(page)
    if not evidence.get("present") and not force:
        return {"attempted": False, "enabled": True, "present": False, "solved": False,
                "detected": evidence}

    hint = tab_hint(page)
    cmd = [sys.executable, str(SOLVE_SCRIPT), "--root", str(ROOT), "--cdp", CDP_URL,
           "--timeout", str(timeout), "--json"]
    if hint:
        cmd += ["--url-contains", hint]
    print(f"[captcha] solving ({stage}) on {hint or CDP_URL} ...", flush=True)
    out, err, code = "", "", None
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 30,
                            encoding="utf-8", errors="replace")
        out, err, code = r.stdout or "", r.stderr or "", r.returncode
    except subprocess.TimeoutExpired:
        err = f"solve_captcha.py timed out after {timeout + 30}s"
    data = None
    for line in reversed([ln for ln in out.splitlines() if ln.strip()]):
        try:
            data = json.loads(line)
            break
        except ValueError:
            continue
    if data is None:
        data = {"solved": False, "error": (err or out or f"solve_captcha.py exited {code}")[-1500:]}
    data.update({
        "attempted": True,
        "enabled": True,
        "present": bool(evidence.get("present")),
        "stage": stage,
        "hint": hint,
        "detected": evidence,
        "exit_code": code,
        "elapsed_s": data.get("elapsed_s") or round(time.time() - t0, 2),
    })
    _EVENTS.append(data)
    if job_dir:
        try:
            p = Path(job_dir) / f"captcha-{stage}.json"
            p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    print(f"[captcha] {'SOLVED' if data.get('solved') else 'NOT solved'}"
          + (f" ({data.get('error')})" if data.get("error") else ""), flush=True)
    return data


def solve_if_present(page, *, job_dir: str | Path | None = None, stage: str = "captcha",
                      timeout: int = 300) -> dict:
    return solve(page, job_dir=job_dir, stage=stage, timeout=timeout, force=False)


def summary() -> dict:
    evs = _EVENTS
    return {
        "enabled": is_enabled(),
        "configured": CONFIG_PATH.is_file(),
        "config_path": str(CONFIG_PATH),
        "attempts": len(evs),
        "solved": any(bool(e.get("solved")) for e in evs),
        "events": evs,
    }
