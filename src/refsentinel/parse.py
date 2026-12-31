"""Turn pasted text into individual references and pull out structured fields.

The parser is heuristic: it only needs to be good enough to build search queries and to
validate candidates. The resolver also searches Crossref with the raw string (Crossref's
"search, then validate" approach), so a parse miss rarely loses the paper.
Covered styles: Vancouver/ICMJE, AMA, APA 7, Harvard, Nature/Cell, Chicago and IEEE.
Regression set: tests/fixtures/parse_stress.py.
"""

from __future__ import annotations

import re
from urllib.parse import unquote

from .bibtex import bibtex_references, looks_like_bibtex
from .models import ParsedReference

# allow < > ( ) inside DOIs (SICI DOIs); trailing junk is trimmed in _clean_doi.
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"。，；：’”]+)", re.IGNORECASE)
# soft hyphen and zero-width characters that copying from PDFs and chats leaves inside DOIs
_INVISIBLE_RE = re.compile("[\u00ad\u200b-\u200d\ufeff]")
PMID_RE = re.compile(r"\bPMID:?\s*(\d{1,9})\b", re.IGNORECASE)
# links chat assistants add: pubmed.ncbi.nlm.nih.gov/12345/ and ncbi.nlm.nih.gov/pubmed/12345
PUBMED_URL_RE = re.compile(r"\bncbi\.nlm\.nih\.gov/(?:pubmed/)?(\d{1,9})\b", re.IGNORECASE)
# Markdown emphasis from chat assistants: **bold** (usually the title), *italic* (journal)
_BOLD_RE = re.compile(r"\*\*([^*]{10,}?)\*\*|__([^_]{10,}?)__")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
PMCID_RE = re.compile(r"\b(PMC\d{4,9})\b", re.IGNORECASE)
# widen to 1800-2099 (old classics like Fleming 1929 were missed).
YEAR_RE = re.compile(r"\b(18\d{2}|19\d{2}|20\d{2})\b")
_PAGE = r"([A-Za-z]{0,2}\d+)"  # S110 (supplement), e1234, l100/m1234 (BMJ), a1234
_DASH = r"[-‐‑‒–—−]"
# Vancouver: 2020;12(3):45-67 | 2020 Jan;12:e123 | 2018;142(Suppl 2):S110
VOL_PAGE_RE = re.compile(
    rf"\b(?:18|19|20)\d{{2}}[^;:]{{0,20}};\s*(\d+)\s*(?:\([^)]*\))?\s*:\s*{_PAGE}"
)
# APA/Harvard: Journal, 12(3), 45-67. | , 17(3), e1003045. | , 25, 101. | 12(3), pp. 45-67
APA_VOL_PAGE_RE = re.compile(
    rf",\s*(\d+)\s*(?:\([^)]*\))?\s*,\s*(?:pp?\.\s*)?{_PAGE}(?=\s*{_DASH}|\s*[.,;]|\s*$)"
)
# Nature / Cell: Nature 596, 583-589 (2021).
NATURE_VOL_PAGE_RE = re.compile(
    rf"(?<=[A-Za-z.])\s(\d{{1,5}}),\s*{_PAGE}(?=\s*{_DASH}|\s*\(|\s*\.|\s*$)"
)
# Chicago: 12, no. 3 (2015): 45-67
CHICAGO_VOL_PAGE_RE = re.compile(rf"\b(\d+)(?:,\s*no\.\s*[\w-]+)?\s*\([^)]*\d{{4}}\)\s*:\s*{_PAGE}")
# IEEE: vol. 39, no. 5, pp. 1234-1245
IEEE_VOL_PAGE_RE = re.compile(rf"\bvol\.\s*(\d+)[^\"]{{0,30}}?\bpp?\.\s*{_PAGE}", re.IGNORECASE)
# "11 Suppl 2, 9-17" or "52 Pt 1, 665": the part number is not the volume
SUPPL_RE = re.compile(r"(\d)\s+(?:Suppl(?:ement)?|Pt)\.?(?:\s*[A-Za-z]?\d+)?\b")
APA_YEAR_RE = re.compile(r"\(((?:18|19|20)\d{2})[a-z]?(?:,[^)]*)?\)")
# \d{1,3} so a wrapped line starting "2021. Nature" is not a list marker; allow
# "1.Smith", "[1]Smith", "1<TAB>Smith", and en/em-dash or other bullets.
LIST_MARKER_RE = re.compile(
    r"^\s*(?:\[\d{1,3}\]\s*|\d{1,3}[.)](?:\s+|(?=[A-Z]))|\d{1,3}\t\s*|[-*•–—·▪◦‣]\s+)"
)
_PARTICLES = {
    "van",
    "von",
    "der",
    "den",
    "de",
    "del",
    "della",
    "di",
    "da",
    "du",
    "dos",
    "das",
    "le",
    "la",
    "ten",
    "ter",
    "vander",
    "op",
}
_ABBREV = {
    "vs",
    "e.g",
    "i.e",
    "st",
    "dr",
    "mr",
    "mrs",
    "ms",
    "no",
    "nos",
    "vol",
    "fig",
    "cf",
    "approx",
    "ca",
    "spp",
    "sp",
    "var",
    "subsp",
}


