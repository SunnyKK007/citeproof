"""Stage 0 of the cascade: find the real paper behind each reference and judge the match.

Approach (adapted from Crossref's search-then-validate matching): gather candidates from
every source in parallel, re-score each candidate against the fields we parsed, then pick
the best and explain the verdict with a field-by-field diff.

Failure modes this is built to catch, from studies of LLM-fabricated references
(see docs/failure-modes.md): fully invented papers, real titles with invented authors,
real DOIs/PMIDs attached to another paper, chimeras mixing two real papers, one-token
title edits ("type 1" for "type 2"), placeholders, and retracted papers. Legitimate drift
(online vs print year, en-dash page ranges, compound surnames) must not be flagged.
"""

from __future__ import annotations

import asyncio
import html
import re
import unicodedata
from collections.abc import Awaitable, Iterable
from typing import NamedTuple

from rapidfuzz import fuzz

from .http import HttpClient
from .models import CitationResult, FieldDiff, PaperRecord, ParsedReference, Verdict
from .parse import _PARTICLES, parse_reference, split_references
from .retractions import default_index
from .sources import crossref, doiorg, europepmc, pubmed

STRONG_TITLE = 0.90  # title similarity above this means "same paper"
MATCH_FLOOR = 0.60  # overall score below this means "not found"
TWIN_TITLE = 0.97  # two records with titles this close may describe the same work
# Backstop only: per-call timeouts and bounded retries in HttpClient do the real work.
# This includes time queued behind the rate limiter, so it must be generous.
SOURCE_DEADLINE = 180.0

WEIGHTS = {"title": 0.55, "author": 0.15, "year": 0.15, "volume": 0.075, "page": 0.075}
ALL_SOURCES = (crossref.NAME, europepmc.NAME, pubmed.NAME)

# Publisher prefixes on a retracted paper's own title, e.g. Elsevier's "RETRACTED: "
RETRACTED_PREFIX = re.compile(r"^\s*(?:retracted|withdrawn)\s*(?:article)?\s*[:\-–—]\s*", re.I)
NOTICE_RE = re.compile(
    r"^\s*(?:notice of\s+)?(retraction|withdrawal|correction|erratum|corrigendum|"
    r"expression of concern)(?:\s+(?:notice|note))?(?:\s+(?:to|for|of|on))?\s*[:\-–—]*\s*",
    re.I,
)
PLACEHOLDER_RE = re.compile(
    r"\b(?:firstname|lastname|first name|last name|author [a-z]\b|surname [a-z]\b|"
    r"to be (?:updated|added|confirmed)|xxxx|placeholder|insert (?:doi|title|reference))",
    re.I,
)
_GREEK = {
    "α": "alpha",
    "β": "beta",
    "γ": "gamma",
    "δ": "delta",
    "ε": "epsilon",
    "κ": "kappa",
    "λ": "lambda",
    "μ": "mu",
    "π": "pi",
    "σ": "sigma",
    "τ": "tau",
    "ω": "omega",
}
_SPELLING = [  # British -> American, applied to both sides before comparing
    (r"tumour", "tumor"),
    (r"haem", "hem"),
    (r"anaem", "anem"),
    (r"oesophag", "esophag"),
    (r"oestr", "estr"),
    (r"paediatr", "pediatr"),
    (r"foet", "fet"),
    (r"leukaem", "leukem"),
    (r"behaviour", "behavior"),
    (r"colour", "color"),
    (r"centre", "center"),
    (r"\b(randomi|organi|characteri|utili|hospitali|immuni|categori|optimi|standardi)s", r"\1z"),
]


# --------------------------------------------------------------------------- normalising


def _norm(s: str | None) -> str:
    if not s:
        return ""
    s = html.unescape(s)
    s = re.sub(r"<[^>]+>", " ", s)  # Crossref titles carry <i>, <sup>, <mml:math>
    # non-breaking and other Unicode dashes would vanish in the ASCII step below: "ill‑being"
    s = "".join(" " if unicodedata.category(ch) == "Pd" else ch for ch in s)
    s = "".join(f" {_GREEK[ch]} " if ch in _GREEK else ch for ch in s.lower())  # IL-1β = IL-1 beta
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    for pat, rep in _SPELLING:
        s = re.sub(pat, rep, s)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", s)).strip()


