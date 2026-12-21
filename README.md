# Breast Trial Matcher

[![Python checks](https://github.com/yrnrkv/Breast-Trial-Matcher/actions/workflows/ci.yml/badge.svg)](https://github.com/yrnrkv/Breast-Trial-Matcher/actions/workflows/ci.yml)

Screen a fictional breast cancer profile against recruiting trials, inspect the
exact wording behind each verdict and prioritise recruiting sites in Hong Kong
and other parts of Asia.

**Synthetic data, not medical advice.** Use only fictional profiles. Never enter
real patient information. “Possible” means no decisive conflict was found.
Only the trial team can confirm eligibility.

## Results at a glance

The offline benchmark contains 50 synthetic profile–trial pairs across five
frozen ClinicalTrials.gov studies. Of these, 21 have the label **possible**.
The rules were developed after inspecting errors on this same set.

| Screening method | Precision | Recall | F1 | False positives | Missed positives |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Keyword baseline](evals/baseline_report.json) | 0.467 | 0.333 | 0.389 | 8 | 14 |
| Always possible | 0.420 | 1.000 | 0.592 | 29 | 0 |
| [Structured rules](evals/rules_report.json) | **0.636** | **1.000** | **0.778** | **12** | **0** |

The rules kept all 21 reference positives, with 12 false positives. **All 33
possible matches required review.** Performance on the 55 labelled criteria was
26 correct for rules and 22 for keywords. The trial-level score rewards leaving
unclear cases open. It cannot establish clinical accuracy.

All three comparisons used zero model calls. Neither Astra nor the Luna–Astra
pipeline has a measured score, token count or cost in this release.
[Read the label audit](docs/label-review.md) and
[compare five misses and nine error categories](docs/error-analysis.md).

## Try the demo

Use [uv](https://docs.astral.sh/uv/) from the repository root. No key is required.

```bash
uv python install 3.12
uv sync --locked
uv run --locked streamlit run app.py
```

Choose one of five synthetic profiles and select **Find trials**. Open a result
to inspect the full criterion, exact evidence, cited fields, review flags and
source record. Download its structured JSON. The default method is deterministic
and runs locally. The first example deliberately omits the PIK3CA result.

![Streamlit demo showing five trials, three possible matches and two exclusions for a fictional Hong Kong profile](docs/demo.png)

## Architecture

```mermaid
flowchart TD
    G["ClinicalTrials.gov API v2"] --> I["Validate fields and parse eligibility"]
    I --> S[("Local SQLite snapshot")]
    S --> T["Trial loader"]
    F["Frozen study fixtures"] --> T
    P["Synthetic Pydantic profile"] --> C["Age and sex checks"]
    T --> C
    C -->|conflict| X["Record registry conflict"]
    C -->|continue| J{"Judge"}
    J --> K["Offline keywords or structured rules"]
    J --> A["Astra direct"]
    J --> L["Luna first pass"]
    L -->|ambiguous, flagged or adverse| R["Astra review with context"]
    L -->|supported and clear| V["Validate citations and profile fields"]
    R --> V
    A --> V
    K --> V
    V --> D["Top-level decision and human review flags"]
    X --> D
    D --> H["Rank recruiting sites and return evidence"]
    H --> U["Streamlit, FastAPI or CLI"]
    D --> E["Offline labels and evaluation metrics"]
```

The interactive search also shortlists on breast-related text and geography.
The benchmark evaluates fixed pairs directly, bypassing that shortlist. Retrieval
and geographic ranking are unit-tested separately.

## Run locally

```bash
uv run --locked trial-match examples/patients/01-pik3ca-unknown.json --judge rules
uv run --locked uvicorn trial_matcher.api:app
uv run --locked trial-ingest --limit 5
uv run --locked trial-ingest --full
```

The last two commands query the live registry. Samples and full refreshes write
separate files under `data/`. Use `--trials data/breast_trials.sqlite3` with
`trial-match` or set `TRIALS_PATH` for the local API. The FastAPI route
`POST /match` uses only the keyword baseline. Try a bundled example in
[the local API docs](http://127.0.0.1:8000/docs). The CLI also defaults to keywords.

## Matching contract

- Only records declared synthetic are accepted. Unknown keys are rejected.
  Missing means unknown. An empty list means confirmed none.
- Registry age and sex conflicts skip the judge. Their evidence is the structured
  registry value. For free-text criteria, each proposed verdict is `satisfied`,
  `violated` or `uncertain`. A violated exclusion means the excluded feature is present.
- The checker validates a literal source span and checks that named profile
  fields exist. A failed check downgrades the verdict to uncertain. This verifies
  provenance, while semantic support still requires judgement.
- Only a violated top-level item can rule out a trial after screening. A child
  may be one of several alternatives. Uncertainty on a possible trial triggers review.
- Possible matches rank first. Among them, recruiting sites in Hong Kong come
  first, followed by other supported Asian locations, then elsewhere. Trials
  without a listed recruiting site come last within their decision group.

## Evaluation

```bash
uv run --locked trial-eval --judge keyword
uv run --locked trial-eval --judge rules
uv run --locked trial-eval --judge rules --case-id SYN-A07 --case-id SYN-E10
```

Use `--output PATH` for JSON. Each report includes the confusion matrix, a seeded
2,000-resample case bootstrap, criterion errors and reviewer workload. The
descriptive 95% F1 intervals are 0.182–0.578 for keywords and 0.638–0.893 for rules.
The resampling unit is a case. Variants from the same trial are correlated.

### Optional model evaluation and cost controls

The following commands **only preview** the requested workload and exit with
code 2. They never construct a paid client.

```bash
uv run --locked trial-eval --judge astra --limit 2
uv run --locked trial-eval --judge astra
uv run --locked trial-eval --judge cascade
```

Paid runs require `OPENAI_API_KEY` in the process environment and an explicit
`--confirm-cost`. Start with two cases. Inspect the returned usage and incremental
cost before separately approving a larger run. The two age conflicts skip
inference, leaving up to 48 pairs. The preflight estimate uses approximate
token counts and assumes full escalation for the cascade. It is not a spending cap.

The direct judge uses [GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra).
The cascade first asks [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna)
for structured verdicts. It keeps supported, unflagged satisfied items. Uncertainty,
proposed exclusions, invalid evidence, exceptions and linked groups go to Astra
for independent review. Other items can remain in the prompt as context.
A cascade can cost more if most items escalate.

The client sends fictional profile fields and public trial text with `store=False`.
It omits synthetic IDs, disables retries, and records input, cached read, cache
write, output and reasoning tokens by model. Reported dollars use
[standard short-context list prices](https://developers.openai.com/api/docs/pricing/).
Reasoning tokens already count toward output. Check current rates and any account
premiums before spending. A model failure stops scoring to avoid counting failures
as positives. Local caches in `data/astra_cache` and `data/cascade_cache` are
separate. Cache hits incur no new token charges. Compare cold runs or sum all
incremental runs including the smoke test.

## Limitations

- This is a development set of five protocols with AI-assisted labels and no
  clinician adjudication. See the [four proposed label changes](docs/label-review.md).
  The reports preserve the original labels. Independent trial-level holdouts are needed.
- The structured rules handle a narrow set of English patterns. They abstained on
  871 of 988 checked items. Only 55 items have individual reference labels.
  The original keyword method can confuse exposure with allergy and miss exceptions.
- A literal quote can be incomplete, especially when an exception or threshold
  appears in another bullet. No general medical inference or safety guarantee follows
  from a passing citation check.
- The frozen trials have no recruiting Hong Kong site. Location matching uses
  selected country and city strings. It does not account for travel or visa constraints.
  Registry status can change. Always consult the current study record.

## Streamlit Community Cloud

Select `yrnrkv/Breast-Trial-Matcher`, branch `main`, entry point `app.py` and Python 3.12.
[Community Cloud uses the committed uv.lock](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies).
The public portfolio demo should run with **no secrets**. It uses bundled trials
and a fixed profile selector, with no free-text patient input.

For a private, access-controlled deployment only, use
[Advanced settings → Secrets](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management)
to provide `OPENAI_API_KEY` and explicitly set `ENABLE_PAID_DEMO` to boolean true.
The app reads `st.secrets` and requires per-selection confirmation. A key alone
leaves paid mode disabled. Anyone with access to an enabled deployment can incur
charges. Never commit `.streamlit/secrets.toml`, environment files or model caches.

## Code map

| Path | Responsibility |
| --- | --- |
| [src/trial_matcher](src/trial_matcher) | Registry client, parser, SQLite cache, schema and Python entry points |
| [matcher.py](src/trial_matcher/matcher.py) | Evidence checks, decisions and geography |
| [baseline.py](src/trial_matcher/baseline.py) · [rules.py](src/trial_matcher/rules.py) | Reproducible offline methods |
| [astra.py](src/trial_matcher/astra.py) | Model routing, request caching and token accounting |
| [evaluate.py](src/trial_matcher/evaluate.py) · [breakdown.py](src/trial_matcher/breakdown.py) | Scoring and error categories |
| [evals](evals) · [examples](examples) | Frozen fixtures, reports and synthetic examples |
| [app.py](app.py) · [api.py](src/trial_matcher/api.py) | Streamlit and FastAPI |
| [tests](tests) · [CI](.github/workflows/ci.yml) | Offline tests and GitHub Actions |

## Search scope and provenance

The source is [ClinicalTrials.gov API v2](https://clinicaltrials.gov/data-api/api).
The client requests selected fields from [the studies endpoint](https://clinicaltrials.gov/api/v2/studies)
using the [registry field names](https://clinicaltrials.gov/api/v2/studies/metadata).

| Parameter | Value | Effect |
| --- | --- | --- |
| `query.cond` | `breast cancer` | Use the registry condition search |
| `filter.overallStatus` | `RECRUITING` | Filter on the overall study status |
| `filter.advanced` | `AREA[StudyType]INTERVENTIONAL` | Include all interventional purposes worldwide |
| `markupFormat` | `markdown` | Preserve section headings, list markers and escapes |

The search can return mixed-cancer trials, supportive care, prevention and education
studies. The cache retains each study's listed conditions and primary purpose for
later filtering. It preserves all returned sites, including those outside Asia and
those with missing or closed recruitment status. A recruiting study can have closed
sites. The ranking uses only sites marked `RECRUITING`.

The client follows `nextPageToken` until the search ends or the sample limit is
reached. It retries transient network errors, HTTP 429 and server errors up to
three attempts. Duplicate IDs, looping tokens, mismatched counts when provided,
invalid responses, empty downloads and registry changes during a run stop publication.
A failed run exits nonzero and leaves the previous snapshot in place.

### SQLite data dictionary

| Table or view | Contents |
| --- | --- |
| `snapshot` | API URL, query parameters, [registry processing timestamp](https://clinicaltrials.gov/api/v2/version), local fetch time in UTC, requested limit and parser version |
| `studies` | NCT ID, source link, title, status, last update, type, phases, purpose, conditions, age bounds, sex, original eligibility text and study flags |
| `locations` | One row per listed site with facility, city, state, country and site status |
| `criteria` | One candidate per study ordinal with section, heading, possible parent, stated any-of or all-of logic, source offsets, quote, review flags and low-priority notes |
| `review_queue` | All flagged items plus study-level issues, including missing eligibility text. A null ordinal marks a study-level issue. |

Arrays and review reasons are JSON strings. A missing site status stays null.
Ordinals are one-based within a study and snapshot. They can change when a sponsor
edits the text. Keep the snapshot with any downstream evaluation.

### Inspect evidence

Using the `sqlite3` shell, display a short sample of the review queue. The original
quote remains in the database even when it spans several lines.

```bash
sqlite3 -header -column data/breast_trials_sample.sqlite3 <<'SQL'
SELECT q.nct_id, q.ordinal, c.section, c.parent_ordinal, q.review_reasons,
       substr(c.quote, 1, 80) AS preview
FROM review_queue AS q
LEFT JOIN criteria AS c USING (nct_id, ordinal)
ORDER BY q.nct_id, q.ordinal
LIMIT 5;
SQL
```

The exact evidence invariant is
`eligibility_text[start_offset:end_offset] == quote` in Python. Offsets count
Unicode characters from zero in the decoded Markdown string. The end is exclusive.
They exclude the outer list marker and boundary whitespace. Line breaks, escapes,
spelling and punctuation inside the quote remain intact. SQLite's `substr` starts
at one, so this check should report zero mismatches.

```bash
sqlite3 data/breast_trials_sample.sqlite3 <<'SQL'
SELECT COUNT(*) AS mismatches
FROM criteria AS c JOIN studies AS s USING (nct_id)
WHERE c.quote IS NOT substr(s.eligibility_text, c.start_offset + 1,
                            c.end_offset - c.start_offset);
SQL
```

## Parsing and human review

The parser recognises common English inclusion and exclusion headings, bullets,
numbered lists and paragraphs. It keeps wrapped lines and indented notes with
their item. For example, the invented text below produces three linked candidates.

```text
Inclusion Criteria:
* Any of the following:
  - Marker A present.
  - Marker B present.
```

Both marker items point to ordinal 1, whose `child_logic` is `any_of`.
Either alternative may satisfy the parent, so the group goes to review. Treating both children as mandatory would
change the meaning. Unindented alternatives receive an `ambiguous_scope` flag
when the parser cannot tell where the group ends.

Headings vary widely, so the parser also accepts forms such as "Procurement Exclusion
Criteria", "Non-inclusion criteria" and "Participants will be excluded if:". These items
carry a `qualified_heading` flag. An exclusion list nested inside an inclusion section gets
`polarity_conflict`.

**Review flags describe structural risk.** They cover unknown sections, qualified or
repeated headings, unstructured text, nested lists, multiline items and unclear grouping.
Possible compound wording gets a note because commas are common. A missing section
or empty eligibility field creates a study-level flag. Rules can still miss unusual formatting, and
an unflagged item still needs interpretation.

A candidate may contain multiple sentences or a cohort label. The offline judges
quote the full item. Model judges are asked for the shortest supporting span.

## Reproduce the checks

After setup, the test suite runs offline with invented responses and the frozen trials.
It checks citations, paid-call guards, grouping, API failures, pagination, site
statuses, cache replacement and recovery from failed refreshes. The same commands run in GitHub Actions.

```bash
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest
```

## Source and reuse

Public study data comes from [ClinicalTrials.gov](https://clinicaltrials.gov/).
This project selects fields, flattens study and site records and adds text spans
and review flags. It leaves the original eligibility string unchanged. Each study's
`registry_url` links to the current record. Check the registry processing date in
`snapshot.registry_timestamp`, refresh before use and follow the
[ClinicalTrials.gov terms and conditions](https://clinicaltrials.gov/about-site/terms-conditions)
when sharing data. Generated databases are excluded from source control.
