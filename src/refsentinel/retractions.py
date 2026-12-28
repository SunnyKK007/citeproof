"""Offline retraction index, built daily by the data pipeline (refsentinel.pipeline).

The index is a small SQLite file mapping a DOI or PMID to its editorial status, merged from
Retraction Watch and PubMed's own retraction links. It complements the live checks: Retraction
Watch lists many retractions that neither PubMed nor the publisher's Crossref record marks.
When no index file exists, lookups return None and the checker works as before.

Location: $REFSENTINEL_RETRACTION_INDEX, else ~/.cache/refsentinel/retractions.sqlite, else the
local lake (data/lake/gold/retractions.sqlite).
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Status:
    retracted: bool
    reinstated: bool
    expression_of_concern: bool
    correction: bool
    retracted_on: str | None
    sources: tuple[str, ...]


def candidates() -> list[Path]:
    env = os.getenv("REFSENTINEL_RETRACTION_INDEX")
    if env:
        return [Path(env)]
    return [
        Path.home() / ".cache/refsentinel/retractions.sqlite",
        Path.cwd() / "data/lake/gold/retractions.sqlite",
    ]


class RetractionIndex:
    def __init__(self, path: Path):
        self.path = path
        self._db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        # connect() does not read the file; fail here, not on the first lookup
        self._db.execute("SELECT 1 FROM status LIMIT 1").fetchall()

    def _get(self, key_type: str, key: str) -> Status | None:
        row = self._db.execute(
            "SELECT retracted, reinstated, expression_of_concern, correction, retracted_on, "
            "sources FROM status WHERE key_type = ? AND key = ?",
            (key_type, key),
        ).fetchone()
        if not row:
            return None
        return Status(
            bool(row[0]),
            bool(row[1]),
            bool(row[2]),
            bool(row[3]),
            row[4],
            tuple(s for s in (row[5] or "").split(",") if s),
        )

    def lookup(self, doi: str | None = None, pmid: str | None = None) -> Status | None:
        """Status by DOI, else by PMID. DOIs are matched case-insensitively."""
        hits = [
            s
            for s in (
                self._get("doi", doi.strip().lower()) if doi else None,
                self._get("pmid", pmid.strip()) if pmid else None,
            )
            if s
        ]
        if not hits:
            return None
        if len(hits) == 1:
            return hits[0]
        a, b = hits
        return Status(
            a.retracted or b.retracted,
            a.reinstated and b.reinstated,
            a.expression_of_concern or b.expression_of_concern,
            a.correction or b.correction,
            a.retracted_on or b.retracted_on,
            tuple(sorted(set(a.sources) | set(b.sources))),
        )

    def meta(self) -> dict[str, object]:
        return {k: json.loads(v) for k, v in self._db.execute("SELECT k, v FROM meta")}


def default_index() -> RetractionIndex | None:
    # keyed on path and mtime, so a refreshed or newly installed index is picked up
    return _open(tuple((str(p), p.stat().st_mtime_ns) for p in candidates() if p.exists()))


@lru_cache(maxsize=2)
def _open(found: tuple[tuple[str, int], ...]) -> RetractionIndex | None:
    for p, _ in found:
        try:
            return RetractionIndex(Path(p))
        except sqlite3.Error as e:  # truncated download, wrong file: try the next one
            log.warning("ignoring unreadable retraction index %s: %s", p, e)
    return None