def _strip_title(t: str | None) -> str | None:
    return RETRACTED_PREFIX.sub("", t) if t else t


def notice_kind(title: str | None) -> str | None:
    m = NOTICE_RE.match(title or "")
    return m.group(1).lower() if m and len(title or "") > m.end() + 10 else None


def title_similarity(a: str | None, b: str | None) -> float:
    a, b = _norm(_strip_title(a)), _norm(_strip_title(b))
    if not a or not b:
        return 0.0
    # token_sort guards against word-order changes; ratio penalises missing words.
    # token_set_ratio is deliberately not used: it scores a subset title as 100.
    sim = min(fuzz.token_sort_ratio(a, b), fuzz.ratio(a, b) + 10) / 100.0
    # A changed number or single-letter token ("type 1" vs "type 2", "vitamin D" vs "C")
    # is a different paper, however similar the characters are.
    critical = {
        t
        for t in set(a.split()) ^ set(b.split())
        if t != "a" and (len(t) == 1 or any(c.isdigit() for c in t))  # a dropped article is not
    }
    if critical:
        sim = min(sim, STRONG_TITLE - 0.01)
    return sim


def title_word_swap(a: str | None, b: str | None) -> tuple[str, str] | None:
    """(cited words, actual words) when a content word was replaced, else None.

    Titles above STRONG_TITLE can still differ by one swapped word ("a sacrificial
    defense" -> "a sacrificial endocrine"), which changes what the paper claims. Only
    substitutions count: a missing subtitle or extra word on one side only does not, and
    near-identical words (plurals, spelling variants) are not substitutions.
    """
    ta, tb = _norm(_strip_title(a)).split(), _norm(_strip_title(b)).split()
    only_a = [t for t in ta if t not in tb and len(t) >= 4 and t.isalpha()]
    only_b = [t for t in tb if t not in ta and len(t) >= 4 and t.isalpha()]
    only_a = [t for t in only_a if all(fuzz.ratio(t, u) < 80 for u in tb)]
    only_b = [t for t in only_b if all(fuzz.ratio(t, u) < 80 for u in ta)]
    if only_a and only_b:
        return " ".join(only_a), " ".join(only_b)
    return None


def _surname_core(name: str) -> str:
    words = [w for w in _norm(name).split() if w not in _PARTICLES]
    return " ".join(words) or _norm(name)  # "Di", "Le": the particle is the whole surname


def author_eq(cited: str | None, actual: str | None) -> bool:
    """Compound surnames are split differently by sources ('De Luca' vs 'Luca')."""
    c, a = _surname_core(cited or ""), _surname_core(actual or "")
    if not c or not a:
        return False
    return c == a or c.replace(" ", "") == a.replace(" ", "") or (c in a.split() or a in c.split())


def _vol(v: str) -> str:
    """'11 Suppl 2' and '52 Pt 1' are volume 11 and 52; sources write the part either way."""
    m = re.match(r"\s*(\d+)", v)
    return m.group(1).lstrip("0") if m else v.strip().lower()


def _page(p: str) -> str:
    return re.split(r"[-‐-―−]", p.strip().lower())[0].lstrip("0") or "0"


# --------------------------------------------------------------------------- scoring


