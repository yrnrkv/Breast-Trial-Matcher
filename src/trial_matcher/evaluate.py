"""Score a judge on labelled synthetic cases. "Possible" is the positive class."""

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

import openai
from pydantic import BaseModel

from .astra import AstraJudge, estimate_cost
from .baseline import KeywordJudge
from .matcher import Judge, TrialMatch, Verdict, match_trial, registry_conflicts
from .profile import PatientProfile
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
    right: Counter[str] = Counter()
    total: Counter[str] = Counter()
    review = proposed = rejected = 0
    for case in cases:
        match = match_trial(case.profile, by_id[case.nct_id], judge)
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
            rejected += bool(
                {"missing_verdict", "invalid_citation", "unsupported_by_profile"}
                & set(item.review_reasons)
            )
        for label in case.criteria:
            total[label.verdict] += 1
            right[label.verdict] += _find(match, label.contains).verdict == label.verdict
    precision, recall, f1 = _f1(pairs)
    return {
        "judge": judge.name,
        "cases": len(cases),
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "f1_95_interval": _interval(pairs),
        # Calling every trial possible needs no reasoning, so a useful judge must beat this.
        "f1_if_always_possible": round(_f1([(truth, True) for truth, _ in pairs])[2], 3),
        "confusion": {
            "true_possible": pairs.count((True, True)),
            "missed_possible": pairs.count((True, False)),
            "wrongly_possible": pairs.count((False, True)),
            "true_ruled_out": pairs.count((False, False)),
        },
        "key_criteria_correct": {k: f"{right[k]}/{total[k]}" for k in sorted(total)},
        "rejected_verdicts": f"{rejected}/{proposed}",
        "sent_to_human_review": review,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate a judge on 50 synthetic cases.")
    parser.add_argument("--judge", choices=["keyword", "astra"], default="keyword")
    parser.add_argument("--confirm-cost", action="store_true", help="Allow paid API calls.")
    parser.add_argument("--data", type=Path, default=Path("evals"), help="Default: ./evals")
    parser.add_argument("--output", type=Path, help="Write the full report as JSON.")
    args = parser.parse_args(argv)

    cases = load_cases(args.data / "cases.jsonl")
    trials = load_fixture(args.data / "trials.json")
    judge: Judge = KeywordJudge()
    if args.judge == "astra":
        by_id = {trial.nct_id: trial for trial in trials}
        paid = [(case.profile, by_id[case.nct_id]) for case in cases]
        paid = [pair for pair in paid if not registry_conflicts(*pair)]
        print(f"{len(paid)} paid requests, roughly ${estimate_cost(paid):.2f}", file=sys.stderr)
        if not args.confirm_cost:
            print("Nothing was sent. Add --confirm-cost to run it.", file=sys.stderr)
            return 2
        try:
            judge = AstraJudge(cache_dir=Path("data/astra_cache"))
        except openai.OpenAIError as exc:
            print(f"Cannot start: {exc}", file=sys.stderr)
            return 1

    try:
        report = evaluate(cases, trials, judge)
    except openai.AuthenticationError:
        print("OpenAI rejected the API key.", file=sys.stderr)
        return 1
    if isinstance(judge, AstraJudge):
        report["spent_usd"] = round(judge.spent, 2)
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0
