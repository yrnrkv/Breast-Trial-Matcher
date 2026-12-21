"""Match one synthetic profile to trials and print JSON."""

import argparse
import json
import sys
from pathlib import Path

import openai
from pydantic import ValidationError

from .astra import AstraJudge, estimate_cost
from .baseline import KeywordJudge
from .matcher import Judge, match_trial, rank, shortlist
from .profile import load_profile
from .trials import load_trials


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Match a synthetic patient to breast trials.")
    parser.add_argument("profile", type=Path, help="Synthetic patient JSON file.")
    parser.add_argument(
        "--trials",
        type=Path,
        default=Path("evals/trials.json"),
        help="SQLite snapshot or JSON fixture. Default: the five frozen evaluation trials.",
    )
    parser.add_argument("--judge", choices=["keyword", "astra"], default="keyword")
    parser.add_argument("--max-trials", type=int, default=5, metavar="N")
    parser.add_argument("--confirm-cost", action="store_true", help="Allow paid API calls.")
    args = parser.parse_args(argv)
    if args.max_trials < 1:
        parser.error("--max-trials must be positive")

    try:
        profile = load_profile(args.profile)
        trials = shortlist(profile, load_trials(args.trials), args.max_trials)
        judge: Judge = KeywordJudge()
        if args.judge == "astra":
            cost = estimate_cost([(profile, trial) for trial in trials])
            print(f"{len(trials)} paid requests, roughly ${cost:.2f}", file=sys.stderr)
            if not args.confirm_cost:
                print("Nothing was sent. Add --confirm-cost to run it.", file=sys.stderr)
                return 2
            judge = AstraJudge(cache_dir=Path("data/astra_cache"))
        matches = rank(match_trial(profile, trial, judge) for trial in trials)
    except (OSError, ValidationError, openai.OpenAIError) as exc:
        print(f"Matching failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps([m.model_dump() for m in matches], indent=2, ensure_ascii=False))
    return 0