def score(ref: ParsedReference, rec: PaperRecord) -> tuple[float, dict[str, float]]:
    """Weighted agreement over the fields the reference actually states (0..1)."""
    parts: dict[str, float] = {}
    if ref.title:
        parts["title"] = title_similarity(ref.title, rec.title)
    if ref.first_author and rec.authors:
        parts["author"] = (
            1.0
            if author_eq(ref.first_author, rec.authors[0])
            else (0.5 if any(author_eq(ref.first_author, a) for a in rec.authors) else 0.0)
        )
    if ref.year and rec.year:
        gap = abs(ref.year - rec.year)
        parts["year"] = 1.0 if gap == 0 else 0.6 if gap == 1 else 0.0
    if ref.volume and rec.volume:
        parts["volume"] = 1.0 if _vol(ref.volume) == _vol(rec.volume) else 0.0
    if ref.first_page and rec.first_page:
        parts["page"] = 1.0 if _page(ref.first_page) == _page(rec.first_page) else 0.0
    id_hit = (ref.doi and ref.doi == rec.doi) or (ref.pmid and ref.pmid == rec.pmid)
    if not parts:
        return (0.9 if id_hit else 0.0), parts
    total = sum(WEIGHTS[k] for k in parts)
    s = sum(WEIGHTS[k] * v for k, v in parts.items()) / total
    if id_hit and parts.get("title", 1.0) >= STRONG_TITLE:
        s = max(s, 0.95)
    if (rec.is_notice or notice_kind(rec.title)) and not notice_kind(ref.title):
        s *= 0.5  # a notice about the paper is not the paper
    return s, parts


def diffs(ref: ParsedReference, rec: PaperRecord, years: set[int] | None = None) -> list[FieldDiff]:
    out: list[FieldDiff] = []
    if (
        ref.title
        and rec.title
        and title_similarity(ref.title, rec.title) >= STRONG_TITLE
        and title_word_swap(ref.title, rec.title)
    ):
        out.append(FieldDiff(field="title", cited=ref.title, actual=rec.title))
    if ref.first_author and rec.authors and not author_eq(ref.first_author, rec.authors[0]):
        out.append(FieldDiff(field="first_author", cited=ref.first_author, actual=rec.authors[0]))
    # Accept any year a twin source reports (epub vs print dates differ across sources)
    years = (years or set()) | ({rec.year} if rec.year else set())
    if ref.year and years and ref.year not in years:
        out.append(FieldDiff(field="year", cited=str(ref.year), actual=str(rec.year)))
    if ref.volume and rec.volume and _vol(ref.volume) != _vol(rec.volume):
        out.append(FieldDiff(field="volume", cited=ref.volume, actual=rec.volume))
    if ref.first_page and rec.first_page and _page(ref.first_page) != _page(rec.first_page):
        out.append(FieldDiff(field="first_page", cited=ref.first_page, actual=rec.first_page))
    for f in ("doi", "pmid", "pmcid"):
        cited, actual = getattr(ref, f), getattr(rec, f)
        if cited and actual and cited.lower() != actual.lower():
            out.append(FieldDiff(field=f, cited=cited, actual=actual))
    return out


def _soft_year(d: list[FieldDiff]) -> bool:
    return (
        len(d) == 1
        and d[0].field == "year"
        and d[0].cited is not None
        and d[0].actual not in (None, "None")
        and abs(int(d[0].cited) - int(d[0].actual)) == 1
    )


# --------------------------------------------------------------------------- gathering


async def _safe(coro: Awaitable[object]) -> list[PaperRecord] | None:
    """None means the source failed; [] means it answered with nothing."""
    try:
        res = await asyncio.wait_for(coro, SOURCE_DEADLINE)
    except Exception:  # one upstream failing must not sink the whole check
        return None
    if res is None:
        return []
    return res if isinstance(res, list) else [res]  # type: ignore[list-item]


class Gathered(NamedTuple):
    candidates: list[PaperRecord]
    failed: list[str]  # sources that could not be reached
    checked: list[str]  # sources that were asked


async def _run(
    tasks: list[tuple[str, Awaitable[object]]],
) -> tuple[list[PaperRecord], set[str], set[str]]:
    results = await asyncio.gather(*(_safe(t) for _, t in tasks))
    failed = {name for (name, _), r in zip(tasks, results, strict=True) if r is None}
    return [rec for batch in results if batch for rec in batch], failed, {n for n, _ in tasks}


