"""Europe PMC REST search: a second biomedical index that also covers preprints."""

from __future__ import annotations

import re
from typing import Any

from ..http import HttpClient
from ..models import PaperRecord

BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
NAME = "europepmc"
_DASH = re.compile(r"[-‐-―−]")
_INITIALS = re.compile(r"^[A-Z]{1,3}$")


def authors_from(author_string: str | None) -> list[str]:
    """'van der Berg J, Smith AB, et al.' -> ['van der Berg', 'Smith']."""
    out: list[str] = []
    for chunk in (author_string or "").rstrip(" .").split(","):
        parts = chunk.split()
        if not parts or parts[0].lower() in {"et", "et al"}:
            continue
        if len(parts) > 1 and _INITIALS.match(parts[-1]):
            parts = parts[:-1]
        out.append(" ".join(parts))
    return out


def to_record(r: dict[str, Any]) -> PaperRecord | None:
    if not isinstance(r, dict):
        return None
    title = (r.get("title") or "").strip()
    if not title:
        return None
    year = r.get("pubYear")
    pmid = r.get("pmid")
    doi = (r.get("doi") or "").lower() or None
    pmcid = r.get("pmcid")
    return PaperRecord(
        source=NAME,
        title=re.sub(r"<[^>]+>", "", title).rstrip("."),
        authors=authors_from(r.get("authorString")),
        year=int(year) if year and str(year).isdigit() else None,
        journal=r.get("journalTitle"),
        volume=r.get("journalVolume"),
        first_page=_DASH.split(r.get("pageInfo") or "")[0].strip() or None,
        doi=doi,
        pmid=pmid,
        pmcid=pmcid.upper() if pmcid else None,
        is_preprint=r.get("source") == "PPR",
        url=f"https://europepmc.org/article/MED/{pmid}" if pmid else None,
    )


async def search(http: HttpClient, query: str, size: int = 5) -> list[PaperRecord]:
    body = await http.get_json(BASE, {"query": query, "format": "json", "pageSize": size})
    items = ((body or {}).get("resultList") or {}).get("result") or []
    return [r for r in (to_record(i) for i in items) if r]


def _quoted(s: str) -> str:
    return re.sub(r"[\"()\[\]:]", " ", s).strip()


async def by_title(http: HttpClient, title: str) -> list[PaperRecord]:
    return await search(http, f'TITLE:"{_quoted(title)[:250]}"')


async def by_pmcid(http: HttpClient, pmcid: str) -> list[PaperRecord]:
    return await search(http, f"PMCID:{pmcid}", size=1)


_TAG = re.compile(r"<[^>]+>")


async def abstract(http: HttpClient, pmid: str) -> str | None:
    """Plain-text abstract of a PubMed record, or None if it has none.

    Europe PMC's 'core' result carries the abstract as light HTML (section headings in
    <h4>, <b> and <i> runs); tags are dropped and headings kept as words.
    """
    if not pmid.isdigit():
        raise ValueError(f"not a PMID: {pmid!r}")
    body = await http.get_json(
        BASE,
        {"query": f"EXT_ID:{pmid} AND SRC:MED", "resultType": "core", "format": "json"},
    )
    items = ((body or {}).get("resultList") or {}).get("result") or []
    text = (items[0].get("abstractText") or "") if items and isinstance(items[0], dict) else ""
    text = re.sub(r"\s+", " ", _TAG.sub(" ", text)).strip()
    return text or None