def _clean_doi(doi: str) -> str:
    doi = unquote(doi.strip())  # https://doi.org/10.1002/%28SICI%29...
    # only strip a trailing ')' / '>' when it is unbalanced
    while doi and doi[-1] in ".,;:]}>)'\"":
        c = doi[-1]
        if c == ")" and doi.count("(") >= doi.count(")"):
            break
        if c == ">" and doi.count("<") >= doi.count(">"):
            break
        doi = doi[:-1]
    return doi.lower()


def _join_lines(parts: list[str]) -> str:
    out = parts[0]
    for nxt in parts[1:]:
        last = out.rsplit(" ", 1)[-1]
        # DOI/URL broken across lines at a hyphen or slash ("s41586-\n021-03819-2")
        if re.search(r"(?:10\.\d{4,9}/|https?://)\S*[-/_]$", last):
            out += nxt.lstrip()
        else:
            out += " " + nxt.strip()
    return out


def _is_continuation(prev: str, ln: str, base_indent: int) -> bool:
    indent = len(ln) - len(ln.lstrip())
    if indent > base_indent:  # hanging indent
        return True
    s = ln.lstrip()
    first = s.split(" ", 1)[0]
    if s[:1].islower() and first.lower() not in _PARTICLES:
        return True
    if re.match(r"(?:18|19|20)\d{2}\s*[;:]|\d+\s*[(:;]", s):  # "2021;596:583" / "596(1):1-9"
        return True
    return bool(re.search(r"(?:[,;:&\-/]|\band|\bin|\bof|\bthe)$", prev.rstrip()))


# Chat assistants often list one field per bullet: "- **Title:** ...", "- **DOI:** ...".
_FIELD_LABELS = (
    r"authors?|title|journal|source|publication|published|year|date|volume|issue|pages?|"
    r"doi|pmid|pmcid|link|url|citation"
)
FIELD_LINE_RE = re.compile(
    rf"^\s*(?:[-*•–—·▪◦‣]\s+|\d{{1,3}}[.)]\s+)?(?:\*\*|__)?({_FIELD_LABELS})"
    rf"(?:\s*[/&(]\s*(?:{_FIELD_LABELS})\)?)?\s*(?:\*\*|__)?\s*:"
    rf"\s*(?:\*\*|__)?",
    re.IGNORECASE,
)


def _group_field_lines(lines: list[str]) -> list[str]:
    """Join runs of labelled-field lines into one line per reference.

    A run ends at a non-field line or when a label repeats (the next reference starts).
    """
    out: list[str] = []
    run: list[str] = []
    seen: set[str] = set()

    def flush() -> None:
        if run:
            out.extend(["", "; ".join(run), ""])  # its own block in any split mode
            run.clear()
            seen.clear()

    for ln in lines:
        m = FIELD_LINE_RE.match(ln)
        if not m:
            flush()
            out.append(ln)
            continue
        label = m.group(1).lower().rstrip("s")
        if label in seen:
            flush()
        seen.add(label)
        run.append(f"{m.group(1).capitalize()}: {ln[m.end() :].strip()}")
    flush()
    return out


