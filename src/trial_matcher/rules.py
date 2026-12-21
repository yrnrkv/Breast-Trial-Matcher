"""Small offline comparator with explicit evidence requirements.

Only recognise narrow language patterns. Never infer an allergy from treatment,
a CNS site from stage, or receptor eligibility from an optional testing clause.
"""

import re

from .matcher import Judgement, Verdict
from .parser import Criterion
from .profile import PatientProfile
from .trials import Trial

type Decision = tuple[Verdict, list[str], str]
_OPEN: Decision = ("uncertain", [], "Check the clinical context and missing details.")
_SHAPE = {"ambiguous_scope", "polarity_conflict", "unknown_section", "qualified_heading"}


def _decide(ok: bool, field: str, reason: str) -> Decision:
    return ("satisfied" if ok else "violated", [field], reason)


def _subtype(p: PatientProfile, text: str, exclusion: bool) -> Decision | None:
    if text.startswith("disease subtype:"):
        if not re.fullmatch(
            r"disease subtype: her2-positive breast cancer or triple-negative breast cancer"
            r"(?: \(tnbc\))?",
            text,
        ):
            return _OPEN
        allowed = {"HER2-positive", "triple-negative"}
    elif text in {"triple-negative breast cancer", "triple-negative breast cancers", "tnbc"}:
        allowed = {"triple-negative"}
    elif text.startswith("histologically confirmed triple-negative phenotype:"):
        if p.subtype == "triple-negative":
            # The protocol may require a particular assay or confirmatory testing.
            return _OPEN
        allowed = {"triple-negative"}
    elif text in {
        "her2-positive breast cancer",
        "human epidermal growth factor receptor-type 2 positive (her2+)",
    }:
        allowed = {"HER2-positive"}
    else:
        return None
    if not p.subtype:
        return _OPEN
    fields = [k for k in ("er", "pr", "her2") if getattr(p, k) is not None]
    ok = (p.subtype in allowed) != exclusion
    return ("satisfied" if ok else "violated", fields, f"Reported subtype is {p.subtype}.")


def _inclusion(p: PatientProfile, text: str) -> Decision:
    age = re.match(r"(?:females?|women|patients?) (?:aged? )?(?:at least|≥)\s*(\d+) years\b", text)
    if age and p.age < int(age[1]) and not re.search(r"\b(?:or|except|unless)\b", text):
        return _decide(False, "age", f"Age {p.age} is below the written minimum of {age[1]}.")
    ecog = re.fullmatch(
        r"(?:eastern cooperative oncology group \()?ecog\)?(?: performance status)? "
        r"(\d)\s*(?:-|or)\s*(\d)",
        text,
    )
    if ecog and p.ecog is not None and (" or " not in text or int(ecog[2]) - int(ecog[1]) == 1):
        return _decide(
            int(ecog[1]) <= p.ecog <= int(ecog[2]), "ecog", f"Reported ECOG is {p.ecog}."
        )
    lvef = re.fullmatch(
        r"(?:left ventricular ejection fraction \(lvef\)|lvef) ≥\s*(\d+)%"
        r"( and no uncontrolled cardiac arrhythmia)?",
        text,
    )
    if lvef and p.lvef_percent is not None:
        if p.lvef_percent < int(lvef[1]) or lvef[2] is None:
            return _decide(
                p.lvef_percent >= int(lvef[1]),
                "lvef_percent",
                f"Reported LVEF is {p.lvef_percent:g}%.",
            )
        return ("uncertain", [], "Check arrhythmia status separately from LVEF.")
    size = re.fullmatch(
        r"pathologic tumor size\s*(<|≤)\s*(\d+(?:\.\d+)?)\s*(cm|mm)(?: \([^()]*\))?", text
    )
    if size and p.tumor_size_mm is not None and re.match(r"^y?pT", p.tnm or ""):
        bound = float(size[2]) * (10 if size[3] == "cm" else 1)
        ok = p.tumor_size_mm < bound if size[1] == "<" else p.tumor_size_mm <= bound
        return (
            "satisfied" if ok else "violated",
            ["tumor_size_mm", "tnm"],
            f"Pathologic size {p.tumor_size_mm:g} mm compared with {size[1]} {bound:g} mm.",
        )
    if text == "lymphovascular invasion absent" and p.lymphovascular_invasion:
        return _decide(
            p.lymphovascular_invasion == "absent",
            "lymphovascular_invasion",
            f"Lymphovascular invasion is {p.lymphovascular_invasion}.",
        )
    if text == "breast conserving surgery" and p.breast_surgery:
        surgery = p.breast_surgery.lower().replace("-", " ")
        if surgery in {"breast conserving surgery", "mastectomy"}:
            return _decide(surgery == text, "breast_surgery", f"Procedure recorded as {surgery}.")
    return _OPEN


