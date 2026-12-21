"""Command line entry point for the public study cache."""

import argparse
import sqlite3
import sys
from pathlib import Path

import httpx

from .cache import sync
from .registry import RegistryError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Cache worldwide recruiting interventional breast cancer trials.",
        allow_abbrev=False,
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--limit", type=int, metavar="N", help="Refresh up to N studies in the sample."
    )
    mode.add_argument("--full", action="store_true", help="Refresh the full worldwide cache.")
    parser.add_argument("--cache-dir", type=Path, default=Path("data"), help="Default: ./data")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")

    try:
        with httpx.Client(headers={"User-Agent": "breast-trial-matcher/0.1"}) as client:
            result = sync(client, cache_dir=args.cache_dir, limit=args.limit)
    except (RegistryError, sqlite3.Error, OSError) as exc:
        print(f"Ingestion failed: {exc}", file=sys.stderr)
        return 1

    print(f"Saved {result.path} (ClinicalTrials.gov dataTimestamp {result.registry_timestamp})")
    print(f"{result.studies} studies, {result.locations} sites, {result.criteria} candidate items")
    print(f"Review queue: studies={result.flagged_studies}, items={result.flagged_items}")
    return 0
