#!/usr/bin/env python3
"""Direct public ATS poller with disk cache and polite rate limits.

Supported adapters (12):
  greenhouse, lever, ashby, smartrecruiters, workable, recruitee,
  breezy, teamtailor, personio, bamboohr, pinpoint, rippling

Seed file: scripts/ats_boards.csv (built by sync_ats_boards.py from
jobs/search/hb*.json + https://github.com/storesignalhq/ats-job-boards).

Output: jobs/search/disc-ats.json with pool-compatible normalized records.
No Firecrawl/Alexandria/Hirebase calls are made.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import email.utils
import html as _html
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from discovery_common import (
    SUPPORTED_ATS,
    DiskCache,
    UsageTracker,
    board_urls,
    ensure_zero_credit_policy,
    filter_tracked,
    load_ats_boards,
    load_pipeline_config,
    make_pool_record,
    reconfigure_stdio,
    workspace_root,
)
from normalize import (
    title_vocabulary,
    clean_text,
    html_to_text,
    infer_experience_level,
    load_json,
    match_title,
    merge_output_file,
    normalize_location_type,
    parse_salary_string,
    parse_yoe_from_text,
    salary_from_any,
)

SOURCE = "ats"
UA = "job-discovery-pipeline/1.0 (public ATS job boards; polite polling)"


class FetchError(RuntimeError):
    pass


class RateLimited(FetchError):
    pass


class HostRateLimiter:
    """At most one request per `delay` seconds to each host."""

    def __init__(self, delay_seconds: float = 1.0):
        self.delay = max(0.0, float(delay_seconds))
        self._last: dict[str, float] = {}

    def wait(self, url: str) -> None:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        now = time.monotonic()
        last = self._last.get(host)
        if last is not None:
            remaining = self.delay - (now - last)
            if remaining > 0:
                time.sleep(remaining)
        self._last[host] = time.monotonic()


class PollContext:
    def __init__(self, root: Path, cfg: dict):
        self.root = root
        self.cfg = cfg
        self.cache = DiskCache(root, "ats", ttl_seconds=float(cfg.get("cache_ttl_seconds") or 43200))
        self.limiter = HostRateLimiter(float(cfg.get("delay_seconds") or 1.0))
        self.timeout = int(cfg.get("timeout_seconds") or 30)
        self.blocked_hosts: set[str] = set()
        self.usage_requests = 0
        self.usage_errors = 0
        self.usage_429 = 0
        self.cache_hits = 0

    def _key(self, url: str, fmt: str) -> dict:
        return {"url": url, "fmt": fmt}

    def _fetch_raw(self, url: str, fmt: str) -> object:
        cache = self.cache
        key = self._key(url, fmt)
        cached = cache.get(key)
        if cached is not None:
            self.cache_hits += 1
            if isinstance(cached, dict) and "__http_status__" in cached:
                raise FetchError(f"HTTP {cached['__http_status__']} (cached) for {url}")
            return cached
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        if host in self.blocked_hosts:
            raise RateLimited(f"host {host} was rate-limited earlier in this run; skipping {url}")
        self.limiter.wait(url)
        self.usage_requests += 1
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Accept": "application/json, application/xml, application/rss+xml, text/xml, */*",
        })
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                self.usage_429 += 1
                self.usage_errors += 1
                self.blocked_hosts.add(host)
                raise RateLimited(f"HTTP 429 on {url}; stopping {host} for this run") from exc
            self.usage_errors += 1
            if exc.code in (404, 410):
                cache.set(key, {"__http_status__": exc.code})
            raise FetchError(f"HTTP {exc.code} for {url}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            self.usage_errors += 1
            raise FetchError(f"{type(exc).__name__} for {url}: {exc}") from exc
        if fmt == "json":
            try:
                value = json.loads(raw)
            except json.JSONDecodeError as exc:
                self.usage_errors += 1
                raise FetchError(f"Invalid JSON from {url}") from exc
        else:
            value = raw
        cache.set(key, value)
        return value

    def get_json(self, url: str) -> object:
        return self._fetch_raw(url, "json")

    def get_xml(self, url: str) -> str:
        return self._fetch_raw(url, "xml")


def infer_location_type(text) -> str | None:
    s = clean_text(text).lower()
    if not s:
        return None
    if "remote" in s:
        return "Remote"
    if "hybrid" in s:
        return "Hybrid"
    if any(x in s for x in ("on-site", "onsite", "in-person", "in person")):
        return "In-Person"
    return None


def _date_from_ms(value) -> str | None:
    if value is None:
        return None
    try:
        return _dt.datetime.fromtimestamp(float(value) / 1000.0, tz=_dt.timezone.utc).date().isoformat()
    except Exception:
        return None


def _date_from_rfc2822(value) -> str | None:
    if not value:
        return None
    try:
        return email.utils.parsedate_to_datetime(value).date().isoformat()
    except Exception:
        return None


def _first(*values):
    for v in values:
        if clean_text(v):
            return clean_text(v)
    return ""


def _base_record(
    *,
    board: dict,
    title: str,
    url: str,
    apply_url: str | None,
    company: str | None = None,
    location=None,
    location_type,
    description_html,
    date_posted=None,
    date_basis=None,
    country_code=None,
    requisition_id=None,
    salary_range=None,
    experience_level=None,
    yoe_range=None,
    skills=None,
    source_suffix: str | None = None,
) -> dict:
    ats = board["ats"]
    text = html_to_text(description_html or "")
    yoe = yoe_range or parse_yoe_from_text(text)
    return make_pool_record(
        url=url,
        apply_url=apply_url or url,
        source_url=url,
        company=_first(company, board.get("company_name"), board.get("slug")),
        role=title,
        location=location or "",
        location_type=location_type,
        experience_level=experience_level or infer_experience_level(title, yoe),
        yoe_range=yoe,
        salary_range=salary_from_any(salary_range),
        date_posted=date_posted,
        date_basis=date_basis,
        country_code=country_code,
        requisition_id=requisition_id,
        description_html=description_html or "",
        description_text=text,
        skills=skills or [],
        board=ats,
        source=source_suffix or f"ats_{ats}",
        sources=[source_suffix or f"ats_{ats}"],
        source_query=f"ats:{ats}:{board.get('slug')}",
        ats_board=f"ats:{ats}:{board.get('slug')}",
        ats_slug=board.get("slug"),
    )


def fetch_greenhouse(board, cfg, ctx: PollContext) -> list[dict]:
    q = urllib.parse.quote(board["slug"], safe="")
    data = ctx.get_json(f"https://boards-api.greenhouse.io/v1/boards/{q}/jobs?content=true")
    out = []
    for j in ((data or {}).get("jobs") or [])[: int(cfg.get("max_jobs_per_board") or 1000)]:
        title = clean_text(j.get("title"))
        if not match_title(title, cfg.get("title_keywords") or []):
            continue
        url = clean_text(j.get("absolute_url"))
        if not url:
            continue
        loc = ((j.get("location") or {}).get("name") or "")
        out.append(_base_record(
            board=board, title=title, url=url, apply_url=url,
            company=j.get("company_name"), location=loc,
            location_type=infer_location_type(loc),
            description_html=_html.unescape(j.get("content") or ""),
            date_posted=j.get("first_published") or j.get("updated_at"),
            date_basis="published" if j.get("first_published") else "updated",
            requisition_id=f"greenhouse:{q}:{j['id']}" if j.get("id") else None,
        ))
    return out


def fetch_lever(board, cfg, ctx: PollContext) -> list[dict]:
    q = urllib.parse.quote(board["slug"], safe="")
    data = None
    last_err = None
    for url in (
        f"https://api.lever.co/v0/postings/{q}?mode=json",
        f"https://api.eu.lever.co/v0/postings/{q}?mode=json",
    ):
        try:
            data = ctx.get_json(url)
            break
        except FetchError as exc:
            last_err = exc
            if "HTTP 404" not in str(exc):
                raise
    if data is None:
        raise last_err or FetchError("lever: no response")
    out = []
    for j in (data or [])[: int(cfg.get("max_jobs_per_board") or 1000)]:
        title = clean_text(j.get("text"))
        if not match_title(title, cfg.get("title_keywords") or []):
            continue
        url = clean_text(j.get("hostedUrl"))
        if not url:
            continue
        cats = j.get("categories") or {}
        loc = cats.get("location") or ""
        desc_html = j.get("description") or ""
        desc_plain = j.get("descriptionPlain") or html_to_text(desc_html)
        if j.get("additionalPlain"):
            desc_plain = (desc_plain + "\n\n" + j["additionalPlain"]).strip()
            desc_html = (desc_html + "\n" + (j.get("additional") or "")).strip()
        out.append(_base_record(
            board=board, title=title, url=url,
            apply_url=j.get("applyUrl") or url,
            location=loc,
            location_type=infer_location_type(j.get("workplaceType") or loc),
            description_html=desc_html or desc_plain,
            date_posted=_date_from_ms(j.get("createdAt")),
            salary_range=j.get("salaryRange"),
        ))
    return out


def fetch_ashby(board, cfg, ctx: PollContext) -> list[dict]:
    q = urllib.parse.quote(board["slug"], safe="")
    data = ctx.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{q}?includeCompensation=true")
    out = []
    for j in ((data or {}).get("jobs") or [])[: int(cfg.get("max_jobs_per_board") or 1000)]:
        title = clean_text(j.get("title"))
        if j.get("isListed") is False or not match_title(title, cfg.get("title_keywords") or []):
            continue
        url = clean_text(j.get("jobUrl"))
        if not url:
            continue
        loc = j.get("location") or ""
        comp = j.get("compensation")
        salary = None
        if isinstance(comp, dict):
            salary = parse_salary_string(comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary"))
        out.append(_base_record(
            board=board, title=title, url=url,
            apply_url=j.get("applyUrl") or url,
            location=loc,
            location_type=normalize_location_type(j.get("workplaceType")) or infer_location_type(loc),
            description_html=j.get("descriptionHtml") or j.get("descriptionPlain") or "",
            date_posted=j.get("publishedAt"),
            salary_range=salary,
        ))
    return out


def _smartrecruiters_description(detail: dict) -> str:
    sections = ((detail or {}).get("jobAd") or {}).get("sections") or {}
    parts = []
    for key in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
        sec = sections.get(key)
        if isinstance(sec, dict) and sec.get("text"):
            parts.append(f"<h3>{clean_text(sec.get('title') or key)}</h3>")
            parts.append(sec["text"])
    return "\n".join(parts)


def fetch_smartrecruiters(board, cfg, ctx: PollContext) -> list[dict]:
    slug = board["slug"]
    q = urllib.parse.quote(slug, safe="")
    max_jobs = int(cfg.get("max_jobs_per_board") or 1000)
    detail_budget = int(cfg.get("max_detail_fetches_per_board") or 25)
    out = []
    offset = 0
    seen = 0
    while seen < max_jobs:
        data = ctx.get_json(
            f"https://api.smartrecruiters.com/v1/companies/{q}/postings?limit=100&offset={offset}"
        )
        content = (data or {}).get("content") or []
        total = (data or {}).get("totalFound") or 0
        if not content:
            break
        for j in content:
            if seen >= max_jobs:
                break
            seen += 1
            title = clean_text(j.get("name"))
            if not match_title(title, cfg.get("title_keywords") or []):
                continue
            jid = j.get("id")
            desc_html = ""
            apply_url = None
            if detail_budget > 0 and jid:
                try:
                    detail = ctx.get_json(f"https://api.smartrecruiters.com/v1/companies/{q}/postings/{jid}")
                    desc_html = _smartrecruiters_description(detail or {})
                    apply_url = (detail or {}).get("applyUrl") or (detail or {}).get("postingUrl")
                    detail_budget -= 1
                except RateLimited:
                    raise
                except FetchError as exc:
                    print(f"[ats] smartrecruiters:{slug} detail {jid} failed: {exc}", file=sys.stderr, flush=True)
            locobj = j.get("location") or {}
            loc = locobj.get("fullLocation") or ", ".join(
                x for x in (locobj.get("city"), locobj.get("region"), locobj.get("country")) if x
            )
            loc_type = "Remote" if locobj.get("remote") else ("Hybrid" if locobj.get("hybrid") else infer_location_type(loc))
            url = f"https://jobs.smartrecruiters.com/{slug}/{jid}"
            out.append(_base_record(
                board=board, title=title, url=url,
                apply_url=apply_url or url, company=(j.get("company") or {}).get("name"),
                location=loc, location_type=loc_type, description_html=desc_html,
                date_posted=j.get("releasedDate"),
                country_code=locobj.get("country"),
                requisition_id=f"smartrecruiters:{slug}:{jid}" if jid else None,
            ))
        offset += len(content)
        if offset >= total:
            break
    return out


def fetch_workable(board, cfg, ctx: PollContext) -> list[dict]:
    q = urllib.parse.quote(board["slug"], safe="")
    data = ctx.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{q}?details=true")
    out = []
    for j in ((data or {}).get("jobs") or [])[: int(cfg.get("max_jobs_per_board") or 1000)]:
        title = clean_text(j.get("title"))
        if not match_title(title, cfg.get("title_keywords") or []):
            continue
        url = clean_text(j.get("url") or j.get("shortlink"))
        if not url:
            continue
        loc = ", ".join(x for x in (j.get("city"), j.get("country")) if x)
        out.append(_base_record(
            board=board, title=title, url=url,
            apply_url=j.get("application_url") or url,
            location=loc,
            location_type="Remote" if j.get("telecommuting") else None,
            description_html=j.get("description") or "",
            date_posted=j.get("published_on") or j.get("created_at"),
            country_code=j.get("country"),
        ))
    return out


def fetch_recruitee(board, cfg, ctx: PollContext) -> list[dict]:
    q = urllib.parse.quote(board["slug"], safe="")
    data = ctx.get_json(f"https://{q}.recruitee.com/api/offers/")
    out = []
    for j in ((data or {}).get("offers") or [])[: int(cfg.get("max_jobs_per_board") or 1000)]:
        title = clean_text(j.get("title"))
        if not match_title(title, cfg.get("title_keywords") or []):
            continue
        url = clean_text(j.get("careers_url"))
        if not url:
            continue
        loc = j.get("location") or ""
        if j.get("remote") is True:
            loc_type = "Remote"
        elif j.get("hybrid") is True:
            loc_type = "Hybrid"
        elif j.get("on_site") is True:
            loc_type = "In-Person"
        else:
            loc_type = infer_location_type(loc)
        desc_html = j.get("description") or ""
        if j.get("requirements"):
            desc_html = (desc_html + "\n<h3>Requirements</h3>\n" + str(j.get("requirements"))).strip()
        out.append(_base_record(
            board=board, title=title, url=url,
            apply_url=j.get("careers_apply_url") or url,
            company=j.get("company_name"), location=loc, location_type=loc_type,
            description_html=desc_html,
            date_posted=j.get("published_at") or j.get("created_at"),
            salary_range=j.get("salary"),
        ))
    return out


def fetch_breezy(board, cfg, ctx: PollContext) -> list[dict]:
    q = urllib.parse.quote(board["slug"], safe="")
    data = ctx.get_json(f"https://{q}.breezy.hr/json?verbose=true")
    out = []
    for j in (data or [])[: int(cfg.get("max_jobs_per_board") or 1000)]:
        title = clean_text(j.get("name"))
        if not match_title(title, cfg.get("title_keywords") or []):
            continue
        url = clean_text(j.get("url"))
        if not url:
            continue
        locobj = j.get("location") or {}
        loc = locobj.get("name") or ", ".join(x for x in (
            locobj.get("city"), (locobj.get("country") or {}).get("name")
        ) if x)
        out.append(_base_record(
            board=board, title=title, url=url, apply_url=url,
            company=(j.get("company") or {}).get("name"),
            location=loc,
            location_type="Remote" if locobj.get("is_remote") else infer_location_type(loc),
            description_html=j.get("description") or "",
            date_posted=j.get("published_date"),
            salary_range=j.get("salary"),
        ))
    return out


def _xml_text(node, tag):
    for c in node:
        if c.tag == tag or c.tag.endswith("}" + tag):
            return (c.text or "").strip()
    return ""


def fetch_teamtailor(board, cfg, ctx: PollContext) -> list[dict]:
    q = urllib.parse.quote(board["slug"], safe="")
    raw = ctx.get_xml(f"https://{q}.teamtailor.com/jobs.rss")
    root = ET.fromstring(raw)
    out = []
    items = root.findall(".//item")
    for item in items[: int(cfg.get("max_jobs_per_board") or 1000)]:
        title = _xml_text(item, "title")
        if not match_title(title, cfg.get("title_keywords") or []):
            continue
        url = _xml_text(item, "link")
        if not url:
            continue
        desc = _xml_text(item, "description") or _xml_text(item, "encoded")
        loc = _xml_text(item, "locations") or ""
        remote = _xml_text(item, "remoteStatus").lower()
        if remote in {"remote", "fully-remote"}:
            loc_type = "Remote"
        elif "hybrid" in remote:
            loc_type = "Hybrid"
        else:
            loc_type = infer_location_type(loc)
        out.append(_base_record(
            board=board, title=title, url=url, apply_url=url,
            location=loc,
            location_type=loc_type,
            description_html=desc,
            date_posted=_date_from_rfc2822(_xml_text(item, "pubDate")),
        ))
    return out


def fetch_personio(board, cfg, ctx: PollContext) -> list[dict]:
    q = urllib.parse.quote(board["slug"], safe="")
    raw = None
    last_err = None
    for url in (
        f"https://{q}.jobs.personio.de/xml",
        f"https://{q}.jobs.personio.com/xml",
    ):
        try:
            raw = ctx.get_xml(url)
            break
        except FetchError as exc:
            last_err = exc
            if "HTTP 404" not in str(exc):
                raise
    if raw is None:
        raise last_err or FetchError("personio: no response")
    root = ET.fromstring(raw)
    out = []
    for pos in root.findall(".//position")[: int(cfg.get("max_jobs_per_board") or 1000)]:
        title = _xml_text(pos, "name")
        if not match_title(title, cfg.get("title_keywords") or []):
            continue
        jid = _xml_text(pos, "id")
        url = _xml_text(pos, "applyUrl") or (f"https://{board['slug']}.jobs.personio.de/job/{jid}" if jid else "")
        if not url:
            continue
        office = _xml_text(pos, "office")
        extra = _xml_text(pos, "additionalOffices")
        loc = "; ".join(x for x in (office, extra) if x)
        desc = _xml_text(pos, "jobDescriptionCombined") or _xml_text(pos, "jobDescriptions")
        yoe = parse_yoe_from_text(_xml_text(pos, "yearsOfExperience") + " years of experience")
        level = infer_experience_level(
            title + " " + _xml_text(pos, "seniority"), yoe
        )
        out.append(_base_record(
            board=board, title=title, url=url, apply_url=url,
            location=loc,
            location_type=None,
            description_html=desc,
            date_posted=_xml_text(pos, "createdAt") or None,
            experience_level=level,
            yoe_range=yoe,
        ))
    return out


def fetch_bamboohr(board, cfg, ctx: PollContext) -> list[dict]:
    q = urllib.parse.quote(board["slug"], safe="")
    data = ctx.get_json(f"https://{q}.bamboohr.com/careers/list")
    detail_budget = int(cfg.get("max_detail_fetches_per_board") or 25)
    out = []
    for j in ((data or {}).get("result") or [])[: int(cfg.get("max_jobs_per_board") or 1000)]:
        title = clean_text(j.get("jobOpeningName"))
        if not match_title(title, cfg.get("title_keywords") or []):
            continue
        jid = j.get("id")
        locobj = j.get("location") or {}
        loc = ", ".join(x for x in (locobj.get("city"), locobj.get("state")) if x)
        desc = ""
        if detail_budget > 0 and jid:
            try:
                detail = ctx.get_json(f"https://{q}.bamboohr.com/careers/{jid}/detail")
                job = ((detail or {}).get("result") or {}).get("jobOpening") or {}
                desc = job.get("description") or ""
                if not loc:
                    locobj = job.get("location") or {}
                    loc = ", ".join(x for x in (locobj.get("city"), locobj.get("state"), locobj.get("addressCountry")) if x)
                detail_budget -= 1
            except RateLimited:
                raise
            except FetchError as exc:
                print(f"[ats] bamboohr:{board['slug']} detail {jid} failed: {exc}", file=sys.stderr, flush=True)
        url = f"https://{board['slug']}.bamboohr.com/careers/{jid}"
        out.append(_base_record(
            board=board, title=title, url=url, apply_url=url,
            location=loc,
            location_type="Remote" if j.get("isRemote") else None,
            description_html=desc,
        ))
    return out


def fetch_pinpoint(board, cfg, ctx: PollContext) -> list[dict]:
    q = urllib.parse.quote(board["slug"], safe="")
    data = ctx.get_json(f"https://{q}.pinpointhq.com/postings.json")
    out = []
    for j in ((data or {}).get("data") or [])[: int(cfg.get("max_jobs_per_board") or 1000)]:
        title = clean_text(j.get("title"))
        if not match_title(title, cfg.get("title_keywords") or []):
            continue
        url = clean_text(j.get("url"))
        if not url:
            continue
        locobj = j.get("location") or {}
        loc = locobj.get("name") or ", ".join(x for x in (locobj.get("city"), locobj.get("province")) if x)
        desc_parts = [
            j.get("description") or "",
            j.get("key_responsibilities") or "",
            j.get("skills_knowledge_expertise") or "",
        ]
        desc = "\n".join(x for x in desc_parts if x)
        salary = None
        if j.get("compensation_minimum") is not None or j.get("compensation_maximum") is not None:
            salary = {
                "min": j.get("compensation_minimum"),
                "max": j.get("compensation_maximum"),
                "currency": j.get("compensation_currency"),
                "period": j.get("compensation_frequency"),
            }
        out.append(_base_record(
            board=board, title=title, url=url, apply_url=j.get("apply_url") or url,
            location=loc,
            location_type=normalize_location_type(j.get("workplace_type_text") or j.get("workplace_type")),
            description_html=desc,
            date_posted=j.get("published_at"),
            salary_range=salary,
        ))
    return out


def fetch_rippling(board, cfg, ctx: PollContext) -> list[dict]:
    q = urllib.parse.quote(board["slug"], safe="")
    data = ctx.get_json(f"https://api.rippling.com/platform/api/ats/v1/board/{q}/jobs")
    rows = data or []
    # The list repeats a uuid once per work location; collapse locations first.
    grouped: dict[str, dict] = {}
    for j in rows:
        uuid = clean_text(j.get("uuid"))
        if not uuid:
            continue
        g = grouped.setdefault(uuid, {
            "uuid": uuid,
            "name": clean_text(j.get("name")),
            "url": clean_text(j.get("url")),
            "locations": [],
            "department": j.get("department"),
        })
        label = ((j.get("workLocation") or {}).get("label") or "").strip()
        if label and label not in g["locations"]:
            g["locations"].append(label)
    detail_budget = int(cfg.get("max_detail_fetches_per_board") or 25)
    out = []
    for g in list(grouped.values())[: int(cfg.get("max_jobs_per_board") or 1000)]:
        title = g["name"]
        if not match_title(title, cfg.get("title_keywords") or []):
            continue
        url = g["url"]
        if not url:
            continue
        loc = "; ".join(g["locations"])
        desc = ""
        apply_url = url
        company = None
        if detail_budget > 0:
            try:
                detail = ctx.get_json(f"https://api.rippling.com/platform/api/ats/v1/board/{q}/jobs/{g['uuid']}")
                dd = (detail or {}).get("description") or {}
                if isinstance(dd, dict):
                    desc = "\n".join(str(v) for v in dd.values() if v)
                else:
                    desc = str(dd or "")
                apply_url = (detail or {}).get("url") or url
                company = (detail or {}).get("companyName")
                detail_budget -= 1
            except RateLimited:
                raise
            except FetchError as exc:
                print(f"[ats] rippling:{board['slug']} detail {g['uuid']} failed: {exc}", file=sys.stderr, flush=True)
        out.append(_base_record(
            board=board, title=title, url=url, apply_url=apply_url,
            company=company, location=loc,
            location_type=infer_location_type(loc),
            description_html=desc,
        ))
    return out


FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "smartrecruiters": fetch_smartrecruiters,
    "workable": fetch_workable,
    "recruitee": fetch_recruitee,
    "breezy": fetch_breezy,
    "teamtailor": fetch_teamtailor,
    "personio": fetch_personio,
    "bamboohr": fetch_bamboohr,
    "pinpoint": fetch_pinpoint,
    "rippling": fetch_rippling,
}


def _select_boards(rows: list[dict], limit: int | None, ats_filter: set[str] | None) -> list[dict]:
    selected = [r for r in rows if r["ats"] in FETCHERS and (not ats_filter or r["ats"] in ats_filter)]
    if not limit or limit <= 0 or len(selected) <= limit:
        return selected
    # Round-robin across ATS providers so a small run exercises different adapters.
    by_ats: dict[str, list[dict]] = {}
    for r in selected:
        by_ats.setdefault(r["ats"], []).append(r)
    out: list[dict] = []
    idx = 0
    order = [a for a in SUPPORTED_ATS if a in by_ats]
    while len(out) < limit and order:
        progressed = False
        for ats in list(order):
            if len(out) >= limit:
                break
            if idx < len(by_ats[ats]):
                out.append(by_ats[ats][idx])
                progressed = True
            if idx >= len(by_ats[ats]) - 1:
                order.remove(ats)
        idx += 1
        if not progressed:
            break
    return out


def _normalize_only_boards(only_boards: list[dict | str]) -> list[dict]:
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in only_boards:
        if isinstance(item, str):
            ats, sep, slug = item.partition(":")
            if not sep:
                continue
            company_name = ""
        elif isinstance(item, dict):
            ats = str(item.get("ats") or "")
            slug = str(item.get("slug") or "")
            company_name = str(item.get("company_name") or "")
        else:
            continue
        ats = ats.strip().lower()
        if ats == "breezyhr":
            ats = "breezy"
        slug = slug.strip()
        if not ats or not slug or ats not in FETCHERS:
            continue
        key = (ats, slug.lower())
        if key in seen:
            continue
        seen.add(key)
        bu, au = board_urls(ats, slug)
        out.append({
            "ats": ats,
            "slug": slug,
            "company_name": company_name,
            "open_jobs": 0,
            "board_url": bu,
            "api_url": au,
            "seed_sources": "targeted_poll",
            "added_at": "",
            "last_seen_at": "",
        })
    return out


def run(
    *,
    config_path: str | None = None,
    out_dir: str | None = None,
    ats_filter: list[str] | None = None,
    only_boards: list[dict | str] | None = None,
    limit: int | None = None,
    max_new: int | None = None,
    dry_run: bool = False,
    refresh_cache: bool = False,
    usage_file: str | None = None,
    boards_file: str | None = None,
) -> dict:
    reconfigure_stdio()
    cfg = load_pipeline_config(config_path)
    root = workspace_root()
    acfg = dict(cfg["sources"]["ats"])
    acfg["title_keywords"] = title_vocabulary(root, acfg.get("title_keywords"))
    out_root = Path(out_dir) if out_dir else root / (cfg.get("output_dir") or "jobs/search")
    out_path = out_root / "disc-ats.json"
    if only_boards is not None:
        boards = _normalize_only_boards(only_boards)
    else:
        boards = load_ats_boards(Path(boards_file) if boards_file else None)
    wanted = {a.strip().lower() for a in (ats_filter or []) if a.strip()} or None
    if wanted:
        wanted = {("breezy" if a == "breezyhr" else a) for a in wanted}
    selected = _select_boards(boards, limit=limit, ats_filter=wanted)
    tracker = UsageTracker(Path(usage_file) if usage_file else None, dry_run=dry_run)
    ctx = PollContext(root, acfg)
    if refresh_cache:
        ctx.cache.clear()

    records_by_url: dict[str, dict] = {}
    errors: list[str] = []
    boards_ok = 0
    boards_failed = 0
    boards_rate_limited = 0
    for i, board in enumerate(selected, 1):
        ats = board["ats"]
        fetcher = FETCHERS.get(ats)
        if not fetcher:
            continue
        try:
            jobs = fetcher(board, acfg, ctx)
            boards_ok += 1
            for r in jobs:
                k = (r.get("url") or "").rstrip("/").lower()
                if k and k not in records_by_url:
                    records_by_url[k] = r
            print(f"[ats] {i}/{len(selected)} {ats}:{board['slug']} -> {len(jobs)} matched job(s)", flush=True)
        except RateLimited as exc:
            boards_failed += 1
            boards_rate_limited += 1
            errors.append(f"{ats}:{board['slug']}: {exc}")
            print(f"[ats] {i}/{len(selected)} {ats}:{board['slug']} RATE LIMITED: {exc}", file=sys.stderr, flush=True)
        except Exception as exc:
            boards_failed += 1
            errors.append(f"{ats}:{board['slug']}: {exc}")
            print(f"[ats] {i}/{len(selected)} {ats}:{board['slug']} FAILED: {exc}", file=sys.stderr, flush=True)

    all_records = list(records_by_url.values())
    new_records, skipped_tracked = filter_tracked(all_records, root)
    cap_new = max_new if max_new is not None else (limit if (limit is not None and dry_run) else None)
    if cap_new is not None and int(cap_new) > 0:
        new_records = new_records[: int(cap_new)]

    tracker.record(
        "ats",
        requests=ctx.usage_requests,
        errors=ctx.usage_errors,
        http_429=ctx.usage_429,
        event=f"poll boards={len(selected)} ok={boards_ok} failed={boards_failed} cache_hits={ctx.cache_hits}",
    )
    summary = {
        "provider": "ats",
        "boards_selected": len(selected),
        "boards_ok": boards_ok,
        "boards_failed": boards_failed,
        "boards_rate_limited": boards_rate_limited,
        "requests": ctx.usage_requests,
        "cache_hits": ctx.cache_hits,
        "errors_count": ctx.usage_errors,
        "http_429": ctx.usage_429,
        "matched_total": len(all_records),
        "filtered_new": len(new_records),
        "skipped_tracked": skipped_tracked,
        "errors": errors[:30],
    }
    if dry_run:
        summary["written"] = 0
        summary["note"] = "dry run; no output file written"
        summary["sample_records"] = new_records[: min(3, len(new_records))]
        return summary
    if new_records:
        merged = merge_output_file(out_path, new_records, source="ats")
        summary.update(merged)
        summary["written"] = len(new_records)
    else:
        old = load_json(out_path, default={}) or {}
        summary.update({"total": len(old.get("jobs") or []), "added": 0, "updated": 0, "path": str(out_path), "written": 0})
    return summary


def main(argv: list[str] | None = None) -> int:
    reconfigure_stdio()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--out-dir")
    ap.add_argument("--ats", help="Comma-separated ATS subset: " + ", ".join(SUPPORTED_ATS))
    ap.add_argument("--limit", type=int, help="Cap boards polled; in dry-run also cap preview records")
    ap.add_argument("--max-new", type=int, help="Cap new deduped records written/returned")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--refresh-cache", action="store_true")
    ap.add_argument("--usage-file")
    ap.add_argument("--boards-file", help="Alternative ats_boards.csv seed file")
    args = ap.parse_args(argv)
    ats_filter = [x.strip().lower() for x in args.ats.split(",")] if args.ats else None
    try:
        summary = run(
            config_path=args.config,
            out_dir=args.out_dir,
            ats_filter=ats_filter,
            limit=args.limit,
            max_new=args.max_new,
            dry_run=args.dry_run,
            refresh_cache=args.refresh_cache,
            usage_file=args.usage_file,
            boards_file=args.boards_file,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
