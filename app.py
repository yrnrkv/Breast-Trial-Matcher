"""Run with uv run --locked streamlit run app.py. Only bundled fictional profiles are used."""

from html import escape
from pathlib import Path

import openai
import streamlit as st

from trial_matcher.astra import AstraJudge, estimate_cost
from trial_matcher.baseline import KeywordJudge
from trial_matcher.matcher import Judge, TrialMatch, match_trial, rank, shortlist
from trial_matcher.profile import PatientProfile, load_profile
from trial_matcher.rules import RulesJudge
from trial_matcher.trials import Trial, load_trials

ROOT = Path(__file__).parent
EXAMPLES = {
    "01  ·  PIK3CA unknown": "01-pik3ca-unknown.json",
    "02  ·  Triple-negative": "02-triple-negative-neoadjuvant.json",
    "03  ·  Early, low risk": "03-early-low-risk.json",
    "04  ·  HER2-positive": "04-her2-positive-metastatic.json",
    "05  ·  Treated CNS disease": "05-male-treated-brain-metastases.json",
}
SOURCES = {
    "Five frozen trials": ROOT / "evals/trials.json",
    "Local sample": ROOT / "data/breast_trials_sample.sqlite3",
    "Full local cache": ROOT / "data/breast_trials.sqlite3",
}
RULES, KEYWORDS, PAID = "Structured rules", "Keyword baseline", "Astra · paid"
# Display names for the long registry titles. The full title accompanies the evidence.
SHORT_TITLES = {
    "NCT07207070": "JS105 with dalpiciclib and fulvestrant for PIK3CA-mutated breast cancer",
    "NCT07457359": "Toripalimab and SBRT for chemo-resistant triple-negative breast cancer",
    "NCT05350722": "Preoperative partial breast irradiation in low-risk breast cancer",
    "NCT07486089": "Dual-target CAR-NK cells for advanced HER2-positive or triple-negative disease",
    "NCT04669873": "Partial versus whole-breast irradiation after breast-conserving surgery",
}

STYLE = """
<style>
[data-testid="stMainBlockContainer"] {padding-top: 3.8rem; max-width: 77rem}
[data-testid="stSidebarUserContent"] {padding-top: 2rem}
[data-testid="stSidebar"] hr {margin: .45rem 0}
[data-testid="stHeadingWithActionElements"] h1 {letter-spacing: -.035em; font-size: 2.2rem}
.bt-small, .bt-meta {color: #48606b; font-size: .9rem; line-height: 1.5}
.bt-kicker, .bt-rank {font-size: .78rem; font-weight: 700; color: #006c64;
    letter-spacing: .1em; text-transform: uppercase}
.bt-profile {padding: .85rem 1rem; background: #fff; border: 1px solid #d6e2e2;
    border-radius: .75rem; line-height: 1.65}
.bt-strip {display: grid; grid-template-columns: repeat(4, 1fr);
    background: #eef7f5; padding: 1rem .25rem; border-radius: .8rem}
.bt-stat {padding: 0 1.1rem; border-left: 1px solid #c8dedb}
.bt-stat:first-child {border-left: none}
.bt-stat strong {display: block; font-size: 1.7rem; color: #075d57; line-height: 1.2}
.bt-meta {display: flex; flex-wrap: wrap; gap: .4rem 1rem; align-items: center}
.bt-status {padding: .15rem .65rem; border-radius: 2rem; background: #dcf4ea;
    color: #125942; font-size: .85rem; font-weight: 650}
.bt-out {background: #f9ecea; color: #8e3b30}
.bt-title {margin: .55rem 0 .2rem; font-weight: 650; font-size: 1.15rem; line-height: 1.35}
.bt-quote {border-left: 3px solid #86bcb5; padding: .18rem .8rem; margin-top: .75rem;
    color: #314c58; overflow-wrap: anywhere; white-space: pre-wrap; display: -webkit-box;
    -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden}
.bt-quote b {font-size: .88rem; color: #00635d; margin-right: .55rem}
@media (max-width: 740px) {
    .bt-strip {grid-template-columns: repeat(2, 1fr); row-gap: 1rem}
    .bt-stat:nth-child(odd) {border: none}
}
</style>
"""


