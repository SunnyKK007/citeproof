"""Silver layer: parse bronze files into typed Parquet tables.

PubMed XML is streamed with iterparse, so a 60 MB update file never sits in memory as a
tree. Only a record's own identifiers are read: every record also lists the papers it
cites, each with its own DOI and PMID, and those must not leak into the record.
"""

from __future__ import annotations

import csv
import gzip
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

_SEQ_RE = re.compile(r"n(\d+)\.xml")
_YEAR_RE = re.compile(r"(1[89]\d\d|20\d\d)")
_DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.I)

# CommentsCorrections RefType -> column. "...In" sits on the original and points to the
# notice; "...Of"/"...For" sits on the notice and points back to the original.
LINKS = {
    "RetractionIn": "retraction_in",
    "RetractionOf": "retraction_of",
    "ExpressionOfConcernIn": "eoc_in",
    "ExpressionOfConcernFor": "eoc_for",
    "ErratumIn": "erratum_in",
    "ErratumFor": "erratum_for",
}
NOTICE_TYPES = {"Retraction of Publication", "Expression of Concern", "Published Erratum"}

PUBMED_SCHEMA = pa.schema(
    [
        ("pmid", pa.string()),
        ("version", pa.int16()),
        ("title", pa.string()),
        ("journal", pa.string()),
        ("journal_abbrev", pa.string()),
        ("year", pa.int16()),
        ("volume", pa.string()),
        ("first_page", pa.string()),
        ("doi", pa.string()),
        ("pmcid", pa.string()),
        ("first_author", pa.string()),
        ("n_authors", pa.int16()),
        ("pub_types", pa.list_(pa.string())),
        ("is_notice", pa.bool_()),
        *[(col, pa.list_(pa.string())) for col in LINKS.values()],
        ("source_file", pa.string()),
        ("file_seq", pa.int32()),
    ]
)
DELETED_SCHEMA = pa.schema(
    [("pmid", pa.string()), ("source_file", pa.string()), ("file_seq", pa.int32())]
)

RW_SCHEMA = pa.schema(
    [
        ("record_id", pa.int64()),
        ("title", pa.string()),
        ("journal", pa.string()),
        ("publisher", pa.string()),
        ("article_type", pa.string()),
        ("nature", pa.string()),
        ("retraction_date", pa.date32()),
        ("retraction_doi", pa.string()),
        ("retraction_pmid", pa.string()),
        ("original_date", pa.date32()),
        ("original_doi", pa.string()),
        ("original_pmid", pa.string()),
        ("reasons", pa.list_(pa.string())),
        ("snapshot", pa.string()),
    ]
)


def norm_doi(raw: str | None) -> str | None:
    if not raw:
        return None
    d = _DOI_PREFIX.sub("", raw.strip()).strip().rstrip(".").lower()
    return d if d.startswith("10.") and "/" in d else None


def file_seq(name: str) -> int:
    m = _SEQ_RE.search(name)
    return int(m.group(1)) if m else 0


def _text(el: ET.Element | None) -> str | None:
    if el is None:
        return None
    t = " ".join("".join(el.itertext()).split())
    return t or None


def _year(article: ET.Element, medline: ET.Element) -> int | None:
    for path in (
        "Journal/JournalIssue/PubDate/Year",
        "Journal/JournalIssue/PubDate/MedlineDate",
        "ArticleDate/Year",
    ):
        m = _YEAR_RE.search(_text(article.find(path)) or "")
        if m:
            return int(m.group(1))
    m = _YEAR_RE.search(_text(medline.find("DateCompleted/Year")) or "")
    return int(m.group(1)) if m else None


def _first_page(article: ET.Element) -> str | None:
    p = _text(article.find("Pagination/StartPage"))
    if not p:
        pgn = _text(article.find("Pagination/MedlinePgn"))
        p = pgn.split("-")[0].strip() if pgn else None
    return p if p and p != "0" else None