_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$")
_COLUMN_LABELS = (
    ("pmid", "PMID"),
    ("doi", "DOI"),
    ("author", "Authors"),
    ("title", "Title"),
    ("journal", "Journal"),
    ("source", "Journal"),
    ("year", "Year"),
)


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _tables_to_lines(lines: list[str]) -> list[str]:
    """Markdown tables: one block per row, header and separator lines dropped.

    With Title/Authors/Journal/Year/DOI/PMID columns a row becomes a labelled record
    ('Authors: ...; Title: ...'); otherwise its cells are joined with '. '.
    """
    out: list[str] = []
    i = 0
    while i < len(lines):
        if i + 1 < len(lines) and "|" in lines[i] and _TABLE_SEP_RE.match(lines[i + 1]):
            labels: list[str | None] = []
            for h in _cells(lines[i]):
                low = re.sub(r"[*_]", "", h).lower()
                hits = [lab for key, lab in _COLUMN_LABELS if key in low]
                # "DOI / PMID": kept unlabelled ("Link"); the identifier regexes pick each out
                ids_only = len(hits) > 1 and set(hits) <= {"DOI", "PMID"}
                labels.append(hits[0] if len(hits) == 1 else "Link" if ids_only else None)
            labelled = "Title" in labels
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = _cells(lines[i])
                if labelled:
                    # the columns already say what each cell is, so emphasis markers only mislead
                    row = "; ".join(
                        f"{lab}: {c.replace('*', '').strip()}"
                        for lab, c in zip(labels, cells, strict=False)
                        if lab and c.replace("*", "").strip()
                    )
                else:
                    row = ". ".join(c.rstrip(".") for c in cells if c and c != "#")
                out.extend(["", row, ""])
                i += 1
            continue
        out.append(lines[i])
        i += 1
    return out


def split_references(text: str) -> list[str]:
    if looks_like_bibtex(text):  # a .bib file or pasted BibTeX entries
        return bibtex_references(text)
    lines = [ln.rstrip() for ln in text.splitlines()]
    if any(_TABLE_SEP_RE.match(ln) for ln in lines):
        lines = _tables_to_lines(lines)
    if sum(1 for ln in lines if FIELD_LINE_RE.match(ln)) >= 2:
        lines = _group_field_lines(lines)
    numbered = sum(1 for ln in lines if LIST_MARKER_RE.match(ln))
    blocks: list[list[str]] = []
    current: list[str] = []
    nonblank = [ln for ln in lines if ln.strip()]
    base_indent = min((len(ln) - len(ln.lstrip()) for ln in nonblank), default=0)
    # blank-line separated input where references wrap across lines
    blank_mode = (
        numbered < 2
        and any(not ln.strip() for ln in lines)
        and len([b for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]) < len(nonblank)
    )
    for ln in lines:
        if not ln.strip():
            if current:
                blocks.append(current)
                current = []
            continue
        if numbered >= 2:
            starts_new = bool(LIST_MARKER_RE.match(ln))
        elif blank_mode:
            starts_new = False
        else:  # one-per-line, but join wrapped/hanging-indent lines
            starts_new = not (current and _is_continuation(current[-1], ln, base_indent))
        if starts_new and current:
            blocks.append(current)
            current = []
        current.append(LIST_MARKER_RE.sub("", ln))
    if current:
        blocks.append(current)
    refs: list[str] = []
    for r in (re.sub(r"\s+", " ", _join_lines(b)).strip() for b in blocks):
        kinds = _id_tail_kinds(r)
        if kinds and refs and not kinds & _id_kinds(refs[-1]):
            refs[-1] = f"{refs[-1]}; {r}"  # "- **PMID:** 123" under the reference it belongs to
        else:
            refs.append(r)
    return [r for r in refs if len(r) >= 15 or PMID_RE.search(r) or DOI_RE.search(r)]


def _id_kinds(text: str) -> set[str]:
    plain = text.replace("*", "").replace("_", " ")
    found = {"doi"} if DOI_RE.search(plain) else set()
    if PMID_RE.search(plain):
        found.add("pmid")
    if PMCID_RE.search(plain):
        found.add("pmcid")
    return found


