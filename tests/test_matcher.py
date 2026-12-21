"""Citation checks, grouping, ranking and the paid-call guards. No network, no cost."""

import asyncio
import json
from pathlib import Path

import httpx
import openai
import pytest
from pydantic import ValidationError

from trial_matcher import evaluate as evaluation
from trial_matcher import match_cli
from trial_matcher.api import app
from trial_matcher.astra import MODEL, AstraJudge
from trial_matcher.baseline import KeywordJudge
from trial_matcher.matcher import Judgement, match_trial, rank, recruiting_sites, shortlist
from trial_matcher.profile import PatientProfile, load_profile
from trial_matcher.registry import Location
from trial_matcher.trials import Trial, load_fixture

ROOT = Path(__file__).parents[1]
TEXT = (
    "Inclusion Criteria:\n* ECOG 0 or 1.\n"
    "Exclusion Criteria:\n* Any of the following:\n  * Prior agent X.\n  * Active infection."
)


def _patient(**changes) -> PatientProfile:
    data = {"patient_id": "T1", "synthetic": True, "age": 50, "sex": "FEMALE", "ecog": 1}
    return PatientProfile(**data | changes)


def _trial(**changes) -> Trial:
    data = {"nct_id": "NCT00000001", "title": "Breast example", "eligibility_text": TEXT}
    return Trial(**data | changes)


def _answer(ordinal: int, verdict: str, quote: str, fields=("ecog",)) -> Judgement:
    return Judgement(
        ordinal=ordinal,
        verdict=verdict,
        evidence_quote=quote,
        patient_fields=list(fields),
        reason="Test.",
    )


GOOD = [
    _answer(1, "satisfied", "ECOG 0 or 1"),
    _answer(2, "satisfied", "Any of the following"),
    _answer(3, "satisfied", "Prior agent X"),
    _answer(4, "satisfied", "Active infection"),
]


class FakeJudge:
    name = "fake"

    def __init__(self, answers: list[Judgement]) -> None:
        self.answers = answers
        self.calls = 0

    def judge(self, profile, trial) -> list[Judgement]:
        self.calls += 1
        return self.answers


def test_valid_citations_are_kept_with_exact_offsets() -> None:
    match = match_trial(_patient(), _trial(), FakeJudge(GOOD))
    assert match.status == "possible" and not match.needs_human_review
    for item in match.criteria:
        assert item.verdict == "satisfied"
        assert TEXT[item.start_offset : item.end_offset] == item.evidence_quote


@pytest.mark.parametrize(
    ("answer", "flag"),
    [
        (_answer(1, "violated", "ECOG 0 only"), "invalid_citation"),
        (_answer(1, "violated", ""), "invalid_citation"),
        (_answer(1, "violated", "ECOG", fields=[]), "unsupported_by_profile"),
        (_answer(1, "violated", "ECOG", fields=["stage"]), "unsupported_by_profile"),
        (_answer(1, "violated", "ECOG", fields=["patient_id"]), "unsupported_by_profile"),
        (_answer(99, "violated", "ECOG"), "missing_verdict"),
    ],
)
def test_an_unsupported_verdict_cannot_rule_a_patient_out(answer: Judgement, flag: str) -> None:
    match = match_trial(_patient(), _trial(), FakeJudge([answer, *GOOD[1:]]))
    assert match.criteria[0].verdict == "uncertain"
    assert flag in match.criteria[0].review_reasons
    assert match.status == "possible" and match.needs_human_review


def test_duplicate_answers_go_to_review() -> None:
    match = match_trial(_patient(), _trial(), FakeJudge([*GOOD, _answer(1, "violated", "ECOG")]))
    assert match.criteria[0].verdict == "uncertain"
    assert "conflicting_verdicts" in match.criteria[0].review_reasons


