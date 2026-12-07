"""Stage 0 of the cascade: find the real paper behind each reference and judge the match.

Approach (adapted from Crossref's search-then-validate matching): gather candidates from
every source in parallel, re-score each candidate against the fields we parsed, then pick
the best and explain the verdict with a field-by-field diff.
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import Awaitable

from rapidfuzz import fuzz

from .http import HttpClient
from .models import CitationResult, FieldDiff, PaperRecord, ParsedReference, Verdict
from .parse import parse_reference, split_references
from .sources import crossref, europepmc, pubmed

STRONG_TITLE = 0.90  # title similarity above this means "same paper"
MATCH_FLOOR = 0.60  # overall score below this means "not found"

WEIGHTS = {"title": 0.55, "author": 0.15, "year": 0.15, "volume": 0.075, "page": 0.075}


def _norm(s: str | None) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]+", " ", s.lower()).strip()


def title_similarity(a: str | None, b: str | None) -> float:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    # token_sort guards against word-order changes; ratio penalises missing words
    return min(fuzz.token_sort_ratio(a, b), fuzz.ratio(a, b) + 10) / 100.0


def score(ref: ParsedReference, rec: PaperRecord) -> tuple[float, dict[str, float]]:
    """Weighted agreement over the fields the reference actually states (0..1)."""
    parts: dict[str, float] = {}
    if ref.title:
        parts["title"] = title_similarity(ref.title, rec.title)
    if ref.first_author and rec.authors:
        parts["author"] = 1.0 if _norm(ref.first_author) == _norm(rec.authors[0]) else (
            0.5 if _norm(ref.first_author) in {_norm(a) for a in rec.authors} else 0.0
        )
    if ref.year and rec.year:
        gap = abs(ref.year - rec.year)
        parts["year"] = 1.0 if gap == 0 else 0.6 if gap == 1 else 0.0
    if ref.volume and rec.volume:
        parts["volume"] = 1.0 if ref.volume == rec.volume else 0.0
    if ref.first_page and rec.first_page:
        parts["page"] = 1.0 if ref.first_page.lower() == rec.first_page.lower() else 0.0
    id_hit = (ref.doi and ref.doi == rec.doi) or (ref.pmid and ref.pmid == rec.pmid)
    if not parts:
        return (0.9 if id_hit else 0.0), parts
    total = sum(WEIGHTS[k] for k in parts)
    s = sum(WEIGHTS[k] * v for k, v in parts.items()) / total
    if id_hit and parts.get("title", 1.0) >= STRONG_TITLE:
        s = max(s, 0.95)
    return s, parts


def diffs(ref: ParsedReference, rec: PaperRecord) -> list[FieldDiff]:
    out: list[FieldDiff] = []
    if ref.first_author and rec.authors and _norm(ref.first_author) != _norm(rec.authors[0]):
        out.append(FieldDiff(field="first_author", cited=ref.first_author, actual=rec.authors[0]))
    if ref.year and rec.year and ref.year != rec.year:
        out.append(FieldDiff(field="year", cited=str(ref.year), actual=str(rec.year)))
    if ref.volume and rec.volume and ref.volume != rec.volume:
        out.append(FieldDiff(field="volume", cited=ref.volume, actual=rec.volume))
    if ref.first_page and rec.first_page and ref.first_page.lower() != rec.first_page.lower():
        out.append(FieldDiff(field="first_page", cited=ref.first_page, actual=rec.first_page))
    if ref.doi and rec.doi and ref.doi != rec.doi:
        out.append(FieldDiff(field="doi", cited=ref.doi, actual=rec.doi))
    if ref.pmid and rec.pmid and ref.pmid != rec.pmid:
        out.append(FieldDiff(field="pmid", cited=ref.pmid, actual=rec.pmid))
    return out


async def _safe(coro: Awaitable[object]) -> list[PaperRecord]:
    try:
        res = await coro
    except Exception:  # one upstream failing must not sink the whole check
        return []
    if res is None:
        return []
    return res if isinstance(res, list) else [res]  # type: ignore[list-item]


async def gather_candidates(http: HttpClient, ref: ParsedReference) -> list[PaperRecord]:
    tasks: list[Awaitable[object]] = []
    if ref.doi:
        tasks += [crossref.by_doi(http, ref.doi), pubmed.by_doi(http, ref.doi)]
    if ref.pmid:
        tasks.append(pubmed.summaries(http, [ref.pmid]))
    if ref.pmcid:
        tasks.append(europepmc.by_pmcid(http, ref.pmcid))
    tasks.append(crossref.search(http, ref.raw))
    if ref.title:
        tasks += [pubmed.by_title(http, ref.title), europepmc.by_title(http, ref.title)]
    results = await asyncio.gather(*(_safe(t) for t in tasks))
    return [r for batch in results for r in batch]


def _same_work(a: PaperRecord, b: PaperRecord) -> bool:
    return bool(
        (a.doi and a.doi == b.doi)
        or (a.pmid and a.pmid == b.pmid)
        or title_similarity(a.title, b.title) >= 0.97
    )


def judge(ref: ParsedReference, candidates: list[PaperRecord]) -> CitationResult:
    sources = sorted({c.source for c in candidates})
    if not candidates:
        return CitationResult(
            reference=ref, verdict=Verdict.NOT_FOUND, confidence=0.7, sources_checked=sources,
            explanation="Not found in PubMed, Crossref or Europe PMC.",
        )
    scored = sorted(((score(ref, c), c) for c in candidates), key=lambda x: -x[0][0])
    (best_score, parts), best = scored[0]
    # Merge identifiers and retraction flags across sources describing the same work
    twins = [c for c in candidates if _same_work(best, c)]
    best = best.model_copy(update={
        "doi": best.doi or next((t.doi for t in twins if t.doi), None),
        "pmid": best.pmid or next((t.pmid for t in twins if t.pmid), None),
        "pmcid": best.pmcid or next((t.pmcid for t in twins if t.pmcid), None),
        "is_retracted": any(t.is_retracted for t in twins),
    })
    sources = sorted({t.source for t in twins})

    # The title is decisive: a weak title match cannot be rescued by a matching year or page,
    # unless the cited DOI/PMID points straight at this record.
    id_hit = bool((ref.doi and ref.doi == best.doi) or (ref.pmid and ref.pmid == best.pmid))
    weak_title = "title" in parts and parts["title"] < MATCH_FLOOR and not id_hit
    if best_score < MATCH_FLOOR or weak_title:
        return CitationResult(
            reference=ref, verdict=Verdict.NOT_FOUND,
            confidence=round(max(1 - best_score, 1 - parts.get("title", best_score)), 2),
            sources_checked=sorted({c.source for c in candidates}),
            explanation=(
                "No record in PubMed, Crossref or Europe PMC matches this reference "
                f"(closest match scored {best_score:.2f}). It may be fabricated or badly garbled."
            ),
        )
    if best.is_retracted:
        return CitationResult(
            reference=ref, verdict=Verdict.RETRACTED, confidence=round(best_score, 2), match=best,
            diffs=diffs(ref, best), sources_checked=sources,
            explanation="This paper exists but has been retracted.",
        )
    d = diffs(ref, best)
    title_ok = parts.get("title", 1.0) >= STRONG_TITLE
    if title_ok and not d:
        verdict, why = Verdict.VERIFIED, "Matches a real record on every stated field."
    elif title_ok:
        verdict = Verdict.WRONG_METADATA
        why = "The paper exists, but some details differ: " + ", ".join(x.field for x in d) + "."
    else:
        verdict = Verdict.NEEDS_REVIEW
        why = "A similar paper exists, but the title only partly matches. Check by hand."
    return CitationResult(
        reference=ref, verdict=verdict, confidence=round(best_score, 2), match=best, diffs=d,
        sources_checked=sources, explanation=why,
    )


async def check_reference(http: HttpClient, raw: str) -> CitationResult:
    ref = parse_reference(raw)
    return judge(ref, await gather_candidates(http, ref))


async def check_text(
    text: str, http: HttpClient | None = None, concurrency: int = 4
) -> list[CitationResult]:
    """Check every reference in a pasted list. Order of results matches input order."""
    own = http is None
    client = http or HttpClient()
    sem = asyncio.Semaphore(concurrency)

    async def one(raw: str) -> CitationResult:
        async with sem:
            return await check_reference(client, raw)

    try:
        return list(await asyncio.gather(*(one(r) for r in split_references(text))))
    finally:
        if own:
            await client.aclose()
