"""Reporting categories for frozen gold anchors. Never used to make predictions."""

from collections import Counter

from .matcher import CheckedCriterion, Verdict

_GROUPS = {
    "biomarkers": (
        "unresectable PIK3CA",
        "triple-negative phenotype",
        "BRCA1, BRCA2",
        "Disease subtype",
        "Tumor antigen",
        "Triple-negative breast cancers",
    ),
    "treatment_history": (
        "Previously treated with fulvestrant",
        "Completed 2 cycles",
        "Prior radiotherapy to the breast",
        "Prior gene-modified",
        "Neoadjuvant chemotherapy",
    ),
    "disease_extent": (
        "only bone metastases",
        "Clinical stage II-III",
        "Presence of untreated or active central",
        "untreated central nervous system",
        "Tumor-negative sentinel node",
    ),
    "pathology": (
        "Inflammatory breast cancer",
        "Invasive lobular carcinoma",
        "On tumor biopsy",
        "Pathologic tumor size",
        "Lymphovascular invasion absent",
    ),
    "surgery_and_margins": (
        "Minimum microscopic margins",
        "Breast conserving surgery",
        "Mastectomy",
    ),
    "performance_and_cardiac": ("ECOG performance status 0 or 1", "Left ventricular"),
    "comorbidities_and_infections": (
        "Coexisting uncontrolled",
        "Negative HIV",
        "Uncontrolled infection",
    ),
    "prior_malignancy": (
        "Any other malignancy",
        "Other type of malignancy",
        "Previous history of breast cancer",
        "Previous malignancy",
    ),
    "demographics_and_language": ("Females at least 50", "Dutch language"),
}
_CATEGORY = {anchor: group for group, anchors in _GROUPS.items() for anchor in anchors}


class Breakdown:
    """Track only the annotated subset, including abstentions as a distinct verdict."""

    def __init__(self) -> None:
        self.counts: dict[str, Counter[str]] = {}
        self.errors: list[dict] = []

    def record(
        self, patient_id: str, anchor: str, expected: Verdict, item: CheckedCriterion
    ) -> None:
        category = _CATEGORY.get(anchor, "other")
        counts = self.counts.setdefault(category, Counter())
        counts["labelled"] += 1
        if item.verdict == expected:
            return
        counts["errors"] += 1
        counts["wrong_uncertain"] += item.verdict == "uncertain"
        self.errors.append(
            {
                "patient_id": patient_id,
                "type": category,
                "ordinal": item.ordinal,
                "criterion": item.criterion,
                "expected": expected,
                "predicted": item.verdict,
            }
        )

    def summary(self) -> dict:
        return {
            group: {key: counts[key] for key in ("labelled", "errors", "wrong_uncertain")}
            for group, counts in sorted(self.counts.items())
        }
