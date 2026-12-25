#!/usr/bin/env python3
"""Search & fetch fallback router (TinyFish -> Exa -> Brave).

Used ONLY for:
  (a) discovering new ATS board slugs via site: queries when the shortlist is low, and
  (b) fetching/extracting job descriptions from non-ATS career-page URLs that have no
      public JSON API.

Strict provider rules:
  - TinyFish: only TinySearch (GET https://api.search.tinyfish.ai) and TinyFetch
    (POST https://api.fetch.tinyfish.ai). No other TinyFish product is called.
  - Exa: only POST https://api.exa.ai/search with type "lite" (default) or "auto"
    when a fresh live crawl is explicitly requested. Estimated cost is tracked and
    hard-stopped at $9/month.
  - Brave: only GET /res/v1/llm/context or /res/v1/web/search, hard-stopped at
    900 requests/month. Key is optional; skipped when absent.

No Firecrawl/Alexandria/Hirebase/Gmail/Crawl4AI calls are made.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from discovery_common import (
    DiskCache,
    UsageTracker,
    append_ats_board,
    filter_tracked,
    load_dotenv_if_present,
    load_pipeline_config,
    make_pool_record,
    parse_ats_board,
    reconfigure_stdio,
    workspace_root,
)
# Optional override hook for tests; None resolves dynamically against workspace_root().
ATS_BOARDS_CSV: Path | None = None
from normalize import atomic_write_json, clean_text, html_to_text, load_json

TINYFISH_KEY = "TINYFISH_API_KEY"
EXA_KEY = "EXA_API_KEY"
BRAVE_KEY = "BRAVE_API_KEY"
ENV_VARS = (TINYFISH_KEY, EXA_KEY, BRAVE_KEY)
UA = "job-discovery-pipeline/1.0"


class ProviderError(RuntimeError):
    pass


class ProviderRateLimited(ProviderError):
    pass


def _key(name: str) -> str:
    val = (os.environ.get(name) or "").strip()
    if not val:
        load_dotenv_if_present()
        val = (os.environ.get(name) or "").strip()
    return val


def missing_env_vars() -> list[str]:
    return [k for k in ENV_VARS if not _key(k)]


def _http_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: dict | None = None,
    timeout: int = 150,
) -> tuple[int, Any]:
    h = {"User-Agent": UA, "Accept": "application/json"}
    if headers:
        h.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                return resp.status, {"raw": raw}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            body = {"raw": raw[:4000]}
        return exc.code, body
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"{type(exc).__name__}: {exc}") from exc


def _cost_from_exa(data: Any) -> float:
    if not isinstance(data, dict):
        return 0.0
    c = data.get("costDollars")
    if isinstance(c, dict):
        try:
            return float(c.get("total") or 0.0)
        except (TypeError, ValueError):
            return 0.0
    try:
        return float(c or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _tinyfish_daily_requests(tracker: UsageTracker) -> int:
    today = _dt.datetime.now().astimezone().date().isoformat()
    n = 0
    for e in tracker.data.get("events") or []:
        if e.get("provider") == "tinyfish" and str(e.get("at") or "").startswith(today):
            n += int(e.get("requests") or 0)
    return n


def _max_age_days(root: Path | None = None) -> int:
    base = root or workspace_root()
    prefs = load_json(base / "profile" / "job-preferences.json", default={}) or {}
    val = (prefs.get("freshness") or {}).get("max_age_days")
    try:
        return max(1, int(val)) if val is not None else 10
    except (TypeError, ValueError):
        return 10


def _after_date_str(root: Path | None = None) -> str:
    return (_dt.datetime.now().astimezone().date() - _dt.timedelta(days=_max_age_days(root))).isoformat()


def provider_skip_reason(provider: str, tracker: UsageTracker, cfg: dict) -> str | None:
    if provider not in ("tinyfish", "exa", "brave"):
        return "unknown provider"
    pcfg = cfg.get(provider) or {}
    if pcfg.get("enabled", True) is False:
        return f"{provider} disabled in config"
    if provider == "tinyfish":
        if not _key(TINYFISH_KEY):
            return f"missing {TINYFISH_KEY}"
        daily_cap = pcfg.get("daily_request_cap")
        if daily_cap:
            if _tinyfish_daily_requests(tracker) >= int(daily_cap):
                return "daily request cap reached"
        return None
    if provider == "exa":
        if not _key(EXA_KEY):
            return f"missing {EXA_KEY}"
        cap = float(pcfg.get("monthly_cap_usd") or 9.0)
        spend = tracker.spend_usd("exa")
        # Keep a small reserve so one response cannot take the ledger over the cap.
        if spend >= cap - 0.05:
            return f"monthly cap reached (${spend:.4f}/${cap:.2f})"
        return None
    if provider == "brave":
        if not _key(BRAVE_KEY):
            return f"missing {BRAVE_KEY}"
        cap = int(pcfg.get("monthly_request_cap") or 900)
        used = tracker.requests_this_month("brave")
        if used >= cap:
            return f"monthly request cap reached ({used}/{cap})"
        return None
    return "unknown provider"


def _country_code(cfg: dict | None = None, root: Path | None = None) -> str:
    c = str((cfg or {}).get("country_code") or "").strip().upper()
    if c:
        return c
    base = root or workspace_root()
    bank = load_json(base / "profile" / "answer-bank.json", default={}) or {}
    return str(((bank.get("personal") or {}).get("current_location") or {}).get("country_code") or "").strip().upper()


def _query_location(cfg: dict | None = None, root: Path | None = None) -> str:
    loc = str((cfg or {}).get("query_location") or "").strip()
    if loc:
        return loc
    base = root or workspace_root()
    bank = load_json(base / "profile" / "answer-bank.json", default={}) or {}
    return str(((bank.get("personal") or {}).get("current_location") or {}).get("country") or "").strip()


def tinyfish_search(query: str, domains: list[str], cfg: dict, tracker: UsageTracker) -> list[dict]:
    tcfg = cfg.get("tinyfish") or {}
    params = {
        "query": query,
        "purpose": "Discover new employer ATS job boards for a job-search pipeline",
        "include_domains": ",".join(domains),
        "language": "en",
        "after_date": _after_date_str(),
        "page": 0,
    }
    cc = _country_code(cfg)
    if cc:
        params["location"] = cc
    url = (tcfg.get("endpoint") or "https://api.search.tinyfish.ai") + "?" + urllib.parse.urlencode(params)
    status, data = _http_json("GET", url, headers={"X-API-Key": _key(TINYFISH_KEY)}, timeout=int(tcfg.get("timeout_seconds") or 150))
    is_429 = status == 429
    tracker.record(
        "tinyfish", requests=1, errors=0 if status == 200 else 1, http_429=1 if is_429 else 0,
        event=f"TinySearch status={status} query={query[:120]}",
    )
    if is_429:
        raise ProviderRateLimited("TinyFish HTTP 429 (per-minute or Hobby daily quota exhausted)")
    if status != 200:
        raise ProviderError(f"TinyFish TinySearch HTTP {status}: {str(data)[:500]}")
    out = []
    for r in (data or {}).get("results") or []:
        out.append({
            "title": clean_text(r.get("title")),
            "url": clean_text(r.get("url")),
            "snippet": clean_text(r.get("snippet") or r.get("description")),
            "date": r.get("date"),
            "site_name": r.get("site_name"),
            "provider": "tinyfish",
        })
    return out


def tinyfish_fetch(urls: list[str], cfg: dict, tracker: UsageTracker) -> dict[str, dict]:
    tcfg = cfg.get("tinyfish") or {}
    endpoint = tcfg.get("fetch_endpoint") or "https://api.fetch.tinyfish.ai"
    out: dict[str, dict] = {}
    for i in range(0, len(urls), 10):
        batch = urls[i:i + 10]
        status, data = _http_json(
            "POST", endpoint,
            headers={"X-API-Key": _key(TINYFISH_KEY)},
            payload={"urls": batch, "format": "markdown", "ttl": 43200},
            timeout=int(tcfg.get("timeout_seconds") or 150),
        )
        is_429 = status == 429
        err_count = 0 if status == 200 else 1
        if status == 200 and isinstance(data, dict):
            err_count += len(data.get("errors") or [])
        tracker.record(
            "tinyfish", requests=1, errors=err_count, http_429=1 if is_429 else 0,
            event=f"TinyFetch status={status} urls={len(batch)}",
        )
        if is_429:
            raise ProviderRateLimited("TinyFish HTTP 429 (per-minute or Hobby daily quota exhausted)")
        if status != 200:
            raise ProviderError(f"TinyFish TinyFetch HTTP {status}: {str(data)[:500]}")
        for r in (data or {}).get("results") or []:
            u = clean_text(r.get("url"))
            if not u:
                continue
            out[u] = {
                "url": u,
                "final_url": clean_text(r.get("final_url")) or u,
                "title": clean_text(r.get("title")),
                "description": clean_text(r.get("description")),
                "text": clean_text(r.get("text")),
                "published_date": r.get("published_date"),
                "provider": "tinyfish",
            }
    return out


def exa_search(query: str, domains: list[str], cfg: dict, tracker: UsageTracker, *, live: bool = False) -> list[dict]:
    ecfg = cfg.get("exa") or {}
    endpoint = ecfg.get("endpoint") or "https://api.exa.ai/search"
    num = int(ecfg.get("num_results") or cfg.get("results_per_query") or 25)
    start_date = f"{_after_date_str()}T00:00:00.000Z"
    cc = _country_code(cfg)
    if live:
        # type="auto" is only used when fresh/live content is explicitly requested.
        payload = {
            "query": query,
            "type": "auto",
            "numResults": num,
            "includeDomains": domains,
            "startPublishedDate": start_date,
            "contents": {"highlights": True, "maxAgeHours": 0},
        }
    else:
        # lite only accepts its documented subset; do not add summary/livecrawl/maxAgeHours/outputSchema.
        payload = {
            "query": query,
            "type": "lite",
            "numResults": num,
            "includeDomains": domains,
            "startPublishedDate": start_date,
            "contents": {"highlights": True},
        }
    if cc:
        payload["userLocation"] = cc
    status, data = _http_json(
        "POST", endpoint,
        headers={"Authorization": f"Bearer {_key(EXA_KEY)}", "x-api-key": _key(EXA_KEY)},
        payload=payload,
        timeout=90,
    )
    cost = _cost_from_exa(data) if status == 200 else 0.0
    tracker.record(
        "exa", requests=1, errors=0 if status == 200 else 1, http_429=1 if status == 429 else 0,
        cost_usd=cost, event=f"Exa search type={'auto' if live else 'lite'} status={status} query={query[:120]}",
    )
    if status == 429:
        raise ProviderRateLimited("Exa HTTP 429")
    if status != 200:
        raise ProviderError(f"Exa HTTP {status}: {str(data)[:500]}")
    out = []
    for r in (data or {}).get("results") or []:
        hl = r.get("highlights")
        if isinstance(hl, list):
            snippet = " … ".join(clean_text(x) for x in hl if clean_text(x))
        else:
            snippet = clean_text(hl or r.get("text") or "")
        out.append({
            "title": clean_text(r.get("title")),
            "url": clean_text(r.get("url")),
            "snippet": snippet,
            "date": r.get("publishedDate"),
            "site_name": None,
            "provider": "exa",
        })
    return out


def brave_search(query: str, cfg: dict, tracker: UsageTracker) -> list[dict]:
    bcfg = cfg.get("brave") or {}
    endpoint = bcfg.get("endpoint") or "https://api.search.brave.com/res/v1/llm/context"
    cc = _country_code(cfg)
    params = {
        "q": query,
        "search_lang": "en",
        "operators": "true" if bcfg.get("operators", True) else "false",
        "operators_fallback": "false",
        "freshness": bcfg.get("freshness") or "pw",
        "maximum_number_of_tokens": int(bcfg.get("maximum_number_of_tokens") or 4096),
        "maximum_number_of_urls": int(bcfg.get("maximum_number_of_urls") or 20),
    }
    if cc:
        params["country"] = cc
    url = endpoint + "?" + urllib.parse.urlencode(params)
    status, data = _http_json("GET", url, headers={"X-Subscription-Token": _key(BRAVE_KEY)}, timeout=60)
    # Amortize the $5/mo credit cap over 900 requests for ledger visibility.
    cost = (5.0 / 900.0) if status == 200 else 0.0
    tracker.record(
        "brave", requests=1, errors=0 if status == 200 else 1, http_429=1 if status == 429 else 0,
        cost_usd=cost, event=f"Brave LLM context status={status} query={query[:120]}",
    )
    if status == 429:
        raise ProviderRateLimited("Brave HTTP 429")
    if status not in (200, 400, 404):
        raise ProviderError(f"Brave HTTP {status}: {str(data)[:500]}")

    # If the LLM Context endpoint is unavailable, use the optional web/search endpoint.
    if status in (400, 404):
        web_ep = bcfg.get("web_endpoint") or "https://api.search.brave.com/res/v1/web/search"
        wparams = {"q": query, "search_lang": "en", "freshness": bcfg.get("freshness") or "pw", "count": 20}
        if cc:
            wparams["country"] = cc
        wstatus, wdata = _http_json(
            "GET", web_ep + "?" + urllib.parse.urlencode(wparams),
            headers={"X-Subscription-Token": _key(BRAVE_KEY)}, timeout=60,
        )
        tracker.record(
            "brave", requests=1, errors=0 if wstatus == 200 else 1, http_429=1 if wstatus == 429 else 0,
            cost_usd=(5.0 / 900.0) if wstatus == 200 else 0.0,
            event=f"Brave web search status={wstatus} query={query[:120]}",
        )
        if wstatus == 429:
            raise ProviderRateLimited("Brave HTTP 429")
        if wstatus != 200:
            raise ProviderError(f"Brave web search HTTP {wstatus}: {str(wdata)[:500]}")
        return [{
            "title": clean_text(r.get("title")),
            "url": clean_text(r.get("url")),
            "snippet": clean_text(r.get("description") or ""),
            "date": r.get("age"),
            "site_name": None,
            "provider": "brave",
        } for r in ((wdata or {}).get("web") or {}).get("results") or []]

    sources = (data or {}).get("sources") or {}
    out = []
    for g in ((data or {}).get("grounding") or {}).get("generic") or []:
        snippets = g.get("snippets") or []
        g_url = clean_text(g.get("url"))
        src_meta = sources.get(g_url) if isinstance(sources, dict) else None
        age = (src_meta or {}).get("age") if isinstance(src_meta, dict) else None
        out.append({
            "title": clean_text(g.get("title")),
            "url": g_url,
            "snippet": " … ".join(clean_text(x) for x in snippets if clean_text(x)),
            "date": age or g.get("age") or None,
            "site_name": None,
            "provider": "brave",
        })
    return out


def search_web_with_fallback(query: str, domains: list[str], cfg: dict, tracker: UsageTracker, *, live: bool = False) -> dict:
    """Try TinyFish TinySearch -> Exa -> Brave, skipping missing keys/caps; no retry loops."""
    skipped = []
    for provider in ("tinyfish", "exa", "brave"):
        reason = provider_skip_reason(provider, tracker, cfg)
        if reason:
            skipped.append({"provider": provider, "reason": reason})
            continue
        try:
            if provider == "tinyfish":
                results = tinyfish_search(query, domains, cfg, tracker)
            elif provider == "exa":
                results = exa_search(query, domains, cfg, tracker, live=live)
            else:
                # Brave uses site: operators in its query.
                site_clause = " OR ".join(f"site:{d}" for d in domains)
                bquery = f"{query} ({site_clause})" if site_clause else query
                results = brave_search(bquery, cfg, tracker)
            return {"provider": provider, "results": results, "skipped": skipped}
        except ProviderRateLimited as exc:
            skipped.append({"provider": provider, "reason": str(exc)})
            continue
        except Exception as exc:
            skipped.append({"provider": provider, "reason": f"{type(exc).__name__}: {exc}"})
            continue
    return {"provider": None, "results": [], "skipped": skipped}


def _local_fetch(url: str, timeout: int = 30) -> dict:
    """Free last-resort fetch for non-JS pages (not Crawl4AI)."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,text/plain,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        ctype = resp.headers.get("Content-Type", "")
        final = resp.geturl()
    text = html_to_text(raw) if "html" in ctype.lower() else raw
    title = ""
    import re
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
    if m:
        title = html_to_text(m.group(1))
    return {
        "url": url,
        "final_url": final,
        "title": title,
        "description": "",
        "text": text,
        "published_date": None,
        "provider": "local_http",
    }


