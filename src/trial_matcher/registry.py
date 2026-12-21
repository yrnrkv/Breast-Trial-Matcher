"""Narrow, read-only client for ClinicalTrials.gov API v2."""

import time
from collections.abc import Iterator
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Literal

import httpx
from pydantic import AliasPath, BaseModel, ConfigDict, Field, ValidationError

_API = "https://clinicaltrials.gov/api/v2"
STUDIES_URL = f"{_API}/studies"
QUERY = {
    "query.cond": "breast cancer",
    "filter.overallStatus": "RECRUITING",
    "filter.advanced": "AREA[StudyType]INTERVENTIONAL",
    "format": "json",
    "markupFormat": "markdown",
    # Select individual location fields. The full Location branch includes contacts.
    "fields": (
        "NCTId,BriefTitle,OverallStatus,LastUpdatePostDate,Condition,StudyType,Phase,"
        "DesignPrimaryPurpose,EligibilityCriteria,MinimumAge,MaximumAge,Sex,"
        "LocationFacility,LocationStatus,LocationCity,LocationState,LocationCountry"
    ),
}


class RegistryError(RuntimeError):
    """A failed request or an inconsistent registry response."""


class Location(BaseModel):
    """The study's overall status does not establish recruitment at this site."""

    facility: str | None = None
    status: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None


def _path(module: str, *fields: str) -> AliasPath:
    return AliasPath("protocolSection", module + "Module", *fields)


class Study(BaseModel):
    """Flatten the protocol fields needed for search and source attribution."""

    model_config = ConfigDict(validate_by_name=True)

    nct_id: str = Field(validation_alias=_path("identification", "nctId"), pattern=r"^NCT[0-9]{8}$")
    brief_title: str = Field(validation_alias=_path("identification", "briefTitle"), min_length=1)
    overall_status: Literal["RECRUITING"] = Field(validation_alias=_path("status", "overallStatus"))
    last_update: str | None = Field(
        None, validation_alias=_path("status", "lastUpdatePostDateStruct", "date")
    )
    conditions: list[str] = Field(
        default_factory=list, validation_alias=_path("conditions", "conditions")
    )
    study_type: Literal["INTERVENTIONAL"] = Field(validation_alias=_path("design", "studyType"))
    phases: list[str] = Field(default_factory=list, validation_alias=_path("design", "phases"))
    primary_purpose: str | None = Field(
        None, validation_alias=_path("design", "designInfo", "primaryPurpose")
    )
    eligibility_text: str | None = Field(
        None, validation_alias=_path("eligibility", "eligibilityCriteria")
    )
    minimum_age: str | None = Field(None, validation_alias=_path("eligibility", "minimumAge"))
    maximum_age: str | None = Field(None, validation_alias=_path("eligibility", "maximumAge"))
    sex: str | None = Field(None, validation_alias=_path("eligibility", "sex"))
    locations: list[Location] = Field(
        default_factory=list, validation_alias=_path("contactsLocations", "locations")
    )


class _Page(BaseModel):
    studies: list[Study]
    next_token: str | None = Field(None, alias="nextPageToken", min_length=1)
    total: int | None = Field(None, alias="totalCount", ge=0)


class _Version(BaseModel):
    timestamp: str = Field(alias="dataTimestamp", min_length=1)


def _delay(retry_after: str | None, attempt: int) -> float:
    """Accept Retry-After in seconds or HTTP date form, with exponential fallback."""
    fallback = 2**attempt
    if not retry_after:
        return fallback
    try:
        if retry_after.isdecimal():
            return int(retry_after)
        deadline = parsedate_to_datetime(retry_after)
        return max(0.0, (deadline - datetime.now(UTC)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return fallback


def _fetch[T: BaseModel](
    client: httpx.Client, url: str, model: type[T], params: dict[str, str] | None = None
) -> T:
    for attempt in range(3):
        retry_after = None
        try:
            response = client.get(url, params=params, timeout=httpx.Timeout(30, connect=10))
        except (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError):
            problem = "network error"
        except httpx.HTTPError:
            raise RegistryError("Registry request failed") from None
        else:
            if response.is_success:
                try:
                    return model.model_validate_json(response.content, strict=True)
                except ValidationError:
                    raise RegistryError(f"Invalid registry response from {url}") from None
            problem = f"HTTP {response.status_code}"
            if response.status_code != 429 and not response.is_server_error:
                raise RegistryError(f"Registry request failed ({problem})")
            retry_after = response.headers.get("Retry-After")

        delay = _delay(retry_after, attempt)
        if attempt == 2 or delay > 60:
            break
        time.sleep(delay)
    raise RegistryError(f"Registry unavailable ({problem}). Try again later.")


def get_data_timestamp(client: httpx.Client) -> str:
    """Return the registry's data refresh timestamp, distinct from local fetch time."""
    return _fetch(client, f"{_API}/version", _Version).timestamp


def iter_studies(
    client: httpx.Client, *, limit: int | None = None, page_size: int = 100
) -> Iterator[Study]:
    """Yield unique studies. A failed or truncated sync must not replace a good cache."""
    if limit is not None and limit < 1:
        raise ValueError("limit must be positive")
    if not 1 <= page_size <= 1000:
        raise ValueError("page_size must be between 1 and 1000")

    params = {**QUERY, "countTotal": "true"}
    tokens: set[str] = set()
    ids: set[str] = set()
    expected = None
    while True:
        size = min(page_size, limit - len(ids)) if limit is not None else page_size
        params["pageSize"] = str(size)
        page = _fetch(client, STUDIES_URL, _Page, params)
        if not tokens and page.total is not None:
            expected = min(limit, page.total) if limit is not None else page.total
        for study in page.studies:
            if study.nct_id in ids:
                raise RegistryError("Duplicate NCT ID in registry response")
            ids.add(study.nct_id)
            yield study
            if len(ids) == limit:
                break
        # A page may be empty even when more records are available.
        if not page.next_token or len(ids) == limit:
            break
        if page.next_token in tokens:
            raise RegistryError("Registry repeated a pagination token")
        tokens.add(page.next_token)
        params["pageToken"] = page.next_token

    if expected is not None and len(ids) != expected:
        raise RegistryError(f"Expected {expected} studies, received {len(ids)}")
