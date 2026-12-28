"""NCBI E-utilities for PubMed: PMID summaries and title / DOI searches.

ESummary calls are micro-batched: every PMID requested within a short window, across all
references being checked, goes out in one call (up to 200 ids). Each summary is cached
per PMID, so later runs reuse them whatever batch they arrived in.
"""

from __future__ import annotations

import asyncio
import os
import re
import weakref
from typing import Any

from ..http import Cache, HttpClient, UpstreamError, default_body_ok
from ..models import PaperRecord

BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
NAME = "pubmed"
SUMMARY_TTL = 3 * 86400  # short: retraction links can appear at any time
BATCH_WINDOW = 0.15
BATCH_MAX = 200

_STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "in",
    "into",
    "is",
    "it",
    "of",
    "on",
    "or",
    "the",
    "to",
    "with",
    "without",
    "vs",
    "versus",
    "its",
    "their",
}
_INITIALS = re.compile(r"^[A-Z]{1,3}$")
_DASH = re.compile(r"[-‐-―−]")

# PubMed "references" link types (ESummary JSON) and what they mean for the cited work
_RETRACTED_LINKS = {"retraction in", "partial retraction in"}
_NOTICE_LINKS = {
    "expression of concern in": "expression_of_concern",
    "erratum in": "correction",
    "retracted and republished in": "retracted_and_republished",
    "update in": "update",
}
_NOTICE_PUBTYPES = {"retraction of publication", "published erratum", "expression of concern"}


def _params(extra: dict[str, Any]) -> dict[str, Any]:
    p = {"db": "pubmed", "retmode": "json", "tool": "refsentinel", **extra}
    if key := os.getenv("NCBI_API_KEY"):
        p["api_key"] = key
    if email := os.getenv("REFSENTINEL_MAILTO"):
        p["email"] = email
    return p


def surname(name: str) -> str:
    """'van der Berg J' -> 'van der Berg'; 'Wakefield AJ' -> 'Wakefield'."""
    parts = name.split()
    if len(parts) > 1 and _INITIALS.match(parts[-1]):
        parts = parts[:-1]
    return " ".join(parts)


def to_record(doc: dict[str, Any]) -> PaperRecord | None:
    if not isinstance(doc, dict) or "error" in doc:
        return None
    title = (doc.get("title") or "").strip()
    if not title:
        return None
    ids = {a.get("idtype"): a.get("value") for a in (doc.get("articleids") or [])}
    year_m = re.search(r"\d{4}", doc.get("pubdate") or doc.get("epubdate") or "")
    pubtypes = {str(p).lower() for p in (doc.get("pubtype") or [])}
    links = {str(r.get("reftype", "")).lower() for r in (doc.get("references") or [])}
    notices = sorted({v for k, v in _NOTICE_LINKS.items() if k in links})
    pmid = str(doc.get("uid"))
    pmc = ids.get("pmc") or ids.get("pmcid")
    if pmc and not pmc.upper().startswith("PMC"):
        pmc = None
    authors = [
        surname(a["name"])
        for a in (doc.get("authors") or [])
        if (a.get("name") or "").strip() and a.get("authtype", "Author") == "Author"
    ]
    return PaperRecord(
        source=NAME,
        title=re.sub(r"<[^>]+>", "", title).rstrip("."),
        authors=[a for a in authors if a],
        year=int(year_m.group()) if year_m else None,
        journal=doc.get("fulljournalname") or doc.get("source"),
        volume=doc.get("volume") or None,
        first_page=_DASH.split(doc.get("pages") or "")[0].strip() or None,
        doi=(ids.get("doi") or "").lower() or None,
        pmid=pmid,
        pmcid=pmc.upper() if pmc else None,
        is_retracted="retracted publication" in pubtypes or bool(links & _RETRACTED_LINKS),
        notices=notices,
        is_notice=bool(pubtypes & _NOTICE_PUBTYPES),
        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
    )