def _confirmed(ref: ParsedReference, cands: list[PaperRecord]) -> PaperRecord | None:
    """A record that is beyond doubt the cited paper: the title matches, the first author
    and year agree, and every cited identifier leads to it. Only then may the slow
    searches be skipped, since they are what catches hijacked IDs and chimeras."""
    if not (ref.title and ref.first_author and ref.year):
        return None
    for c in cands:
        if (
            c.is_notice
            or c.is_preprint
            or not c.authors
            or not c.year
            or title_similarity(ref.title, c.title) < STRONG_TITLE
            or not author_eq(ref.first_author, c.authors[0])
            or abs(ref.year - c.year) > 1
        ):
            continue
        twins = [t for t in cands if same_work(c, t)]
        if all(
            any((getattr(t, f) or "").lower() == cited.lower() for t in twins)
            for f in ("doi", "pmid", "pmcid")
            if (cited := getattr(ref, f))
        ):
            return c
    return None


async def gather_candidates(http: HttpClient, ref: ParsedReference) -> Gathered:
    """Fast lookups first (identifiers, PubMed title search). If they already confirm the
    paper, only Crossref's single-DOI record is fetched, for its retraction and correction
    notices. Otherwise run the slow bibliographic searches on Crossref and Europe PMC.

    Crossref's query endpoint is the bottleneck (1-3 concurrent queries, often 5-20 s
    each), so skipping it for references PubMed has already confirmed makes a typical list
    several times faster without losing any check that could change the verdict.
    """
    fast: list[tuple[str, Awaitable[object]]] = []
    if ref.doi:
        fast += [
            (crossref.NAME, crossref.by_doi(http, ref.doi)),
            (pubmed.NAME, pubmed.by_doi(http, ref.doi)),
        ]
    if ref.pmid:
        fast.append((pubmed.NAME, pubmed.summaries(http, [ref.pmid])))
    if ref.pmcid:
        fast.append((europepmc.NAME, europepmc.by_pmcid(http, ref.pmcid)))
    if ref.title:
        fast.append((pubmed.NAME, pubmed.by_title(http, ref.title)))
    cands, failed, checked = await _run(fast)

    hit = _confirmed(ref, cands)
    slow: list[tuple[str, Awaitable[object]]] = []
    if hit is None:
        slow.append((crossref.NAME, crossref.search(http, ref.raw)))
        if ref.title:
            slow.append((europepmc.NAME, europepmc.by_title(http, ref.title)))
    else:
        doi = hit.doi or next((c.doi for c in cands if c.doi and same_work(hit, c)), None)
        if doi and not any(c.source == crossref.NAME and c.doi == doi for c in cands):
            slow.append((crossref.NAME, crossref.by_doi(http, doi)))
    if slow:
        more, more_failed, more_checked = await _run(slow)
        cands += more
        failed |= more_failed
        checked |= more_checked
    return Gathered(cands, sorted(failed), sorted(checked))


# --------------------------------------------------------------------------- judging


_JOURNAL_STOP = {"the", "of", "and", "for", "in", "on", "de", "la", "y", "et"}


def _jtokens(name: str) -> list[str]:
    name = re.sub(r"['’]", "", name)  # "Alzheimer's" -> "Alzheimers", as abbreviations write it
    head = re.split(r":| - | — ", name)[0]  # "JAMA: The Journal of...", "BBA - Molecular ..."
    # drop "(Clinical research ed.)", "(New York, N.Y.)"
    s = _norm(re.sub(r"\([^)]*\)", " ", head if len(head) > 2 else name))
    return [w for w in re.findall(r"[a-z]+", s) if w not in _JOURNAL_STOP]


def _abbrev_of(short: str, word: str) -> bool:
    """'engl' abbreviates 'england', 'natl' abbreviates 'national': same first letter and
    the remaining letters appear in order."""
    if not short or short[0] != word[0]:
        return False
    if len(short) > 1 and short[1] not in word[1:3]:
        return False  # 'mol' is not 'metabolism', 'nat' is not 'neonatal'
    it = iter(word)
    return all(ch in it for ch in short)


