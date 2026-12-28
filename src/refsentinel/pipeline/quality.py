"""Data-quality checks, run after each layer. An "error" check stops the pipeline; a
"warn" check is reported but does not.

Thresholds are deliberately loose enough to survive normal day-to-day variation and tight
enough to catch the failures that matter: a truncated download, a schema change upstream,
a parser bug that drops identifiers, duplicate keys, or a stale source.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb

DOI_RE = r"^10\.\d{4,9}/\S+$"


@dataclass(frozen=True)
class Limits:
    """Minimum sizes that a real run must reach. Tests use tiny fixtures with tiny limits."""

    pubmed_min_rows: int = 1000
    rw_min_rows: int = 50_000
    min_retracted: int = 10_000


@dataclass
class Check:
    layer: str
    name: str
    passed: bool
    detail: str
    level: str = "error"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _one(con: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | None = None) -> Any:
    row = con.execute(sql, params or []).fetchone()
    return row[0] if row else None


def silver_pubmed(path: Path, min_rows: int = 1000) -> list[Check]:
    con = duckdb.connect()
    src = f"read_parquet('{path.as_posix()}')"
    n = _one(con, f"SELECT count(*) FROM {src}")
    out = [Check("silver", f"{path.name}: has rows", n >= min_rows, f"{n} articles")]
    if not n:
        return out
    bad_pmid = _one(
        con,
        f"SELECT count(*) FROM {src} WHERE pmid IS NULL OR NOT regexp_matches(pmid, '^[0-9]+$')",
    )
    out.append(Check("silver", f"{path.name}: pmid numeric", bad_pmid == 0, f"{bad_pmid} bad"))
    dup = _one(con, f"SELECT count(*) - count(DISTINCT (pmid, version)) FROM {src}")
    out.append(
        Check("silver", f"{path.name}: (pmid, version) unique", dup == 0, f"{dup} duplicates")
    )
    no_title = _one(con, f"SELECT avg((title IS NULL)::INT) FROM {src}")
    out.append(
        Check("silver", f"{path.name}: title present", no_title < 0.01, f"{no_title:.2%} missing")
    )
    bad_doi = _one(
        con,
        f"SELECT count(*) FROM {src} WHERE doi IS NOT NULL AND NOT regexp_matches(doi, ?)",
        [DOI_RE],
    )
    out.append(Check("silver", f"{path.name}: DOI format", bad_doi == 0, f"{bad_doi} malformed"))
    with_doi = _one(con, f"SELECT avg((doi IS NOT NULL)::INT) FROM {src}")
    out.append(
        Check(
            "silver",
            f"{path.name}: DOI coverage",
            with_doi > 0.5,
            f"{with_doi:.1%} have a DOI",
            "warn",
        )
    )
    hi = date.today().year + 2  # journals date some issues 1-2 years ahead
    bad_year = _one(
        con, f"SELECT count(*) FROM {src} WHERE year IS NOT NULL AND (year < 1700 OR year > {hi})"
    )
    out.append(
        Check("silver", f"{path.name}: year in range", bad_year == 0, f"{bad_year} out of range")
    )
    return out


def silver_rw(path: Path, min_rows: int = 50_000) -> list[Check]:
    con = duckdb.connect()
    src = f"read_parquet('{path.as_posix()}')"
    n = _one(con, f"SELECT count(*) FROM {src}")
    out = [
        Check(
            "silver",
            "retraction_watch: row count",
            n >= min_rows,
            f"{n} rows (a truncated download would show far fewer than {min_rows})",
        )
    ]
    if not n:
        return out
    dup = _one(con, f"SELECT count(*) - count(DISTINCT record_id) FROM {src}")
    out.append(Check("silver", "retraction_watch: record_id unique", dup == 0, f"{dup} duplicates"))
    odd = _one(
        con,
        # NOT IN is NULL for a missing type, which would let those rows (dropped later) pass
        f"SELECT list(DISTINCT coalesce(nature, '(missing)')) FROM {src} WHERE nature IS NULL "
        "OR nature NOT IN ('Retraction', 'Expression of concern', 'Correction', 'Reinstatement')",
    )
    out.append(
        Check(
            "silver",
            "retraction_watch: known notice types",
            not odd,
            f"unexpected: {odd}" if odd else "all known",
        )
    )
    undated = _one(con, f"SELECT avg((retraction_date IS NULL)::INT) FROM {src}")
    out.append(
        Check("silver", "retraction_watch: dates parse", undated < 0.01, f"{undated:.2%} unparsed")
    )
    keyed = _one(
        con, f"SELECT avg((original_doi IS NOT NULL OR original_pmid IS NOT NULL)::INT) FROM {src}"
    )
    out.append(
        Check(
            "silver",
            "retraction_watch: identifier coverage",
            keyed > 0.85,
            f"{keyed:.1%} of notices name a DOI or PMID",
        )
    )
    bad_doi = _one(
        con,
        f"SELECT count(*) FROM {src} WHERE original_doi IS NOT NULL "
        "AND NOT regexp_matches(original_doi, ?)",
        [DOI_RE],
    )
    out.append(
        Check("silver", "retraction_watch: DOI format", bad_doi == 0, f"{bad_doi} malformed")
    )
    snap = _one(con, f"SELECT max(snapshot) FROM {src}")
    age = (datetime.now(UTC).date() - date.fromisoformat(snap)).days if snap else 999
    out.append(
        Check(
            "silver",
            "retraction_watch: fresh",
            age <= 3,
            f"snapshot {snap}, {age} days old",
            "warn",
        )
    )
    return out


def gold(con: duckdb.DuckDBPyConnection, min_retracted: int = 10_000) -> list[Check]:
    out = []
    dup = _one(con, "SELECT count(*) - count(DISTINCT pmid) FROM records")
    out.append(Check("gold", "records: one row per pmid", dup == 0, f"{dup} duplicates"))
    dup = _one(con, "SELECT count(*) - count(DISTINCT (key_type, key)) FROM status")
    out.append(Check("gold", "status: one row per identifier", dup == 0, f"{dup} duplicates"))
    n = _one(con, "SELECT count(*) FILTER (WHERE retracted) FROM status")
    out.append(
        Check(
            "gold", "status: retractions present", n >= min_retracted, f"{n} retracted identifiers"
        )
    )
    # Every Retraction Watch retraction with a DOI must surface as retracted or reinstated.
    lost = _one(
        con,
        """
        SELECT count(*) FROM notices n
        WHERE n.source = 'retraction_watch' AND n.nature = 'Retraction' AND n.doi IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM status s WHERE s.key_type = 'doi' AND s.key = n.doi
                          AND (s.retracted OR s.reinstated))""",
    )
    out.append(Check("gold", "status: no retraction lost", lost == 0, f"{lost} lost"))
    pm = _one(con, "SELECT count(*) FROM notices WHERE source = 'pubmed' AND nature = 'Retraction'")
    out.append(
        Check("gold", "notices: PubMed retraction links found", pm > 0, f"{pm} links", "warn")
    )
    return out


def failed(checks: list[Check]) -> list[Check]:
    return [c for c in checks if not c.passed and c.level == "error"]
