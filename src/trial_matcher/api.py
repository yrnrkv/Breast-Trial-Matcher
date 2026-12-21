"""Local HTTP API. It serves the free keyword judge only, so a request can never cost money."""

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query

from .baseline import KeywordJudge
from .matcher import TrialMatch, match_trial, rank, shortlist
from .profile import PatientProfile
from .trials import load_trials

app = FastAPI(title="Breast Trial Matcher", description="Synthetic profiles only.")


@app.post("/match")
def match(profile: PatientProfile, limit: int = Query(5, ge=1, le=50)) -> list[TrialMatch]:
    path = Path(os.environ.get("TRIALS_PATH", "evals/trials.json"))
    try:
        trials = load_trials(path)
    except OSError as exc:
        raise HTTPException(503, "The trial data is not available.") from exc
    judge = KeywordJudge()
    return rank(match_trial(profile, trial, judge) for trial in shortlist(profile, trials, limit))
