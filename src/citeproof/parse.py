"""Turn pasted text into individual references and pull out structured fields.

The parser is deliberately heuristic: it only needs to be good enough to build search
queries. The resolver does the real matching by searching upstream sources with the raw
string and re-scoring candidates (Crossref's "search, then validate" approach).
"""

from __future__ import annotations

import re

from .models import ParsedReference

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.IGNORECASE)
PMID_RE = re.compile(r"\bPMID:?\s*(\d{1,9})\b", re.IGNORECASE)
PMCID_RE = re.compile(r"\b(PMC\d{4,9})\b", re.IGNORECASE)
YEAR_RE = re.compile(r"\b(19[5-9]\d|20[0-4]\d)\b")
# Vancouver style: 2020;12(3):45-67  or  2020 Jan;12:e123
VOL_PAGE_RE = re.compile(r"\b(?:19|20)\d{2}[^;:]{0,20};\s*(\d+)\s*(?:\([^)]*\))?\s*:\s*([eE]?\d+)")
# APA style: Journal, 12(3), 45-67.
APA_VOL_PAGE_RE = re.compile(r",\s*(\d+)\s*(?:\([^)]*\))?\s*,\s*([eE]?\d+)\s*[-–]")
APA_YEAR_RE = re.compile(r"\((19[5-9]\d|20[0-4]\d)[a-z]?\)")
LIST_MARKER_RE = re.compile(r"^\s*(?:\[\d+\]|\d+[.)]|[-*•])\s+")

_TRAILING = ".,;)]}>"


def _clean_doi(doi: str) -> str:
    doi = doi.strip().rstrip(_TRAILING)
    return doi.lower()


def split_references(text: str) -> list[str]:
    """Split a pasted reference list into one string per reference.

    Handles numbered lists ("1.", "[1]"), bullets, and one-reference-per-line input.
    Lines that do not start a new reference are joined to the previous one, so a
    reference wrapped across lines stays whole.
    """
    lines = [ln.rstrip() for ln in text.splitlines()]
    numbered = sum(1 for ln in lines if LIST_MARKER_RE.match(ln))
    refs: list[str] = []
    current: list[str] = []
    for ln in lines:
        if not ln.strip():
            if current:
                refs.append(" ".join(current))
                current = []
            continue
        starts_new = bool(LIST_MARKER_RE.match(ln)) if numbered >= 2 else True
        if starts_new and current:
            refs.append(" ".join(current))
            current = []
        current.append(LIST_MARKER_RE.sub("", ln).strip())
    if current:
        refs.append(" ".join(current))
    return [r for r in (re.sub(r"\s+", " ", r).strip() for r in refs) if len(r) >= 15]


def _first_author(raw: str) -> str | None:
    # "Smith J, Doe A." / "Smith, J., & Doe, A." / "John Smith and ..."
    m = re.match(r"\s*([A-Z][A-Za-z'\-À-ſ]+(?:\s[A-Z][a-z]+)?)[\s,]+[A-Z]{1,3}\b", raw)
    if m:
        return m.group(1).split()[-1]
    m = re.match(r"\s*([A-Z][A-Za-z'\-À-ſ]+),", raw)
    return m.group(1) if m else None


def _title(raw: str) -> str | None:
    text = DOI_RE.sub("", raw)
    text = re.sub(r"\b(?:doi|PMID|PMCID|https?)\S*", "", text, flags=re.IGNORECASE)
    apa = APA_YEAR_RE.search(text)
    if apa:  # APA: Authors (2020). Title. Journal...
        rest = text[apa.end():].lstrip(" .")
        title = re.split(r"(?<=[a-z0-9\])])[.?!]\s", rest, maxsplit=1)[0]
        return title.strip(" .") or None
    # Vancouver: Authors. Title. Journal. 2020;...
    # Split on ". " after a word, a digit or an author initial ("Smith J. Title...")
    splitter = r"(?:(?<=[a-z0-9\])])|(?<=\s[A-Z])|(?<=\s[A-Z]{2}))\.\s+(?=[A-Z0-9])"
    parts = [p.strip() for p in re.split(splitter, text) if p.strip()]
    if len(parts) >= 2:
        cand = parts[1]
        # Author blocks look like "Smith J, Doe AB" - skip if part 0 is not authors
        if len(cand.split()) >= 3:
            return cand.strip(" .")
    longest = max(parts, key=len) if parts else None
    return longest.strip(" .") if longest and len(longest.split()) >= 4 else None


def parse_reference(raw: str) -> ParsedReference:
    raw = re.sub(r"\s+", " ", raw).strip()
    doi_m = DOI_RE.search(raw)
    pmid_m = PMID_RE.search(raw)
    pmcid_m = PMCID_RE.search(raw)
    apa_year = APA_YEAR_RE.search(raw)
    year_m = apa_year or YEAR_RE.search(DOI_RE.sub("", raw))
    vp = VOL_PAGE_RE.search(raw) or APA_VOL_PAGE_RE.search(raw)
    return ParsedReference(
        raw=raw,
        doi=_clean_doi(doi_m.group(1)) if doi_m else None,
        pmid=pmid_m.group(1) if pmid_m else None,
        pmcid=pmcid_m.group(1).upper() if pmcid_m else None,
        title=_title(raw),
        year=int(year_m.group(1)) if year_m else None,
        first_author=_first_author(raw),
        volume=vp.group(1) if vp else None,
        first_page=vp.group(2) if vp else None,
    )
