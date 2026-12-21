# Synthetic label review

Reviewed all 50 rows and 55 labelled criteria in the [frozen cases](../evals/cases.jsonl)
against the [five frozen protocols](../evals/trials.json). Each label resolves to
one top-level item. Two cases have only a registry age exclusion. This is an
engineering consistency audit. Clinical adjudication remains outstanding.
**All labels are unchanged.** Item numbers below follow the parser's one-based ordinals.

## Proposed changes for adjudication

| Case | Source and profile evidence | Proposed action |
| --- | --- | --- |
| SYN-A01 | [NCT07207070](https://clinicaltrials.gov/study/NCT07207070) #2 says “Patients with unresectable PIK3CA-mutated HR-positive HER2-negative recurrent or metastatic breast cancer;”. Stage IV with liver and bone disease establishes metastasis. The record lacks a surgical assessment. | Change satisfied to uncertain unless the sponsor confirms the scope of “unresectable”. Keep possible. See the [NCI definition](https://www.cancer.gov/publications/dictionaries/cancer-terms/def/unresectable). |
| SYN-C01 | [NCT05350722](https://clinicaltrials.gov/study/NCT05350722) #2 says “Females at least 50 years of age with unifocal cT1N0 breast cancer on mammography, ultrasound and MRI.” Age, focality and TNM are present. Those imaging modalities are undocumented. | Change satisfied to uncertain. Keep possible. |
| SYN-D10 | [NCT07486089](https://clinicaltrials.gov/study/NCT07486089) #16 qualifies the exception with “controlled infections may be eligible per investigator”. HBV is controlled, and investigator confirmation is absent. | Prefer uncertain with human review if discretion must be documented. Satisfied is defensible under a no-automatic-block convention. Keep possible. |
| SYN-E04 | [NCT04669873](https://clinicaltrials.gov/study/NCT04669873) #11 says “Minimum microscopic margins of non-cancerous tissue of 2mm (excluding deep margin when in deep fascia)”. The 1 mm margin has no anatomical location. | Change violated to uncertain and ruled out to possible with review, **or** document a non-exempt margin in the synthetic profile and retain the original label. This is the only proposed trial-level change. |

Changing E04 would change prevalence and both reference baselines. Recompute every
comparison on a versioned label set after approval. Keep this release fixed for comparison.

## Checks that do not require a change to the trial outcome

- **Receptor status.** B03 fails the triple-negative definition. B10 has ER 0.5%, PR 0% and HER2 IHC 2+ with negative ISH, which meets [NCT07457359](https://clinicaltrials.gov/study/NCT07457359) #2. D02 has the allowed triple-negative phenotype with reported MUC1. D03 is HR-positive/HER2-negative and fails #2 despite MUC1. E03 fails the explicit triple-negative exclusion.
- **Treatment and timing.** A02 and A09 violate #9 in trial A. [NCI identifies everolimus as an mTOR inhibitor](https://www.cancer.gov/about-cancer/treatment/drugs/everolimus). B02 reports partial response where #4 needs stable or progressive disease after two cycles. D07 is inside the six-month window and D08 is outside it with resolved toxicity. The D profiles claim progression on standard lines without dated line-level histories. Preserve the wording as synthetic assertions and avoid inferring line counts from drug counts.
- **Performance and labs.** B08 reports ECOG 2 against #5 requiring 0 or 1. D04 has LVEF 40% against #10 requiring at least 45%. D09 has no LVEF. D01's cardiac label assumes the explicit empty comorbidity list rules out uncontrolled arrhythmia. Trial B lacks test dates, WBC and the required creatinine or GFR values in the profiles. Trial D #7–9 breaks off comparison operators at bullet boundaries. These organ panels have no gold criterion labels. Keep them open for review and avoid claiming organ-function accuracy.
- **Exceptions.** D05 meets the stated CNS stability and steroid conditions. Soften its rationale to “may be eligible” pending review. E07 remains excluded for neoadjuvant chemotherapy. If its TNM is post-treatment, clarify whether the pathological categories should use the yp prefix per [NCI breast staging guidance](https://www.cancer.gov/types/breast/hp/breast-treatment-pdq).
- **Evidence scope.** C02 is 46. The registry minimum is 40, while criterion #2 requires 50. Keep ruled out under the frozen text rule and disclose the conflict. C05's parent #5 is only “On tumor biopsy:”. Its grade threshold is in child #6. C09 relies on the separate cervical carcinoma exception in #18 to interpret #17. Retain the outcomes and annotate the linked evidence before evaluating citation sufficiency. C10 correctly leaves sentinel-node status open despite clinical N0.