def test_top_level_violation_rules_out_and_names_the_criterion() -> None:
    answers = [_answer(1, "violated", "ECOG 0 or 1"), *GOOD[1:]]
    match = match_trial(_patient(ecog=3), _trial(), FakeJudge(answers))
    assert match.status == "ruled_out"
    assert match.ruled_out_by == ["ECOG 0 or 1."]


def test_group_that_contradicts_its_own_exclusion_goes_to_review() -> None:
    answers = [*GOOD[:3], _answer(4, "violated", "Active infection")]
    match = match_trial(_patient(), _trial(), FakeJudge(answers))
    assert match.criteria[1].verdict == "uncertain"
    assert "inconsistent_group" in match.criteria[1].review_reasons
    assert match.needs_human_review


def test_unknown_section_never_rules_out() -> None:
    trial = _trial(eligibility_text="* Prior agent X.")
    match = match_trial(_patient(), trial, FakeJudge([_answer(1, "violated", "Prior agent X")]))
    assert match.status == "possible"
    assert "unknown_polarity" in match.criteria[0].review_reasons


@pytest.mark.parametrize("change", [{"minimum_age": "60 Years"}, {"sex": "MALE"}])
def test_registry_conflicts_rule_out_without_calling_the_judge(change: dict) -> None:
    judge = FakeJudge(GOOD)
    match = match_trial(_patient(), _trial(**change), judge)
    assert match.status == "ruled_out" and match.ruled_out_by
    assert judge.calls == 0


def test_hong_kong_then_asia_and_closed_sites_do_not_count() -> None:
    def at(number: int, country: str, status: str = "RECRUITING") -> Trial:
        site = Location(city="X", country=country, status=status)
        return _trial(nct_id=f"NCT{number:08}", locations=[site])

    trials = [
        at(1, "Hong Kong", "COMPLETED"),
        at(2, "France"),
        at(3, "Japan"),
        at(4, "Hong Kong"),
    ]
    matches = rank(match_trial(_patient(), trial, FakeJudge(GOOD)) for trial in trials)
    assert [m.region for m in matches] == ["Hong Kong", "Asia", "Elsewhere", "No recruiting site"]
    assert [t.nct_id[-1] for t in shortlist(_patient(), trials, 2)] == ["4", "3"]
    assert recruiting_sites(trials[0]) == []


def test_profile_must_be_declared_synthetic_and_rejects_unknown_fields() -> None:
    for bad in ({"synthetic": False}, {"hospital_number": "1"}):
        with pytest.raises(ValidationError):
            _patient(**bad)


@pytest.mark.parametrize(
    ("receptors", "subtype"),
    [
        ({"er": "negative", "pr": "negative", "her2": "negative"}, "triple-negative"),
        ({"er": "negative", "her2": "negative"}, None),
        ({"er": "positive"}, None),
        ({"er": "positive", "her2": "negative"}, "HR-positive/HER2-negative"),
        ({"her2": "positive"}, "HER2-positive"),
    ],
)
def test_subtype_needs_every_receptor_it_depends_on(receptors: dict, subtype) -> None:
    assert _patient(**receptors).subtype == subtype


def _astra(reply, tmp_path: Path) -> AstraJudge:
    client = openai.OpenAI(
        api_key="test",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(reply)),
    )
    return AstraJudge(client, tmp_path)


def _response(content: dict, status: str = "completed") -> dict:
    return {
        "id": "r",
        "object": "response",
        "created_at": 0,
        "model": MODEL,
        "status": status,
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "tools": [],
        "output": [
            {
                "id": "m",
                "type": "message",
                "role": "assistant",
                "status": status,
                "content": [content],
            }
        ],
        "usage": {
            "input_tokens": 1000,
            "output_tokens": 1000,
            "total_tokens": 2000,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 0},
        },
    }