def journal_eq(cited: str, actual: str) -> bool:
    """The cited journal name or abbreviation names this journal: 'N Engl J Med' and
    'NEJM' name 'The New England Journal of Medicine'; 'Nature' does not name 'Nature Medicine'."""
    a, b = _jtokens(cited), _jtokens(actual)
    if not a or not b:
        return True  # nothing to compare
    if len(a) == 1 and len(b) > 1 and a[0] == "".join(w[0] for w in b):
        return True  # acronym: NEJM
    if len(b) == 1 and len(a) > 1 and b[0] == "".join(w[0] for w in a):
        return True  # Br Med J -> BMJ
    if len(a) == 1 and len(b) == 1 and len(a[0]) < 3:
        return a == b  # a lone "J" or "N" abbreviates nothing
    return len(a) == len(b) and all(_abbrev_of(x, y) for x, y in zip(a, b, strict=True))


def _journal_diff(ref: ParsedReference, twins: list[PaperRecord]) -> list[FieldDiff]:
    """A journal difference, reported only when no source's name for the journal matches the
    cited one and none appears anywhere in the reference (a misread segment is not a diff)."""
    names = [t.journal for t in twins if t.journal]
    if not ref.journal or not names or any(journal_eq(ref.journal, n) for n in names):
        return []
    words = [w for w in re.findall(r"[a-z]+", _norm(ref.raw)) if w not in _JOURNAL_STOP]
    for n in names:
        k = len(_jtokens(n))
        windows = (" ".join(words[i : i + w]) for w in {1, k} for i in range(len(words)))
        if any(journal_eq(win, n) for win in windows):
            return []
    return [FieldDiff(field="journal", cited=ref.journal, actual=html.unescape(names[0]))]


def _id_linked(a: PaperRecord, b: PaperRecord) -> bool:
    return bool(
        (a.doi and a.doi == b.doi)
        or (a.pmid and a.pmid == b.pmid)
        or (a.pmcid and a.pmcid == b.pmcid)
    )


def _conflicting_ids(a: PaperRecord, b: PaperRecord) -> bool:
    return any(
        getattr(a, f) and getattr(b, f) and getattr(a, f) != getattr(b, f)
        for f in ("doi", "pmid", "pmcid")
    )


def same_work(a: PaperRecord, b: PaperRecord) -> bool:
    """Title-only twins must not carry conflicting identifiers and must agree on first
    author and year (+-1), so same-titled different papers (a retracted original and
    its replacement, two editorials called "Introduction") are never merged."""
    if _id_linked(a, b):
        return True
    if _conflicting_ids(a, b) or title_similarity(a.title, b.title) < TWIN_TITLE:
        return False
    if a.authors and b.authors and not author_eq(a.authors[0], b.authors[0]):
        return False
    return not (a.year and b.year and abs(a.year - b.year) > 1)


def _id_mismatch(
    ref: ParsedReference,
    best: PaperRecord,
    twins: list[PaperRecord],
    candidates: list[PaperRecord],
) -> list[FieldDiff]:
    """A cited identifier must lead to this paper, not merely fail to contradict it."""
    out = []
    for f in ("doi", "pmid", "pmcid"):
        cited = getattr(ref, f)
        if not cited or getattr(best, f):
            continue  # compared normally in diffs()
        hits = [c for c in candidates if (getattr(c, f) or "").lower() == cited.lower()]
        if any(h in twins for h in hits):
            continue
        actual = f"another paper: {hits[0].title}" if hits else "does not resolve"
        out.append(FieldDiff(field=f, cited=cited, actual=actual))
    return out


def _chimera_partner(
    ref: ParsedReference, best: PaperRecord, candidates: Iterable[PaperRecord]
) -> PaperRecord | None:
    """A different real paper that matches the cited authors and year, when the best
    title match does not. That is the signature of a reference stitched together from
    two real papers."""
    if not (ref.first_author and ref.year):
        return None
    for c in candidates:
        if same_work(best, c) or not c.authors or not c.year:
            continue
        if author_eq(ref.first_author, c.authors[0]) and c.year == ref.year:
            return c
    return None


