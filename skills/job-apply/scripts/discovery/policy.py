#!/usr/bin/env python3
"""Configuration + hard 0-credit policy for local job discovery.

This guard fails closed if a future config or environment variable tries to enable a
paid source while the hard budget is still zero.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parents[1]
TEMPLATE_CONFIG_PATH = SKILL_DIR / "templates" / "discovery-config.example.json"
HARD_FIRECRAWL_CREDIT_BUDGET = 0


class PaidDiscoveryBlocked(RuntimeError):
    """Raised when a run would violate the hard 0-credit rule."""


def workspace_root() -> Path:
    env = os.environ.get("JOB_AUTOMATION_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    return Path.cwd().resolve()


def default_config_path(root: str | Path | None = None) -> Path:
    base = Path(root).expanduser().resolve() if root else workspace_root()
    for cand in (
        base / "scripts" / "discovery" / "config.json",
        base / "profile" / "discovery-config.json",
        TEMPLATE_CONFIG_PATH,
    ):
        if cand.exists():
            return cand
    return TEMPLATE_CONFIG_PATH


def parse_env_file(path: Path) -> dict[str, str]:
    """Read a small KEY=VALUE .env file without logging any values."""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    with path.open(encoding="utf-8-sig") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            if key:
                out[key] = value
    return out


def load_local_env(root: str | Path | None = None, *, override: bool = False) -> list[str]:
    """Load workspace .env into os.environ (existing env wins unless override=True).

    Looks for <workspace>/.env first, then <workspace>/scripts/.env. Returns only
    the key names loaded, never values.
    """
    base = Path(root).expanduser().resolve() if root else workspace_root()
    loaded: list[str] = []
    for candidate in (base / ".env", base / "scripts" / ".env"):
        for key, value in parse_env_file(candidate).items():
            if override or not os.environ.get(key):
                os.environ[key] = value
            loaded.append(key)
    return loaded


def load_config(path: str | Path | None = None) -> dict:
    p = Path(path).expanduser() if path else default_config_path()
    with p.open(encoding="utf-8") as fh:
        return json.load(fh)


def enforce_zero_credit_policy(config: dict | None = None) -> dict:
    """Fail closed unless Firecrawl/Alexandria are explicitly still at zero."""
    cfg = config if config is not None else load_config()
    policy = cfg.get("policy") or {}
    budget = policy.get("firecrawl_credits_budget", 0)
    allow_fc = bool(policy.get("allow_firecrawl", False))
    allow_alex = bool(policy.get("allow_alexandria", False))
    env_allow = (os.environ.get("FIRECRAWL_CREDITS_ALLOWED") or "0").strip().lower()
    env_on = env_allow in {"1", "true", "yes", "on"}

    if HARD_FIRECRAWL_CREDIT_BUDGET != 0 or budget != 0 or allow_fc or allow_alex or env_on:
        raise PaidDiscoveryBlocked(
            "Discovery is locked to 0 Firecrawl/Alexandria credits. "
            "No Hirebase, Alexandria, or Firecrawl call may be made until the user "
            "explicitly changes the policy."
        )

    os.environ["FIRECRAWL_CREDITS_ALLOWED"] = "0"
    os.environ["ALEXANDRIA_DISABLED"] = "1"
    return {
        "firecrawl_credits_budget": 0,
        "allow_firecrawl": False,
        "allow_alexandria": False,
    }


try:
    ENV_KEYS_LOADED = load_local_env()
except Exception:
    ENV_KEYS_LOADED = []
