#!/usr/bin/env python3
"""Shared helpers for the zero-credit discovery providers (workspace-rooted)."""
from __future__ import annotations

import csv
import datetime as _dt
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
DISCOVERY_DIR = SCRIPTS_DIR / "discovery"
if str(DISCOVERY_DIR) not in sys.path:
    sys.path.insert(0, str(DISCOVERY_DIR))

from normalize import (  # noqa: E402
    atomic_write_json,
    clean_text,
    html_to_text,
    is_empty,
    load_json,
    load_tracked_urls,
    normalize_location_type,
    now_iso,
    parse_date,
    url_key,
)
from policy import enforce_zero_credit_policy, load_config, workspace_root  # noqa: E402

# Optional override hooks (used by tests); None resolves dynamically against workspace_root().
ATS_BOARDS_CSV: Path | None = None
USAGE_JSON: Path | None = None
DEFAULT_CACHE_DIR = "jobs/search/cache"

BOARD_COLUMNS = [
    "ats", "slug", "company_name", "open_jobs", "board_url", "api_url",
    "seed_sources", "added_at", "last_seen_at",
]

SUPPORTED_ATS = (
    "greenhouse", "lever", "ashby", "smartrecruiters", "workable",
    "recruitee", "breezy", "teamtailor", "personio", "bamboohr",
    "pinpoint", "rippling",
)
ATS_ALIASES = {"breezyhr": "breezy", "breezy": "breezy"}


def default_ats_boards_csv(root: Path | None = None) -> Path:
    return (root or workspace_root()) / "scripts" / "ats_boards.csv"


def default_usage_json(root: Path | None = None) -> Path:
    return (root or workspace_root()) / "scripts" / "discovery_usage.json"


def load_dotenv_if_present(root: Path | None = None, *, override: bool = False) -> list[str]:
    """Load simple KEY=VALUE entries from <workspace_root>/.env into os.environ.

    Does not override existing environment variables unless override=True.
    Returns the list of variable names loaded from the file.
    """
    env_path = (root or workspace_root()) / ".env"
    if not env_path.is_file():
        return []
    loaded: list[str] = []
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
            if not name or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
                continue
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if override or not os.environ.get(name):
                os.environ[name] = val
                loaded.append(name)
    except OSError:
        return []
    return loaded


def reconfigure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def load_pipeline_config(config_path: str | None = None) -> dict:
    cfg = load_config(config_path) if config_path else load_config()
    enforce_zero_credit_policy(cfg)
    return cfg


def ensure_zero_credit_policy(config: dict | None = None) -> dict:
    cfg = config if config is not None else load_config()
    enforce_zero_credit_policy(cfg)
    return cfg


def make_pool_record(
    *,
    url: str,
    company: str,
    role: str,
    source: str,
    board: str | None,
    location: Any = "",
    location_type: Any = None,
    experience_level: Any = None,
    yoe_range: dict | None = None,
    salary_range: Any = None,
    date_posted: Any = None,
    description_html: Any = "",
    description_text: Any = "",
    skills: Any = None,
    sources: list[str] | None = None,
    source_url: str | None = None,
    apply_url: str | None = None,
    company_link: Any = None,
    source_query: Any = None,
    **extra: Any,
) -> dict:
    """Build one normalized record with pool-compatible keys plus aliases."""
    desc_html = clean_text(description_html)
    desc_text = clean_text(description_text) or html_to_text(desc_html)
    if isinstance(skills, str):
        skills_list = [x.strip() for x in re.split(r",", skills) if x.strip()]
    elif isinstance(skills, (list, tuple)):
        skills_list = [clean_text(x) for x in skills if clean_text(x)]
    else:
        skills_list = []
    srcs = list(sources or [source])
    if source and source not in srcs:
        srcs.insert(0, source)
    rec = {
        "url": clean_text(url),
        "company": clean_text(company),
        "role": clean_text(role),
        "location": clean_text(location),
        "location_type": normalize_location_type(location_type) or None,
        "experience_level": clean_text(experience_level) or None,
        "yoe_range": yoe_range,
        "salary_range": salary_range,
        "date_posted": parse_date(date_posted),
        "description_html": desc_html,
        "skills": skills_list,
        "board": clean_text(board) or None,
        "sources": srcs,
        "application_link": clean_text(url),
        "company_name": clean_text(company),
        "job_title": clean_text(role),
        "location_raw": clean_text(location),
        "description": desc_html,
        "description_text": desc_text,
        "job_board": clean_text(board) or None,
        "source": clean_text(source),
        "source_url": clean_text(source_url) or clean_text(url),
        "apply_url": clean_text(apply_url) or clean_text(url),
        "company_link": clean_text(company_link) or None,
        "source_query": clean_text(source_query) or None,
        "fetched_at": now_iso(),
    }
    for k, v in extra.items():
        if v is not None:
            rec[k] = v
    return rec


