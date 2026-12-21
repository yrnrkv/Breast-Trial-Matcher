"""Reproducible offline comparisons and safety checks for the paid CLI."""

import json
from pathlib import Path

import pytest

from trial_matcher import evaluate as ev
from trial_matcher.matcher import JudgeError
from trial_matcher.rules import RulesJudge
from trial_matcher.trials import load_fixture

DATA = Path(__file__).parents[1] / "evals"


def test_rules_report_is_reproducible_and_excludes_unlabelled_items():
    cases = ev.load_cases(DATA / "cases.jsonl")
    trials = load_fixture(DATA / "trials.json")
    report = ev.evaluate(cases, trials, RulesJudge())
    assert report == json.loads((DATA / "rules_report.json").read_text())
    types = report["criterion_types"]
    assert "other" not in types
    assert sum(group["labelled"] for group in types.values()) == sum(len(c.criteria) for c in cases)
    assert sum(group["errors"] for group in types.values()) == len(report["criterion_errors"])
    assert report["always_possible"] == {"precision": 0.42, "recall": 1.0, "f1": 0.592}


@pytest.mark.parametrize("engine", ["astra", "cascade"])
def test_preview_is_limited_and_free(engine, capsys, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("A cost preview must never construct a paid client")

    monkeypatch.setattr(ev, "AstraJudge", forbidden)
    monkeypatch.setattr(ev, "CascadeJudge", forbidden)
    assert ev.main(["--judge", engine, "--limit", "2"]) == 2
    assert "2 pairs before caching" in capsys.readouterr().err


def test_replay_selects_only_named_cases(capsys):
    assert ev.main(["--case-id", "SYN-C02", "--case-id", "SYN-E10"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["cases"] == 2
    assert [row["patient_id"] for row in report["errors"]] == ["SYN-C02", "SYN-E10"]
    with pytest.raises(SystemExit):
        ev.main(["--case-id", "not-a-case"])


def test_api_failure_cannot_inflate_possible_recall(monkeypatch, tmp_path, capsys):
    class FailingJudge:
        name = "offline-failure"
        failures = 0

        def __init__(self, cache_dir):
            pass

        def judge(self, profile, trial):
            self.failures += 1
            if self.failures > 1:
                pytest.fail("Repeated a failed request")
            raise JudgeError("private diagnostic")

    monkeypatch.setattr(ev, "AstraJudge", FailingJudge)
    target = tmp_path / "report.json"
    assert ev.main(["--judge", "astra", "--confirm-cost", "--output", str(target)]) == 1
    assert not target.exists()
    logs = capsys.readouterr()
    assert "private diagnostic" not in logs.err and not logs.out


def test_every_offline_quote_resolves_to_its_original_source():
    trials = {trial.nct_id: trial for trial in load_fixture(DATA / "trials.json")}
    cases = ev.load_cases(DATA / "cases.jsonl")
    for judge in (ev.KeywordJudge(), RulesJudge()):
        checked = 0
        for case in cases:
            trial = trials[case.nct_id]
            match = ev.match_trial(case.profile, trial, judge)
            for item in match.criteria:
                assert item.evidence_quote
                source = trial.eligibility_text[item.start_offset : item.end_offset]
                assert source == item.evidence_quote
                checked += 1
        assert checked == 988  # Two registry age conflicts bypass the judge.
