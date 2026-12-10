"""Gold layer: run the SQL models in DuckDB, export Parquet, and build the runtime index.

The checker must not need DuckDB at runtime, so the status table is also written to a
small SQLite file with one indexed lookup table (`status`) and a `meta` table.
"""

from __future__ import annotations

import json
import sqlite3
from importlib import resources
from pathlib import Path
from typing import Any

import duckdb

from .lake import Lake, now

MODELS = ("01_records.sql", "02_notices.sql", "03_status.sql")


def _sql(name: str, lake: Lake) -> str:
    text = resources.files("citeproof.pipeline").joinpath("sql", name).read_text()
    return text.format(
        silver_pubmed=lake.silver_pubmed.as_posix(),
        silver_deleted=(lake.silver_pubmed.parent / "pubmed_deleted").as_posix(),
        silver_rw=lake.silver_rw.as_posix(),
    )


def connect(lake: Lake) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(lake.gold / "lake.duckdb"))


def build(lake: Lake, export: bool = True) -> dict[str, int]:
    """Run every model in order and export the results. Returns row counts.

    export=False leaves the SQLite index alone, so a run can check gold quality first and
    only then call publish_index; a failed run never replaces a good index.
    """
    con = connect(lake)
    try:
        for m in MODELS:
            con.execute(_sql(m, lake))
        counts = {}
        for table in ("records", "notices", "status"):
            dest = (lake.gold / f"{table}.parquet").as_posix()
            con.execute(f"COPY {table} TO '{dest}' (FORMAT parquet, COMPRESSION zstd)")
            row = con.execute(f"SELECT count(*) FROM {table}").fetchone()
            counts[table] = int(row[0]) if row else 0
        if export:
            export_index(con, lake.index_db, counts)
        return counts
    finally:
        con.close()


def publish_index(lake: Lake, counts: dict[str, int]) -> None:
    con = connect(lake)
    try:
        export_index(con, lake.index_db, counts)
    finally:
        con.close()


def export_index(con: duckdb.DuckDBPyConnection, path: Path, counts: dict[str, int]) -> None:
    rows = con.execute(
        "SELECT key_type, key, retracted, reinstated, expression_of_concern, correction, "
        "CAST(retracted_on AS VARCHAR), CAST(last_notice AS VARCHAR), "
        "array_to_string(sources, ',') "
        "FROM status"
    ).fetchall()
    rw = con.execute(
        "SELECT max(snapshot) FROM read_parquet(?)",
        [str(path.parent.parent / "silver" / "retraction_watch" / "*.parquet")],
    ).fetchone()
    files = con.execute(
        "SELECT list(DISTINCT source_file ORDER BY source_file) FROM records"
    ).fetchone()
    meta: dict[str, Any] = {
        "built_at": now(),
        "retraction_watch_snapshot": rw[0] if rw else None,
        "pubmed_files": files[0] if files else [],
        "counts": counts,
    }
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    try:
        db.executescript(
            """
            CREATE TABLE status (
                key_type TEXT NOT NULL, key TEXT NOT NULL,
                retracted INTEGER NOT NULL, reinstated INTEGER NOT NULL,
                expression_of_concern INTEGER NOT NULL, correction INTEGER NOT NULL,
                retracted_on TEXT, last_notice TEXT, sources TEXT,
                PRIMARY KEY (key_type, key)
            ) WITHOUT ROWID;
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
            """
        )
        db.executemany("INSERT INTO status VALUES (?,?,?,?,?,?,?,?,?)", rows)
        db.executemany(
            "INSERT INTO meta VALUES (?,?)", [(k, json.dumps(v)) for k, v in meta.items()]
        )
        db.commit()
    finally:
        db.close()
    tmp.replace(path)  # atomic: a reader never sees a half-written index
