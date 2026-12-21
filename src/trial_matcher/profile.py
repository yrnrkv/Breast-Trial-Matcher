"""Synthetic patient profile. Never put real patient data in this schema."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

type Receptor = Literal["positive", "negative"]
type Finding = Literal["positive", "negative"]


class PatientProfile(BaseModel):
    """`None` means "not provided". An empty list means "confirmed none"."""

    model_config = ConfigDict(extra="forbid")

    patient_id: str = Field(min_length=1)
    synthetic: Literal[True]  # The schema refuses a record that is not declared fictional.
    age: int = Field(ge=18, le=110)
    sex: Literal["FEMALE", "MALE"]
    city: str | None = None
    country: str | None = None
    languages: list[str] | None = None

    er: Receptor | None = None
    pr: Receptor | None = None
    her2: Receptor | None = None
    receptor_detail: str | None = None
    histology: str | None = None
    stage: Literal["0", "I", "II", "III", "IV"] | None = None
    tnm: str | None = None
    grade: int | None = Field(None, ge=1, le=3)
    tumor_size_mm: float | None = Field(None, gt=0)
    focality: Literal["unifocal", "multifocal"] | None = None
    nodal_status: str | None = None
    lymphovascular_invasion: Literal["present", "absent"] | None = None
    metastatic_sites: list[str] | None = None
    cns_metastases: str | None = None
    measurable_disease: bool | None = None
    mutations: dict[str, Finding] | None = None

    prior_treatments: list[str] | None = None
    treatment_response: str | None = None
    breast_surgery: str | None = None
    surgical_margin_mm: float | None = Field(None, ge=0)

    ecog: int | None = Field(None, ge=0, le=4)
    menopausal_status: Literal["premenopausal", "postmenopausal"] | None = None
    pregnant_or_breastfeeding: bool | None = None
    organ_function: str | None = None
    lvef_percent: float | None = Field(None, gt=0, le=100)
    infections: dict[str, str] | None = None
    comorbidities: list[str] | None = None
    prior_cancers: list[str] | None = None
    allergies: list[str] | None = None

    @property
    def subtype(self) -> str | None:
        """Derive the clinical subtype, or None when a receptor needed for it is missing."""
        if self.her2 == "positive":
            return "HER2-positive"
        if self.her2 is None:
            return None
        if "positive" in (self.er, self.pr):
            return "HR-positive/HER2-negative"
        return "triple-negative" if self.er == self.pr == "negative" else None

    def known_fields(self) -> set[str]:
        """Fields a verdict may cite. Identifiers are not clinical evidence."""
        data = self.model_dump(exclude_none=True)
        return set(data) - {"patient_id", "synthetic"}


def load_profile(path: Path) -> PatientProfile:
    return PatientProfile.model_validate_json(path.read_text(encoding="utf-8"))
