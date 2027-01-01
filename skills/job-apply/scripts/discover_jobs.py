#!/usr/bin/env python3
"""Unified zero-credit discovery CLI.

Providers (default cascade order):
  hiringcafe : HiringCafe MCP (primary broad discovery)
  ats         : Direct public ATS APIs (12 providers)
  jobspy     : python-jobspy (Naukri, LinkedIn, Indeed, Glassdoor)
  search      : TinyFish TinySearch -> Exa -> Brave (only when shortlist is low)

Optional, explicitly disabled by default:
  hirebase    : requires --allow-paid-hirebase; this zero-credit build does not
                 include a Firecrawl/Alexandria client and will not make paid calls.

Examples:
  .venv/Scripts/python.exe scripts/discover_jobs.py --providers hiringcafe,ats --target-new 50
  .venv/Scripts/python.exe scripts/discover_jobs.py --dry-run --limit 5
  .venv/Scripts/python.exe scripts/discover_jobs.py --providers ats --dry-run --limit 5

Run the selected providers once, then rotate additional JobSpy queries up to the configured budget if too few new candidates pass.
No Firecrawl/Alexandria/Hirebase/Gmail/Crawl4AI calls are made by default.
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from discovery_common import (  # noqa: E402
    UsageTracker,
    load_pipeline_config,
    reconfigure_stdio,
    workspace_root,
)
from normalize import load_json, url_key, atomic_write_json  # noqa: E402

KNOWN_PROVIDERS = ("hiringcafe", "ats", "jobspy", "search", "hirebase")
DEFAULT_PROVIDERS = ("hiringcafe", "ats", "jobspy", "search")


def tracker_status_counts(root: Path) -> dict[str, int]:
    latest: dict[str, dict] = {}
    p = root / "jobs" / "applications.jsonl"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("id"):
                latest[r["id"]] = {**latest.get(r["id"], {}), **r}
    counts: dict[str, int] = {}
    for r in latest.values():
        st = r.get("status") or "unknown"
        counts[st] = counts.get(st, 0) + 1
    return counts


def _run_hiringcafe(args, limit: int | None) -> dict:
    from discovery.hiringcafe_source import run as run_hiringcafe
    use_small_cap = (args.limit is not None) or bool(args.dry_run)
    cap = limit if use_small_cap else None
    res = run_hiringcafe(
        config_path=args.config,
        out_dir=args.out_dir,
        max_search_calls=(1 if use_small_cap else None),
        max_detail_fetches=(cap if use_small_cap else None),
        no_details=args.no_details,
        dry_run=args.dry_run,
        limit=cap,
    )
    # Record provider activity in the unified ledger.
    tr = UsageTracker(Path(args.usage_file) if args.usage_file else None, dry_run=args.dry_run)
    reqs = int(res.get("requests") if res.get("requests") is not None else ((res.get("search_calls") or 0) + (res.get("details_fetched") or 0)))
    errs = len(res.get("errors") or [])
    tr.record(
        "hiringcafe", requests=reqs, errors=errs, http_429=0,
        event=f"search_calls={res.get('search_calls')} details={res.get('details_fetched')} cache_hits={res.get('cache_hits', 0)} new={res.get('filtered_new')}",
    )
    return res


def _run_ats(args, limit: int | None, max_new: int | None = None) -> dict:
    from ats_poller import run as run_ats
    return run_ats(
        config_path=args.config,
        out_dir=args.out_dir,
        limit=limit,
        max_new=max_new,
        dry_run=args.dry_run,
        usage_file=args.usage_file,
    )


def _run_jobspy(args, limit: int | None) -> dict:
    from jobspy_provider import run as run_jobspy
    kwargs = {}
    if limit:
        # Keep small runs polite: cap per-site queries and results.
        kwargs.update(
            max_queries_per_site=(1 if int(limit) <= 10 else 2),
            results_wanted=min(int(limit), 10),
        )
    return run_jobspy(
        config_path=args.config,
        out_dir=args.out_dir,
        limit=limit,
        dry_run=args.dry_run,
        usage_file=args.usage_file,
        **kwargs,
    )


def _run_search(args, limit: int | None, *, force: bool) -> dict:
    root = workspace_root()
    cfg = load_pipeline_config(args.config)
    scfg = cfg["sources"].get("search") or {}
    threshold = int(scfg.get("shortlist_threshold") or 20)
    counts = tracker_status_counts(root)
    shortlisted = int(counts.get("shortlisted") or 0)
    if not args.dry_run and not force and shortlisted >= threshold:
        return {
            "provider": "search",
            "skipped": True,
            "reason": f"shortlist count {shortlisted} >= threshold {threshold}; pass --force-search to override",
            "filtered_new": 0,
        }
    from search_fetch_router import run_search
    res = run_search(
        config_path=args.config,
        out_dir=args.out_dir,
        limit=limit,
        dry_run=args.dry_run,
        live=False,
        usage_file=args.usage_file,
    )
    res["shortlisted_before"] = shortlisted
    res["shortlist_threshold"] = threshold
    new_boards = res.get("new_boards_added") or []
    if new_boards and not args.dry_run:
        from ats_poller import run as run_ats
        poll_res = run_ats(
            config_path=args.config,
            out_dir=args.out_dir,
            only_boards=new_boards,
            dry_run=False,
            usage_file=args.usage_file,
        )
        res["targeted_ats_poll"] = poll_res
        res["filtered_new"] = int(res.get("filtered_new") or 0) + int(poll_res.get("filtered_new") or 0)
    elif new_boards and args.dry_run:
        res["targeted_ats_poll"] = {
            "skipped": True,
            "reason": "dry_run",
            "would_poll": new_boards,
        }
    return res


def count_passes(root, prefs, path, keys, viable):
    """Count new records only, without writing or replacing the user's current pool."""
    from hard_filter import evaluate_candidate, load_tracked_state
    from harness.pool import _new_candidate_from_normalized, _clean_html
    tracked, pairs = load_tracked_state(root)
    before = len(viable)
    for row in load_json(Path(path), default={}).get("jobs", []):
        url, cand = _new_candidate_from_normalized(row, None, Path(path).name)
        if not url or url_key(url) not in keys:
            continue
        if not cand["description_text"]:
            cand["description_text"] = _clean_html(cand.get("description_html"))
        try:
            ok, _, meta = evaluate_candidate(cand, prefs, tracked, pairs, datetime.date.today())
        except (ValueError,TypeError,AttributeError,OverflowError):
            continue
        if ok and meta["decision"] == "pass":
            req=cand.get("requisition_id")
            viable.add(("requisition",cand["company"].strip().casefold(),str(req)) if req and cand.get("company") else url_key(cand.get("apply_url") or url))
    return len(viable) - before