def _exclusion(p: PatientProfile, text: str) -> Decision:
    if re.match(
        r"(?:presence of )?(?:active, untreated|untreated or active) central nervous system", text
    ):
        finding = (p.cns_metastases or "").lower()
        if re.fullmatch(r"(?:new |active )?untreated (?:brain|cns) metastases", finding):
            return _decide(False, "cns_metastases", "Untreated CNS disease is documented.")
        if finding == "none on mri" and "leptomeningeal" not in text:
            return _decide(True, "cns_metastases", "No CNS metastases reported on MRI.")
        return _OPEN
    if text == "distant metastasis" and p.stage == "IV" and p.metastatic_sites:
        return (
            "violated",
            ["stage", "metastatic_sites"],
            "Stage IV with documented distant sites.",
        )
    if text.startswith("known intolerance or hypersensitivity"):
        # Even an empty allergy list does not establish absence of intolerance.
        return ("uncertain", [], "Prior use alone cannot establish or exclude intolerance.")
    if text == "mastectomy" and (p.breast_surgery or "").lower() == text:
        return _decide(False, "breast_surgery", "Mastectomy is explicitly recorded.")
    if text in {"invasive lobular carcinoma", "inflammatory breast cancer"} and (
        (p.histology or "").lower() == text
    ):
        return _decide(False, "histology", "The recorded diagnosis matches this exclusion.")
    history = {entry.lower() for entry in p.prior_treatments or []}
    if text == "neoadjuvant chemotherapy" and text in history:
        return _decide(False, "prior_treatments", "Neoadjuvant chemotherapy is recorded.")
    prior = re.fullmatch(
        r"previously treated with ([a-z0-9/-]+(?: or [a-z0-9/-]+)*(?: inhibitors)?)", text
    )
    if prior and history.intersection(prior[1].split(" or ")):
        return _decide(False, "prior_treatments", "A named prior therapy matches this exclusion.")
    if re.fullmatch(r"[a-z0-9]+(?:, [a-z0-9]+)* or [a-z0-9]+ gene mutation", text):
        genes = re.split(", | OR ", text.removesuffix(" gene mutation").upper())
        results = [(p.mutations or {}).get(gene) for gene in genes]
        if "positive" in results or all(v == "negative" for v in results):
            return _decide("positive" not in results, "mutations", "Checked reported gene results.")
    return _OPEN


def _assess(p: PatientProfile, item: Criterion) -> Decision:
    if _SHAPE.intersection(item.review_reasons) or item.parent_ordinal is not None:
        return _OPEN
    text = item.quote.lower().replace("\\", "").rstrip(".;")
    exclusion = item.section == "exclusion"
    subtype = _subtype(p, text, exclusion)
    if subtype:
        return subtype
    return _exclusion(p, text) if exclusion else _inclusion(p, text)


class RulesJudge:
    """A transparent, deliberately limited development comparator."""

    name = "structured-rules"

    def judge(self, profile: PatientProfile, trial: Trial) -> list[Judgement]:
        answers = []
        for item in trial.criteria:
            verdict, fields, reason = _assess(profile, item)
            answers.append(
                Judgement(
                    ordinal=item.ordinal,
                    verdict=verdict,
                    patient_fields=fields,
                    reason=reason,
                    evidence_quote=item.quote,
                )
            )
        return answers
