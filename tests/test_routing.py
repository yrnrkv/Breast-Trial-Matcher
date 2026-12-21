"""Offline Responses API tests for routing, token accounting and failure isolation."""

import json
from pathlib import Path

import httpx
import openai
import pytest

from trial_matcher.astra import FIRST_PASS, MODEL, AstraJudge, CascadeJudge
from trial_matcher.matcher import JudgeError, match_trial
from trial_matcher.profile import PatientProfile
from trial_matcher.trials import Trial

PROFILE = PatientProfile(patient_id="Demo", synthetic=True, age=50, sex="FEMALE", ecog=1)
TRIAL = Trial(
    nct_id="NCT00000001",
    title="Synthetic study",
    eligibility_text="Inclusion Criteria:\n* Age over 18.\n* ECOG 0 or 1.",
)


def _reply(body: dict, changes: dict | None = None) -> dict:
    answers = []
    for item in json.loads(body["input"])["criteria"]:
        answer = {
            "ordinal": item["ordinal"],
            "verdict": "satisfied",
            "evidence_quote": item["text"],
            "patient_fields": ["age" if item["ordinal"] == 1 else "ecog"],
            "reason": body["model"],
        }
        if changes and item["ordinal"] == 2:
            answer.update(changes)
        answers.append(answer)
    text = json.dumps({"judgements": answers})
    return {
        "id": "test",
        "object": "response",
        "created_at": 0,
        "model": body["model"],
        "status": "completed",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "annotations": [], "text": text}],
            }
        ],
        "usage": {
            "input_tokens": 1000,
            "input_tokens_details": {"cached_tokens": 200, "cache_write_tokens": 100},
            "output_tokens": 250,
            "output_tokens_details": {"reasoning_tokens": 50},
            "total_tokens": 1250,
        },
    }


def _client(reply) -> openai.OpenAI:
    return openai.OpenAI(
        api_key="test",
        http_client=httpx.Client(transport=httpx.MockTransport(reply)),
    )


def test_straightforward_rules_use_only_the_first_pass(tmp_path: Path) -> None:
    def reply(request):
        body = json.loads(request.content)
        assert body["model"] == FIRST_PASS
        assert body["reasoning"]["effort"] == "low"
        assert body["store"] is False
        return httpx.Response(200, json=_reply(body))

    client = _client(reply)
    judge = CascadeJudge(client, tmp_path)
    first = judge.judge(PROFILE, TRIAL)
    assert len(first) == 2
    assert judge.usage_report()[FIRST_PASS]["calls"] == 1
    assert judge.spent == pytest.approx((700 * 0.10 + 200 * 0.01 + 100 * 0.125 + 250 * 0.5) / 1e6)
    replay = CascadeJudge(client, tmp_path)
    assert replay.judge(PROFILE, TRIAL) == first
    assert replay.spent == 0
    assert replay.usage_report()[FIRST_PASS]["cache_hits"] == 1


@pytest.mark.parametrize(
    "change",
    [
        {"verdict": "uncertain"},
        {"verdict": "violated"},
        {"patient_fields": ["missing"]},
        {"evidence_quote": "Wrong quote"},
        {"ordinal": 99},
    ],
)
def test_review_targets_only_doubtful_items_and_keeps_context(change) -> None:
    def reply(request):
        body = json.loads(request.content)
        if body["model"] == FIRST_PASS:
            return httpx.Response(200, json=_reply(body, change))
        payload = json.loads(body["input"])
        assert [c["ordinal"] for c in payload["criteria"]] == [2]
        assert payload["context_only"] == [[1, "inclusion", "Age over 18."]]
        return httpx.Response(200, json=_reply(body))

    judge = CascadeJudge(_client(reply))
    match = match_trial(PROFILE, TRIAL, judge)
    assert [item.reason for item in match.criteria] == [FIRST_PASS, MODEL]
    assert judge.failures == 0
    assert judge.usage_report()[MODEL] == {
        "calls": 1,
        "cache_hits": 0,
        "criteria_requested": 1,
        "input_tokens": 1000,
        "cached_tokens": 200,
        "cache_write_tokens": 100,
        "output_tokens": 250,
        "reasoning_tokens": 50,
        "spent_usd": pytest.approx((700 * 8 + 200 * 0.40 + 100 * 10 + 250 * 40) / 1e6),
    }


def test_group_and_separate_exception_are_reviewed_together() -> None:
    text = (
        "Inclusion Criteria:\n* Age over 18.\n"
        "Exclusion Criteria:\n* Any of the following:\n  * A.\n  * B.\n"
        "* Prior malignancy within a year.\n* For skin lesions no specific time span applies."
    )
    trial = TRIAL.model_copy(update={"eligibility_text": text})

    def reply(request):
        return httpx.Response(200, json=_reply(json.loads(request.content)))

    judge = CascadeJudge(_client(reply))
    result = judge.judge(PROFILE, trial)
    assert [item.reason for item in result] == [FIRST_PASS, MODEL, MODEL, MODEL, MODEL, MODEL]


@pytest.mark.parametrize("problem", ["server", "no_usage", "incomplete", "bad_ordinals"])
def test_failed_calls_stop_with_redacted_errors_and_no_cache(problem, tmp_path) -> None:
    def reply(request):
        body = json.loads(request.content)
        if problem == "server":
            return httpx.Response(500, json={"error": {"message": "sensitive content"}})
        data = _reply(body, {"ordinal": 1} if problem == "bad_ordinals" else None)
        if problem == "no_usage":
            del data["usage"]
        if problem == "incomplete":
            data["status"] = "incomplete"
            data["output"][0]["content"][0]["text"] = "{"
        return httpx.Response(200, json=data)

    judge = AstraJudge(_client(reply), tmp_path)
    with pytest.raises(JudgeError) as error:
        judge.judge(PROFILE, TRIAL)
    assert "sensitive content" not in str(error.value)
    assert judge.failures == 1
    assert judge.usage_report()[MODEL]["calls"] == 1
    assert not list(tmp_path.iterdir())
    if problem in {"incomplete", "bad_ordinals"}:
        assert judge.spent > 0


def test_full_review_can_reuse_a_cached_astra_call(tmp_path) -> None:
    def reply(request):
        body = json.loads(request.content)
        change = {"verdict": "uncertain"} if body["model"] == FIRST_PASS else {}
        return httpx.Response(200, json=_reply(body, change))

    trial = TRIAL.model_copy(
        update={"eligibility_text": "Exclusion Criteria:\n* Prior X unless Y."}
    )
    client = _client(reply)
    full = AstraJudge(client, tmp_path).judge(PROFILE, trial)
    cascade = CascadeJudge(client, tmp_path)
    assert cascade.judge(PROFILE, trial) == full
    assert cascade.usage_report()[MODEL]["calls"] == 0
    assert cascade.usage_report()[MODEL]["cache_hits"] == 1
    assert cascade.usage_report()[FIRST_PASS]["calls"] == 1