_TAIL_LABEL_RE = re.compile(
    r"\b(?:doi|pmid|pmcid|pubmed|pages?|year|volume|issue|link|url|https?|org|dx|www|ncbi|nlm|nih|gov)\b",
    re.IGNORECASE,
)


def _id_tail_kinds(text: str) -> set[str]:
    """Identifier kinds in a block that holds nothing but identifiers and page/year fields."""
    kinds = _id_kinds(text)
    if not kinds:
        return kinds
    plain = text.replace("*", "").replace("_", " ")
    rest = PMCID_RE.sub(" ", PMID_RE.sub(" ", DOI_RE.sub(" ", plain)))
    rest = _TAIL_LABEL_RE.sub(" ", rest)
    return kinds if len(re.findall(r"[^\W\d_]", rest)) <= 2 else set()


def _first_author(raw: str) -> str | None:
    raw = raw.lstrip(" \"'“")
    name = r"[^\W\d_][\w'’\-]*"
    # IEEE / "J. Smith and K. Jones"
    m = re.match(rf"(?:[A-Z]\.\s*-?\s*){{1,3}}({name})\b", raw)
    if m and m.group(1)[0].isupper():
        return m.group(1)
    # Vancouver "Smith J," / "De Luca G," / "van der Berg J," / "Müller H,"
    particles = "|".join(_PARTICLES)
    m = re.match(rf"((?:(?i:{particles})\s+)*{name}(?:\s{name})?)[\s,]+[A-Z]{{1,4}}\b", raw)
    if m:
        words = m.group(1).split()
        if len(words) > 1 and re.fullmatch(r"[A-Z]{1,4}", words[-1]):
            words = words[:-1]  # "McDonald CJ, O'Brien K": CJ are initials, not a 2nd surname
        core = [w for w in words if w.lower() not in _PARTICLES]
        if core and all(w[0].isupper() for w in core):
            return " ".join(words)
        if words[0][0].isupper():
            return words[0]
    # chat style "Smith et al. (2020)" / "Smith and Jones (2020)" / "Smith & Jones"
    m = re.match(rf"((?:(?:{particles})\s+)*{name})\s+(?:et\s+al\b|and\s|&\s)", raw)
    if m and m.group(1).split()[-1][0].isupper():
        return m.group(1)
    # APA / Harvard / Chicago "Smith, J." / "Müller, H."
    m = re.match(rf"((?:(?:{particles})\s+)*{name}),", raw)
    if m and m.group(1).split()[-1][0].isupper():
        return m.group(1)
    return None


def _split_points(text: str) -> list[tuple[int, int]]:
    """Return (end_of_segment, start_of_next) sentence boundaries."""
    out: list[tuple[int, int]] = []
    for m in re.finditer(r"([.?!][\"”’]?)\s+(?=[A-Z0-9\"“]|[a-z]+[A-Z]|npj\b)", text):
        punct = m.group(1)[0]
        tok = text[: m.start()].rsplit(None, 1)[-1] if text[: m.start()].strip() else ""
        if punct == ".":
            if tok.lower().rstrip(".") in _ABBREV:
                continue
            core = tok.rstrip(",;")
            if re.fullmatch(r"[A-Z]", core) and re.match(r"[A-Z]\.", text[m.end() :]):
                continue  # "J. D. & Crick": initial followed by another initial
            if not (re.search(r"[a-z0-9\])]$", core) or re.fullmatch(r"[A-Z0-9\-]{1,8}", core)):
                continue
            out.append((m.start(), m.end()))
        else:  # keep ? and ! inside the title
            out.append((m.start() + len(m.group(1)), m.end()))
    return out


def _segments(text: str) -> list[str]:
    segs, pos = [], 0
    for end, nxt in _split_points(text):
        segs.append(text[pos:end])
        pos = nxt
    segs.append(text[pos:])
    return [s.strip() for s in segs if s.strip()]


_QUOTED_RE = re.compile(r"(?:^|[\s(,])[\"“‘']([^\"”’]{10,}?)[\"”’'](?=[\s,.;:]|$)")
_YEARSEG_RE = re.compile(r"(?:18|19|20)\d{2}(?:\s*[;:.]|\s+[A-Z][a-z]{2}|\s*$)")


