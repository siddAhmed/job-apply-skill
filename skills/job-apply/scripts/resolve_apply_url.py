#!/usr/bin/env python3
"""Resolve a HiringCafe (or aggregator redirect) URL to its direct ATS apply URL.

Strategy (zero Firecrawl/Alexandria credits):
  1. If URL is already off hiringcafe.com, return it immediately with parsed board.
  2. Follow stdlib HTTP redirects.
  3. Optionally call TinyFetch (when TINYFISH_API_KEY is configured and enabled) and
     inspect final_url + Apply/ATS links in markdown.
  4. If still on hiringcafe.com, open a single tab in the persistent Chrome on CDP 9222
     (context.new_page()), extract the outbound Apply URL, close ONLY that tab, and
     return JSON: {"apply_url": ..., "board": ..., "resolved": true|false, "method": ...}.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from discovery_common import (  # noqa: E402
    UsageTracker,
    load_pipeline_config,
    parse_ats_board,
    reconfigure_stdio,
    workspace_root,
)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

SKIP_HOSTS = (
    "hiringcafe.com",
    "facebook.com",
    "twitter.com",
    "x.com",
    "instagram.com",
    "youtube.com",
    "tiktok.com",
    "reddit.com",
    "pinterest.com",
    "discord.com",
    "discord.gg",
    "apple.com",
    "play.google.com",
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "gravatar.com",
    "logo.dev",
    "clearbit.com",
)


def _host(url: str) -> str:
    try:
        return (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def is_hiringcafe_url(url: str) -> bool:
    h = _host(url)
    return h == "hiringcafe.com" or h.endswith(".hiringcafe.com")


def infer_board(url: str) -> str:
    parsed = parse_ats_board(url)
    if parsed:
        return parsed[0]
    u = (url or "").lower()
    for needle, name in (
        ("dover.com", "dover"),
        ("keka.com", "keka"),
        ("zohorecruit", "zohorecruit"),
        ("eightfold.ai", "eightfold"),
        ("careers-page.com", "manatal"),
        ("greythr.com", "greythr"),
        ("recruiterflow.com", "recruiterflow"),
        ("gem.com", "gem"),
        ("trakstar.com", "trakstar"),
        ("darwinbox", "darwinbox"),
        ("myworkdayjobs.com", "workday"),
        ("successfactors", "successfactors"),
        ("oraclecloud", "oraclecloud"),
        ("linkedin.com", "linkedin"),
        ("avature", "avature"),
    ):
        if needle in u:
            return name
    if is_hiringcafe_url(url):
        return "hiringcafe"
    return "company_site"


def _is_candidate_external(url: str) -> bool:
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return False
    h = _host(u)
    if not h:
        return False
    if any(h == sh or h.endswith("." + sh) for sh in SKIP_HOSTS):
        return False
    if any(h.startswith(p) for p in ("cdn.", "static.", "assets.", "img.", "images.")):
        return False
    return True


def pick_best_outbound(urls: list[tuple[str, str]]) -> str | None:
    """Given (href, label) pairs, return best outbound apply URL (ATS first, apply-labeled second)."""
    ats_hits: list[str] = []
    apply_hits: list[str] = []
    career_hits: list[str] = []
    for raw_href, label in urls:
        href = (raw_href or "").strip().rstrip(".,;)")
        if not _is_candidate_external(href):
            continue
        parsed_u = urllib.parse.urlparse(href)
        path_l = (parsed_u.path or "").lower()
        # Skip generic root, EEO, contact, about, and privacy pages.
        if path_l in ("", "/") or re.search(r"/(eeo|contact-us|about|privacy|cookies|legal)/?$", path_l):
            continue
        if parse_ats_board(href) is not None:
            ats_hits.append(href)
        elif re.search(r"\b(apply|application|i'?m interested|submit application)\b", label or "", re.I):
            apply_hits.append(href)
        elif re.search(r"/(apply|jobs?|careers?|openings?|positions?|postings?|req)/?", href, re.I):
            career_hits.append(href)
    if ats_hits:
        return ats_hits[0]
    if apply_hits:
        return apply_hits[0]
    if career_hits:
        return career_hits[0]
    return None


def _try_http_redirect(url: str, timeout: int = 15) -> str | None:
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                final_url = resp.geturl()
                if final_url and _is_candidate_external(final_url):
                    return final_url
                return None
        except urllib.error.HTTPError as exc:
            if method == "HEAD" and exc.code in (403, 405):
                continue
            final_url = exc.geturl() if hasattr(exc, "geturl") else None
            if final_url and _is_candidate_external(final_url):
                return final_url
            return None
        except Exception:
            if method == "HEAD":
                continue
            return None
    return None


def _extract_markdown_links(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for m in re.finditer(r"\[([^\]]{0,120})\]\((https?://[^)\s]+)\)", text or ""):
        out.append((m.group(2), m.group(1)))
    for m in re.finditer(r"https?://[^\s)\]>\"']+", text or ""):
        out.append((m.group(0), ""))
    return out


def _try_tinyfetch(url: str, *, config_path: str | None = None, usage_file: str | None = None) -> str | None:
    try:
        import search_fetch_router as sfr
        cfg = load_pipeline_config(config_path)
        scfg = (cfg.get("sources") or {}).get("search") or {}
        tracker = UsageTracker(Path(usage_file) if usage_file else None)
        if sfr.provider_skip_reason("tinyfish", tracker, scfg) is not None:
            return None
        fetched = sfr.tinyfish_fetch([url], scfg, tracker)
        rec = fetched.get(url) or (next(iter(fetched.values())) if fetched else None)
        if not rec:
            return None
        final_url = (rec.get("final_url") or "").strip()
        if final_url and _is_candidate_external(final_url):
            return final_url
        return pick_best_outbound(_extract_markdown_links(rec.get("text") or ""))
    except Exception:
        return None


def _try_cdp(url: str, timeout: int = 25) -> tuple[str | None, str]:
    cdp_url = os.environ.get("CDP_URL", "http://127.0.0.1:9222")
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return None, "playwright_missing"

    pw = None
    page = None
    popups: list = []
    initial_pages: set = set()
    try:
        pw = sync_playwright().start()
        browser = pw.chromium.connect_over_cdp(cdp_url)
        context = browser.contexts[0]
        initial_pages = set(context.pages)
        page = context.new_page()
        page.set_viewport_size({"width": 1280, "height": 800})
        page.set_default_timeout(timeout * 1000)

        def _on_page(new_p):
            popups.append(new_p)

        context.on("page", _on_page)
        page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
        time.sleep(2.5)

        if _is_candidate_external(page.url):
            return page.url, "cdp_redirect"

        # 1. Inspect links directly without clicking anything.
        links = page.evaluate("""() => {
            const out = [];
            for (const a of document.querySelectorAll('a[href]')) {
                const href = a.href || a.getAttribute('href') || '';
                const lab = ((a.innerText || '') + ' ' + (a.getAttribute('aria-label') || '')).trim().slice(0, 120);
                out.push([href, lab]);
            }
            return out;
        }""")
        picked = pick_best_outbound([(h, l) for h, l in (links or [])])
        if picked:
            return picked, "cdp_link"

        # 2. Check structured data / meta refresh / Next.js __NEXT_DATA__ payloads for apply URL.
        script_urls = page.evaluate("""() => {
            const found = [];
            const nd = document.getElementById('__NEXT_DATA__');
            if (nd && nd.textContent) {
                const m = nd.textContent.match(/https?:\\/\\/[^"'\\\\\\s]+/g) || [];
                for (const u of m) found.push([u, 'next_data']);
            }
            return found.slice(0, 300);
        }""")
        picked = pick_best_outbound([(u, l) for u, l in (script_urls or [])])
        if picked:
            return picked, "cdp_data"

        # 3. Last resort: click an explicit Apply button/link to capture popup/redirect URL only.
        btn = page.locator("a, button").filter(
            has_text=re.compile(r"^\s*(apply|apply now|apply directly(?:\s+on\s+employer'?s\s+site)?|view\s*&\s*apply|apply on company site)\s*$", re.I)
        ).first
        if not btn.count():
            btn = page.locator('[data-testid="job-page-apply"]').first
        if btn.count() and btn.is_visible():
            try:
                btn.click(timeout=5000)
            except Exception:
                pass
            end = time.time() + 12.0
            while time.time() < end:
                # pump the Playwright event loop so new popup pages are delivered
                try:
                    page.wait_for_timeout(400)
                except Exception:
                    time.sleep(0.4)
                for pp in list(context.pages):
                    try:
                        if pp is page or pp in initial_pages or pp.is_closed():
                            continue
                        if _is_candidate_external(pp.url):
                            return pp.url, "cdp_click_popup"
                    except Exception:
                        pass
                try:
                    if _is_candidate_external(page.url):
                        return page.url, "cdp_click_redirect"
                except Exception:
                    pass
        return None, "cdp_not_found"
    except Exception as exc:
        return None, f"cdp_error:{type(exc).__name__}"
    finally:
        try:
            if page is not None:
                for pp in list(page.context.pages):
                    try:
                        if pp is not page and pp not in initial_pages and not pp.is_closed():
                            pp.close()
                    except Exception:
                        pass
        except Exception:
            pass
        for pp in popups:
            try:
                if not pp.is_closed():
                    pp.close()
            except Exception:
                pass
        if page is not None:
            try:
                if not page.is_closed():
                    page.close()
            except Exception:
                pass
        if pw is not None:
            try:
                pw.stop()
            except Exception:
                pass


def resolve_apply_url(
    url: str,
    *,
    use_tinyfetch: bool = True,
    use_cdp: bool = True,
    timeout: int = 25,
    config_path: str | None = None,
    usage_file: str | None = None,
) -> dict:
    raw = (url or "").strip()
    if not raw:
        return {"apply_url": "", "board": "", "resolved": False, "method": "empty", "source_url": raw}

    if not is_hiringcafe_url(raw):
        return {
            "apply_url": raw,
            "board": infer_board(raw),
            "resolved": True,
            "method": "already_direct",
            "source_url": raw,
        }

    # Step 1: HTTP redirect check (free)
    found = _try_http_redirect(raw, timeout=min(timeout, 15))
    if found:
        return {
            "apply_url": found,
            "board": infer_board(found),
            "resolved": True,
            "method": "http_redirect",
            "source_url": raw,
        }

    # Step 2: TinyFetch (if configured/enabled)
    if use_tinyfetch:
        found = _try_tinyfetch(raw, config_path=config_path, usage_file=usage_file)
        if found:
            return {
                "apply_url": found,
                "board": infer_board(found),
                "resolved": True,
                "method": "tinyfetch",
                "source_url": raw,
            }

    # Step 3: CDP 9222 single-tab extraction
    method = "cdp_skipped"
    if use_cdp:
        found, method = _try_cdp(raw, timeout=timeout)
        if found:
            return {
                "apply_url": found,
                "board": infer_board(found),
                "resolved": True,
                "method": method,
                "source_url": raw,
            }

    return {
        "apply_url": raw,
        "board": "hiringcafe",
        "resolved": False,
        "method": method,
        "source_url": raw,
    }


def main(argv: list[str] | None = None) -> int:
    reconfigure_stdio()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url_pos", nargs="?", help="HiringCafe (or aggregator) URL")
    ap.add_argument("--url", help="HiringCafe (or aggregator) URL")
    ap.add_argument("--no-tinyfetch", action="store_true")
    ap.add_argument("--no-cdp", action="store_true")
    ap.add_argument("--timeout", type=int, default=25)
    ap.add_argument("--config")
    ap.add_argument("--usage-file")
    args = ap.parse_args(argv)
    target = (args.url or args.url_pos or "").strip()
    if not target:
        ap.error("provide a URL positionally or via --url")
    res = resolve_apply_url(
        target,
        use_tinyfetch=not args.no_tinyfetch,
        use_cdp=not args.no_cdp,
        timeout=args.timeout,
        config_path=args.config,
        usage_file=args.usage_file,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
