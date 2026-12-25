#!/usr/bin/env python3
"""Build/merge scripts/ats_boards.csv.

Seed sources:
  1. All unique ATS board slugs inferred from jobs/search/hb*.json
  2. Verified boards from https://github.com/storesignalhq/ats-job-boards (boards.csv),
     optionally filtered by --ats, --top N per ATS, or --priority-file

Examples:
    python scripts/sync_ats_boards.py
    python scripts/sync_ats_boards.py --refresh --top 20
    python scripts/sync_ats_boards.py --ats greenhouse,lever --top 50
    python scripts/sync_ats_boards.py --priority-file scripts/priority_boards.csv

The StoreSignal directory is CC BY 4.0:
https://github.com/storesignalhq/ats-job-boards
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import urllib.request
from pathlib import Path

from discovery_common import (
    ATS_ALIASES,
    BOARD_COLUMNS,
    SUPPORTED_ATS,
    board_urls,
    default_ats_boards_csv,
    load_ats_boards,
    now_iso,
    parse_ats_board,
    reconfigure_stdio,
    workspace_root,
)

BOARDS_URL = "https://raw.githubusercontent.com/storesignalhq/ats-job-boards/main/boards.csv"
LOCAL_BOARDS_DEFAULT = "scripts/discovery/data/boards.csv"


def norm_company(value: str | None) -> str:
    s = (value or "").lower().replace("&", " and ")
    s = re.sub(
        r"\b(inc|llc|ltd|limited|pvt|private|technologies|technology|software|solutions|group|corp|corporation)\b",
        " ",
        s,
    )
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def download_boards(url: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "job-discovery-pipeline/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    path.with_name(path.name + ".meta.json").write_text(json.dumps({
        "source_url": url,
        "fetched_at": now_iso(),
        "bytes": len(data),
        "attribution": "StoreSignal ATS job boards directory (CC BY 4.0)",
    }, indent=2), encoding="utf-8")


def load_boards_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    out = []
    for r in rows:
        ats = (r.get("ats") or "").strip().lower()
        ats = ATS_ALIASES.get(ats, ats)
        if ats not in SUPPORTED_ATS:
            continue
        slug = (r.get("slug") or "").strip()
        if not slug:
            continue
        try:
            open_jobs = int(r.get("open_jobs") or 0)
        except ValueError:
            open_jobs = 0
        out.append({
            "ats": ats,
            "slug": slug,
            "company_name": (r.get("company_name") or "").strip(),
            "open_jobs": open_jobs,
            "board_url": (r.get("board_url") or "").strip(),
            "api_url": (r.get("api_url") or "").strip(),
        })
    return out


def hb_companies(root: Path) -> list[dict]:
    out = []
    for f in sorted(root.glob("jobs/search/hb*.json")):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        for a in (d.get("data") or {}).get("alexandria") or []:
            for j in ((a.get("data") or {}).get("jobs") or []):
                out.append({
                    "company_name": (j.get("company_name") or "").strip(),
                    "company_slug": (j.get("company_slug") or "").strip(),
                    "application_link": (j.get("application_link") or "").strip(),
                    "job_board": (j.get("job_board") or "").strip(),
                })
    return out


def read_priority_file(path: Path) -> list[dict]:
    if not path.exists():
        raise SystemExit(f"priority file not found: {path}")
    out = []
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    first = lines[0].strip() if lines else ""
    # Support CSV with an ats/slug header, or plain lines `ats,slug[,company]` / `ats:slug`.
    if "ats" in first.lower() and "slug" in first.lower():
        rows = list(csv.DictReader(lines))
        for r in rows:
            ats = (r.get("ats") or "").strip().lower()
            ats = ATS_ALIASES.get(ats, ats)
            slug = (r.get("slug") or "").strip()
            if ats and slug:
                out.append({"ats": ats, "slug": slug, "company_name": (r.get("company_name") or "").strip()})
    else:
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            m = re.match(r"^([a-zA-Z0-9_-]+)[,:]\s*(.+)$", line)
            if m:
                ats = ATS_ALIASES.get(m.group(1).lower(), m.group(1).lower())
                rest = m.group(2).strip()
                slug, _, company = rest.partition(",")
                out.append({"ats": ats, "slug": slug.strip(), "company_name": company.strip()})
    return out


def _add(rows: dict, row: dict, seed: str) -> bool:
    ats = ATS_ALIASES.get((row.get("ats") or "").lower(), (row.get("ats") or "").lower())
    slug = (row.get("slug") or "").strip()
    if not ats or not slug:
        return False
    key = (ats, slug.lower())
    existing = rows.get(key)
    if existing:
        old = existing.get("seed_sources") or ""
        srcs = [s for s in old.split(";") if s]
        if seed and seed not in srcs:
            srcs.append(seed)
        existing["seed_sources"] = ";".join(srcs)
        if row.get("company_name") and not existing.get("company_name"):
            existing["company_name"] = row["company_name"]
        if row.get("open_jobs") and not existing.get("open_jobs"):
            existing["open_jobs"] = row["open_jobs"]
        if row.get("board_url") and not existing.get("board_url"):
            existing["board_url"] = row["board_url"]
        if row.get("api_url") and not existing.get("api_url"):
            existing["api_url"] = row["api_url"]
        existing["last_seen_at"] = now_iso()
        return False
    bu, au = board_urls(ats, slug)
    rows[key] = {
        "ats": ats,
        "slug": slug,
        "company_name": row.get("company_name") or "",
        "open_jobs": row.get("open_jobs") or "",
        "board_url": row.get("board_url") or bu,
        "api_url": row.get("api_url") or au,
        "seed_sources": seed,
        "added_at": now_iso(),
        "last_seen_at": now_iso(),
    }
    return True


def main(argv: list[str] | None = None) -> int:
    reconfigure_stdio()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=None, help="Output CSV path (default: <workspace>/scripts/ats_boards.csv)")
    ap.add_argument("--boards-csv", help="Local boards.csv path (default: scripts/discovery/data/boards.csv)")
    ap.add_argument("--refresh", action="store_true", help="Download the latest boards.csv from GitHub first")
    ap.add_argument("--boards-url", default=BOARDS_URL)
    ap.add_argument("--top", type=int, default=0, help="Add the top N boards per selected ATS by open_jobs")
    ap.add_argument("--top-total", type=int, default=0, help="Add the top N boards overall by open_jobs")
    ap.add_argument("--ats", help="Comma-separated ATS filter for boards.csv additions")
    ap.add_argument("--all-boards", action="store_true", help="Merge every supported row from boards.csv (large: >30k rows)")
    ap.add_argument("--priority-file", help="Include extra boards: CSV ats,slug[,company_name] or lines ats:slug")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    root = workspace_root()
    if args.out:
        out_path = Path(args.out).expanduser()
        if not out_path.is_absolute():
            out_path = root / out_path
    else:
        out_path = default_ats_boards_csv(root)
    boards_csv = Path(args.boards_csv).expanduser() if args.boards_csv else root / LOCAL_BOARDS_DEFAULT
    if args.refresh or not boards_csv.exists():
        print(f"[sync] downloading {args.boards_url} -> {boards_csv}", flush=True)
        download_boards(args.boards_url, boards_csv)
    boards = load_boards_csv(boards_csv) if boards_csv.exists() else []
    wanted_ats = {ATS_ALIASES.get(x.strip().lower(), x.strip().lower()) for x in args.ats.split(",") if x.strip()} if args.ats else None

    rows: dict[tuple[str, str], dict] = {}
    if out_path.exists():
        for r in load_ats_boards(out_path):
            rows[(r["ats"], r["slug"].lower())] = {
                "ats": r["ats"], "slug": r["slug"], "company_name": r["company_name"],
                "open_jobs": r["open_jobs"], "board_url": r["board_url"], "api_url": r["api_url"],
                "seed_sources": r["seed_sources"], "added_at": r["added_at"], "last_seen_at": r["last_seen_at"],
            }

    hb = hb_companies(root)
    hb_unique = {}
    for rec in hb:
        # Prefer exact ATS URL inference; keep company metadata for name matching too.
        parsed = parse_ats_board(rec.get("application_link"))
        if parsed:
            ats, slug = parsed
            if ats in SUPPORTED_ATS:
                hb_unique[(ats, slug.lower())] = {"ats": ats, "slug": slug, "company_name": rec.get("company_name") or ""}
    hb_added = sum(1 for r in hb_unique.values() if _add(rows, r, "existing_hb_url"))
    print(f"[sync] hb companies={len(hb)} unique ATS boards inferred={len(hb_unique)} newly added={hb_added}", flush=True)

    # Fill company metadata for hb-inferred rows from boards.csv by (ats, slug).
    by_pair = {(b["ats"], b["slug"].lower()): b for b in boards}
    for key, row in rows.items():
        b = by_pair.get(key)
        if b:
            if not row.get("company_name"):
                row["company_name"] = b.get("company_name") or ""
            if not row.get("board_url"):
                row["board_url"] = b.get("board_url") or ""
            if not row.get("api_url"):
                row["api_url"] = b.get("api_url") or ""
            if not row.get("open_jobs"):
                row["open_jobs"] = b.get("open_jobs") or ""

    # Optional direct name matches for the hb companies (catches boards whose slug differs from the URL host).
    name_matches = {}
    for b in boards:
        name_matches.setdefault(norm_company(b.get("company_name")), []).append(b)
    name_added = 0
    for rec in hb:
        for b in name_matches.get(norm_company(rec.get("company_name")), []):
            if wanted_ats and b["ats"] not in wanted_ats:
                continue
            if _add(rows, b, "boards_csv_name_match"):
                name_added += 1
    print(f"[sync] boards.csv name matches newly added={name_added}", flush=True)

    # Optional top N per ATS / top total / all boards / priority list.
    filtered = [b for b in boards if not wanted_ats or b["ats"] in wanted_ats]
    filtered.sort(key=lambda b: -int(b.get("open_jobs") or 0))
    added_top = 0
    if args.top and args.top > 0:
        for ats in sorted({b["ats"] for b in filtered}):
            for b in [x for x in filtered if x["ats"] == ats][: args.top]:
                if _add(rows, b, "boards_csv_top_per_ats"):
                    added_top += 1
    if args.top_total and args.top_total > 0:
        for b in filtered[: args.top_total]:
            if _add(rows, b, "boards_csv_top_total"):
                added_top += 1
    if args.all_boards:
        for b in filtered:
            if _add(rows, b, "boards_csv_all"):
                added_top += 1
    priority_added = 0
    if args.priority_file:
        for r in read_priority_file(Path(args.priority_file)):
            if _add(rows, r, "priority_list"):
                priority_added += 1
    print(f"[sync] boards.csv rows={len(boards)} selected_added={added_top} priority_added={priority_added} total={len(rows)}", flush=True)

    result = sorted(rows.values(), key=lambda r: (r["ats"], -int(r.get("open_jobs") or 0) if str(r.get("open_jobs") or "").isdigit() else 0, r["slug"].lower()))
    if not args.dry_run:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_suffix(out_path.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=BOARD_COLUMNS, extrasaction="ignore")
            w.writeheader()
            for r in result:
                w.writerow({k: r.get(k, "") for k in BOARD_COLUMNS})
        tmp.replace(out_path)
    by_ats = {}
    for r in result:
        by_ats[r["ats"]] = by_ats.get(r["ats"], 0) + 1
    print(json.dumps({
        "path": str(out_path),
        "total": len(result),
        "by_ats": by_ats,
        "dry_run": args.dry_run,
        "boards_csv_source": "https://github.com/storesignalhq/ats-job-boards",
        "boards_csv_attribution": "StoreSignal ATS job boards directory (CC BY 4.0)",
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
