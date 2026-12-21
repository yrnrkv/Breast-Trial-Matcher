"""Score a judge on labelled synthetic cases. "Possible" is the positive class."""

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

import openai
from pydantic import BaseModel

from .astra import AstraJudge, CascadeJudge, estimate_cascade_cost, estimate_cost
from .baseline import KeywordJudge
from .breakdown import Breakdown
from .matcher import Judge, JudgeError, TrialMatch, Verdict, match_trial, registry_conflicts
from .profile import PatientProfile
from .rules import RulesJudge
from .trials import Trial, load_fixture


class CriterionLabel(BaseModel):
    contains: str  # Text that identifies one criterion, robust to ordinal changes.
    verdict: Verdict


class Case(BaseModel):
    nct_id: str
    possible: bool
    rationale: str
    criteria: list[CriterionLabel]
    profile: PatientProfile


def load_cases(path: Path) -> list[Case]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Case.model_validate_json(line) for line in lines if line.strip()]


def _f1(pairs: list[tuple[bool, bool]]) -> tuple[float, float, float]:
    counts = Counter(pairs)
    hit, missed, false = counts[True, True], counts[True, False], counts[False, True]
    precision = hit / (hit + false) if hit + false else 0.0
    recall = hit / (hit + missed) if hit + missed else 0.0
    total = precision + recall
    return precision, recall, 2 * precision * recall / total if total else 0.0


def _interval(pairs: list[tuple[bool, bool]], rounds: int = 2000) -> list[float]:
    rng = random.Random(0)
    scores = sorted(_f1(rng.choices(pairs, k=len(pairs)))[2] for _ in range(rounds))
    return [round(scores[int(rounds * q)], 3) for q in (0.025, 0.975)]


def _find(match: TrialMatch, text: str):
    found = [item for item in match.criteria if text in item.criterion]
    if len(found) != 1:
        raise ValueError(f"{match.nct_id}: label {text!r} matches {len(found)} criteria")
    return found[0]


def evaluate(cases: list[Case], trials: list[Trial], judge: Judge) -> dict:
    by_id = {trial.nct_id: trial for trial in trials}
    pairs, errors = [], []
    verdicts: Counter[str] = Counter()
    breakdown = Breakdown()
    right: Counter[str] = Counter()
    total: Counter[str] = Counter()
    review = proposed = rejected = 0
    for case in cases:
        match = match_trial(case.profile, by_id[case.nct_id], judge)
        if getattr(judge, "failures", 0):
            raise JudgeError(
                f"Judge failed at {case.profile.patient_id}. No partial score published."
            )
        predicted = match.status == "possible"
        pairs.append((case.possible, predicted))
        review += match.needs_human_review
        if predicted != case.possible:
            errors.append(
                {
                    "patient_id": case.profile.patient_id,
                    "nct_id": case.nct_id,
                    "expected": "possible" if case.possible else "ruled_out",
                    "rationale": case.rationale,
                    "ruled_out_by": match.ruled_out_by,
                }
            )
        for item in match.criteria:
            proposed += 1
            verdicts[item.verdict] += 1
            rejected += bool(
                {
                    "missing_verdict",
                    "invalid_citation",
                    "unsupported_by_profile",
                    "conflicting_verdicts",
                }
                & set(item.review_reasons)
            )
        for label in case.criteria:
            total[label.verdict] += 1
            item = _find(match, label.contains)
            right[label.verdict] += item.verdict == label.verdict
            breakdown.record(case.profile.patient_id, label.contains, label.verdict, item)
    precision, recall, f1 = _f1(pairs)
    always = _f1([(truth, True) for truth, _ in pairs])
    return {
        "judge": judge.name,
        "cases": len(cases),
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "f1_95_interval": _interval(pairs),
        # Calling every trial possible needs no reasoning, so a useful judge must beat this.
        "always_possible": {
            "precision": round(always[0], 3),
            "recall": round(always[1], 3),
            "f1": round(always[2], 3),
        },
        "criterion_types": breakdown.summary(),
        "criterion_errors": breakdown.errors,
        "confusion": {
            "true_possible": pairs.count((True, True)),
            "missed_possible": pairs.count((True, False)),
            "wrongly_possible": pairs.count((False, True)),
            "true_ruled_out": pairs.count((False, False)),
        },
        "all_criterion_verdicts": dict(sorted(verdicts.items())),
        "key_criteria_correct": {k: f"{right[k]}/{total[k]}" for k in sorted(total)},
        "rejected_verdicts": f"{rejected}/{proposed}",
        "sent_to_human_review": review,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate a judge on 50 synthetic cases.")
    parser.add_argument(
        "--judge", choices=["keyword", "rules", "astra", "cascade"], default="keyword"
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--limit", type=int, help="Evaluate only the first N cases.")
    selection.add_argument("--case-id", action="append", help="Repeat to replay selected cases.")
    parser.add_argument("--confirm-cost", action="store_true", help="Allow paid API calls.")
    parser.add_argument("--data", type=Path, default=Path("evals"), help="Default: ./evals")
    parser.add_argument("--output", type=Path, help="Write the full report as JSON.")
    args = parser.parse_args(argv)

    cases = load_cases(args.data / "cases.jsonl")
    if args.limit is not None:
        if not 1 <= args.limit <= len(cases):
            parser.error("--limit outside the available case range")
        cases = cases[: args.limit]
    if args.case_id:
        wanted = set(args.case_id)
        cases = [case for case in cases if case.profile.patient_id in wanted]
        if len(cases) != len(wanted):
            parser.error("Unknown or duplicate patient ID in the dataset")
    if not cases:
        parser.error("No cases selected")
    trials = load_fixture(args.data / "trials.json")
    judge: Judge = RulesJudge() if args.judge == "rules" else KeywordJudge()
    if args.judge in ("astra", "cascade"):
        by_id = {trial.nct_id: trial for trial in trials}
        paid = [(case.profile, by_id[case.nct_id]) for case in cases]
        paid = [pair for pair in paid if not registry_conflicts(*pair)]
        estimate = estimate_cascade_cost if args.judge == "cascade" else estimate_cost
        print(f"{len(paid)} pairs before caching, roughly ${estimate(paid):.2f}", file=sys.stderr)
        if not args.confirm_cost:
            print("Nothing was sent. Add --confirm-cost to run it.", file=sys.stderr)
            return 2
        try:
            factory = CascadeJudge if args.judge == "cascade" else AstraJudge
            judge = factory(cache_dir=Path("data") / f"{args.judge}_cache")
        except openai.OpenAIError:
            print("Cannot start the API client. Check the local configuration.", file=sys.stderr)
            return 1

    try:
        report = evaluate(cases, trials, judge)
    except (openai.OpenAIError, JudgeError):
        print(
            "Evaluation stopped after a model error. No partial score published.", file=sys.stderr
        )
        if hasattr(judge, "usage_report"):
            print(json.dumps(judge.usage_report()), file=sys.stderr)
        return 1
    if isinstance(judge, AstraJudge):
        report["spent_usd"] = round(judge.spent, 8)
        report["usage"] = judge.usage_report()
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0
