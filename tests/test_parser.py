"""Invented registry text exercises source fidelity and conservative segmentation."""

import pytest

from trial_matcher.parser import parse_eligibility


@pytest.mark.parametrize(
    "source", [None, "", " \r\n\t", "Inclusion Criteria:\nExclusion Criteria:"]
)
def test_missing_or_empty_criteria_require_review(source: str | None) -> None:
    result = parse_eligibility(source)
    assert not result.items
    assert result.review_reasons


@pytest.mark.parametrize("marker", ["*", "-", "•", "1.", "1)"])
def test_list_markers_are_outside_the_quote(marker: str) -> None:
    source = f"Inclusion Criteria:\n{marker}   Age ≥ 18 years.  \nExclusion Criteria:\n- Prior X."
    first, second = parse_eligibility(source).items
    assert first.quote == "Age ≥ 18 years."
    assert second.quote == "Prior X."
    for item in (first, second):
        assert item.quote == source[item.start : item.end]
        assert item.parent_ordinal is None


def test_exact_spans_survive_wrapping_unicode_and_duplicate_items() -> None:
    wrapped = "HER2-negative disease with\r\n  a lesion ≥\u00a01.5 cm."
    repeated = "Prior treatment with agent X."
    source = (
        f"INCLUSION CRITERIA:\r\n* {wrapped}\r\n"
        f"* {repeated}\r\n\r\nExclusion criteria:\r\n* {repeated}"
    )
    result = parse_eligibility(source)
    assert [item.ordinal for item in result.items] == [1, 2, 3]
    assert [item.section for item in result.items] == ["inclusion", "inclusion", "exclusion"]
    assert [item.quote for item in result.items] == [wrapped, repeated, repeated]
    previous_end = 0
    for item in result.items:
        assert previous_end <= item.start < item.end <= len(source)
        assert source[item.start : item.end] == item.quote
        assert item.heading and item.heading in source[: item.start]
        previous_end = item.end
    assert parse_eligibility(source) == result


def test_section_changes_follow_repeated_and_reordered_headings() -> None:
    source = (
        "Exclusion Criteria:\n- Active infection.\n"
        "Inclusion Criteria:\n- Consent provided.\n"
        "Exclusion Criteria:\n- Previous exposure to agent X."
    )
    items = parse_eligibility(source).items
    assert [item.section for item in items] == ["exclusion", "inclusion", "exclusion"]


def test_unheaded_items_are_retained_without_guessing_section() -> None:
    result = parse_eligibility("* No prior therapy.\n* Age ≥ 21.")
    assert result.review_reasons
    assert [item.quote for item in result.items] == ["No prior therapy.", "Age ≥ 21."]
    for item in result.items:
        assert item.section == "unknown"
        assert item.heading is None
        assert item.review_reasons


def test_unmarked_prose_is_preserved_for_review() -> None:
    paragraph = "Consent is required. A separate form is needed for cohort B."
    source = f"Inclusion Criteria:\n{paragraph}\n\nExclusion Criteria:\n* Prior agent X."
    prose, exclusion = parse_eligibility(source).items
    assert prose.quote == paragraph
    assert prose.section == "inclusion"
    assert prose.review_reasons
    assert exclusion.section == "exclusion"


def test_alternatives_keep_their_parent_and_do_not_capture_following_siblings() -> None:
    source = (
        "Inclusion Criteria:\n"
        "* Any of the following:\n"
        "  * Marker A detected.\n"
        "  * Marker B detected.\n"
        "* Consent provided.\n"
        "Exclusion Criteria:\n"
        "* Active infection."
    )
    parent, first, second, sibling, exclusion = parse_eligibility(source).items
    assert parent.quote == "Any of the following:"
    assert parent.parent_ordinal is None
    assert parent.review_reasons
    assert first.parent_ordinal == second.parent_ordinal == parent.ordinal
    assert first.review_reasons and second.review_reasons
    assert sibling.parent_ordinal is None
    assert exclusion.parent_ordinal is None


def test_compound_item_keeps_logic_and_gets_a_low_priority_note() -> None:
    text = "Prior agent X or agent Y, unless given in cohort A."
    source = f"Inclusion Criteria:\n- Consent provided.\nExclusion Criteria:\n- {text}"
    _, compound = parse_eligibility(source).items
    assert compound.section == "exclusion"
    assert compound.quote == text
    assert compound.notes == ("possible_compound",)
    assert not compound.review_reasons


def test_successive_cohort_labels_do_not_nest_under_each_other() -> None:
    text = (
        "Inclusion Criteria:\n\nGroup A:\n\n* A first item\n\n"
        "OR Group B:\n\n* A separate item\n\nExclusion Criteria:\n* Example"
    )
    a, first, b, separate, exclusion = parse_eligibility(text).items
    assert a.parent_ordinal is b.parent_ordinal is exclusion.parent_ordinal is None
    assert first.parent_ordinal == a.ordinal
    assert separate.parent_ordinal == b.ordinal
    assert all(item.review_reasons for item in (a, first, b, separate))


