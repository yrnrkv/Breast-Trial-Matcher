"""Offline contract tests for the ClinicalTrials.gov adapter."""

import httpx
import pytest

from trial_matcher.registry import STUDIES_URL, RegistryError, get_data_timestamp, iter_studies


def _record(number: int = 1) -> dict:
    return {
        "protocolSection": {
            "identificationModule": {"nctId": f"NCT{number:08}", "briefTitle": "Example trial"},
            "statusModule": {"overallStatus": "RECRUITING"},
            "designModule": {"studyType": "INTERVENTIONAL"},
        }
    }


def test_query_and_selected_fields() -> None:
    raw = _record()
    protocol = raw["protocolSection"]
    text = "Inclusion Criteria:\r\n* Age ≥ 18 years.\r\n"
    protocol["statusModule"]["lastUpdatePostDateStruct"] = {"date": "2025-01-02"}
    protocol["conditionsModule"] = {"conditions": ["Breast cancer"]}
    protocol["designModule"].update(phases=["PHASE2"], designInfo={"primaryPurpose": "TREATMENT"})
    protocol["eligibilityModule"] = {
        "eligibilityCriteria": text,
        "minimumAge": "18 Years",
        "sex": "ALL",
    }
    protocol["contactsLocationsModule"] = {
        "locations": [{"status": "COMPLETED", "city": "Hong Kong", "contacts": [{"name": "OMIT"}]}]
    }

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.copy_with(query=None) == httpx.URL(STUDIES_URL)
        params = request.url.params
        assert params["query.cond"] == "breast cancer"
        assert params["filter.overallStatus"] == "RECRUITING"
        assert params["filter.advanced"] == "AREA[StudyType]INTERVENTIONAL"
        assert "query.locn" not in params
        assert params["markupFormat"] == "markdown"
        fields = params["fields"].split(",")
        assert {
            "LocationCity",
            "LocationStatus",
            "EligibilityCriteria",
            "DesignPrimaryPurpose",
        } <= set(fields)
        assert "Location" not in fields and all("Contact" not in field for field in fields)
        return httpx.Response(200, json={"studies": [raw]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        (study,) = iter_studies(client)
    assert study.last_update == "2025-01-02"
    assert study.conditions == ["Breast cancer"]
    assert study.phases == ["PHASE2"]
    assert study.primary_purpose == "TREATMENT"
    assert study.eligibility_text == text
    assert (study.minimum_age, study.maximum_age, study.sex) == ("18 Years", None, "ALL")
    assert study.locations[0].city == "Hong Kong"
    assert study.locations[0].status == "COMPLETED"
    assert "OMIT" not in study.model_dump_json()


def test_pagination_allows_empty_pages_and_stops_at_limit() -> None:
    pages = iter(
        [
            {"totalCount": 17, "studies": [_record()], "nextPageToken": "+A=="},
            {"studies": [], "nextPageToken": "B"},
            {"studies": [_record(2)], "nextPageToken": "C"},
        ]
    )
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        requests.append((params.get("pageToken"), params["pageSize"]))
        return httpx.Response(200, json=next(pages))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        studies = list(iter_studies(client, limit=2))
    assert requests == [(None, "2"), ("+A==", "1"), ("B", "1")]
    assert [s.nct_id for s in studies] == ["NCT00000001", "NCT00000002"]
    assert studies[0].eligibility_text is None and studies[0].locations == []


@pytest.mark.parametrize(
    ("page", "message"),
    [
        ({"studies": [], "nextPageToken": "loop"}, "repeated"),
        ({"studies": [_record(), _record()]}, "Duplicate"),
        ({"studies": [_record()], "totalCount": 2}, "Expected 2"),
        ({"unexpected": []}, "Invalid"),
    ],
)
def test_inconsistent_page_aborts_sync(page: dict, message: str) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=page))
    with httpx.Client(transport=transport) as client, pytest.raises(RegistryError, match=message):
        list(iter_studies(client))


@pytest.mark.parametrize(
    ("module", "field", "value"),
    [
        ("identificationModule", "nctId", "bad-id"),
        ("statusModule", "overallStatus", "NOT_YET_RECRUITING"),
        ("designModule", "studyType", "OBSERVATIONAL"),
    ],
)
def test_rejects_unexpected_studies_without_echoing_content(module, field, value) -> None:
    raw = _record()
    raw["protocolSection"][module][field] = value
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"studies": [raw]}))
    with httpx.Client(transport=transport) as client, pytest.raises(RegistryError) as error:
        list(iter_studies(client))
    assert value not in str(error.value)


def test_retry_delay_and_version(monkeypatch: pytest.MonkeyPatch) -> None:
    delays = []
    monkeypatch.setattr("trial_matcher.registry.time.sleep", delays.append)
    responses = iter(
        [
            httpx.Response(429, headers={"Retry-After": "5"}),
            httpx.Response(503, headers={"Retry-After": "invalid"}),
            httpx.Response(200, json={"dataTimestamp": "2025-01-03T08:00:00Z"}),
        ]
    )

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v2/version"
        return next(responses)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert get_data_timestamp(client) == "2025-01-03T08:00:00Z"
    assert delays == [5, 2]


def test_timeout_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    delays = []
    monkeypatch.setattr("trial_matcher.registry.time.sleep", delays.append)

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout")

    with (
        httpx.Client(transport=httpx.MockTransport(timeout)) as client,
        pytest.raises(RegistryError),
    ):
        list(iter_studies(client))
    assert delays == [1, 2]


@pytest.mark.parametrize("status", [400, 429])
def test_bad_request_or_long_retry_after_fails_immediately(status: int) -> None:
    responses = iter([httpx.Response(status, headers={"Retry-After": "3600"})])
    transport = httpx.MockTransport(lambda request: next(responses))
    with (
        httpx.Client(transport=transport) as client,
        pytest.raises(RegistryError, match=str(status)),
    ):
        list(iter_studies(client))