def _strip_ids(raw: str) -> str:
    text = DOI_RE.sub("", raw)
    # the old r"\b(?:doi|PMID|PMCID|https?)\S*" (IGNORECASE) also deleted words
    # such as "doing", "Doi" (surname), "httpd"
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"\b(?:doi|DOI)\b\s*:?|\bDoi:", "", text)
    text = re.sub(r"\b(?:PMID|PMCID)\b\s*:?\s*(?:PMC)?\d*|\bPMC\d+", "", text, flags=re.I)
    return text


def _title(raw: str) -> str | None:
    text = _strip_ids(raw)
    apa = APA_YEAR_RE.search(text)
    if apa and apa.start() >= len(text) * 0.5:
        apa = None
    q = _QUOTED_RE.search(text)
    # Harvard/Chicago/IEEE quoted titles; in APA only if the quote opens right after the
    # year (a quoted phrase inside an APA title is part of the title, not the title)
    if q and q.start() < len(text) * 0.6 and (apa is None or q.start() <= apa.end() + 3):
        return q.group(1).strip(" ,.") or None
    # only use the APA branch when "(2021)" sits near the start; Nature-style refs
    # end with "(2021)." and used to yield an empty title.
    if apa:
        rest = text[apa.end() :].lstrip(" .")
        segs = _segments(rest)
        if segs:
            return segs[0].strip(" .") or None
    parts = _segments(text)
    if len(parts) >= 2:
        # title = everything between the author block and the journal, where the
        # journal is the segment just before the one that starts with the year.
        j = next((i for i, p in enumerate(parts) if i >= 3 and _YEARSEG_RE.match(p)), None)
        if j is not None and not any(p.startswith("In:") for p in parts[1:j]):
            body = parts[1 : j - 1]
            joined = ". ".join(p if p.endswith(("?", "!")) else p.rstrip(".") for p in body)
            return re.sub(r"([?!])\.", r"\1", joined).strip(" .") or None
        cand = parts[1]
        if len(cand.split()) >= 2:
            return cand.strip(" .")
    longest = max(parts, key=len) if parts else None
    return longest.strip(" .") if longest and len(longest.split()) >= 4 else None


def _year(text: str, title: str | None) -> int | None:
    text = _strip_ids(text)
    # Vancouver "2020;396(...)" / "2019 Mar;393" is the publication year; prefer it
    # over years in group-author names ("GBD 2019 ... Collaborators") or titles,
    # including a bracketed "(1948)" inside the title.
    v = re.search(r"\b((?:18|19|20)\d{2})(?:\s+[A-Z][a-z]{2}[^;:]{0,15})?\s*;\s*\d", text)
    if v:
        return int(v.group(1))
    apa = APA_YEAR_RE.search(text)
    if apa:
        return int(apa.group(1))
    if title and title in text:  # ignore years that appear inside the title
        text = text.replace(title, " ")
    text = re.sub(r"\[cited[^\]]*\]|\b[Aa]ccessed\b[^.]*", " ", text)
    m = YEAR_RE.search(text)
    return int(m.group(1)) if m else None


def _markdown(raw: str) -> tuple[str, str | None]:
    """(text without Markdown, bold span). Chat assistants bold the title."""
    raw = _MD_LINK_RE.sub(r"\1 \2", raw)
    bold = _BOLD_RE.search(raw)
    title = (bold.group(1) or bold.group(2)).strip(" .") if bold else None
    text = _BOLD_RE.sub(lambda m: m.group(1) or m.group(2), raw)
    text = re.sub(r"(?<![\w*])\*([^*\s][^*]*?)\*(?![\w*])", r"\1", text)  # *Journal*
    text = re.sub(r"\*\*|__", "", text)  # short bold spans such as PMID: **11294973**
    return text, title


_LABELLED_RE = re.compile(rf"(?:^|;\s*)({_FIELD_LABELS}):\s*", re.IGNORECASE)