def fetch_urls(
    urls: list[str],
    cfg: dict,
    tracker: UsageTracker,
    *,
    cache: DiskCache,
    dry_run: bool = False,
) -> dict:
    """Fetch non-ATS URLs: TinyFetch (batched up to 10) first, then zero-cost local HTTP fallback."""
    urls = [u.strip() for u in urls if u and u.strip()]
    results: dict[str, dict] = {}
    cached_hits = 0
    ats_skipped = []
    to_fetch = []
    for u in urls:
        parsed = parse_ats_board(u)
        if parsed:
            ats_skipped.append({"url": u, "ats": parsed[0], "slug": parsed[1], "reason": "use ats_poller.py"})
            continue
        c = cache.get({"task": "fetch", "url": u})
        if c is not None:
            results[u] = c
            cached_hits += 1
        else:
            to_fetch.append(u)

    errors = []
    if to_fetch:
        reason = provider_skip_reason("tinyfish", tracker, cfg)
        if reason:
            errors.append(f"tinyfish skipped for fetch: {reason}")
        else:
            try:
                fetched = tinyfish_fetch(to_fetch, cfg, tracker)
                for u, r in fetched.items():
                    results[u] = r
                    cache.set({"task": "fetch", "url": u}, r)
                # Any batch URL not returned (per-URL error) falls through to local fetch below.
            except ProviderRateLimited as exc:
                errors.append(str(exc))
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {exc}")
        # Free local fallback for any URL still missing; no Crawl4AI/browser.
        for u in to_fetch:
            if u in results:
                continue
            try:
                r = _local_fetch(u)
                results[u] = r
                cache.set({"task": "fetch", "url": u}, r)
                errors.append(f"local_http fallback used for {u}")
            except Exception as exc:
                errors.append(f"fetch failed {u}: {type(exc).__name__}: {exc}")

    return {
        "provider": "tinyfish" if any((v or {}).get("provider") == "tinyfish" for v in results.values()) else ("local_http" if results else None),
        "fetched": len(results),
        "cached_hits": cached_hits,
        "ats_skipped": ats_skipped,
        "errors": errors[:30],
        "results": results,
    }


