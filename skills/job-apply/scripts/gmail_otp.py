#!/usr/bin/env python3
"""Fetch the newest Gmail OTP / security code (and optional magic links).

Reads Gmail from the visible persistent Chrome started by
<script_dir>/scripts/browser_start.sh (CDP port 9222 by default) where the user is logged in
to their Gmail account. Uses a temporary tab; does not touch the user's tabs.

Usage:
  python <skill_dir>/scripts/gmail_otp.py
  python <skill_dir>/scripts/gmail_otp.py --query 'from:greenhouse subject:"Security code" newer_than:1d'
  python <skill_dir>/scripts/gmail_otp.py --query 'newer_than:1d' --json
  python <skill_dir>/scripts/gmail_otp.py --query 'newer_than:1d' --all      # print every matching row

Output (plain text): one block per match, newest first:
  code: 75204946
  subject: Security code for your application to Bottomline
  sender: Greenhouse
  ...
With --json: a JSON object {found, code, subject, sender, snippet, links, query, url, matches}
"""
import argparse
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from browser import Browser  # noqa: E402

DEFAULT_QUERY = (
    'newer_than:1d ("security code" OR "verification code" OR "one-time code" '
    'OR "one time code" OR "login code" OR "confirm your email" OR "verify your email")'
)

CODE_PATTERNS = [
    # "security code", "verification code", "code" followed by digits
    re.compile(r"(?:security code|verification code|verify code|login code|one[- ]time (?:code|password)|otp|passcode|code)\D{0,60}(\d{4,10})", re.I),
    # 6-8 digit standalone number (fallback)
    re.compile(r"\b(\d{6,8})\b"),
]

LINK_RE = re.compile(r"https?://[^\s\"'<>)]+")
BAD_LINK_PARTS = ("google.com", "gmail.com", "gstatic.com", "googleusercontent.com", "accounts.google.com", "support.google.com", "policies.google.com")


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def extract_code(text: str):
    for pat in CODE_PATTERNS:
        m = pat.search(text or "")
        if m:
            return m.group(1)
    return None


def extract_links(text: str, html_links):
    links = []
    for href in html_links:
        if href and href.startswith("http") and not any(b in href for b in BAD_LINK_PARTS):
            if href not in links:
                links.append(href)
    for m in LINK_RE.finditer(text or ""):
        u = m.group(0).rstrip(".,;")
        if not any(b in u for b in BAD_LINK_PARTS) and u not in links:
            links.append(u)
    return links


def main():
    ap = argparse.ArgumentParser(description="Fetch the newest Gmail OTP / verification code")
    ap.add_argument("--query", default=DEFAULT_QUERY, help="Gmail search query")
    ap.add_argument("--cdp", default=os.environ.get("CDP_URL", "http://127.0.0.1:9222"))
    ap.add_argument("--timeout", type=int, default=25, help="seconds to wait for Gmail rows")
    ap.add_argument("--max-rows", type=int, default=12)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--all", action="store_true", help="return all matching rows, not just the newest")
    ap.add_argument("--open-body", action="store_true", default=True, help="open message when snippet has no code")
    args = ap.parse_args()

    url = "https://mail.google.com/mail/u/0/#search/" + urllib.parse.quote(args.query)
    matches = []
    with Browser(cdp_url=args.cdp) as b:
        page = b.context.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            # wait for Gmail result rows
            rows = page.locator("tr.zA")
            waited = 0
            while rows.count() == 0 and waited < args.timeout:
                page.wait_for_timeout(1000)
                waited += 1
            n = min(rows.count(), args.max_rows)
            for i in range(n):
                row = rows.nth(i)
                row_text = clean(row.inner_text())
                if not row_text:
                    continue
                cells = row.locator("td")
                sender = clean(cells.nth(3).inner_text()) if cells.count() > 3 else ""
                sender = re.sub(r"\s+\d+$", "", sender)  # drop unread-count badge
                subj_el = row.locator(".bog")
                subject = clean(subj_el.first.inner_text()) if subj_el.count() else ""
                if not subject and cells.count() > 4:
                    lines = [l.strip() for l in cells.nth(4).inner_text().split("\n") if l.strip()]
                    subject = lines[1] if len(lines) > 1 else (lines[0] if lines else "")
                code = extract_code(row_text)
                links = []
                body_text = ""
                if code is None and args.open_body:
                    # open the message to read the body
                    try:
                        row.locator("td").nth(4).click()
                        page.wait_for_timeout(4000)
                        body_loc = page.locator(".a3s")
                        body_text = clean(body_loc.first.inner_text()) if body_loc.count() else ""
                        code = extract_code(body_text)
                        links = extract_links(body_text, [])
                        # go back to results
                        page.go_back(wait_until="domcontentloaded")
                        page.wait_for_timeout(1500)
                    except Exception as e:  # keep going with the snippet
                        body_text = f"(could not open message: {e})"
                m = {
                    "code": code,
                    "sender": sender,
                    "subject": subject,
                    "snippet": row_text[:400],
                    "links": links,
                    "body_excerpt": body_text[:600],
                }
                matches.append(m)
                if code and not args.all:
                    break
        finally:
            try:
                page.close()
            except Exception:
                pass

    first = matches[0] if matches else None
    result = {
        "found": bool(first and first.get("code")),
        "code": first.get("code") if first else None,
        "subject": first.get("subject") if first else None,
        "sender": first.get("sender") if first else None,
        "snippet": first.get("snippet") if first else None,
        "links": first.get("links", []) if first else [],
        "query": args.query,
        "url": url,
        "matches": matches,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        if not matches:
            print("NO MATCHING EMAIL FOUND for query:", args.query)
        for m in matches:
            print(f"code: {m['code']}")
            print(f"sender: {m['sender']}")
            print(f"subject: {m['subject']}")
            print(f"snippet: {m['snippet'][:200]}")
            if m.get("links"):
                print("links:", ", ".join(m["links"][:3]))
            if m.get("body_excerpt"):
                print(f"body: {m['body_excerpt'][:300]}")
            print("-" * 60)
    sys.exit(0 if result["found"] or matches else 1)


if __name__ == "__main__":
    main()