def parse_ats_board(url: str | None) -> tuple[str, str] | None:
    """Return (ats, slug) from a known public ATS URL, else None."""
    u = clean_text(url)
    if not u:
        return None
    try:
        p = urllib.parse.urlparse(u)
    except Exception:
        return None
    host = (p.hostname or "").lower()
    parts = [x for x in p.path.split("/") if x]

    def subdomain() -> str:
        return host.split(".")[0] if host else ""

    if host.endswith("greenhouse.io"):
        if parts and parts[0] == "embed":
            qs = urllib.parse.parse_qs(p.query)
            slug = (qs.get("for") or [""])[0]
            if slug:
                return "greenhouse", slug
        if parts:
            return "greenhouse", parts[0]
        return None
    if "lever.co" in host:
        if "api." in host and "postings" in parts:
            i = parts.index("postings")
            if i + 1 < len(parts):
                return "lever", parts[i + 1]
        if parts:
            return "lever", parts[0]
        return None
    if host.endswith("ashbyhq.com"):
        if parts:
            return "ashby", parts[0]
        return None
    if host.endswith("smartrecruiters.com"):
        if "companies" in parts and "postings" in parts:
            i = parts.index("companies")
            if i + 1 < len(parts):
                return "smartrecruiters", parts[i + 1]
        if parts and parts[0] not in {"v1", "api"}:
            return "smartrecruiters", parts[0]
        return None
    if host.endswith("workable.com"):
        if parts and parts[0] not in {"j", "view"}:
            return "workable", parts[0]
        return None
    if host.endswith("breezy.hr"):
        return "breezy", subdomain()
    if host.endswith("teamtailor.com"):
        return "teamtailor", subdomain()
    if host.endswith("recruitee.com"):
        return "recruitee", subdomain()
    if host.endswith("jobs.personio.de") or host.endswith("jobs.personio.com"):
        return "personio", subdomain()
    if host.endswith("bamboohr.com"):
        return "bamboohr", subdomain()
    if host.endswith("pinpointhq.com"):
        return "pinpoint", subdomain()
    if host == "api.rippling.com" and "board" in parts:
        i = parts.index("board")
        if i + 1 < len(parts):
            return "rippling", parts[i + 1]
    if host.endswith("rippling.com") and parts:
        return "rippling", parts[0]
    return None