def test_qualified_heading_and_indented_exception_are_preserved() -> None:
    heading = "Inclusion Criteria specific to group B:"
    body = "Baseline value \\<2.\n\n    Note: Repeat values are allowed."
    text = f"{heading}\n1. {body}\n2. Signed consent.\n**Exclusion Criteria:** Prior X."
    first, second, last = parse_eligibility(text).items
    assert first.quote == body
    assert first.heading == second.heading == heading
    assert "multiline" in first.review_reasons
    assert "qualified_heading" in second.review_reasons
    assert last.section == "exclusion"
    assert last.quote == "Prior X."


def test_unrecognized_heading_stops_section_inheritance() -> None:
    text = (
        "Inclusion Criteria:\n* Written consent.\n"
        "Exclusion Criteria - Cohort A:\n* Prior X.\n"
        "Inclusion and Exclusion Criteria:\n* Study group B.\n"
        "Exclusion Criteria:\n* Prior Y."
    )
    consent, prior_x, label, other, prior_y = parse_eligibility(text).items
    assert consent.section == "inclusion"
    assert prior_x.section == prior_y.section == "exclusion"
    assert "qualified_heading" in prior_x.review_reasons
    assert label.section == other.section == "unknown"
    assert "unknown_section" in other.review_reasons


def test_unindented_alternatives_require_review_until_next_heading() -> None:
    source = (
        "Inclusion Criteria:\n* Any of the following:\n* Marker A.\n* Marker B.\n"
        "Exclusion Criteria:\n* Previous X;"
    )
    intro, a, b, last = parse_eligibility(source).items
    assert all("ambiguous_scope" in i.review_reasons for i in [intro, a, b])
    assert not last.review_reasons


@pytest.mark.parametrize(
    "heading",
    [
        "Procurement Exclusion Criteria",
        "Treatment Exclusion Criteria:",
        "\\*\\*Exclusion Criteria:\\*\\*",
        "Non-inclusion criteria:",
        "Ineligibility criteria:",
        "Participants will be excluded if:",
        "Patients who satisfy any of the following exclusion criteria are NOT eligible:",
    ],
)
def test_unusual_exclusion_headings_never_become_inclusions(heading: str) -> None:
    text = f"Inclusion Criteria:\n\n* Written consent.\n\n{heading}\n\n* HIV infection."
    consent, hiv = parse_eligibility(text).items
    assert (consent.section, hiv.section) == ("inclusion", "exclusion")
    assert hiv.heading == heading
    assert hiv.review_reasons == ("qualified_heading",)


def test_listed_text_that_mentions_criteria_is_not_a_heading() -> None:
    text = "Exclusion Criteria:\n* Not meeting the inclusion criteria\n* Prior X."
    assert [i.section for i in parse_eligibility(text).items] == ["exclusion", "exclusion"]


def test_exclusion_list_nested_inside_inclusion_is_flagged() -> None:
    text = (
        "Inclusion Criteria:\n* Patients are not eligible with any of the following:\n"
        "  * HIV infection.\n* Written consent."
    )
    intro, hiv, consent = parse_eligibility(text).items
    assert "polarity_conflict" in intro.review_reasons
    assert "polarity_conflict" in hiv.review_reasons
    assert "polarity_conflict" not in consent.review_reasons


def test_one_of_introduction_links_unindented_alternatives() -> None:
    text = (
        "Inclusion Criteria:\n\n* Consent.\n* Meets one or more guidelines as described below\n\n"
        "Female breast\n\n* Diagnosed by 50\n\nOR Prostate\n\n* High risk\n\n"
        "Exclusion Criteria:\n\n* Prior X."
    )
    consent, intro, breast, young, prostate, risk, last = parse_eligibility(text).items
    assert intro.child_logic == "any_of"
    assert breast.parent_ordinal == prostate.parent_ordinal == intro.ordinal
    assert young.parent_ordinal == breast.ordinal
    assert risk.parent_ordinal == prostate.ordinal
    assert consent.parent_ordinal is last.parent_ordinal is None
    assert "ambiguous_scope" in breast.review_reasons


@pytest.mark.parametrize(
    ("intro", "logic"),
    [
        ("Any of the following:", "any_of"),
        ("Must meet all of the following criteria:", "all_of"),
        ("Adequate organ function:", None),
    ],
)
def test_stated_child_logic_is_recorded(intro: str, logic: str | None) -> None:
    text = f"Inclusion Criteria:\n* {intro}\n  * A.\n  * B.\nExclusion Criteria:\n* C."
    assert parse_eligibility(text).items[0].child_logic == logic


def test_escaped_and_roman_markers_are_outside_the_quote() -> None:
    text = (
        "Inclusion Criteria:\n\n1\\) Age 18.\n\nii) ECOG 0.\n\nExclusion Criteria:\n\n\\-\n\n* X."
    )
    assert [i.quote for i in parse_eligibility(text).items] == ["Age 18.", "ECOG 0.", "X."]
