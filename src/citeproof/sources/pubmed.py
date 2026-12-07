"""NCBI E-utilities for PubMed: PMID summaries and title / DOI searches."""

from __future__ import annotations

import os
import re
from typing import Any

from ..http import HttpClient
from ..models import PaperRecord

BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
NAME = "pubmed"


def _params(extra: dict[str, Any]) -> dict[str, Any]:
    p = {"db": "pubmed", "retmode": "json", "tool": "citeproof", **extra}
    if key := os.getenv("NCBI_API_KEY"):
        p["api_key"] = key
    if email := os.getenv("CITEPROOF_MAILTO"):
        p["email"] = email
    return p


def to_record(doc: dict[str, Any]) -> PaperRecord | None:
    title = (doc.get("title") or "").strip()
    if not title or "error" in doc:
        return None
    ids = {a.get("idtype"): a.get("value") for a in doc.get("articleids", [])}
    year_m = re.search(r"\d{4}", doc.get("pubdate", "") or doc.get("epubdate", ""))
    pubtypes = [p.lower() for p in doc.get("pubtype", [])]
    pmid = str(doc.get("uid"))
    pmc = ids.get("pmc") or ids.get("pmcid")
    if pmc and not pmc.upper().startswith("PMC"):
        pmc = None
    return PaperRecord(
        source=NAME,
        title=re.sub(r"<[^>]+>", "", title).rstrip("."),
        authors=[a["name"].split()[0] for a in doc.get("authors", []) if a.get("name")],
        year=int(year_m.group()) if year_m else None,
        journal=doc.get("fulljournalname") or doc.get("source"),
        volume=doc.get("volume") or None,
        first_page=(doc.get("pages") or "").split("-")[0] or None,
        doi=(ids.get("doi") or "").lower() or None,
        pmid=pmid,
        pmcid=pmc.upper() if pmc else None,
        is_retracted="retracted publication" in pubtypes,
        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
    )


async def summaries(http: HttpClient, pmids: list[str]) -> list[PaperRecord]:
    if not pmids:
        return []
    body = await http.get_json(f"{BASE}/esummary.fcgi", _params({"id": ",".join(pmids)}))
    result = (body or {}).get("result", {})
    return [r for r in (to_record(result[u]) for u in result.get("uids", [])) if r]


async def search(http: HttpClient, term: str, retmax: int = 5) -> list[PaperRecord]:
    body = await http.get_json(f"{BASE}/esearch.fcgi", _params({"term": term, "retmax": retmax}))
    pmids = (body or {}).get("esearchresult", {}).get("idlist", [])
    return await summaries(http, pmids)


async def by_title(http: HttpClient, title: str) -> list[PaperRecord]:
    words = re.sub(r"[^\w\s-]", " ", title).split()
    return await search(http, " ".join(words[:25]) + "[Title]")


async def by_doi(http: HttpClient, doi: str) -> list[PaperRecord]:
    return await search(http, f"{doi}[DOI]", retmax=2)
