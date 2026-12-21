"""Load trials for matching from a SQLite snapshot or a frozen JSON fixture."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from .parser import Criterion, parse_eligibility
from .registry import Location


class Trial(BaseModel):
    nct_id: str
    title: str
    conditions: list[str] = []
    minimum_age: str | None = None
    maximum_age: str | None = None
    sex: str | None = None
    eligibility_text: str | None = None
    locations: list[Location] = []

    @property
    def url(self) -> str:
        return f"https://clinicaltrials.gov/study/{self.nct_id}"

    @property
    def criteria(self) -> tuple[Criterion, ...]:
        """Parse on demand so a snapshot and a fixture always use the same parser."""
        return parse_eligibility(self.eligibility_text).items


def load_snapshot(path: Path) -> list[Trial]:
    if not path.is_file():
        raise FileNotFoundError(f"No trial snapshot at {path}. Run trial-ingest first.")
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        sites: dict[str, list[Location]] = {}
        for row in db.execute("SELECT * FROM locations ORDER BY nct_id, ordinal"):
            sites.setdefault(row["nct_id"], []).append(Location(**dict(row)))
        return [
            Trial(
                nct_id=row["nct_id"],
                title=row["brief_title"],
                conditions=json.loads(row["conditions_json"]),
                minimum_age=row["minimum_age"],
                maximum_age=row["maximum_age"],
                sex=row["sex"],
                eligibility_text=row["eligibility_text"],
                locations=sites.get(row["nct_id"], []),
            )
            for row in db.execute("SELECT * FROM studies ORDER BY nct_id")
        ]


def load_fixture(path: Path) -> list[Trial]:
    return TypeAdapter(list[Trial]).validate_json(path.read_bytes())


def load_trials(path: Path) -> list[Trial]:
    return load_fixture(path) if path.suffix == ".json" else load_snapshot(path)
