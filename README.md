# Breast Trial Matcher

Match a fictional breast cancer patient to recruiting trials and trace every verdict
to the exact registry sentence behind it. Hong Kong sites rank first, then the rest of
Asia, then everywhere else.

**The strongest answer is "possible", never "eligible".** Only a trial team can decide
eligibility. This is a portfolio project for synthetic profiles only. Never enter, store
or commit real patient data. It is not medical advice.

| Judge on 50 synthetic cases | Precision | Recall | F1 |
| --- | ---: | ---: | ---: |
| Keyword baseline | 0.467 | 0.333 | 0.389 |
| Call every trial possible | 0.420 | 1.000 | 0.592 |
| GPT-6.3 Astra | not run yet | not run yet | not run yet |

The Astra run costs money and has not been made. See [Evaluation](#evaluation).

## Quick start

From the repository root, use [uv](https://docs.astral.sh/uv/) and Python 3.12.
The lockfile pins runtime and development dependencies. The live commands need
internet access to ClinicalTrials.gov. No API key is required.

```bash
uv python install 3.12
uv sync --locked
uv run --locked streamlit run app.py
```

The demo opens with five frozen trials and five fictional patients. It needs no API key
and uses the free keyword baseline. To work with current trials, fetch a sample.

```bash
uv run --locked trial-ingest --limit 5
```

The sample goes to `data/breast_trials_sample.sqlite3`. It contains the first results
in registry order and may change between runs. To refresh the entire search, run

```bash
uv run --locked trial-ingest --full
```

The full cache goes to `data/breast_trials.sqlite3`. Either mode accepts
`--cache-dir DIRECTORY`. Each successful run replaces only its own file, so a sample
cannot shrink a full cache. Choose a separate directory to retain an earlier snapshot.

## Repository map

```text
src/trial_matcher/
  cli.py        trial-ingest command and exit codes
  registry.py   API v2 query, Pydantic validation, retries and pagination
  parser.py     eligibility sections, source spans and review flags
  cache.py      SQLite writes and atomic snapshot replacement
  schema.sql    tables, keys and review queue
  profile.py    synthetic patient schema
  trials.py     load trials from a snapshot or the frozen fixture
  matcher.py    citation checks, grouping, verdicts and site ranking
  baseline.py   free keyword judge
  astra.py      GPT-6.3 Astra judge, the only module that costs money
  match_cli.py  trial-match command
  evaluate.py   trial-eval command and metrics
  api.py        local FastAPI endpoint
app.py          Streamlit demo
examples/patients/          five fictional patients
evals/                      five frozen trials, 50 labelled cases, baseline report
tests/                      offline tests, no network and no cost
.github/workflows/ci.yml    Python 3.12 checks for pushes and pull requests
data/                       local snapshots and Astra answers, ignored by Git
```

## How matching works

1. **Free checks.** Age and sex are compared with the structured registry fields. A
   conflict rules the trial out before any model call.
2. **Judge.** A judge returns one verdict per criterion: `satisfied`, `violated` or
   `uncertain`, with a quote, the profile fields used and a short reason.
3. **Citation check.** The quote must appear character for character in that criterion,
   and the cited profile fields must contain a value. Otherwise the verdict becomes
   `uncertain`, so an invented quote cannot rule a patient out.
4. **Decision.** Any violated top-level criterion rules the trial out. Nested items inform
   their parent, because they may be alternatives. Everything else is `possible`, and any
   open question sends it to human review.
5. **Ranking.** Possible trials come first, then region, then fewest open questions. Only
   sites whose own status is `RECRUITING` count.

In a profile, a missing field means "not provided" and an empty list means "confirmed
none". The schema rejects unknown fields and any record without `"synthetic": true`.

```bash
uv run --locked trial-match examples/patients/01-pik3ca-unknown.json
```

Add `--trials data/breast_trials.sqlite3` to use a local snapshot. The local API offers
the same result over HTTP with the free judge only.

```bash
uv run --locked uvicorn trial_matcher.api:app
```

### Using GPT-6.3 Astra

Set `OPENAI_API_KEY` in your shell. Both commands print a rough cost and stop. Nothing is
sent until you add `--confirm-cost`. Answers are cached in `data/astra_cache`, so a repeat
run is free. The request sends the synthetic profile and public trial text to OpenAI with
`store=False`. Prices in `astra.py` are $8 per million input tokens and $40 per million
output tokens. Check them before a large run.

```bash
uv run --locked trial-match examples/patients/01-pik3ca-unknown.json --judge astra
```

## Evaluation

`evals/cases.jsonl` holds 50 synthetic patients, ten for each of five real trials saved on
21 December 2026. Of these, 21 are labelled possible and 29 ruled out. The cases test
exceptions, time windows, drug classes, missing results and one trial whose text and
registry field disagree on minimum age. "Possible" is the positive class.

```bash
uv run --locked trial-eval
uv run --locked trial-eval --judge astra
```

The keyword baseline scores F1 0.389, with a bootstrap 95% interval of 0.182 to 0.578. It
does worse than calling every trial possible (0.592), because it cannot read negation or
exceptions. **A useful judge has to beat 0.592, not only the baseline.**
`evals/baseline_report.json` lists every error.

Limits to keep in mind when quoting a score:

- The cases and labels were drafted with an AI assistant. No clinician has reviewed them.
- The same author wrote the baseline, the prompt and the labels.
- Five trials are too few to represent the registry, and 50 cases give a wide interval.
- Many cases change one fact from a matching patient, which is cleaner than real records.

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
sites. Check `locations.status` before using a site in any future ranking.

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

Both marker items point to ordinal 1, whose `child_logic` is `any_of`. The group goes to review because either
alternative may satisfy the parent. Treating both children as mandatory would
change the meaning. Unindented alternatives receive an `ambiguous_scope` flag
when the parser cannot tell where the group ends.

Headings vary widely, so the parser also accepts forms such as "Procurement Exclusion
Criteria", "Non-inclusion criteria" and "Participants will be excluded if:". These items
carry a `qualified_heading` flag. An exclusion list nested inside an inclusion section gets
`polarity_conflict`.

**Review flags describe structural risk.** They cover unknown sections, qualified or
repeated headings, unstructured text, nested lists, multiline items and unclear grouping.
Possible compound wording is only a note, because almost any comma triggers it. In a
100-trial sample this reduced flagged items from 77% to 36%. A missing section or empty
eligibility field creates a study-level flag. Rules can still miss unusual formatting, and
an unflagged item still needs interpretation.

A candidate can contain multiple sentences or a cohort label, so a verdict cites the
shortest supporting span inside it.

## Reproduce the checks

After setup, the test suite runs offline with invented responses and the frozen trials.
It checks citations, paid-call guards, exact quotes, grouping, API failures, pagination, site statuses, cache replacement
and recovery from failed refreshes. The same commands run in GitHub Actions.

```bash
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest
```

## Next steps

- Run the Astra evaluation and add its score to the table above.
- Ask a clinician to review the 50 labels.
- Add trials with Hong Kong sites to the evaluation set.

## Source and reuse

Public study data comes from [ClinicalTrials.gov](https://clinicaltrials.gov/).
This project selects fields, flattens study and site records and adds text spans
and review flags. It leaves the original eligibility string unchanged. Each study's
`registry_url` links to the current record. Check the registry processing date in
`snapshot.registry_timestamp`, refresh before use and follow the
[ClinicalTrials.gov terms and conditions](https://clinicaltrials.gov/about-site/terms-conditions)
when sharing data. Generated databases are excluded from source control.
