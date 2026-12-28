"""Open-access full text from Europe PMC, split into sentences with their section.

Abstracts often leave out the result a citing sentence relies on, so for papers in the PMC
open-access subset the claim checker can read the body as well. Europe PMC serves the JATS
XML at /rest/{PMCID}/fullTextXML; it returns 404 for papers it may not redistribute.

Licence gate: the text is always used to choose and score evidence, but sentences are only
shown verbatim when the article carries an open licence (Creative Commons or public
domain). Otherwise each evidence item keeps its section and position and the text is
withheld, with a link to the article so the reader can check it there.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any

from ..http import HttpClient
from .europepmc import BASE as SEARCH

REST = "https://www.ebi.ac.uk/europepmc/webservices/rest"
WITHHELD = "[text withheld: the article's licence does not allow reproducing it]"

# Back matter that never supports a scientific claim.
_SKIP_TYPES = {"ack", "ref-list", "associated-data", "supplementary-material", "COI-statement"}
_SKIP_TITLES = re.compile(
    r"^(acknowledg|data availability|funding|author.?s?.? contributions?|competing interests?"
    r"|conflicts? of interest|declaration|ethics|abbreviations|supplementary|references)",
    re.IGNORECASE,
)
_DROP_TAGS = {"table-wrap", "fig", "disp-formula", "supplementary-material", "ref-list"}
_CC_URL = re.compile(
    r"creativecommons\.org/(?:licenses/(by(?:-nc)?(?:-sa|-nd)?)|publicdomain/(zero|mark))",
    re.IGNORECASE,
)
_CC_CODE = re.compile(r"\bCC[ -]?(0|BY(?:[ -]NC)?(?:[ -](?:SA|ND))?)\b")
_PMCID = re.compile(r"^PMC\d{1,9}$")


@dataclass(frozen=True)
class Passage:
    section: str  # "Abstract", "Results", ...
    text: str


@dataclass
class FullText:
    pmcid: str
    title: str
    licence: str | None  # "cc-by", "cc-by-nc-nd", "cc0", "public-domain", or None if unknown
    passages: list[Passage] = field(default_factory=list)

    @property
    def open_licence(self) -> bool:
        return self.licence is not None

    @property
    def url(self) -> str:
        return f"https://europepmc.org/article/PMC/{self.pmcid}"


def _ln(tag: Any) -> str:
    """Local name of an element tag, without any namespace."""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def classify_licence(text: str) -> str | None:
    """Short licence code from licence text or URL, or None when it is not clearly open."""
    if m := _CC_URL.search(text):
        if m.group(1):
            return "cc-" + m.group(1).lower()
        return "cc0" if m.group(2).lower() == "zero" else "public-domain"
    if m := _CC_CODE.search(text):
        code = re.sub(r"[ -]+", "-", m.group(1).lower())
        return "cc0" if code == "0" else "cc-" + code
    low = re.sub(r"\s+", " ", text.lower())
    if "creative commons" in low and "attribution" in low:
        code = "cc-by"
        if re.search(r"non-?commercial", low):
            code += "-nc"
        if "sharealike" in low or "share alike" in low:
            code += "-sa"
        elif re.search(r"no-?deriv|noderiv", low):
            code += "-nd"
        return code
    if "creative commons" in low and ("cc0" in low or "public domain dedication" in low):
        return "cc0"
    if "public domain" in low and "not subject to copyright" in low:
        return "public-domain"
    return None


def _licence(root: ET.Element) -> str | None:
    """Licence of the article itself. Only front/article-meta/permissions counts: figures
    and tables carry their own licences ("reproduced under CC BY"), which say nothing about
    the article text."""
    perms = root.find("front/article-meta/permissions")
    if perms is None:
        return None
    for el in perms.iter():
        name = _ln(el.tag)
        if name not in {"license", "license_ref"}:
            continue
        parts = [" ".join(el.itertext())] + [str(v) for v in el.attrib.values()]
        if code := classify_licence(" ".join(parts)):
            return code
    return None


def _text(el: ET.Element) -> str:
    """Paragraph text without tables, figures or formulas; whitespace collapsed."""

    def walk(e: ET.Element) -> list[str]:
        if _ln(e.tag) in _DROP_TAGS:
            return [e.tail or ""]
        out = [e.text or ""]
        for child in e:
            out.extend(walk(child))
        out.append(e.tail or "")
        return out

    body = "".join(walk(el)[:-1])  # drop the paragraph's own tail
    body = re.sub(r"\[\s*[\d,\s–-]*\]", "", body)  # numeric citation markers like [3, 4-6]
    body = re.sub(r"\s+", " ", body)
    return re.sub(r"\s+([.,;:)])", r"\1", body).strip()


def _skip(sec: ET.Element) -> bool:
    title = (sec.findtext("title") or "").strip()
    return sec.get("sec-type") in _SKIP_TYPES or bool(_SKIP_TITLES.match(title))


def _paragraphs(sec: ET.Element, section: str) -> list[Passage]:
    out: list[Passage] = []
    for child in sec:
        name = _ln(child.tag)
        if name == "p":
            if text := _text(child):
                out.append(Passage(section, text))
        elif name == "sec" and not _skip(child):
            out.extend(_paragraphs(child, section))
    return out


def parse(xml: str, pmcid: str) -> FullText:
    """Parse Europe PMC JATS XML. Raises ValueError on malformed XML."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise ValueError(f"malformed full-text XML for {pmcid}: {e}") from e
    meta = root.find("front/article-meta")
    title = ""
    passages: list[Passage] = []
    if meta is not None:
        t = meta.find("title-group/article-title")
        title = _text(t) if t is not None else ""
        for abstract in meta.findall("abstract"):
            if abstract.get("abstract-type") in {"graphical", "teaser"}:
                continue
            for p in abstract.iter("p"):
                if text := _text(p):
                    passages.append(Passage("Abstract", text))
    body = root.find("body")
    if body is not None:
        loose = [c for c in body if _ln(c.tag) == "p"]
        passages.extend(Passage("Body", txt) for el in loose if (txt := _text(el)))
        for sec in body.findall("sec"):
            if _skip(sec):
                continue
            name = re.sub(r"\s+", " ", sec.findtext("title") or "Body").strip() or "Body"
            passages.extend(_paragraphs(sec, name))
    return FullText(pmcid=pmcid, title=title, licence=_licence(root), passages=passages)


