#!/usr/bin/env python3
"""Solve the CAPTCHA in a browser that is already running (persistent Chrome on CDP 9222).

This is the runtime entry point used by the job-apply harness and by the agent. It only acts
when the optional CAPTCHA solver was explicitly enabled in `<workspace>/profile/captchakraken-config.json`
(created by `scripts/captcha_setup.py --interactive`).

Usage:
    python scripts/solve_captcha.py --cdp http://127.0.0.1:9222 --url-contains "/apply" --json

Exit codes:
    0  CAPTCHA solved
    1  solver ran but failed (see JSON `error`)
    3  CAPTCHA solver is disabled for this workspace (opt-in required)
    4  local solver server is not reachable / could not be started

Output is one JSON object (with --json) or a short human summary.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SCRIPTS_DIR = Path(__file__).resolve().parent
STATE_DIR = Path(os.environ.get("CAPTCHA_KRAKEN_STATE_DIR") or (Path.home() / ".captchakraken"))
NATIVE_DIR = STATE_DIR / "native"
SELFHOST_PATH = STATE_DIR / "selfhost.json"
WORKSPACE_CONFIG_REL = Path("profile") / "captcha-config.json"
CLIENT_VERSION = "5.4.0"
PLAYWRIGHT_CORE_VERSION = "1.66.0"


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def workspace_root(explicit: str | None = None) -> Path:
    return Path(explicit or os.environ.get("JOB_AUTOMATION_ROOT") or str(Path.cwd())).resolve()


def workspace_config(root: Path) -> dict:
    data = read_json(root / WORKSPACE_CONFIG_REL)
    return data if isinstance(data, dict) else {}


def health_url_for(server_url: str) -> str:
    base = (server_url or "http://127.0.0.1:8000/v1").rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    return base + "/health"


def is_healthy(server_url: str, timeout: float = 2.0) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(health_url_for(server_url), timeout=timeout) as r:
            return 200 <= getattr(r, "status", r.getcode()) < 300
    except Exception:
        return False


def _candidate_client_pythons(cfg: dict) -> list[str]:
    out = []
    if cfg.get("client_python"):
        out.append(str(cfg["client_python"]))
    out.append(os.environ.get("CAPTCHA_KRAKEN_PYTHON") or "")
    if os.name == "nt":
        out += [
            str(NATIVE_DIR / ".venv" / "Scripts" / "python.exe"),
            str(STATE_DIR / "runtime" / "bin" / "python.exe"),
        ]
    else:
        out += [
            str(NATIVE_DIR / ".venv" / "bin" / "python"),
            str(STATE_DIR / "runtime" / "bin" / "python"),
        ]
    out.append(sys.executable)
    seen = []
    for p in out:
        if p and p not in seen:
            seen.append(p)
    return seen


def find_client_python(cfg: dict) -> str | None:
    for py in _candidate_client_pythons(cfg):
        if not Path(py).exists():
            continue
        try:
            r = subprocess.run([py, "-c", "import captchakraken"], capture_output=True, timeout=20)
            if r.returncode == 0:
                return py
        except Exception:
            continue
    return None


PYTHON_CLIENT_CODE = r"""
import json, sys
cdp = sys.argv[1]
hint = sys.argv[2] or None
try:
    from captchakraken import solve_over_cdp
    res = solve_over_cdp(cdp, hint)
    verdicts = []
    for v in getattr(res.result, "verdicts", []) or []:
        verdicts.append({
            "vendor": str(getattr(v, "vendor", "")),
            "verdict": str(getattr(v, "verdict", "")),
        })
    out = {"solved": bool(res.result.is_solved), "url": res.url, "verdicts": verdicts}
except Exception as e:
    out = {"solved": False, "error": f"{type(e).__name__}: {e}"}
