"""Offline regression tests independent of the frozen cases and their labels."""

import pytest

from trial_matcher.matcher import match_trial
from trial_matcher.profile import PatientProfile
from trial_matcher.rules import RulesJudge
from trial_matcher.trials import Trial


def _check(rule: str, expected: str, section="Inclusion", **facts):
    source = f"{section} Criteria:\n* {rule}"
    trial = Trial(nct_id="NCT00000001", title="Example", eligibility_text=source)
    fields = dict(patient_id="Test", synthetic=True, age=53, sex="FEMALE") | facts
    match = match_trial(PatientProfile(**fields), trial, RulesJudge())
    (item,) = match.criteria
    assert item.verdict == expected
    assert source[item.start_offset : item.end_offset] == item.evidence_quote == rule


def test_specialised_exclusions_require_specific_evidence():
    _check(
        "Known intolerance or hypersensitivity to agent X.",
        "uncertain",
        "Exclusion",
        prior_treatments=["agent X"],
    )
    _check(
        "Presence of untreated or active central nervous system metastases.",
        "uncertain",
        "Exclusion",
        stage="IV",
        metastatic_sites=["bone"],
    )
    _check(
        "Tumor antigen assessment. For TNBC, other tests may be done.", "uncertain", her2="positive"
    )


def test_gene_list_checks_every_gene_and_preserves_partial_unknown():
    for findings, expected in [
        ({"ABC": "positive"}, "violated"),
        ({"DEF": "positive"}, "violated"),
        ({"GHI": "positive"}, "violated"),
        ({"ABC": "negative"}, "uncertain"),
        (dict.fromkeys(("ABC", "DEF", "GHI"), "negative"), "satisfied"),
    ]:
        _check("ABC, DEF or GHI gene mutation.", expected, "Exclusion", mutations=findings)


@pytest.mark.parametrize(
    ("value", "expected"), [(29.9, "satisfied"), (30, "violated"), (31, "violated")]
)
def test_strict_size_boundary_with_unit_conversion(value, expected):
    _check("Pathologic tumor size < 3 cm", expected, tnm="pT2", tumor_size_mm=value)
    _check("Pathologic tumor size < 3 cm", "uncertain", tnm="cT2", tumor_size_mm=value)


def test_age_and_performance_thresholds_preserve_missing_context():
    _check("Females at least 60 years with a confirmed diagnosis.", "violated")
    _check("Females at least 60 years or postmenopausal.", "uncertain")
    _check("ECOG 0 or 1", "uncertain")
    _check("ECOG 0 or 1", "violated", ecog=2)
    _check("ECOG 0 or 2", "uncertain", ecog=1)
    _check("LVEF ≥ 45% and no uncontrolled cardiac arrhythmia.", "uncertain", lvef_percent=50)
    _check("LVEF ≥ 45% and no uncontrolled cardiac arrhythmia.", "violated", lvef_percent=40)


def test_distant_disease_and_cns_disease_are_distinct():
    facts = {"stage": "IV", "metastatic_sites": ["liver"]}
    _check("Distant metastasis.", "violated", "Exclusion", **facts)
    _check(
        "Presence of untreated or active central nervous system metastases.",
        "uncertain",
        "Exclusion",
        **facts,
    )