def _summary_key(pmid: str) -> str:
    return Cache.key(f"{BASE}/esummary.fcgi#pmid", {"id": pmid})


class _SummaryBatcher:
    def __init__(self, http: HttpClient) -> None:
        self.http = http
        self.waiting: dict[str, list[asyncio.Future[dict[str, Any] | None]]] = {}
        self.flusher: asyncio.Task[None] | None = None

    async def get(self, pmids: list[str]) -> list[dict[str, Any] | None]:
        loop = asyncio.get_running_loop()
        futs: list[asyncio.Future[dict[str, Any] | None]] = []
        for p in pmids:
            f: asyncio.Future[dict[str, Any] | None] = loop.create_future()
            hit = self.http.cache.get(_summary_key(p), SUMMARY_TTL) if self.http.cache else None
            if hit is not None:
                f.set_result(hit)
            else:
                self.waiting.setdefault(p, []).append(f)
            futs.append(f)
        if self.waiting and self.flusher is None:
            self.flusher = asyncio.create_task(self._flush())
        return list(await asyncio.gather(*futs))

    async def _flush(self) -> None:
        await asyncio.sleep(BATCH_WINDOW)
        waiting, self.waiting, self.flusher = self.waiting, {}, None
        ids = list(waiting)
        for i in range(0, len(ids), BATCH_MAX):
            chunk = ids[i : i + BATCH_MAX]
            try:
                body = await self.http.get_json(
                    f"{BASE}/esummary.fcgi", _params({"id": ",".join(chunk)}), use_cache=False
                )
                result = (body or {}).get("result") or {}
                if not isinstance(result, dict):  # else every waiter hangs until the deadline
                    raise UpstreamError("eutils.ncbi.nlm.nih.gov returned an unexpected summary")
            except Exception as exc:  # handed to every waiter
                for p in chunk:
                    for f in waiting[p]:
                        if not f.done():
                            f.set_exception(exc)
                continue
            for p in chunk:
                doc = result.get(p)
                if isinstance(doc, dict) and "error" not in doc and self.http.cache:
                    self.http.cache.put(_summary_key(p), doc)
                for f in waiting[p]:
                    if not f.done():
                        f.set_result(doc if isinstance(doc, dict) else None)


_batchers: weakref.WeakKeyDictionary[HttpClient, _SummaryBatcher] = weakref.WeakKeyDictionary()


async def summaries(http: HttpClient, pmids: list[str]) -> list[PaperRecord]:
    if not pmids:
        return []
    batcher = _batchers.get(http)
    if batcher is None:
        batcher = _batchers[http] = _SummaryBatcher(http)
    docs = await batcher.get([str(p) for p in pmids])
    return [r for r in (to_record(d) for d in docs if d) if r]


async def search(http: HttpClient, term: str, retmax: int = 5) -> list[PaperRecord]:
    body = await http.get_json(
        f"{BASE}/esearch.fcgi", _params({"term": term, "retmax": retmax, "sort": "relevance"})
    )
    if not default_body_ok(body):  # HTTP 200 carrying a backend error is not "no hits"
        raise UpstreamError("eutils.ncbi.nlm.nih.gov returned an error")
    pmids = ((body or {}).get("esearchresult") or {}).get("idlist") or []
    return await summaries(http, pmids)


def title_query(title: str) -> str:
    """Every content word must appear in the title field. Exact phrases are too brittle,
    and untagged words get expanded across all fields by PubMed's term mapping."""
    words = [w for w in re.sub(r"[^\w\s-]", " ", title).split() if w.lower() not in _STOPWORDS]
    return " AND ".join(f"{w}[ti]" for w in words[:20])


async def by_title(http: HttpClient, title: str) -> list[PaperRecord]:
    q = title_query(title)
    return await search(http, q) if q else []


async def by_doi(http: HttpClient, doi: str) -> list[PaperRecord]:
    return await search(http, f'"{doi}"[doi]', retmax=2)