print(json.dumps(out))
"""


def ensure_server(cfg: dict, *, auto_start: bool, timeout: int) -> tuple[bool, str]:
    server_url = cfg.get("server_url") or "http://127.0.0.1:8000/v1"
    if is_healthy(server_url):
        return True, ""
    if not auto_start:
        return False, f"local CaptchaKraken server is not healthy at {health_url_for(server_url)} (auto-start disabled)"
    launcher = Path(cfg.get("launcher") or (NATIVE_DIR / "captchakraken_server.py"))
    client_py = find_client_python(cfg)
    if not launcher.is_file():
        return False, (f"local CaptchaKraken server is not running and no launcher was found at {launcher}. "
                       "Run: python scripts/captcha_setup.py --interactive")
    if not client_py:
        return False, ("local CaptchaKraken server is not running and no Python environment with "
                       "captchakraken was found to start it.")
    print(f"[solve_captcha] starting local server via {launcher} ...", file=sys.stderr, flush=True)
    try:
        r = subprocess.run([client_py, str(launcher), "start", "--wait", str(timeout)],
                            capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=timeout + 30)
    except subprocess.TimeoutExpired:
        return False, f"starting the local server timed out after {timeout}s"
    if r.returncode != 0 or not is_healthy(server_url):
        tail = ((r.stderr or "") + "\n" + (r.stdout or "")).strip()[-1200:]
        return False, f"could not start the local CaptchaKraken server: {tail}"
    return True, ""


def solve(cdp: str, url_contains: str | None, *, root: Path, timeout: int = 300,
          auto_start: bool = True, force: bool = False, client_python: str | None = None) -> tuple[int, dict]:
    t0 = time.time()
    cfg = workspace_config(root)
    enabled = bool(cfg.get("enabled"))
    if not enabled and not force:
        return 3, {
            "solved": False,
            "disabled": True,
            "error": ("CAPTCHA solver is disabled for this workspace. Enable it with: "
                      "python scripts/captcha_setup.py --interactive"),
            "elapsed_s": round(time.time() - t0, 2),
        }

    server_url = cfg.get("server_url") or "http://127.0.0.1:8000/v1"
    selfhost = read_json(SELFHOST_PATH)
    if not cfg.get("server_url") and selfhost.get("port"):
        server_url = f"http://127.0.0.1:{int(selfhost['port'])}/v1"

    ok, err = ensure_server(cfg, auto_start=auto_start, timeout=min(timeout, 180))
    if not ok:
        return 4, {"solved": False, "error": err, "server_url": server_url,
                   "elapsed_s": round(time.time() - t0, 2)}

    env = os.environ.copy()
    env["VLLM_BASE_URL"] = server_url
    env["CAPTCHA_KRAKEN_AUTOSTART"] = "0"
    if cfg.get("server_python"):
        env.setdefault("CAPTCHA_KRAKEN_PYTHON", str(cfg["server_python"]))
    if selfhost.get("key"):
        env["CAPTCHA_KRAKEN_API_KEY"] = str(selfhost["key"])
    elif cfg.get("api_key"):
        env["CAPTCHA_KRAKEN_API_KEY"] = str(cfg["api_key"])

    py = client_python if client_python and Path(client_python).exists() else find_client_python(cfg)
    try:
        if py:
            cmd = [py, "-c", PYTHON_CLIENT_CODE, cdp, url_contains or ""]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env,
                                encoding="utf-8", errors="replace")
            lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
            data = None
            for ln in reversed(lines):
                try:
                    data = json.loads(ln)
                    break
                except ValueError:
                    continue
            if data is None:
                data = {"solved": False, "error": (r.stderr or r.stdout or f"client exited {r.returncode}")[-1500:]}
            data["client"] = "python"
            data["elapsed_s"] = round(time.time() - t0, 2)
            return (0 if data.get("solved") else 1), data

        # Fallback: npm CLI (bundles its own Python client environment).
        npx = shutil.which("npx")
        if not npx:
            return 1, {"solved": False, "error": "no captchakraken Python client and no npx found",
                       "elapsed_s": round(time.time() - t0, 2)}
        cmd = [npx, "-y", "-p", f"captchakraken@{CLIENT_VERSION}",
               "-p", f"playwright-core@{PLAYWRIGHT_CORE_VERSION}",
               "captchakraken", "attach", "--cdp", cdp]
        if url_contains:
            cmd += ["--url-contains", url_contains]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env,
                            encoding="utf-8", errors="replace")
        lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
        data = None
        for ln in reversed(lines):
            try:
                data = json.loads(ln)
                break
            except ValueError:
                continue
        if data is None:
            data = {"solved": False, "error": ((r.stderr or "") + "\n" + (r.stdout or ""))[-1500:]}
        data["client"] = "npx"
        data["elapsed_s"] = round(time.time() - t0, 2)
        return (0 if data.get("solved") else 1), data
    except subprocess.TimeoutExpired:
        return 1, {"solved": False, "error": f"solve timed out after {timeout}s",
                   "elapsed_s": round(time.time() - t0, 2)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Solve the CAPTCHA in the running CDP browser.")
    ap.add_argument("--root", default=None, help="Workspace root (default: cwd or JOB_AUTOMATION_ROOT)")
    ap.add_argument("--cdp", default=os.environ.get("CDP_URL", "http://127.0.0.1:9222"),
                     help="Chrome DevTools endpoint (default http://127.0.0.1:9222)")
    ap.add_argument("--url-contains", default=None,
                     help="Part of the URL of the tab with the CAPTCHA (needed when several tabs are open)")
    ap.add_argument("--timeout", type=int, default=300, help="Seconds before giving up (default 300)")
    ap.add_argument("--no-start", action="store_true", help="Do not auto-start the local server")
    ap.add_argument("--force", action="store_true", help="Run even if the workspace config is disabled")
    ap.add_argument("--client-python", default=None, help="Python interpreter with captchakraken installed")
    ap.add_argument("--json", action="store_true", help="Print one JSON object")
    args = ap.parse_args(argv)

    root = workspace_root(args.root)
    code, data = solve(
        args.cdp, args.url_contains, root=root, timeout=args.timeout,
        auto_start=not args.no_start, force=args.force, client_python=args.client_python,
    )
    if args.json:
        print(json.dumps(data, ensure_ascii=False))
    else:
        if data.get("solved"):
            v = ", ".join(f"{x.get('vendor')}: {x.get('verdict')}" for x in (data.get("verdicts") or []))
            print(f"CAPTCHA solved in {data.get('elapsed_s')}s"
                  + (f" ({v})" if v else "") + f" — {data.get('url', '')}")
        else:
            print(f"CAPTCHA NOT solved: {data.get('error')}")
    return code


if __name__ == "__main__":
    sys.exit(main())
