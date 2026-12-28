#!/usr/bin/env python3
"""Start/stop/status for a local self-hosted CaptchaKraken pointer server.

This is the small cross-platform launcher the optional CAPTCHA solver uses. It reads the
standard CaptchaKraken self-host config at ``~/.captchakraken/selfhost.json`` (override the
state directory with ``CAPTCHA_KRAKEN_STATE_DIR``) and runs the pointer HTTP server from the
Python environment executing this script.

Usage:
    python captchakraken_server.py start   [--wait SECONDS]
    python captchakraken_server.py stop
    python captchakraken_server.py status [--json]
    python captchakraken_server.py restart

Environment:
    CAPTCHA_KRAKEN_STATE_DIR   Directory holding selfhost.json and the server logs/pid file.
    CAPTCHA_KRAKEN_PYTHON      Optional Python interpreter to run the server with
                                 (default: the interpreter running this script).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

STATE_DIR = Path(os.environ.get("CAPTCHA_KRAKEN_STATE_DIR") or (Path.home() / ".captchakraken"))
SELFHOST_PATH = STATE_DIR / "selfhost.json"
PID_PATH = STATE_DIR / "server.pid"
STOPPED_PATH = STATE_DIR / "server.stopped"
OUT_LOG = STATE_DIR / "server.out.log"
ERR_LOG = STATE_DIR / "server.err.log"


def load_config() -> dict:
    if not SELFHOST_PATH.is_file():
        raise SystemExit(
            f"CaptchaKraken self-host config not found: {SELFHOST_PATH}\n"
            "Run the skill's captcha setup first: python scripts/captcha_setup.py --interactive"
        )
    return json.loads(SELFHOST_PATH.read_text(encoding="utf-8"))


def health_url(cfg: dict) -> str:
    return f"http://127.0.0.1:{int(cfg.get('port') or 8000)}/health"


def is_healthy(cfg: dict, timeout: float = 2.0) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(health_url(cfg), timeout=timeout) as r:
            return 200 <= getattr(r, "status", r.getcode()) < 300
    except Exception:
        return False


def read_pid():
    try:
        return int(PID_PATH.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def pid_alive(pid: int) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
        return str(pid) in (r.stdout or "")
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def server_python() -> str:
    override = (os.environ.get("CAPTCHA_KRAKEN_PYTHON") or "").strip()
    if override and Path(override).exists():
        return override
    return sys.executable


def server_command(cfg: dict) -> list[str]:
    engine = str(cfg.get("engine") or "llamacpp").lower()
    port = str(int(cfg.get("port") or 8000))
    cmd = [
        server_python(), "-m", "captchakraken.pointer.server",
        "--engine", engine,
        "--host", "127.0.0.1",
        "--port", port,
        "--model", str(cfg.get("model_path") or ""),
    ]
    if engine == "llamacpp":
        if cfg.get("processor_path"):
            cmd += ["--processor", str(cfg["processor_path"])]
        if cfg.get("pointer_states"):
            cmd += ["--pointer-states", str(cfg["pointer_states"])]
        if cfg.get("quant"):
            cmd += ["--quant", str(cfg["quant"])]
        if cfg.get("gpu_pci"):
            cmd += ["--device", str(cfg["gpu_pci"])]
    return cmd


def start(cfg: dict, wait_s: int = 180) -> int:
    if is_healthy(cfg):
        print(f"CaptchaKraken server already running: {health_url(cfg)}", flush=True)
        return 0
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STOPPED_PATH.unlink(missing_ok=True)
    cmd = server_command(cfg)
    env = os.environ.copy()
    if cfg.get("key"):
        env["VLLM_API_KEY"] = str(cfg["key"])
    env.setdefault("PYTHONUNBUFFERED", "1")
    out = open(OUT_LOG, "ab")
    err = open(ERR_LOG, "ab")
    kwargs = {"cwd": str(STATE_DIR), "env": env, "stdin": subprocess.DEVNULL, "stdout": out, "stderr": err}
    if os.name == "nt":
        flags = 0
        for name in ("CREATE_NEW_PROCESS_GROUP", "DETACHED_PROCESS", "CREATE_NO_WINDOW"):
            flags |= getattr(subprocess, name, 0)
        kwargs["creationflags"] = flags
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kwargs)
    out.close()
    err.close()
    PID_PATH.write_text(str(proc.pid), encoding="utf-8")
    print(f"Starting CaptchaKraken server on port {int(cfg.get('port') or 8000)} (pid {proc.pid})...", flush=True)
    deadline = time.time() + max(5, wait_s)
    last_note = time.time()
    while time.time() < deadline:
        if is_healthy(cfg):
            print(f"CaptchaKraken server is healthy: {health_url(cfg)}", flush=True)
            return 0
        if proc.poll() is not None:
            print(f"CaptchaKraken server exited with code {proc.returncode}", file=sys.stderr)
            _tail_log()
            return 1
        if time.time() - last_note >= 15:
            print(f"  ... still loading ({int(time.time() - (deadline - wait_s))}s)", flush=True)
            last_note = time.time()
        time.sleep(1.0)
    print(f"CaptchaKraken server did not become healthy within {wait_s}s", file=sys.stderr)
    _tail_log()
    return 1


def _tail_log(lines: int = 30) -> None:
    if ERR_LOG.is_file():
        try:
            tail = ERR_LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
            if tail:
                print("--- server.err.log (tail) ---", file=sys.stderr)
                print("\n".join(tail), file=sys.stderr)
        except OSError:
            pass


def stop(cfg: dict | None = None) -> int:
    pid = read_pid()
    killed = 0
    if pid and pid_alive(pid):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            import signal
            try:
                os.killpg(os.getpgid(pid), signal.SIGTERM)
            except OSError:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
        killed += 1
    if pid and os.name == "nt":
        # The venv launcher can have a child interpreter; /T above kills the tree.
        time.sleep(0.5)
    PID_PATH.unlink(missing_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STOPPED_PATH.write_text("", encoding="utf-8")
    print(f"Stopped {killed} CaptchaKraken server process(es)." if killed else "CaptchaKraken server was not running.")
    return 0


def status(cfg: dict | None, as_json: bool = False) -> int:
    cfg = cfg or {}
    pid = read_pid()
    data = {
        "healthy": is_healthy(cfg) if cfg else False,
        "health_url": health_url(cfg) if cfg else None,
        "running": bool(is_healthy(cfg)) if cfg else False,
        "pid": pid if (pid and pid_alive(pid)) else None,
        "stopped_marker": STOPPED_PATH.exists(),
        "engine": cfg.get("engine"),
        "model": cfg.get("title") or cfg.get("model"),
        "port": cfg.get("port"),
        "config": str(SELFHOST_PATH),
        "log_error": str(ERR_LOG),
    }
    if as_json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print(f"CaptchaKraken local server: {'running (healthy)' if data['healthy'] else 'stopped / not responding'}")
        if cfg:
            print(f"  health: {data['health_url']}")
            print(f"  model:  {data['model']}")
            print(f"  pid:    {data['pid']}")
            print(f"  config: {data['config']}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Manage the local CaptchaKraken pointer server.")
    ap.add_argument("action", nargs="?", default="status", choices=["start", "stop", "restart", "status"])
    ap.add_argument("--wait", type=int, default=int(os.environ.get("CAPTCHA_KRAKEN_STARTUP_TIMEOUT", "180")))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        cfg = load_config()
    except SystemExit as e:
        if args.action == "status":
            print(json.dumps({"healthy": False, "configured": False, "error": str(e)}, indent=2) if args.json else str(e))
            return 1
        raise
    if args.action == "start":
        return start(cfg, wait_s=args.wait)
    if args.action == "stop":
        return stop(cfg)
    if args.action == "restart":
        stop(cfg)
        time.sleep(1.0)
        return start(cfg, wait_s=args.wait)
    return status(cfg, as_json=args.json)


if __name__ == "__main__":
    sys.exit(main())