def _labelled(raw: str) -> tuple[str, str, str | None] | None:
    """'Authors: X; Title: Y; Journal: Z; Year: 2011; DOI: ...'
    -> ('X. Y. Z. 2011. DOI ...', Y, Z)"""
    parts = _LABELLED_RE.split(raw)
    if len(parts) < 5 or parts[0].strip(" ;"):
        return None
    fields: dict[str, str] = {}
    for label, value in zip(parts[1::2], parts[2::2], strict=False):
        fields.setdefault(label.lower().rstrip("s"), value.strip(" ;."))
    if "title" not in fields:
        return None
    out = [
        fields.get("author", ""),
        fields["title"],
        fields.get("journal") or fields.get("source", ""),
    ]
    year = fields.get("year") or fields.get("date") or fields.get("published", "")
    text = ". ".join(x for x in out if x) + "."
    if year:
        text += f" {year}."
    for key, prefix in (
        ("doi", "DOI: "),
        ("pmid", "PMID: "),
        ("pmcid", "PMCID: "),
        ("link", ""),
        ("url", ""),
    ):
        if fields.get(key):
            text += f" {prefix}{fields[key]}."
    journal = fields.get("journal") or fields.get("source")
    return text, fields["title"].strip(" \"'“”‘’"), journal or None


def _journal(raw: str) -> str | None:
    """The journal segment, read only where the layout makes it unambiguous:
    Vancouver ("... Title. N Engl J Med. 2002;346:393") and
    APA ("(2001). Title. J Cell Biol, 152(6), 1159")."""
    text = _strip_ids(raw)
    apa = APA_YEAR_RE.search(text)
    if apa and apa.start() < len(text) * 0.5:
        segs = _segments(text[apa.end() :].lstrip(" ."))
        m = re.match(r"([A-Za-z][^,\d]{1,80}?),\s*\d", segs[1]) if len(segs) >= 2 else None
        return _journal_ok(m.group(1)) if m else None
    parts = _segments(text)
    j = next((i for i, p in enumerate(parts) if i >= 2 and _YEARSEG_RE.match(p)), None)
    return _journal_ok(parts[j - 1]) if j else None


def _journal_ok(seg: str) -> str | None:
    seg = seg.strip(" .,;:")
    words = seg.split()
    if not 1 <= len(words) <= 12 or re.search(r"\d|\bet al\b|\b[Ii]n:|[?!]", seg):
        return None
    return seg


def _title_like(span: str) -> bool:
    """A Markdown-emphasised span that is a title, not an author list or a journal."""
    words = span.split()
    if len(words) < 4 or re.search(r"\bet\s+al\b", span):
        return False
    if all(len(w.strip(".,")) <= 5 and w[:1].isupper() for w in words):
        return False  # "N Engl J Med", "J Am Coll Cardiol"
    return not re.search(r"\s[A-Z]{1,3}(?:,|$)", span)  # "Van den Berghe G", "Smith J, Lee K"


def parse_reference(raw: str) -> ParsedReference:
    raw, bold_title = _markdown(re.sub(r"\s+", " ", _INVISIBLE_RE.sub("", raw)).strip())
    if bold_title and not _title_like(bold_title):
        bold_title = None
    labelled = _labelled(raw)
    journal = None
    if labelled:
        raw, bold_title, journal = labelled  # the Title field is the title
    else:
        journal = _journal(raw)
        if bold_title and journal and bold_title.strip(" .") == journal:
            bold_title = None  # some assistants bold the journal, not the title
    doi_m = DOI_RE.search(raw)
    pmid_m = PMID_RE.search(raw) or PUBMED_URL_RE.search(raw)
    pmcid_m = PMCID_RE.search(raw)
    title = bold_title or _title(raw)
    novol = SUPPL_RE.sub(r"\1", _strip_ids(raw))
    vp = (
        VOL_PAGE_RE.search(novol)
        or IEEE_VOL_PAGE_RE.search(novol)
        or CHICAGO_VOL_PAGE_RE.search(novol)
        or APA_VOL_PAGE_RE.search(novol)
        or NATURE_VOL_PAGE_RE.search(novol)
    )
    return ParsedReference(
        raw=raw,
        doi=_clean_doi(doi_m.group(1)) if doi_m else None,
        pmid=pmid_m.group(1) if pmid_m else None,
        pmcid=pmcid_m.group(1).upper() if pmcid_m else None,
        title=title,
        year=_year(raw, title),
        first_author=_first_author(raw),
        journal=journal,
        volume=vp.group(1) if vp else None,
        first_page=vp.group(2) if vp else None,
    )