def parse_article(el: ET.Element) -> dict[str, Any] | None:
    medline = el.find("MedlineCitation")
    if medline is None:
        return None
    pmid_el = medline.find("PMID")
    article = medline.find("Article")
    if pmid_el is None or article is None or not (pmid_el.text or "").strip():
        return None
    ids = {
        a.get("IdType"): (a.text or "").strip()
        for a in el.findall("PubmedData/ArticleIdList/ArticleId")
    }
    doi = norm_doi(ids.get("doi"))
    if not doi:
        for loc in article.findall("ELocationID"):
            if loc.get("EIdType") == "doi" and loc.get("ValidYN", "Y") == "Y":
                doi = norm_doi(loc.text)
                break
    authors = article.findall("AuthorList/Author")
    first = None
    if authors:
        first = _text(authors[0].find("LastName")) or _text(authors[0].find("CollectiveName"))
    pub_types = [
        t for t in (_text(p) for p in article.findall("PublicationTypeList/PublicationType")) if t
    ]
    links: dict[str, list[str]] = {col: [] for col in LINKS.values()}
    for cc in medline.findall("CommentsCorrectionsList/CommentsCorrections"):
        col = LINKS.get(cc.get("RefType") or "")
        target = _text(cc.find("PMID"))
        if col and target:
            links[col].append(target)
    pmcid = ids.get("pmc") or None
    return {
        "pmid": pmid_el.text.strip() if pmid_el.text else None,
        "version": int(pmid_el.get("Version") or 1),
        "title": _text(article.find("ArticleTitle")) or _text(article.find("VernacularTitle")),
        "journal": _text(article.find("Journal/Title")),
        "journal_abbrev": _text(article.find("Journal/ISOAbbreviation")),
        "year": _year(article, medline),
        "volume": _text(article.find("Journal/JournalIssue/Volume")),
        "first_page": _first_page(article),
        "doi": doi,
        "pmcid": pmcid.upper() if pmcid else None,
        "first_author": first,
        "n_authors": len(authors),
        "pub_types": pub_types,
        "is_notice": bool(NOTICE_TYPES & set(pub_types)),
        **links,
    }


def iter_pubmed(path: Path) -> Iterator[tuple[str, dict[str, Any] | str]]:
    """Yield ("article", row) and ("deleted", pmid) events from an update file."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as f:
        for _, el in ET.iterparse(f, events=("end",)):
            if el.tag == "PubmedArticle":
                row = parse_article(el)
                if row:
                    yield "article", row
                el.clear()
            elif el.tag == "DeleteCitation":
                for p in el.findall("PMID"):
                    if p.text:
                        yield "deleted", p.text.strip()
                el.clear()


def pubmed_to_silver(src: Path, out_dir: Path) -> tuple[Path, int, int]:
    """Parse one update file. Returns (articles parquet, n_articles, n_deleted)."""
    name = src.name
    seq = file_seq(name)
    rows: list[dict[str, Any]] = []
    deleted: list[dict[str, Any]] = []
    for kind, val in iter_pubmed(src):
        if kind == "article":
            assert isinstance(val, dict)
            rows.append({**val, "source_file": name, "file_seq": seq})
        else:
            deleted.append({"pmid": val, "source_file": name, "file_seq": seq})
    stem = name.split(".")[0]
    out = out_dir / f"{stem}.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=PUBMED_SCHEMA), out, compression="zstd")
    del_dir = out_dir.parent / "pubmed_deleted"  # separate dir: different schema
    del_dir.mkdir(parents=True, exist_ok=True)
    pq.write_table(
        pa.Table.from_pylist(deleted, schema=DELETED_SCHEMA),
        del_dir / f"{stem}.parquet",
        compression="zstd",
    )
    return out, len(rows), len(deleted)


def _date(s: str) -> Any:
    s = (s or "").strip()
    for fmt in ("%m/%d/%Y %H:%M", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _pmid(s: str) -> str | None:
    s = (s or "").strip()
    return s if s.isdigit() and s != "0" else None


def _split(s: str) -> list[str]:
    return [x.strip() for x in (s or "").split(";") if x.strip()]


def rw_to_silver(src: Path, out_dir: Path) -> tuple[Path, int]:
    """Parse a Retraction Watch snapshot. Rows that are not even parseable raise."""
    snapshot = src.stem.replace("retraction_watch_", "")
    rows = []
    with src.open(newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rows.append(
                {
                    "record_id": int(r["Record ID"]),
                    "title": (r.get("Title") or "").strip() or None,
                    "journal": (r.get("Journal") or "").strip() or None,
                    "publisher": (r.get("Publisher") or "").strip() or None,
                    "article_type": ";".join(_split(r.get("ArticleType", ""))) or None,
                    "nature": (r.get("RetractionNature") or "").strip() or None,
                    "retraction_date": _date(r.get("RetractionDate", "")),
                    "retraction_doi": norm_doi(r.get("RetractionDOI")),
                    "retraction_pmid": _pmid(r.get("RetractionPubMedID", "")),
                    "original_date": _date(r.get("OriginalPaperDate", "")),
                    "original_doi": norm_doi(r.get("OriginalPaperDOI")),
                    "original_pmid": _pmid(r.get("OriginalPaperPubMedID", "")),
                    "reasons": [x.lstrip("+") for x in _split(r.get("Reason", ""))],
                    "snapshot": snapshot,
                }
            )
    for old in out_dir.glob("*.parquet"):
        old.unlink()  # silver keeps only the current snapshot; bronze keeps history
    out = out_dir / f"retraction_watch_{snapshot}.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=RW_SCHEMA), out, compression="zstd")
    return out, len(rows)
