"""Keyword baseline. Deliberately simple: the evaluation needs something to beat."""

import re

from .matcher import Judgement
from .profile import PatientProfile
from .trials import Trial

_SUBTYPES = {
    "HER2-positive": r"her2[- ]?(?:positive|\+)|receptor-type 2 positive",
    "HR-positive/HER2-negative": r"(?:hr|er|hormone receptor)[- ]?(?:positive|\+)",
    "triple-negative": r"triple[- ]negative|\btnbc\b",
}


def _terms(profile: PatientProfile) -> dict[str, str]:
    """Map each search term to the profile field it came from."""
    terms = {}
    for field in ("prior_treatments", "comorbidities", "prior_cancers", "allergies"):
        for value in getattr(profile, field) or []:
            terms[value.lower()] = field
    for gene, finding in (profile.mutations or {}).items():
        if finding == "positive":
            terms[gene.lower()] = "mutations"
    if profile.stage == "IV":
        terms["metasta"] = "stage"
    if profile.histology:
        terms[profile.histology.lower()] = "histology"
    if profile.breast_surgery:
        terms[profile.breast_surgery.lower()] = "breast_surgery"
    return terms


class KeywordJudge:
    name = "keyword-baseline"

    def judge(self, profile: PatientProfile, trial: Trial) -> list[Judgement]:
        terms = _terms(profile)
        answers = []
        for item in trial.criteria:
            text = item.quote.lower()
            named = [name for name, pattern in _SUBTYPES.items() if re.search(pattern, text)]
            verdict, fields, reason = "uncertain", [], "No keyword matched."
            if named and profile.subtype:
                hit = profile.subtype in named
                verdict = "satisfied" if hit == (item.section == "inclusion") else "violated"
                fields = ["her2"]
                reason = f"Subtype keyword: {', '.join(named)}."
            elif hits := [term for term in terms if term in text]:
                verdict = "violated" if item.section == "exclusion" else "satisfied"
                fields = sorted({terms[term] for term in hits})
                reason = f"Keyword: {', '.join(hits)}."
            answers.append(
                Judgement(
                    ordinal=item.ordinal,
                    verdict=verdict,
                    evidence_quote=item.quote,
                    patient_fields=fields,
                    reason=reason,
                )
            )
        return answers
