"""Command-line entry point.

    python -m dealer_lead_bot https://www.example-dealer.com
    python -m dealer_lead_bot --file sites.txt --out results.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

from .browser import browser_context
from .config import LeadIdentity, RunConfig
from .models import Outcome, RunResult
from .pipeline import run_one


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="dealer-lead-bot",
        description="Submit a new-vehicle inquiry starting from a dealership homepage.",
    )
    p.add_argument("url", nargs="?", help="dealership homepage URL")
    p.add_argument("--file", help="file with one homepage URL per line (batch mode)")
    p.add_argument("--out", help="write a CSV summary here (batch mode)")
    p.add_argument("--dry-run", action="store_true",
                   help="fill the form but stop before clicking submit")
    p.add_argument("--headed", action="store_true", help="show the browser window")
    p.add_argument("--artifacts", default="artifacts", help="artifact directory")
    p.add_argument("--delay", type=float, default=20.0,
                   help="seconds to wait between sites in batch mode (default 20)")
    p.add_argument("--attempts", type=int, default=3,
                   help="vehicles to try per dealership before giving up")
    p.add_argument("--json", action="store_true", help="print the full result as JSON")
    return p.parse_args(argv)


def _print_result(r: RunResult, as_json: bool) -> None:
    if as_json:
        print(json.dumps(r.to_dict(), indent=2))
        return
    mark = "OK " if r.outcome.is_success else "-- "
    print(f"\n{mark}{r.homepage}")
    print(f"    outcome    : {r.outcome.value}")
    if r.platform:
        print(f"    platform   : {', '.join(r.platform)}")
    if r.inventory_url:
        print(f"    inventory  : {r.inventory_url}")
        print(f"      strategy : {r.inventory_strategy}")
    if r.vehicle_url:
        print(f"    vehicle    : {r.vehicle_url}")
        if r.vehicle_title:
            print(f"      title    : {r.vehicle_title}")
    if r.form_strategy:
        print(f"    form       : {r.form_strategy}")
    if r.fields_filled:
        print(f"    filled     : {', '.join(sorted(r.fields_filled))}")
    for e in r.confirmation_evidence:
        print(f"    evidence   : {e}")
    if r.error:
        print(f"    note       : {r.error}")
    print(f"    duration   : {r.duration_s}s")


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if not args.url and not args.file:
        print("error: provide a homepage URL or --file", file=sys.stderr)
        return 2

    urls: list[str] = []
    if args.url:
        urls.append(args.url)
    if args.file:
        for line in Path(args.file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)

    lead = LeadIdentity.from_env()
    cfg = RunConfig(
        headless=not args.headed,
        dry_run=args.dry_run,
        artifacts_dir=args.artifacts,
        max_vehicle_attempts=args.attempts,
    )

    results: list[RunResult] = []
    with browser_context(cfg) as ctx:
        for i, url in enumerate(urls, 1):
            if len(urls) > 1:
                print(f"\n[{i}/{len(urls)}] {url}", flush=True)
            results.append(run_one(ctx, url, lead, cfg))
            _print_result(results[-1], args.json and len(urls) == 1)
            # Be a polite client: one lead per site, spaced out.
            if i < len(urls) and args.delay:
                time.sleep(args.delay)

    if len(results) > 1:
        _summarise(results, args.out)
    return 0 if results and results[0].outcome.is_success else 1


def _summarise(results: list[RunResult], out: str | None) -> None:
    confirmed = sum(1 for r in results if r.outcome is Outcome.CONFIRMED)
    print("\n" + "=" * 62)
    print(f"confirmed submissions: {confirmed}/{len(results)}")
    counts: dict[str, int] = {}
    for r in results:
        counts[r.outcome.value] = counts.get(r.outcome.value, 0) + 1
    for k, v in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {k:26} {v}")

    if out:
        with open(out, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["homepage", "outcome", "platform", "inventory_url",
                        "inventory_strategy", "vehicle_url", "form_strategy",
                        "fields_filled", "evidence", "duration_s", "note"])
            for r in results:
                w.writerow([r.homepage, r.outcome.value, "|".join(r.platform),
                            r.inventory_url or "", r.inventory_strategy or "",
                            r.vehicle_url or "", r.form_strategy or "",
                            "|".join(sorted(r.fields_filled)),
                            " ; ".join(r.confirmation_evidence),
                            r.duration_s, r.error or ""])
        print(f"\nCSV written to {out}")


if __name__ == "__main__":
    raise SystemExit(main())
