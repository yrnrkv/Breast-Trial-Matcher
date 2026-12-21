"""Turn a judge's criterion verdicts into a checked, ranked trial match.

A judge proposes verdicts. This module trusts none of them until the citations check out.
The strongest result is "possible". Only a trial team can decide that someone is eligible.
"""

import re
from collections.abc import Iterable
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from .profile import PatientProfile
from .registry import Location
from .trials import Trial

type Verdict = Literal["satisfied", "violated", "uncertain"]

ASIA = {
    "Bangladesh", "Brunei", "Cambodia", "China", "Hong Kong", "India", "Indonesia", "Japan",
    "Kazakhstan", "Kyrgyzstan", "Laos", "Macau", "Malaysia", "Mongolia", "Myanmar", "Nepal",
    "Pakistan", "Philippines", "Singapore", "South Korea", "Sri Lanka", "Taiwan", "Thailand",
    "Uzbekistan", "Vietnam",
}  # fmt: skip


class Judgement(BaseModel):
    """One proposed verdict. This is also the JSON schema the language model must fill."""

    ordinal: int
    verdict: Verdict = Field(
        description="satisfied: this rule does not block the patient. violated: it does. "
        "For an exclusion, violated means the patient has the excluded feature."
    )
    evidence_quote: str = Field(description="Exact text copied from this criterion.")
    patient_fields: list[str] = Field(description="Profile fields that support the verdict.")
    reason: str = Field(description="One short sentence.")


class Judge(Protocol):
    name: str

    def judge(self, profile: PatientProfile, trial: Trial) -> list[Judgement]: ...


class JudgeError(RuntimeError):
    """The judge gave no usable answer. The trial goes to human review."""


class CheckedCriterion(BaseModel):
    ordinal: int
    section: str
    parent_ordinal: int | None
    criterion: str
    verdict: Verdict
    evidence_quote: str
    start_offset: int
    end_offset: int
    patient_fields: list[str]
    reason: str
    review_reasons: list[str]


class TrialMatch(BaseModel):
    nct_id: str
    title: str
    url: str
    patient_id: str
    judge: str
    status: Literal["possible", "ruled_out"]
    needs_human_review: bool
    ruled_out_by: list[str]
    criteria: list[CheckedCriterion]
    sites: list[Location]
    region: Literal["Hong Kong", "Asia", "Elsewhere", "No recruiting site"]


def _years(value: str | None) -> float | None:
    match = re.fullmatch(r"(\d+)\s+(year|month|week|day)s?", (value or "").strip(), re.I)
    if not match:
        return None
    per_year = {"year": 1, "month": 12, "week": 52, "day": 365}[match[2].lower()]
    return int(match[1]) / per_year


def registry_conflicts(profile: PatientProfile, trial: Trial) -> list[str]:
    """Free checks on structured fields, run before any judge."""
    problems = []
    low, high = _years(trial.minimum_age), _years(trial.maximum_age)
    if low is not None and profile.age < low:
        problems.append(f"Age {profile.age} is below the registry minimum of {trial.minimum_age}")
    if high is not None and profile.age > high:
        problems.append(f"Age {profile.age} is above the registry maximum of {trial.maximum_age}")
    if trial.sex in ("FEMALE", "MALE") and trial.sex != profile.sex:
        problems.append(f"The registry limits this trial to sex {trial.sex}")
    return problems


