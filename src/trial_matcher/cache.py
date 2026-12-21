"""Publish a complete SQLite snapshot only after the registry scan succeeds."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from .parser import parse_eligibility
from .registry import QUERY, STUDIES_URL, RegistryError, Study, get_data_timestamp, iter_studies

_SCHEMA = Path(__file__).with_name("schema.sql")
_PARSER_VERSION = 2


@dataclass(frozen=True, slots=True)
class Snapshot:
    path: Path
    studies: int
    locations: int
    criteria: int
    flagged_studies: int
    flagged_items: int
    registry_timestamp: str


def _insert(db: sqlite3.Connection, study: Study) -> None:
    parsed = parse_eligibility(study.eligibility_text)
    db.execute(
        """INSERT INTO studies (
            nct_id, registry_url, brief_title, overall_status, study_type, last_update,
            conditions_json, phases_json, primary_purpose, minimum_age, maximum_age,
            sex, eligibility_text, review_reasons
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            study.nct_id,
            f"https://clinicaltrials.gov/study/{study.nct_id}",
            study.brief_title,
            study.overall_status,
            study.study_type,
            study.last_update,
            json.dumps(study.conditions, ensure_ascii=False),
            json.dumps(study.phases),
            study.primary_purpose,
            study.minimum_age,
            study.maximum_age,
            study.sex,
            study.eligibility_text,
            json.dumps(parsed.review_reasons),
        ),
    )
    db.executemany(
        """INSERT INTO locations (nct_id, ordinal, facility, city, state, country, status)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            (study.nct_id, i, site.facility, site.city, site.state, site.country, site.status)
            for i, site in enumerate(study.locations, 1)
        ),
    )
    db.executemany(
        """INSERT INTO criteria (
            nct_id, ordinal, section, heading, start_offset, end_offset,
            quote, parent_ordinal, review_reasons, notes, child_logic
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            (
                study.nct_id,
                item.ordinal,
                item.section,
                item.heading,
                item.start,
                item.end,
                item.quote,
                item.parent_ordinal,
                json.dumps(item.review_reasons),
                json.dumps(item.notes),
                item.child_logic,
            )
            for item in parsed.items
        ),
    )


def sync(client: httpx.Client, *, cache_dir: Path, limit: int | None) -> Snapshot:
    """Refresh the bounded sample or the full cache without changing the other."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / (
        "breast_trials.sqlite3" if limit is None else "breast_trials_sample.sqlite3"
    )
    timestamp = get_data_timestamp(client)
    # Staging on the same filesystem makes the final rename atomic. No previous
    # snapshot is touched on HTTP, validation, parsing or disk failures.
    with TemporaryDirectory(dir=cache_dir) as staging:
        path = Path(staging) / target.name
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(_SCHEMA.read_text(encoding="utf-8"))
            for study in iter_studies(client, limit=limit):
                _insert(db, study)

            count = db.execute("SELECT COUNT(*) FROM studies").fetchone()[0]
            if not count:
                raise RegistryError("Empty search result. Previous cache retained.")
            if get_data_timestamp(client) != timestamp:
                raise RegistryError("Registry refreshed during download. Please retry.")
            db.execute(
                """INSERT INTO snapshot (
                    source_url, query_json, registry_timestamp, fetched_at_utc,
                    requested_limit, parser_version
                ) VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    STUDIES_URL,
                    json.dumps(QUERY, sort_keys=True),
                    timestamp,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                    limit,
                    _PARSER_VERSION,
                ),
            )
            summary = Snapshot(
                path=target,
                studies=count,
                locations=db.execute("SELECT COUNT(*) FROM locations").fetchone()[0],
                criteria=db.execute("SELECT COUNT(*) FROM criteria").fetchone()[0],
                flagged_studies=db.execute(
                    "SELECT COUNT(*) FROM studies WHERE review_reasons <> '[]'"
                ).fetchone()[0],
                flagged_items=db.execute(
                    "SELECT COUNT(*) FROM criteria WHERE review_reasons <> '[]'"
                ).fetchone()[0],
                registry_timestamp=timestamp,
            )
        path.replace(target)
    return summary
