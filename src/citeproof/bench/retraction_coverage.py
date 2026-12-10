"""How many known retractions do the live sources flag, and what does the offline index add?

Samples retractions from the Retraction Watch snapshot in the lake (fixed seed), asks
Crossref (by DOI) and PubMed (by PMID) the way the checker does, and compares with the
offline index. Writes bench/results/retraction-coverage.{json,md}.

    python -m citeproof.bench.retraction_coverage --n 300
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import time
from pathlib import Path
from typing import Any

import duckdb

from ..http import HttpClient
from ..pipeline.lake import Lake
from ..retractions import RetractionIndex
from ..sources import crossref, pubmed


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def sample(lake: Lake, n: int, seed: int) -> list[dict[str, Any]]:
    rel = duckdb.sql(
        f"""SELECT record_id, original_doi, original_pmid, retraction_date
            FROM read_parquet('{lake.silver_rw.as_posix()}/*.parquet')
            WHERE nature = 'Retraction' AND (original_doi IS NOT NULL OR original_pmid IS NOT NULL)
            ORDER BY record_id"""
    )
    assert rel is not None
    rows = rel.fetchall()
    pick = random.Random(seed).sample(rows, min(n, len(rows)))
    return [dict(zip(("record_id", "doi", "pmid", "date"), r, strict=True)) for r in pick]


async def live(http: HttpClient, item: dict[str, Any]) -> dict[str, Any]:
    t0 = time.perf_counter()
    cr = pm = None
    failed = []
    if item["doi"]:
        try:
            rec = await crossref.by_doi(http, item["doi"])
            cr = bool(rec and rec.is_retracted)
        except Exception:
            failed.append("crossref")
    if item["pmid"]:
        try:
            recs = await pubmed.summaries(http, [item["pmid"]])
            pm = any(r.is_retracted for r in recs)
        except Exception:
            failed.append("pubmed")
    return {
        **item,
        "crossref": cr,
        "pubmed": pm,
        "failed": failed,
        "live_ms": round((time.perf_counter() - t0) * 1000),
    }


async def run(items: list[dict[str, Any]], concurrency: int) -> list[dict[str, Any]]:
    http = HttpClient()
    sem = asyncio.Semaphore(concurrency)

    async def one(it: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            return await live(http, it)

    try:
        return list(await asyncio.gather(*(one(i) for i in items)))
    finally:
        await http.aclose()


def report(rows: list[dict[str, Any]], idx: RetractionIndex) -> dict[str, Any]:
    ok = [r for r in rows if not r["failed"]]
    t0 = time.perf_counter()
    for r in ok:
        st = idx.lookup(r["doi"], r["pmid"])
        r["index"] = bool(st and st.retracted)
    index_us = (time.perf_counter() - t0) / max(1, len(ok)) * 1e6
    n = len(ok)
    live_hit = sum(bool(r["crossref"] or r["pubmed"]) for r in ok)
    both = sum(bool(r["crossref"] or r["pubmed"] or r["index"]) for r in ok)
    only_index = sum(bool(r["index"] and not (r["crossref"] or r["pubmed"])) for r in ok)
    doi_rows = [r for r in ok if r["doi"]]
    pmid_only = [r for r in ok if not r["doi"]]
    lat = sorted(r["live_ms"] for r in ok)
    return {
        "n_sampled": len(rows),
        "n_answered": n,
        "live_flags": live_hit,
        "live_rate": live_hit / n if n else 0,
        "live_ci95": wilson(live_hit, n),
        "with_index_flags": both,
        "with_index_rate": both / n if n else 0,
        "with_index_ci95": wilson(both, n),
        "only_index": only_index,
        "crossref_rate_on_doi": sum(bool(r["crossref"]) for r in doi_rows) / max(1, len(doi_rows)),
        "n_with_doi": len(doi_rows),
        "n_pmid_only": len(pmid_only),
        "live_rate_pmid_only": sum(bool(r["pubmed"]) for r in pmid_only) / max(1, len(pmid_only)),
        "live_median_ms": lat[len(lat) // 2] if lat else None,
        "index_lookup_us": round(index_us, 1),
        "index_meta": idx.meta(),
    }


def markdown(s: dict[str, Any]) -> str:
    def pct(x: float) -> str:
        return f"{100 * x:.1f}%"

    lo, hi = s["live_ci95"]
    lo2, hi2 = s["with_index_ci95"]
    n = s["n_pmid_only"]
    pmid_line = (
        f"{n} sampled retractions have a PMID but no DOI; PubMed flagged "
        f"{pct(s['live_rate_pmid_only'])} of them."
        if n
        else "Every sampled retraction has a DOI, so PubMed-only coverage is not measured here."
    )
    return f"""# Retraction coverage: live sources vs the offline index

Random sample of {s["n_sampled"]} retractions from the Retraction Watch snapshot
{s["index_meta"].get("retraction_watch_snapshot")} (seeded), each looked up the way the checker
does: Crossref by DOI, PubMed by PMID. {s["n_answered"]} lookups completed.

| | Flagged as retracted | 95% CI |
|---|---|---|
| Live sources only (Crossref + PubMed) | {s["live_flags"]}/{s["n_answered"]} = {pct(s["live_rate"])} | {pct(lo)} to {pct(hi)} |
| Live sources + offline index | {s["with_index_flags"]}/{s["n_answered"]} = {pct(s["with_index_rate"])} | {pct(lo2)} to {pct(hi2)} |

- Retractions only the index caught: {s["only_index"]}.
- Crossref flagged {pct(s["crossref_rate_on_doi"])} of the {s["n_with_doi"]} sampled retractions that have a DOI.
- {pmid_line}
- Median live lookup {s["live_median_ms"]} ms (with the HTTP cache cold or warm as found);
  index lookup {s["index_lookup_us"]} microseconds, with no network.

The sample comes from the same database the index is built from, so the "with index" row is
coverage of Retraction Watch by construction; the useful number is the gap between the rows.
"""


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m citeproof.bench.retraction_coverage")
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--seed", type=int, default=13)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--lake", type=Path)
    ap.add_argument("--out", type=Path, default=Path("bench/results/retraction-coverage"))
    a = ap.parse_args()
    lake = Lake.at(a.lake)
    rows = asyncio.run(run(sample(lake, a.n, a.seed), a.concurrency))
    s = report(rows, RetractionIndex(lake.index_db))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.with_suffix(".json").write_text(
        json.dumps({"summary": s, "rows": rows}, indent=1, default=str)
    )
    a.out.with_suffix(".md").write_text(markdown(s))
    print(markdown(s))


if __name__ == "__main__":
    main()