def _check(profile: PatientProfile, trial: Trial, proposed: list[Judgement]) -> list:
    by_ordinal: dict[int, Judgement] = {}
    duplicated = set()
    for item in proposed:
        if item.ordinal in by_ordinal:
            duplicated.add(item.ordinal)
        by_ordinal[item.ordinal] = item

    known = profile.known_fields()
    checked = []
    for source in trial.criteria:
        flags = list(source.review_reasons)
        answer = by_ordinal.get(source.ordinal)
        quote, fields, reason, verdict = "", [], "No verdict was returned.", "uncertain"
        if answer is None:
            flags.append("missing_verdict")
        elif source.ordinal in duplicated:
            flags.append("conflicting_verdicts")
            reason = "The judge answered this criterion more than once."
        else:
            quote, fields = answer.evidence_quote.strip(), answer.patient_fields
            reason, verdict = answer.reason, answer.verdict
            if not quote or quote not in source.quote:
                flags.append("invalid_citation")
                quote, verdict = "", "uncertain"
            if verdict != "uncertain" and (not fields or not set(fields) <= known):
                flags.append("unsupported_by_profile")
                verdict = "uncertain"
            if verdict == "violated" and source.section == "unknown":
                flags.append("unknown_polarity")
                verdict = "uncertain"
        start = source.start + source.quote.find(quote) if quote else source.start
        checked.append(
            CheckedCriterion(
                ordinal=source.ordinal,
                section=source.section,
                parent_ordinal=source.parent_ordinal,
                criterion=source.quote,
                verdict=verdict,
                evidence_quote=quote,
                start_offset=start,
                end_offset=start + len(quote) if quote else source.end,
                patient_fields=fields,
                reason=reason,
                review_reasons=flags,
            )
        )

    # A group cannot be clear of an exclusion that one of its own members triggers.
    parents = {item.ordinal: item for item in checked}
    for item in reversed(checked):
        parent = parents.get(item.parent_ordinal)
        if (
            parent
            and item.section == "exclusion"
            and item.verdict != "satisfied"
            and parent.verdict == "satisfied"
        ):
            parent.verdict = "uncertain"
            parent.review_reasons.append("inconsistent_group")
    return checked


def recruiting_sites(trial: Trial) -> list[Location]:
    """Recruiting sites only, Hong Kong first and then the rest of Asia."""
    sites = [site for site in trial.locations if site.status == "RECRUITING"]
    return sorted(sites, key=_site_rank)


def _site_rank(site: Location) -> int:
    if "Hong Kong" in (site.country, site.city):
        return 0
    return 1 if site.country in ASIA else 2


def match_trial(profile: PatientProfile, trial: Trial, judge: Judge) -> TrialMatch:
    conflicts = registry_conflicts(profile, trial)
    checked: list[CheckedCriterion] = []
    failed = False
    if not conflicts:
        try:
            proposed = judge.judge(profile, trial)
        except JudgeError:
            proposed, failed = [], True
        checked = _check(profile, trial, proposed)
        # Only top-level items decide. A nested item may be one of several alternatives.
        conflicts = [
            item.criterion
            for item in checked
            if item.parent_ordinal is None and item.verdict == "violated"
        ]
    sites = recruiting_sites(trial)
    regions = ("Hong Kong", "Asia", "Elsewhere")
    return TrialMatch(
        nct_id=trial.nct_id,
        title=trial.title,
        url=trial.url,
        patient_id=profile.patient_id,
        judge=judge.name,
        status="ruled_out" if conflicts else "possible",
        needs_human_review=not conflicts
        and (failed or not checked or any(item.verdict == "uncertain" for item in checked)),
        ruled_out_by=conflicts,
        criteria=checked,
        sites=sites,
        region=regions[_site_rank(sites[0])] if sites else "No recruiting site",
    )


def _uncertain(match: TrialMatch) -> int:
    return sum(item.verdict == "uncertain" for item in match.criteria)


def rank(matches: Iterable[TrialMatch]) -> list[TrialMatch]:
    """Possible trials first, then nearest region, then fewest open questions."""
    order = ["Hong Kong", "Asia", "Elsewhere", "No recruiting site"]
    return sorted(
        matches,
        key=lambda m: (m.status != "possible", order.index(m.region), _uncertain(m), m.nct_id),
    )


def shortlist(profile: PatientProfile, trials: Iterable[Trial], limit: int) -> list[Trial]:
    """Choose which trials are worth judging, using free registry fields only."""
    candidates = [
        trial
        for trial in trials
        if not registry_conflicts(profile, trial)
        and any("breast" in text.lower() for text in [trial.title, *trial.conditions])
    ]

    def key(trial: Trial) -> tuple[int, str]:
        sites = recruiting_sites(trial)
        return (_site_rank(sites[0]) if sites else 3, trial.nct_id)

    return sorted(candidates, key=key)[:limit]