def paid_key() -> str | None:
    """Fail closed on absent secrets or a disabled paid demo, including local runs."""
    try:
        if st.secrets.get("ENABLE_PAID_DEMO") is True:
            key = st.secrets.get("OPENAI_API_KEY")
            if isinstance(key, str) and key.strip():
                return key
    except (OSError, ValueError):
        pass
    return None


def show_profile(profile: PatientProfile) -> None:
    treatments = ", ".join(profile.prior_treatments or []) or "None"
    if profile.prior_treatments is None:
        treatments = "Unknown"
    st.html(
        f'<div class="bt-profile"><strong>{escape(profile.subtype or "Unknown subtype")}</strong>'
        f'<div class="bt-small">{profile.age} years · {profile.sex.title()} · '
        f"{escape(profile.city or 'City unknown')}<br>Stage {profile.stage} · ECOG {profile.ecog}"
        f'</div><div style="margin-top:.55rem"><b>Prior therapy</b></div>'
        f'<div class="bt-small">{escape(treatments)}</div></div>'
    )
    with st.expander("Full synthetic profile"):
        st.json(profile.model_dump(exclude_none=True))


def show_summary(matches: list[TrialMatch]) -> None:
    possible = sum(m.status == "possible" for m in matches)
    counts = {
        "Trials checked": len(matches),
        "Possible": possible,
        "Ruled out": len(matches) - possible,
        "Criteria checked": sum(len(m.criteria) for m in matches),
    }
    cells = "".join(
        f'<div class="bt-stat"><strong>{value}</strong><span class="bt-small">{label}</span></div>'
        for label, value in counts.items()
    )
    st.html(f'<div class="bt-strip">{cells}</div>')


def show_match(position: int, match: TrialMatch) -> None:
    possible = match.status == "possible"
    status = "Possible" if possible else "Ruled out"
    if match.needs_human_review:
        status += " · needs review"
    places = dict.fromkeys(
        ", ".join(dict.fromkeys(x for x in (site.city, site.country) if x)) for site in match.sites
    )
    sites = "  /  ".join(filter(None, list(places)[:2])) or "No recruiting site listed"
    if len(places) > 2:
        sites += f"  +{len(places) - 2} more"
    questions = [item for item in match.criteria if item.verdict == "uncertain"]
    blockers = [item for item in match.criteria if item.criterion in match.ruled_out_by]
    # Highlight unresolved biomarker requirements ahead of administrative questions.
    biomarkers = [
        item
        for item in questions
        if item.parent_ordinal is None
        and any(term in item.criterion.lower() for term in ("mutat", "receptor", "her2", "tnbc"))
    ]
    focus = blockers or biomarkers or questions
    quote = ""
    if focus:
        item = focus[0]
        label = "Blocking criterion" if blockers else "Open question"
        text = item.evidence_quote or item.criterion
        quote = f'<div class="bt-quote"><b>{label}</b>{escape(text)}</div>'

    with st.container(border=True):
        st.html(
            f'<div class="bt-meta"><span class="bt-rank">#{position:02d}</span>'
            f'<span class="bt-status {"" if possible else "bt-out"}">{status}</span>'
            f"<span>{escape(match.nct_id)}</span><span>{escape(match.region)}</span></div>"
            f'<div class="bt-title">{escape(SHORT_TITLES.get(match.nct_id, match.title))}</div>'
            f'<div class="bt-small">{escape(sites)} · {len(questions)} uncertain '
            f"of {len(match.criteria)} criteria</div>{quote}"
        )
        with st.expander("Review evidence and open questions"):
            st.text(match.title)
            st.link_button("Open registry record", match.url)
            st.dataframe(
                [
                    {
                        "#": item.ordinal,
                        "Verdict": item.verdict,
                        "Section": item.section,
                        "Exact evidence": item.evidence_quote,
                        "Reason": item.reason,
                        "Profile fields": ", ".join(item.patient_fields),
                        "Review flags": ", ".join(item.review_reasons),
                        "Full criterion": item.criterion,
                    }
                    for item in match.criteria
                ],
                hide_index=True,
                width="stretch",
                column_config={"Exact evidence": st.column_config.TextColumn(width="large")},
            )
            st.download_button(
                "Download JSON",
                match.model_dump_json(indent=2),
                f"{match.nct_id}.json",
                mime="application/json",
                on_click="ignore",
            )