def answer_bank_terms(root: Path) -> list[str]:
    bank = load_json(root / "profile" / "answer-bank.json", default={}) or {}
    roles = [str(x).strip() for x in (bank.get("target_roles") or []) if str(x).strip()]
    return roles or ["AI Engineer", "Applied AI Engineer", "Forward Deployed Engineer", "Software Engineer"]


def core_role_terms(root: Path) -> list[str]:
    prefs = load_json(root / "profile" / "job-preferences.json", default={}) or {}
    core = [str(x).strip() for x in ((prefs.get("roles") or {}).get("core") or []) if str(x).strip()]
    return core or answer_bank_terms(root)


def run_search(
    *,
    config_path: str | None = None,
    out_dir: str | None = None,
    queries: list[str] | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    live: bool = False,
    usage_file: str | None = None,
) -> dict:
    reconfigure_stdio()
    cfg = load_pipeline_config(config_path)
    root = workspace_root()
    scfg = cfg["sources"]["search"]
    cache = DiskCache(root, "search", ttl_seconds=float(scfg.get("cache_ttl_seconds") or 86400))
    tracker = UsageTracker(Path(usage_file) if usage_file else None, dry_run=dry_run)
    domains = scfg.get("exa", {}).get("include_domains") or scfg.get("ats_domains") or [
        "boards.greenhouse.io", "job-boards.greenhouse.io", "jobs.ashbyhq.com",
        "jobs.lever.co", "apply.workable.com", "jobs.smartrecruiters.com",
    ]
    max_queries = int(scfg.get("queries_per_run") or 4)
    if limit is not None and limit > 0:
        max_queries = min(max_queries, max(1, int(limit)))
    if queries:
        qlist = [str(q) for q in queries][:max_queries]
    else:
        terms = core_role_terms(root)
        qloc = _query_location(scfg, root)
        cursor = int(tracker.data.get("search_query_cursor") or 0) % len(terms)
        pick_count = min(max_queries, len(terms))
        qlist = [f"{terms[(cursor + i) % len(terms)]} {qloc}".strip() for i in range(pick_count)]
        new_cursor = (cursor + pick_count) % len(terms)
        tracker.data["search_query_cursor"] = new_cursor
        if not dry_run:
            atomic_write_json(tracker.path, tracker.data)

    discovered_boards: list[str] = []
    new_boards_added: list[dict[str, str]] = []
    new_boards_seen: set[tuple[str, str]] = set()
    provider_counts: dict[str, int] = {}
    search_results: list[dict] = []
    errors: list[str] = []
    for q in qlist:
        cached = cache.get({"task": "ats_search", "query": q, "domains": domains, "live": bool(live)})
        if cached is not None:
            search_results.append({**cached, "query": q, "cache_hit": True})
            continue
        res = search_web_with_fallback(q, domains, scfg, tracker, live=live)
        if res.get("provider"):
            cache.set({"task": "ats_search", "query": q, "domains": domains, "live": bool(live)}, res)
        search_results.append({**res, "query": q})
        if not res.get("provider"):
            errors.append(f"no search provider available for {q!r}: {res.get('skipped')}")

    for res in search_results:
        provider = res.get("provider")
        for r in res.get("results") or []:
            url = clean_text(r.get("url"))
            if not url:
                continue
            parsed = parse_ats_board(url)
            if not parsed:
                continue
            ats, slug = parsed
            if ats == "breezyhr":
                ats = "breezy"
            label = f"{ats}:{slug}"
            if label not in discovered_boards:
                discovered_boards.append(label)
            provider_counts[str(provider or "cache")] = provider_counts.get(str(provider or "cache"), 0) + 1
            added = append_ats_board(
                ats, slug, "", path=ATS_BOARDS_CSV,
                seed_source=f"search_{provider}", dry_run=bool(dry_run),
            )
            key = (ats, slug.lower())
            if added and key not in new_boards_seen:
                new_boards_seen.add(key)
                new_boards_added.append({"ats": ats, "slug": slug})

    skipped_providers = []
    for res in search_results:
        for s in res.get("skipped") or []:
            if s not in skipped_providers:
                skipped_providers.append(s)
    return {
        "provider": "search",
        "queries": qlist,
        "search_query_cursor": int(tracker.data.get("search_query_cursor") or 0),
        "missing_env": missing_env_vars(),
        "providers_used": provider_counts,
        "board_slugs_discovered": discovered_boards[:100],
        "new_boards_added": new_boards_added,
        "new_boards_count": len(new_boards_added),
        "filtered_new": 0,
        "skipped_tracked": 0,
        "written": 0,
        "errors": errors[:30],
        "skipped_providers": skipped_providers,
        "note": (
            "dry run; no boards appended and no snippet-only stubs written"
            if dry_run
            else "newly discovered ATS boards returned for targeted polling; no snippet-only stubs written"
        ),
    }