def main(argv: list[str] | None = None) -> int:
    reconfigure_stdio()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--providers", default=",".join(DEFAULT_PROVIDERS),
                    help="Comma-separated order: " + ", ".join(KNOWN_PROVIDERS))
    ap.add_argument("--target-new", type=int, default=50, help="Target distinct new hard-filter passes after provider coverage")
    ap.add_argument("--out-dir")
    ap.add_argument("--limit", type=int, help="Per-provider limit for a small/dry run")
    ap.add_argument("--dry-run", action="store_true", help="Call providers with small caps but do not write candidates/boards")
    ap.add_argument("--no-details", action="store_true", help="HiringCafe: skip get_job_details")
    ap.add_argument("--force-search", action="store_true", help="Run search even when shortlist >= threshold")
    ap.add_argument("--allow-paid-hirebase", action="store_true",
                    help="Explicit opt-in for paid Hirebase; default False. This zero-credit build makes no paid calls.")
    ap.add_argument("--usage-file")
    ap.add_argument("--summary", action="store_true", help="Print a concise human-readable summary + next steps instead of full JSON")
    args = ap.parse_args(argv)

    cfg = load_pipeline_config(args.config)
    providers = [x.strip().lower() for x in args.providers.split(",") if x.strip()]
    unknown = [p for p in providers if p not in KNOWN_PROVIDERS]
    if unknown:
        print(f"ERROR: unknown provider(s): {', '.join(unknown)} (known: {', '.join(KNOWN_PROVIDERS)})", file=sys.stderr)
        return 2

    root = workspace_root()
    prefs = load_json(root / "profile/job-preferences.json", default={})
    viable = set()
    results: dict[str, dict] = {}
    total_new = 0
    stopped_reason = None
    target = max(1, int(args.target_new))
    rounds = int(cfg["sources"].get("jobspy", {}).get("max_rounds", 2))
    extra_rounds = max(0, rounds - 1) if prefs and "jobspy" in providers and not (args.limit or args.dry_run) else 0
    for index, provider in enumerate(providers + ["jobspy"] * extra_rounds):
        if index >= len(providers):
            if len(viable) >= target:
                stopped_reason = "viable target reached"
                break
            if results.get("jobspy", {}).get("error"):
                break
        if (cfg["sources"].get(provider) or {}).get("enabled") is False:
            results[provider] = {"provider": provider, "skipped": True, "reason": "disabled by config"}
            continue
        if provider == "hirebase":
            if not args.allow_paid_hirebase:
                results["hirebase"] = {
                    "provider": "hirebase",
                    "skipped": True,
                    "filtered_new": 0,
                    "reason": "Hirebase is disabled by default. Pass --allow-paid-hirebase to opt in.",
                }
            else:
                # Zero-credit build: no Firecrawl/Alexandria client is present.
                results["hirebase"] = {
                    "provider": "hirebase",
                    "skipped": True,
                    "filtered_new": 0,
                    "reason": "No Firecrawl/Alexandria client is included in this zero-credit build; no call was made.",
                }
            continue

        explicit_limit = int(args.limit) if args.limit and args.limit > 0 else None
        # Only apply small per-provider call caps when --limit or --dry-run is explicitly set;
        # never let --target-new throttle HiringCafe/JobSpy query budgets on normal runs.
        small_cap = explicit_limit if explicit_limit is not None else (5 if args.dry_run else None)
        print(f"[discover] provider={provider} target_new={target} total_new={total_new} limit={small_cap}", flush=True)
        try:
            if provider == "hiringcafe":
                res = _run_hiringcafe(args, small_cap)
            elif provider == "ats":
                res = _run_ats(args, small_cap, max_new=(small_cap if small_cap is not None else None))
            elif provider == "jobspy":
                res = _run_jobspy(args, small_cap)
            elif provider == "search":
                res = _run_search(args, small_cap, force=args.force_search or len(viable) < target)
            else:
                res = {"provider": provider, "skipped": True, "reason": "unsupported"}
        except Exception as exc:
            res = {"provider": provider, "error": f"{type(exc).__name__}: {exc}", "filtered_new": 0}
            print(f"[discover] {provider} FAILED: {exc}", file=sys.stderr, flush=True)
        results[provider if index < len(providers) else f"jobspy_round_{index-len(providers)+2}"] = res
        total_new += int(res.get("filtered_new") or 0)
        for batch in (res, res.get("targeted_ats_poll") or {}):
            keys = set(batch.pop("_new_keys", []))
            if not keys or not prefs or not batch.get("path"):
                continue
            batch["new_passes"] = count_passes(root, prefs, batch["path"], keys, viable)

    if stopped_reason is None:
        stopped_reason = "viable target reached" if len(viable) >= target else "provider budget exhausted"

    # Build actionable next-step hints (including optional search API key tips).
    next_steps: list[str] = []
    missing_keys: list[str] = []
    try:
        from search_fetch_router import missing_env_vars
        missing_keys = missing_env_vars()
    except Exception:
        missing_keys = []
    if total_new > 0:
        next_steps.append("Rebuild pool & filter: pool.py -> hard_filter.py --show 60 (or run `/job-run`).")
    else:
        next_steps.append("No new jobs found. Try --force-search, broaden profile/job-preferences.json, or re-run later.")
    search_res = results.get("search") or {}
    if missing_keys and (search_res.get("skipped") or "search" in providers):
        next_steps.append(
            f"Tip (optional, recommended): add {', '.join(missing_keys)} to .env via `setup_prereqs.py --set-keys` for broader ATS discovery."
        )
    if search_res.get("skipped") and "threshold" in str(search_res.get("reason") or ""):
        next_steps.append("Search fallback was skipped because shortlist >= threshold; pass --force-search to override.")

    out = {
        "generated_at": datetime.datetime.now().astimezone().isoformat(),
        "policy": {
            "firecrawl_credits_budget": 0,
            "allow_firecrawl": False,
            "allow_alexandria": False,
            "allow_paid_hirebase": bool(args.allow_paid_hirebase),
        },
        "providers": providers,
        "target_new": target,
        "total_new": total_new,
        "distinct_new_passes": len(viable),
        "stopped_reason": stopped_reason,
        "dry_run": bool(args.dry_run),
        "limit": args.limit,
        "tracker_status_counts": tracker_status_counts(workspace_root()),
        "missing_optional_api_keys": missing_keys,
        "next_steps": next_steps,
        "results": results,
    }
    if not args.dry_run and any(r.get("path") or r.get("queries") for r in results.values()):
        directory = Path(args.out_dir) if args.out_dir else root / (cfg.get("output_dir") or "jobs/search")
        atomic_write_json(directory / "run-coverage.json", out)
    if args.summary:
        print(f"Discovery finished ({'DRY RUN' if args.dry_run else 'LIVE'}): {total_new} provider rows, {len(viable)} distinct new passes — {stopped_reason}")
        for prov, res in results.items():
            if res.get("skipped"):
                print(f"  - {prov}: skipped ({res.get('reason')})")
            elif res.get("error"):
                print(f"  - {prov}: ERROR ({res.get('error')})")
            else:
                print(f"  - {prov}: +{int(res.get('filtered_new') or 0)} new")
        print("\nSuggested next steps:")
        for i, s in enumerate(next_steps, 1):
            print(f"  {i}. {s}")
    else:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