async def pmcid_for(http: HttpClient, pmid: str) -> str | None:
    """PMCID of a PubMed record that Europe PMC holds in full text, or None."""
    if not pmid.isdigit():
        raise ValueError(f"not a PMID: {pmid!r}")
    body = await http.get_json(
        SEARCH,
        {"query": f"EXT_ID:{pmid} AND SRC:MED", "resultType": "lite", "format": "json"},
    )
    items = ((body or {}).get("resultList") or {}).get("result") or []
    item = items[0] if items and isinstance(items[0], dict) else {}
    pmcid = str(item.get("pmcid") or "").upper()
    if not _PMCID.match(pmcid) or item.get("inEPMC") != "Y":
        return None
    return pmcid


async def fetch(http: HttpClient, pmcid: str) -> FullText | None:
    """Full text of an article in the open-access subset, or None if it is not there."""
    pmcid = pmcid.strip().upper()
    if not _PMCID.match(pmcid):
        raise ValueError(f"not a PMCID: {pmcid!r}")
    xml = await http.get_text(f"{REST}/{pmcid}/fullTextXML")
    return parse(xml, pmcid) if xml else None


async def for_pmid(http: HttpClient, pmid: str) -> FullText | None:
    pmcid = await pmcid_for(http, pmid)
    return await fetch(http, pmcid) if pmcid else None