def _merge(best: PaperRecord, twins: list[PaperRecord]) -> PaperRecord:
    id_twins = [t for t in twins if _id_linked(best, t)] or [best]
    return best.model_copy(
        update={
            # identifiers only from identifier-linked twins, never from a same-titled preprint
            "doi": best.doi or next((t.doi for t in id_twins if t.doi), None),
            "pmid": best.pmid or next((t.pmid for t in id_twins if t.pmid), None),
            "pmcid": best.pmcid or next((t.pmcid for t in id_twins if t.pmcid), None),
            # a Crossref record without pages would otherwise hide a wrong cited page
            "volume": best.volume or next((t.volume for t in id_twins if t.volume), None),
            "first_page": best.first_page
            or next((t.first_page for t in id_twins if t.first_page), None),
            "is_retracted": any(t.is_retracted for t in twins),
            "notices": sorted({n for t in twins for n in t.notices}),
        }
    )


def _doi_owner_fits(ref: ParsedReference, rec: PaperRecord) -> bool:
    """The paper behind the cited DOI is named word for word in the reference text, even though
    the parsed title was spoiled by surrounding prose. Author and year alone are not enough:
    a fabricated title wrapped around a real DOI often keeps them."""
    title = _norm(rec.title).replace(" ", "")  # spaces dropped: "Covid‑19" with odd hyphens
    return len(title) >= 20 and title in _norm(ref.raw).replace(" ", "")


def _failure_note(failed: list[str]) -> str:
    return f" Could not reach {', '.join(failed)}, so this check is incomplete." if failed else ""