def run_fetch(
    urls: list[str],
    *,
    config_path: str | None = None,
    dry_run: bool = False,
    usage_file: str | None = None,
) -> dict:
    reconfigure_stdio()
    cfg = load_pipeline_config(config_path)
    root = workspace_root()
    scfg = cfg["sources"]["search"]
    cache = DiskCache(root, "fetch", ttl_seconds=float(scfg.get("cache_ttl_seconds") or 86400))
    tracker = UsageTracker(Path(usage_file) if usage_file else None, dry_run=dry_run)
    res = fetch_urls(urls, scfg, tracker, cache=cache, dry_run=dry_run)
    res["provider_name"] = "search_fetch"
    res["missing_env"] = missing_env_vars()
    if dry_run:
        # Return short previews instead of full markdown.
        res["results"] = {
            u: {
                "url": u, "final_url": r.get("final_url"), "title": r.get("title"),
                "provider": r.get("provider"), "text_preview": (r.get("text") or "")[:500],
            }
            for u, r in (res.get("results") or {}).items()
        }
    return res


def main(argv: list[str] | None = None) -> int:
    reconfigure_stdio()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["search", "fetch"], default="search")
    ap.add_argument("--config")
    ap.add_argument("--out-dir")
    ap.add_argument("--query", action="append", help="Search query (repeatable; search mode)")
    ap.add_argument("--url", action="append", help="URL to fetch (repeatable; fetch mode)")
    ap.add_argument("--url-file", help="File containing one URL per line (fetch mode)")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--live", action="store_true", help="Allow Exa type=auto with maxAgeHours=0 when live crawl is explicitly needed")
    ap.add_argument("--usage-file")
    args = ap.parse_args(argv)
    try:
        if args.mode == "fetch":
            urls = list(args.url or [])
            if args.url_file:
                urls.extend(line.strip() for line in Path(args.url_file).read_text(encoding="utf-8").splitlines() if line.strip())
            # Also allow comma-separated URLs in one --url value.
            expanded = []
            for u in urls:
                expanded.extend(x.strip() for x in u.split(",") if x.strip())
            if args.limit is not None:
                expanded = expanded[: int(args.limit)]
            summary = run_fetch(expanded, config_path=args.config, dry_run=args.dry_run, usage_file=args.usage_file)
        else:
            summary = run_search(
                config_path=args.config, out_dir=args.out_dir, queries=args.query,
                limit=args.limit, dry_run=args.dry_run, live=args.live, usage_file=args.usage_file,
            )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
