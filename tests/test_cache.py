"""Exercise the path from an invented v2 response through the on-disk cache."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest

from trial_matcher.cache import Snapshot, sync
from trial_matcher.registry import QUERY, STUDIES_URL, RegistryError
from trial_matcher.trials import load_trials

_VERSION = {"dataTimestamp": "2025-01-02T03:04:05"}
_SOURCE = (
    "Inclusion Criteria:\r\n* Any of the following:\r\n"
    "  - Marker A present.\r\n  - Marker B present.\r\n"
    "Exclusion Criteria:\r\n* Value ≥ 2.5."
)


def _study(num: int, text: str | None = _SOURCE) -> dict:
    protocol = {
        "identificationModule": {"nctId": f"NCT{num:08}", "briefTitle": "Fictional example"},
        "designModule": {
            "studyType": "INTERVENTIONAL",
            "designInfo": {"primaryPurpose": "SUPPORTIVE_CARE"},
        },
        "statusModule": {"overallStatus": "RECRUITING"},
        "conditionsModule": {"conditions": ["Breast Cancer", "Example condition"]},
        "contactsLocationsModule": {
            "locations": [
                {"city": "Hong Kong", "country": "China", "status": "NOT_YET_RECRUITING"},
                {"city": "Melbourne", "country": "Australia"},
            ]
        },
    }
    if text is not None:
        protocol["eligibilityModule"] = {"eligibilityCriteria": text}
    return {"protocolSection": protocol}


def _run(directory: Path, *responses: dict, limit: int | None = None) -> Snapshot:
    pages = iter((_VERSION, *responses, _VERSION))

    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=next(pages))

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        return sync(client, cache_dir=directory, limit=limit)


def test_full_snapshot_has_exact_evidence_sites_and_provenance(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        {"studies": [_study(1)], "nextPageToken": "last", "totalCount": 2},
        {"studies": [_study(2, None)]},
    )
    assert (result.studies, result.locations, result.criteria) == (2, 4, 4)
    assert (result.flagged_studies, result.flagged_items) == (1, 3)
    with closing(sqlite3.connect(result.path)) as db:
        db.row_factory = sqlite3.Row
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        meta = db.execute("SELECT * FROM snapshot").fetchone()
        assert meta["source_url"] == STUDIES_URL
        assert json.loads(meta["query_json"]) == QUERY
        assert meta["requested_limit"] is None
        assert meta["registry_timestamp"] == _VERSION["dataTimestamp"]
        assert datetime.fromisoformat(meta["fetched_at_utc"]).utcoffset() == timedelta(0)

        trial = db.execute("SELECT * FROM studies WHERE nct_id='NCT00000001'").fetchone()
        assert trial["registry_url"] == "https://clinicaltrials.gov/study/NCT00000001"
        assert trial["primary_purpose"] == "SUPPORTIVE_CARE"
        assert json.loads(trial["conditions_json"]) == ["Breast Cancer", "Example condition"]
        assert trial["eligibility_text"] == _SOURCE
        sites = db.execute(
            "SELECT city, status FROM locations WHERE nct_id=? ORDER BY ordinal", (trial["nct_id"],)
        )
        assert [tuple(row) for row in sites] == [
            ("Hong Kong", "NOT_YET_RECRUITING"),
            ("Melbourne", None),
        ]

        items = list(db.execute("SELECT * FROM criteria ORDER BY ordinal"))
        assert [row["parent_ordinal"] for row in items] == [None, 1, 1, None]
        for row in items:
            assert _SOURCE[row["start_offset"] : row["end_offset"]] == row["quote"]
        queue = list(db.execute("SELECT * FROM review_queue ORDER BY nct_id, ordinal"))
        assert len(queue) == 4
        assert queue[-1]["ordinal"] is None and queue[-1]["nct_id"] == "NCT00000002"
        assert "missing_eligibility" in json.loads(queue[-1]["review_reasons"])


def test_refresh_replaces_stale_rows_and_keeps_sample_separate(tmp_path: Path) -> None:
    full = _run(tmp_path, {"studies": [_study(1), _study(2)]})
    sample = _run(tmp_path, {"studies": [_study(3)]}, limit=1)
    assert full.path != sample.path
    second = _run(tmp_path, {"studies": [_study(2)]})
    assert full.path == second.path
    with closing(sqlite3.connect(full.path)) as db:
        assert db.execute("SELECT nct_id FROM studies").fetchall() == [("NCT00000002",)]
        assert db.execute("SELECT COUNT(*) FROM criteria").fetchone()[0] == 4
        assert db.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 2
    with closing(sqlite3.connect(sample.path)) as db:
        assert db.execute("SELECT nct_id FROM studies").fetchone()[0] == "NCT00000003"
        assert db.execute("SELECT requested_limit FROM snapshot").fetchone()[0] == 1


@pytest.mark.parametrize(
    "responses",
    [
        ({"studies": []},),
        ({"studies": [_study(2)], "nextPageToken": "go"}, {"bad": True}),
        ({"studies": [_study(2)]}, {"dataTimestamp": "2025-01-03T03:04:05"}),
    ],
    ids=["empty", "malformed-second-page", "registry-changed"],
)
def test_failed_refresh_leaves_previous_cache_untouched(tmp_path, responses) -> None:
    path = _run(tmp_path, {"studies": [_study(1)]}).path
    before = path.read_bytes()
    with pytest.raises(RegistryError):
        _run(tmp_path, *responses)
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]


def test_snapshot_loads_for_matching(tmp_path: Path) -> None:
    path = _run(tmp_path, {"studies": [_study(1)]}).path
    (trial,) = load_trials(path)
    assert trial.eligibility_text == _SOURCE
    assert [site.city for site in trial.locations] == ["Hong Kong", "Melbourne"]
    assert len(trial.criteria) == 4
    with pytest.raises(FileNotFoundError):
        load_trials(tmp_path / "missing.sqlite3")