def judge(
    ref: ParsedReference,
    candidates: list[PaperRecord],
    failed: list[str] | None = None,
    checked: list[str] | None = None,
    doi_registered: bool | None = None,
) -> CitationResult:
    """Decide the verdict. `checked` lists the sources that were asked (default: all);
    `doi_registered` says whether the cited DOI exists with any registration agency."""
    failed = sorted(set(failed or []))
    answered = sorted(set(checked or ALL_SOURCES) - set(failed))
    flags: list[str] = []
    if PLACEHOLDER_RE.search(ref.raw):
        flags.append("placeholder")

    def result(verdict: Verdict, confidence: float, why: str, **kw: object) -> CitationResult:
        if failed:
            flags.append("incomplete")
        return CitationResult(
            reference=ref,
            verdict=verdict,
            confidence=round(max(0.0, min(1.0, confidence)), 2),
            sources_checked=answered,
            sources_failed=failed,
            flags=sorted(set(flags)),
            explanation=why + _failure_note(failed),
            **kw,  # type: ignore[arg-type]
        )

    if not answered:
        return result(Verdict.NEEDS_REVIEW, 0.0, "Nothing could be checked.")
    # Absence is only evidence if the broad indexes answered: Crossref covers nearly every
    # DOI, and PubMed and Europe PMC overlap heavily, so one of those two may be missing.
    absence_trusted = crossref.NAME in answered and len(answered) >= 2
    penalty = 0.2 if failed else 0.0

    def absent(conf: float, why: str) -> CitationResult:
        """Nothing matches. The DOI registry can still settle it either way."""
        if ref.doi and doi_registered is False:
            flags.append("doi_not_registered")
            why += f" The cited DOI {ref.doi} is not registered with any DOI agency."
            conf += 0.15
        elif ref.doi and doi_registered:
            flags.append("doi_outside_index")
            return result(
                Verdict.NEEDS_REVIEW,
                0.5,
                "No record in PubMed, Crossref or Europe PMC matches this reference, but the "
                f"cited DOI {ref.doi} does exist, registered outside these indexes (for "
                "example arXiv, Zenodo or a dataset). Open the DOI to check it.",
            )
        if not absence_trusted:
            return result(Verdict.NEEDS_REVIEW, min(conf, 0.5), why)
        return result(Verdict.NOT_FOUND, conf - penalty, why)

    if not candidates:
        return absent(0.8, "Not found in PubMed, Crossref or Europe PMC. It may be fabricated.")

    scored = sorted(((score(ref, c), c) for c in candidates), key=lambda x: -x[0][0])
    (best_score, parts), best = scored[0]
    twins = [c for c in candidates if same_work(best, c)]
    best = _merge(best, twins)
    years = {t.year for t in twins if t.year}

    id_hit = bool((ref.doi and ref.doi == best.doi) or (ref.pmid and ref.pmid == best.pmid))
    has_title = "title" in parts
    weak_title = has_title and parts["title"] < MATCH_FLOOR and not id_hit
    # A retraction notice whose title names the cited paper means the paper was retracted
    notice_hit = next(
        (
            c
            for c in candidates
            if notice_kind(c.title) in {"retraction", "withdrawal"}
            and ref.title
            and title_similarity(ref.title, NOTICE_RE.sub("", c.title)) >= STRONG_TITLE
        ),
        None,
    )

    doi_owner = next((c for c in candidates if ref.doi and c.doi == ref.doi), None)
    weak = best_score < MATCH_FLOOR or parts.get("title", 0.0) < STRONG_TITLE
    if weak and doi_owner and _doi_owner_fits(ref, doi_owner):
        # Prose around the citation spoiled the parsed title, but the paper behind the cited
        # DOI fits the rest of it: judge the reference against that paper, ignoring the title.
        ref = ref.model_copy(update={"title": None})
        twins = [c for c in candidates if same_work(doi_owner, c)]
        best = _merge(doi_owner, twins)
        years = {t.year for t in twins if t.year}
        best_score, parts = score(ref, best)
        id_hit, has_title = True, False
    elif best_score < MATCH_FLOOR or weak_title:
        if notice_hit:
            flags.append("retraction_notice_only")
            return result(
                Verdict.RETRACTED,
                0.7,
                "Only a retraction notice for this title was found.",
                match=notice_hit,
            )
        why = (
            "No record in PubMed, Crossref or Europe PMC matches this reference "
            f"(closest match scored {best_score:.2f}). It may be fabricated or badly garbled."
        )
        if doi_owner:
            flags.append("identifier_mismatch")
            why += f" The cited DOI belongs to a different paper: {doi_owner.title}."
        return absent(max(1 - best_score, 1 - parts.get("title", best_score)), why)

    d = diffs(ref, best, years) + _id_mismatch(ref, best, twins, candidates)
    d += _journal_diff(ref, twins or [best])
    title_ok = parts.get("title", 0.0) >= STRONG_TITLE
    # Without a readable title, only a DOI/PMID hit can establish which paper this is
    identified = title_ok if has_title else id_hit
    if any(x.field in {"doi", "pmid", "pmcid"} for x in d):
        flags.append("identifier_mismatch")
    if (
        identified
        and ref.first_author
        and best.authors
        and not any(author_eq(ref.first_author, a) for a in best.authors)
    ):
        flags.append("author_mismatch")  # real title, invented authors
        partner = _chimera_partner(ref, best, candidates)
        if partner:
            flags.append("chimeric")
    for n in best.notices:
        flags.append(n)

    if notice_hit and any(
        c.is_retracted
        and not c.is_notice
        and not notice_kind(c.title)
        and not same_work(best, c)
        and title_similarity(c.title, NOTICE_RE.sub("", notice_hit.title)) >= STRONG_TITLE
        for c in candidates
    ):
        notice_hit = None  # the notice is about another, same-titled work that is itself retracted
    if identified and (best.is_retracted or notice_hit):
        return result(
            Verdict.RETRACTED,
            best_score,
            "This paper exists but has been retracted.",
            match=best,
            diffs=d,
        )
    if identified and not d:
        verdict, why = Verdict.VERIFIED, "Matches a real record on every stated field."
    elif identified and _soft_year(d):
        flags.append("year_off_by_one")
        verdict = Verdict.VERIFIED
        why = "Matches a real record; the year differs by one (online vs print date)."
    elif identified and best.is_preprint and all(x.field == "year" for x in d):
        # e.g. a 2017 conference paper whose only indexed copy is a 2025 repost
        flags.append("preprint_only")
        verdict = Verdict.NEEDS_REVIEW
        why = (
            f"Only a preprint or repost of this paper ({best.year}) is indexed, so the "
            "cited version could not be checked. Check by hand."
        )
    elif identified:
        verdict = Verdict.WRONG_METADATA
        why = "The paper exists, but some details differ: " + ", ".join(x.field for x in d) + "."
        if "chimeric" in flags:
            why += (
                " The cited authors and year match a different real paper, so this "
                "reference may be stitched together from two papers."
            )
    elif not has_title:
        verdict = Verdict.NEEDS_REVIEW
        why = "No title could be read, and only author or year match a record. Check by hand."
    else:
        verdict = Verdict.NEEDS_REVIEW
        why = "A similar paper exists, but the title only partly matches. Check by hand."
        if id_hit and parts["title"] < MATCH_FLOOR:
            flags.append("identifier_mismatch")
            why = (
                f"The cited identifier belongs to a paper with a different title "
                f"({best.title}). The reference may be fabricated around a real DOI/PMID."
            )
        d.insert(0, FieldDiff(field="title", cited=ref.title, actual=best.title))
        if best.is_retracted:
            why += " The similar record has been retracted."
    if "expression_of_concern" in best.notices:
        why += " The journal has published an expression of concern about this paper."
    elif verdict in {Verdict.VERIFIED, Verdict.WRONG_METADATA} and (
        {"correction", "erratum", "corrigendum"} & set(best.notices)
    ):
        why += " A correction to this paper has been published; check it still says what you cite."
    if "placeholder" in flags and verdict == Verdict.VERIFIED:
        verdict = Verdict.NEEDS_REVIEW
        why = "Matches a real record, but the reference contains placeholder text."
    return result(verdict, best_score, why, match=best, diffs=d)