def board_urls(ats: str, slug: str) -> tuple[str, str]:
    q = urllib.parse.quote(slug, safe="")
    if ats == "greenhouse":
        return f"https://boards.greenhouse.io/{q}", f"https://boards-api.greenhouse.io/v1/boards/{q}/jobs"
    if ats == "lever":
        return f"https://jobs.lever.co/{q}", f"https://api.lever.co/v0/postings/{q}?mode=json"
    if ats == "ashby":
        return f"https://jobs.ashbyhq.com/{q}", f"https://api.ashbyhq.com/posting-api/job-board/{q}"
    if ats == "smartrecruiters":
        return f"https://jobs.smartrecruiters.com/{q}", f"https://api.smartrecruiters.com/v1/companies/{q}/postings"
    if ats == "workable":
        return f"https://apply.workable.com/{q}/", f"https://apply.workable.com/api/v1/widget/accounts/{q}"
    if ats == "recruitee":
        return f"https://{q}.recruitee.com/o/", f"https://{q}.recruitee.com/api/offers/"
    if ats == "breezy":
        return f"https://{q}.breezy.hr/", f"https://{q}.breezy.hr/json"
    if ats == "teamtailor":
        return f"https://{q}.teamtailor.com/jobs", f"https://{q}.teamtailor.com/jobs.rss"
    if ats == "personio":
        return f"https://{q}.jobs.personio.de/", f"https://{q}.jobs.personio.de/xml"
    if ats == "bamboohr":
        return f"https://{q}.bamboohr.com/careers", f"https://{q}.bamboohr.com/careers/list"
    if ats == "pinpoint":
        return f"https://{q}.pinpointhq.com/", f"https://{q}.pinpointhq.com/postings.json"
    if ats == "rippling":
        return f"https://ats.rippling.com/{q}/jobs", f"https://api.rippling.com/platform/api/ats/v1/board/{q}/jobs"
    return "", ""


def load_ats_boards(path: Path | None = None) -> list[dict]:
    p = path or ATS_BOARDS_CSV or default_ats_boards_csv()
    if not p.exists():
        return []
    with p.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    out = []
    for r in rows:
        ats = clean_text(r.get("ats")).lower()
        if ats in ATS_ALIASES:
            ats = ATS_ALIASES[ats]
        slug = clean_text(r.get("slug"))
        if not ats or not slug:
            continue
        out.append({
            "ats": ats,
            "slug": slug,
            "company_name": clean_text(r.get("company_name")),
            "open_jobs": int(r.get("open_jobs") or 0) if str(r.get("open_jobs") or "").strip().isdigit() else 0,
            "board_url": clean_text(r.get("board_url")),
            "api_url": clean_text(r.get("api_url")),
            "seed_sources": clean_text(r.get("seed_sources")),
            "added_at": clean_text(r.get("added_at")),
            "last_seen_at": clean_text(r.get("last_seen_at")),
        })
    return out


def append_ats_board(
    ats: str,
    slug: str,
    company_name: str = "",
    *,
    path: Path | None = None,
    seed_source: str = "auto_discovered",
    dry_run: bool = False,
    max_rows: int | None = None,
) -> bool:
    """Append a newly discovered (ATS, slug) pair if not already in ats_boards.csv."""
    ats = ATS_ALIASES.get((ats or "").lower(), (ats or "").lower())
    slug = clean_text(slug)
    if not ats or not slug:
        return False
    p = path or ATS_BOARDS_CSV or default_ats_boards_csv()
    rows: list[dict] = []
    if p.exists():
        with p.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
    for r in rows:
        if clean_text(r.get("ats")).lower() in {ats, "breezyhr" if ats == "breezy" else ats} and clean_text(r.get("slug")).lower() == slug.lower():
            return False
    bu, au = board_urls(ats, slug)
    row = {
        "ats": ats,
        "slug": slug,
        "company_name": clean_text(company_name),
        "open_jobs": "",
        "board_url": bu,
        "api_url": au,
        "seed_sources": seed_source,
        "added_at": now_iso(),
        "last_seen_at": now_iso(),
    }
    rows.append(row)
    if max_rows is not None and max_rows >= 0:
        rows = rows[:max_rows]
    if dry_run:
        return True
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=BOARD_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in BOARD_COLUMNS})
    tmp.replace(p)
    return True


