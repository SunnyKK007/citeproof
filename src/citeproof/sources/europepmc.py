"""Europe PMC REST search: a second biomedical index that also covers preprints."""

from __future__ import annotations

import re
from typing import Any

from ..http import HttpClient
from ..models import PaperRecord

BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
NAME = "europepmc"


def to_record(r: dict[str, Any]) -> PaperRecord | None:
    title = (r.get("title") or "").strip()
    if not title:
        return None
    authors = [a.strip().split()[0] for a in (r.get("authorString") or "").rstrip(".").split(",")]
    year = r.get("pubYear")
    pmid = r.get("pmid")
    doi = (r.get("doi") or "").lower() or None
    return PaperRecord(
        source=NAME,
        title=re.sub(r"<[^>]+>", "", title).rstrip("."),
        authors=[a for a in authors if a],
        year=int(year) if year and str(year).isdigit() else None,
        journal=r.get("journalTitle"),
        volume=r.get("journalVolume"),
        first_page=(r.get("pageInfo") or "").split("-")[0] or None,
        doi=doi,
        pmid=pmid,
        pmcid=r.get("pmcid"),
        url=f"https://europepmc.org/article/MED/{pmid}" if pmid else None,
    )


async def search(http: HttpClient, query: str, size: int = 5) -> list[PaperRecord]:
    body = await http.get_json(BASE, {"query": query, "format": "json", "pageSize": size})
    items = (body or {}).get("resultList", {}).get("result", [])
    return [r for r in (to_record(i) for i in items) if r]


async def by_title(http: HttpClient, title: str) -> list[PaperRecord]:
    clean = re.sub(r"[\"()\[\]:]", " ", title)
    return await search(http, f'TITLE:"{clean[:250]}"')


async def by_pmcid(http: HttpClient, pmcid: str) -> list[PaperRecord]:
    return await search(http, f"PMCID:{pmcid}", size=1)