def apply_retraction_index(cands: list[PaperRecord]) -> list[PaperRecord]:
    """Mark candidates the offline index (Retraction Watch + PubMed links) knows about.

    The live sources miss many retractions: Retraction Watch lists notices that neither
    PubMed nor the publisher's Crossref record carries. A reinstatement dated after the last
    retraction clears a live retraction flag too, since live records keep the old notice.
    """
    idx = default_index()
    if idx is None:
        return cands
    out = []
    for c in cands:
        st = idx.lookup(c.doi, c.pmid)
        if st is None:
            out.append(c)
            continue
        notices = list(c.notices)
        if st.expression_of_concern and "expression_of_concern" not in notices:
            notices.append("expression_of_concern")
        if st.correction and "correction" not in notices:
            notices.append("correction")
        if st.retracted and not c.is_retracted:
            notices.append("retraction_index")  # only the offline index knew
        if st.reinstated and "reinstated" not in notices:
            notices.append("reinstated")
        retracted = st.retracted or (c.is_retracted and not st.reinstated)
        out.append(c.model_copy(update={"is_retracted": retracted, "notices": notices}))
    return out


async def check_reference(http: HttpClient, raw: str) -> CitationResult:
    ref = parse_reference(raw)
    found = await gather_candidates(http, ref)
    found = found._replace(candidates=apply_retraction_index(found.candidates))
    registered = None
    if ref.doi and not any((c.doi or "").lower() == ref.doi.lower() for c in found.candidates):
        registered = await doiorg.registered(http, ref.doi)  # a cited DOI nobody indexed
    return judge(ref, found.candidates, found.failed, found.checked, registered)


async def check_references(
    refs: list[str], http: HttpClient | None = None, concurrency: int = 8
) -> list[CitationResult]:
    """Check already-split references. Order of results matches input order.

    Concurrency here only sets how many references are in flight; the per-source rate
    and concurrency limits in HttpClient decide how fast upstream calls actually go.
    """
    own = http is None
    client = http or HttpClient()
    sem = asyncio.Semaphore(concurrency)

    async def one(raw: str) -> CitationResult:
        async with sem:
            return await check_reference(client, raw)

    try:
        return list(await asyncio.gather(*(one(r) for r in refs)))
    finally:
        if own:
            await client.aclose()


async def check_text(
    text: str, http: HttpClient | None = None, concurrency: int = 8
) -> list[CitationResult]:
    """Check every reference in a pasted list."""
    return await check_references(split_references(text), http, concurrency)
