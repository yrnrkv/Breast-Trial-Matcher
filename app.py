"""Streamlit demo. Run with: uv run --locked streamlit run app.py"""

import os
from pathlib import Path

import streamlit as st
from pydantic import ValidationError

from trial_matcher.astra import AstraJudge, estimate_cost
from trial_matcher.baseline import KeywordJudge
from trial_matcher.matcher import match_trial, rank, shortlist
from trial_matcher.profile import PatientProfile
from trial_matcher.trials import load_trials

ROOT = Path(__file__).parent
SOURCES = {
    "Five frozen evaluation trials": ROOT / "evals/trials.json",
    "Local sample": ROOT / "data/breast_trials_sample.sqlite3",
    "Full local cache": ROOT / "data/breast_trials.sqlite3",
}
ICONS = {"satisfied": "✅", "violated": "❌", "uncertain": "❔"}

st.set_page_config(page_title="Breast Trial Matcher", layout="wide")
st.title("Breast Trial Matcher")
st.warning("Research demo for fictional patients only. Not medical advice. Do not enter real data.")

with st.sidebar:
    examples = {path.stem: path for path in sorted((ROOT / "examples/patients").glob("*.json"))}
    example = st.selectbox("Fictional patient", examples)
    source = st.selectbox("Trials", [name for name, path in SOURCES.items() if path.is_file()])
    limit = st.slider("Trials to check", 1, 20, 5)
    has_key = bool(os.environ.get("OPENAI_API_KEY"))
    engine = st.radio(
        "Reasoning",
        ["Keyword baseline (free)", "GPT-6.3 Astra (paid)"],
        disabled=not has_key,
        help=None if has_key else "Set OPENAI_API_KEY to enable Astra.",
    )

text = st.text_area("Patient profile (JSON)", examples[example].read_text(), height=320)
try:
    profile = PatientProfile.model_validate_json(text)
except ValidationError as exc:
    st.error(f"The profile is not valid: {exc.errors()[0]['msg']}")
    st.stop()

trials = shortlist(profile, load_trials(SOURCES[source]), limit)
paid = engine.startswith("GPT") and has_key
if paid:
    cost = estimate_cost([(profile, trial) for trial in trials])
    paid_ok = st.checkbox(f"Send {len(trials)} paid requests, roughly ${cost:.2f}")
else:
    paid_ok = True
    st.caption("The keyword baseline is a weak comparison method. Expect wrong answers.")

if st.button("Find trials", type="primary", disabled=not paid_ok):
    judge = AstraJudge(cache_dir=ROOT / "data/astra_cache") if paid else KeywordJudge()
    with st.spinner("Checking each criterion"):
        matches = rank(match_trial(profile, trial, judge) for trial in trials)
    if not matches:
        st.info("No trial passed the age, sex and condition checks.")
    for match in matches:
        possible = match.status == "possible"
        label = "Possible, needs review" if match.needs_human_review else "Possible"
        with st.expander(f"{label if possible else 'Ruled out'} · {match.region} · {match.title}"):
            st.markdown(f"[{match.nct_id}]({match.url})")
            places = dict.fromkeys(f"{s.city}, {s.country}" for s in match.sites)
            st.text("Recruiting sites: " + ("; ".join(list(places)[:8]) or "none listed"))
            st.dataframe(
                [
                    {
                        "": ICONS[item.verdict],
                        "Section": item.section,
                        "Evidence from the trial": item.evidence_quote or item.criterion,
                        "Reason": item.reason,
                        "Profile fields": ", ".join(item.patient_fields),
                        "Review flags": ", ".join(item.review_reasons),
                    }
                    for item in match.criteria
                ],
                hide_index=True,
                width="stretch",
            )
            st.download_button(
                "Download JSON", match.model_dump_json(indent=2), f"{match.nct_id}.json"
            )
