PRAGMA foreign_keys = ON;
PRAGMA user_version = 2;

-- A file is one snapshot. The registry processing time, our retrieval time and
-- each sponsor's last update date have different meanings.
CREATE TABLE snapshot (
    source_url TEXT NOT NULL,
    query_json TEXT NOT NULL,
    registry_timestamp TEXT NOT NULL,
    fetched_at_utc TEXT NOT NULL,
    requested_limit INTEGER CHECK (requested_limit > 0),
    parser_version INTEGER NOT NULL
);

CREATE TABLE studies (
    nct_id TEXT PRIMARY KEY NOT NULL,
    registry_url TEXT NOT NULL,
    brief_title TEXT NOT NULL,
    overall_status TEXT NOT NULL CHECK (overall_status = 'RECRUITING'),
    study_type TEXT NOT NULL CHECK (study_type = 'INTERVENTIONAL'),
    last_update TEXT,
    conditions_json TEXT NOT NULL,
    phases_json TEXT NOT NULL,
    primary_purpose TEXT,
    minimum_age TEXT,
    maximum_age TEXT,
    sex TEXT,
    eligibility_text TEXT,
    review_reasons TEXT NOT NULL
);

CREATE TABLE locations (
    nct_id TEXT NOT NULL REFERENCES studies,
    ordinal INTEGER NOT NULL,
    facility TEXT,
    city TEXT,
    state TEXT,
    country TEXT,
    status TEXT,
    PRIMARY KEY (nct_id, ordinal)
);
CREATE INDEX locations_by_place ON locations(country, city, status);

CREATE TABLE criteria (
    nct_id TEXT NOT NULL REFERENCES studies,
    ordinal INTEGER NOT NULL CHECK (ordinal > 0),
    section TEXT NOT NULL CHECK (section IN ('inclusion', 'exclusion', 'unknown')),
    heading TEXT,
    start_offset INTEGER NOT NULL CHECK (start_offset >= 0),
    end_offset INTEGER NOT NULL CHECK (end_offset > start_offset),
    quote TEXT NOT NULL CHECK (length(quote) = end_offset - start_offset),
    parent_ordinal INTEGER CHECK (parent_ordinal < ordinal),
    review_reasons TEXT NOT NULL,
    notes TEXT NOT NULL,
    child_logic TEXT CHECK (child_logic IN ('any_of', 'all_of')),
    PRIMARY KEY (nct_id, ordinal),
    FOREIGN KEY (nct_id, parent_ordinal) REFERENCES criteria(nct_id, ordinal)
);

-- Include study-level issues even when no criterion could be extracted.
CREATE VIEW review_queue AS
SELECT nct_id, NULL AS ordinal, review_reasons FROM studies WHERE review_reasons <> '[]'
UNION ALL
SELECT nct_id, ordinal, review_reasons FROM criteria WHERE review_reasons <> '[]';