def test_astra_sends_a_strict_schema_and_caches_the_answer(tmp_path: Path) -> None:
    requests = []

    def reply(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        text = json.dumps({"judgements": [answer.model_dump() for answer in GOOD]})
        return httpx.Response(
            200, json=_response({"type": "output_text", "text": text, "annotations": []})
        )

    judge = _astra(reply, tmp_path)
    first = match_trial(_patient(), _trial(), judge)
    assert first == match_trial(_patient(), _trial(), judge)
    assert first.status == "possible" and not first.needs_human_review
    (sent,) = requests
    assert sent["model"] == MODEL and sent["store"] is False
    assert sent["text"]["format"]["strict"] is True
    assert "T1" not in sent["input"]
    assert judge.spent == pytest.approx(0.048)


@pytest.mark.parametrize("problem", ["refusal", "server", "incomplete"])
def test_a_failed_astra_call_is_reviewed_and_not_cached(problem: str, tmp_path: Path) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        if problem == "server":
            return httpx.Response(500, json={})
        if problem == "refusal":
            return httpx.Response(200, json=_response({"type": "refusal", "refusal": "No."}))
        cut = {"type": "output_text", "text": '{"judgements": [', "annotations": []}
        return httpx.Response(200, json=_response(cut, "incomplete"))

    match = match_trial(_patient(), _trial(), _astra(reply, tmp_path))
    assert match.status == "possible" and match.needs_human_review
    assert {item.verdict for item in match.criteria} == {"uncertain"}
    assert not list(tmp_path.iterdir())


def test_paid_commands_send_nothing_without_confirmation(monkeypatch, capsys) -> None:
    def forbidden(*args, **kwargs):
        raise AssertionError("A paid client was created")

    monkeypatch.setattr(evaluation, "AstraJudge", forbidden)
    monkeypatch.setattr(match_cli, "AstraJudge", forbidden)
    assert evaluation.main(["--judge", "astra", "--data", str(ROOT / "evals")]) == 2
    patient = next((ROOT / "examples/patients").glob("*.json"))
    trials = str(ROOT / "evals/trials.json")
    assert match_cli.main([str(patient), "--trials", trials, "--judge", "astra"]) == 2
    assert "Nothing was sent" in capsys.readouterr().err


def test_evaluation_labels_resolve_and_baseline_report_is_reproducible() -> None:
    cases = evaluation.load_cases(ROOT / "evals/cases.jsonl")
    trials = load_fixture(ROOT / "evals/trials.json")
    assert len(cases) == len({case.profile.patient_id for case in cases}) == 50
    report = evaluation.evaluate(cases, trials, KeywordJudge())
    saved = json.loads((ROOT / "evals/baseline_report.json").read_text())
    assert json.loads(json.dumps(report)) == saved


def test_every_label_names_one_top_level_criterion() -> None:
    trials = {trial.nct_id: trial for trial in load_fixture(ROOT / "evals/trials.json")}
    for case in evaluation.load_cases(ROOT / "evals/cases.jsonl"):
        for label in case.criteria:
            found = [c for c in trials[case.nct_id].criteria if label.contains in c.quote]
            assert len(found) == 1, (case.profile.patient_id, label.contains)
            assert found[0].parent_ordinal is None
        violated = any(label.verdict == "violated" for label in case.criteria)
        assert not (case.possible and violated)


def test_api_returns_ranked_matches(monkeypatch) -> None:
    monkeypatch.setenv("TRIALS_PATH", str(ROOT / "evals/trials.json"))
    path = sorted((ROOT / "examples/patients").glob("*.json"))[0]

    async def requests():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post("/match", json=load_profile(path).model_dump())
            assert response.status_code == 200
            assert response.json()[0]["judge"] == "keyword-baseline"
            invalid = await client.post("/match", json={"age": 50})
            assert invalid.status_code == 422

    asyncio.run(requests())


def test_demo_runs_with_the_free_judge(monkeypatch) -> None:
    from streamlit.testing.v1 import AppTest

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    page = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
    page.button[0].click().run()
    assert not page.exception
    assert page.expander