class DiskCache:
    """Small disk JSON cache with TTL, used to make repeat runs zero-request."""

    def __init__(self, root: Path, namespace: str, ttl_seconds: float = 43200):
        self.root = root
        self.dir = root / DEFAULT_CACHE_DIR / namespace
        self.ttl = float(ttl_seconds)
        self.hits = 0
        self.misses = 0

    @staticmethod
    def _key(key: Any) -> str:
        raw = json.dumps(key, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _path(self, key: Any) -> Path:
        return self.dir / f"{self._key(key)}.json"

    def get(self, key: Any) -> Any:
        p = self._path(key)
        if not p.exists():
            self.misses += 1
            return None
        try:
            with p.open(encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            self.misses += 1
            return None
        if self.ttl >= 0 and time.time() - float(d.get("cached_at", 0)) > self.ttl:
            self.misses += 1
            return None
        self.hits += 1
        return d.get("value")

    def set(self, key: Any, value: Any) -> None:
        atomic_write_json(self._path(key), {
            "cached_at": time.time(),
            "cached_at_iso": now_iso(),
            "key": key,
            "value": value,
        })

    def clear(self) -> None:
        if self.dir.exists():
            for p in self.dir.glob("*.json"):
                try:
                    p.unlink()
                except OSError:
                    pass


USAGE_PROVIDERS = ("hiringcafe", "ats", "jobspy", "tinyfish", "exa", "brave")


class UsageTracker:
    """Monthly local ledger: requests, errors, 429s and estimated spend per provider."""

    def __init__(self, path: Path | None = None, *, dry_run: bool = False):
        self.path = path or USAGE_JSON or default_usage_json()
        self.dry_run = dry_run
        self.data = self._load()

    @staticmethod
    def month_key() -> str:
        return _dt.datetime.now().strftime("%Y-%m")

    def _fresh_provider(self, name: str) -> dict:
        d = {
            "requests": 0,
            "errors": 0,
            "http_429": 0,
            "estimated_spend_usd": 0.0,
            "last_request_at": None,
        }
        if name == "exa":
            d["cap_usd"] = 9.0
        elif name == "brave":
            d["cap_requests"] = 900
            d["budget_usd"] = 5.0
        elif name == "tinyfish":
            d["cost_note"] = "Hobby free daily allowance; 429 means quota exhausted"
        return d

    def _load(self) -> dict:
        d = load_json(self.path, default=None)
        month = self.month_key()
        if not isinstance(d, dict) or d.get("schema") != "discovery-usage-v1" or d.get("month") != month:
            d = {"schema": "discovery-usage-v1", "month": month, "providers": {}, "events": []}
        d.setdefault("providers", {})
        d.setdefault("events", [])
        for name in USAGE_PROVIDERS:
            d["providers"].setdefault(name, self._fresh_provider(name))
        return d

    def provider(self, name: str) -> dict:
        return self.data["providers"].setdefault(name, self._fresh_provider(name))

    def requests_this_month(self, name: str) -> int:
        return int(self.provider(name).get("requests") or 0)

    def spend_usd(self, name: str) -> float:
        return float(self.provider(name).get("estimated_spend_usd") or 0.0)

    def record(
        self,
        provider: str,
        *,
        requests: int = 0,
        errors: int = 0,
        http_429: int = 0,
        cost_usd: float = 0.0,
        event: str | None = None,
        dry_run: bool | None = None,
    ) -> dict:
        p = self.provider(provider)
        p["requests"] = int(p.get("requests") or 0) + requests
        p["errors"] = int(p.get("errors") or 0) + errors
        p["http_429"] = int(p.get("http_429") or 0) + http_429
        p["estimated_spend_usd"] = round(float(p.get("estimated_spend_usd") or 0.0) + float(cost_usd or 0.0), 6)
        if requests:
            p["last_request_at"] = now_iso()
        if event:
            self.data["events"].append({
                "at": now_iso(),
                "provider": provider,
                "event": event,
                "requests": requests,
                "errors": errors,
                "http_429": http_429,
                "cost_usd": round(float(cost_usd or 0.0), 6),
            })
            self.data["events"] = self.data["events"][-500:]
        if not (self.dry_run if dry_run is None else dry_run):
            atomic_write_json(self.path, self.data)
        return p


def filter_tracked(records: list[dict], root: Path) -> tuple[list[dict], int]:
    tracked = load_tracked_urls(root)
    out, skipped = [], 0
    for r in records:
        keys = {url_key(r.get(k)) for k in ("url", "application_link", "apply_url", "source_url")}
        keys.discard("")
        if keys & tracked:
            skipped += 1
        else:
            out.append(r)
    return out, skipped
