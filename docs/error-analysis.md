# What went wrong in the offline benchmark

The [keyword report](../evals/baseline_report.json) and [structured rules report](../evals/rules_report.json)
score the same 50 frozen pairs. “Possible” is positive. Both reports contain item-level
errors with source text. The all-possible comparator makes no criterion predictions.
Astra and the two-model pipeline have no live measurements in this release.

## Five consequential keyword misses

The baseline has no confidence scores. I selected three false exclusions and two
missed exclusions covering different failure mechanisms. These are diagnostic examples
chosen after inspecting the errors. They cannot establish generalisation.

| Synthetic case | What caused the error | Change in the separate rules judge | Trial decision after replay |
| --- | --- | --- | --- |
| A07 | [Trial A](https://clinicaltrials.gov/study/NCT07207070) #10 says “Presence of untreated or active central nervous system (CNS) metastases;”. The baseline matched the stem “metasta” from stage IV despite treated, stable brain disease. | Require CNS-specific evidence. Leave unrecognised stability descriptions uncertain. | Ruled out → possible, review |
| B01 | [Trial B](https://clinicaltrials.gov/study/NCT07457359) #15 says “Known intolerance or hypersensitivity to toripalimab, paclitaxel, or carboplatin.” Prior exposure triggered the allergy exclusion. | Keep treatment history separate from intolerance. Empty allergy history alone does not establish tolerability. | Ruled out → possible, review |
| C02 | [Trial C](https://clinicaltrials.gov/study/NCT05350722) #2 requires “Females at least 50 years of age with unifocal cT1N0 breast cancer on mammography, ultrasound and MRI.” The structured minimum is 40. Age 46 passed the first check. | Check the written minimum as well. A definite failed conjunct can rule out a case. Send the conflicting source values for adjudication. | Possible → ruled out under the frozen text rule |
| D01 | [Trial D](https://clinicaltrials.gov/study/NCT07486089) #5 ends “For TNBC, mesothelin assessment may be performed for exploratory analyses.” The baseline treated a mention of TNBC as mandatory and also misread the CNS exclusion in #13. | Restrict subtype checks to explicit requirements. Preserve uncertainty on antigen testing and on complex CNS conditions. | Ruled out → possible, review |
| E10 | [Trial E](https://clinicaltrials.gov/study/NCT04669873) #4 requires “Pathologic tumor size \\< 3 cm (maximum microscopic diameter of the invasive component)”. Keyword overlap ignored a 34 mm measurement. | Convert cm to mm, preserve the strict inequality and require pathological TNM context. The tests include the 30 mm boundary. | Possible → ruled out |

Reproduce the targeted offline replay with

```bash
uv run --locked trial-eval --judge rules \
  --case-id SYN-A07 --case-id SYN-B01 --case-id SYN-C02 \
  --case-id SYN-D01 --case-id SYN-E10
```

All five trial decisions matched the frozen labels. Only three of their seven
labelled criteria agreed. A07 #10, B01 #2 and #4, and D01 #10 remained uncertain
where the benchmark expects satisfied. The keyword baseline is unchanged.

## Criterion errors by type

Counts are mismatches out of manually selected labels. A wrong abstention counts
as an error. Each compound item has one primary category, so categories do not
overlap. The [anchor map](../src/trial_matcher/breakdown.py) is used only for scoring.

| Criterion type | Labelled | Keyword errors | Structured rules errors |
| --- | ---: | ---: | ---: |
| Biomarkers and subtype | 14 | 3 | 5 |
| Treatment history and response | 9 | 8 | 8 |
| Disease extent and CNS | 7 | 3 | 4 |
| Pathology and tumour size | 7 | 4 | 1 |
| Surgery and margins | 4 | 3 | 2 |
| Performance and cardiac function | 4 | 3 | 1 |
| Prior malignancy | 4 | 4 | 4 |
| Comorbidities and infections | 3 | 2 | 2 |
| Demographics and language | 3 | 3 | 2 |
| **Total** | **55** | **33** | **29** |

The rules judge got 26/55 labelled items right. All 29 remaining item errors
were abstentions. It returned 871 uncertain verdicts across 988 checked items.
The keyword comparator got 22/55 right and returned 851 uncertain verdicts.
The other 933 checked items have no individual reference verdict.

## Where the rules still fail

Twelve false positives remain. Their case IDs are listed in the rules report.
Common gaps include recognising drug classes, time windows and therapy response,
interpreting a parent through its children, and handling exceptions in another
bullet. For example, A09 names everolimus while the trial excludes a drug class.
The [NCI entry](https://www.cancer.gov/about-cancer/treatment/drugs/everolimus)
supports that label. A small lexicon without time or negation handling could
introduce new false exclusions. The current rule abstains.

The measured gain comes with more work for reviewers. The rules retained all
21 reference positives and another 12 cases, versus 7 and 8 for keywords.
There are 33 review referrals for the rules method and 15 for keywords. A future
comparison should report reviewer workload, escalation counts, total model cost
and both levels of accuracy on **new trials** with independent adjudication.