def run_search(
    profile: PatientProfile, trials: list[Trial], engine: str, api_key: str | None
) -> list[TrialMatch]:
    def search(judge: Judge) -> list[TrialMatch]:
        return rank(match_trial(profile, trial, judge) for trial in trials)

    if engine == PAID:
        if not api_key:
            raise ValueError("Paid demo disabled")
        with openai.OpenAI(api_key=api_key, max_retries=0) as client:
            return search(AstraJudge(client=client, cache_dir=ROOT / "data/astra_cache"))
    return search(KeywordJudge() if engine == KEYWORDS else RulesJudge())


def main() -> None:
    st.set_page_config(page_title="Breast Trial Matcher", layout="wide")
    st.html(STYLE)
    with st.sidebar:
        st.html('<div class="bt-kicker">Search settings</div>')
        example = st.selectbox("Synthetic profile", list(EXAMPLES))
        profile = load_profile(ROOT / "examples/patients" / EXAMPLES[example])
        show_profile(profile)
        st.divider()
        source = st.selectbox("Trial source", [k for k, v in SOURCES.items() if v.is_file()])
        limit = 5 if source == "Five frozen trials" else st.slider("Maximum trials", 1, 20, 5)
        trials = shortlist(profile, load_trials(SOURCES[source]), limit)
        api_key = paid_key()
        engines = [RULES, KEYWORDS] + ([PAID] if api_key else [])
        engine = st.radio("Matching method", engines)
        confirmed = engine != PAID
        if not confirmed:
            cost = estimate_cost([(profile, trial) for trial in trials])
            confirmed = st.checkbox(
                f"Send this synthetic case to OpenAI for up to {len(trials)} trials "
                f"(estimated ${cost:.2f}).",
                key=f"paid-{example}-{source}-{limit}",
            )
        submitted = st.button(
            "Find trials", type="primary", disabled=not confirmed, width="stretch"
        )
        if engine != PAID:
            st.caption("Runs locally without an API call.")

    st.html('<div class="bt-kicker">ClinicalTrials.gov · Breast oncology</div>')
    st.title("Breast Trial Matcher")
    st.markdown("**Synthetic data only.** Not medical advice. Trial teams confirm eligibility.")
    context = (example, source, limit, engine)
    if st.session_state.get("context") != context or not confirmed:
        st.session_state.pop("matches", None)
    if submitted and confirmed:
        st.session_state.pop("matches", None)
        with st.spinner("Checking each criterion…"):
            try:
                st.session_state.matches = run_search(profile, trials, engine, api_key)
            except Exception:
                st.error("Search failed. Check your configuration or select a free method.")
                return
        st.session_state.context = context

    if "matches" not in st.session_state:
        st.subheader("Ready to screen")
        st.markdown(
            f"Choose **Find trials** to check {len(trials)} shortlisted studies for "
            f"**{profile.patient_id}**. Each result links to its source and lists open questions."
        )
        st.dataframe(
            [{"Study": t.nct_id, "Title": SHORT_TITLES.get(t.nct_id, t.title)} for t in trials],
            hide_index=True,
            width="stretch",
        )
        return

    matches = st.session_state.matches
    if not matches:
        st.info("No trial passed the age, sex and condition checks.")
        return
    if engine == KEYWORDS:
        st.warning("The keyword baseline can miss negation and exceptions.")
    if any("missing_verdict" in c.review_reasons for m in matches for c in m.criteria):
        st.warning("Some verdicts are missing. Review the source criteria manually.")
    show_summary(matches)
    st.subheader("Ranked trials")
    st.caption(
        "Possible trials come first. Recruiting sites in Hong Kong rank ahead of other Asian sites."
    )
    for position, match in enumerate(matches, start=1):
        show_match(position, match)


if __name__ == "__main__":
    main()
