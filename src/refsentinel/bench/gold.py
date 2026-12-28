"""Build the G1 resolver gold set from real PubMed records.

Each item is a reference string with a known answer:

- exact:  a real paper, rendered correctly (Vancouver, APA, Nature or chatbot style)
- minor:  a real paper with one metadata error (year, volume, page, author order, DOI typo)
- major:  a fabrication of a kind documented for LLMs (invented paper, real DOI on an
          invented title, chimera of two papers, one-word title edit)
- retracted: a real retracted paper, rendered correctly

The corruption scheme follows CiteCheck's Exact / Minor / Major classes; the fabrication
kinds follow docs/failure-modes.md. Everything is driven by one seeded RNG, and PubMed
metadata is public, so the set can be rebuilt and published.
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..http import HttpClient
from ..sources import pubmed

# Spread over MeSH trees C (diseases), D (drugs), E (techniques) and G (phenomena)
TOPICS = [
    "type 2 diabetes metformin",
    "breast cancer immunotherapy",
    "sepsis mortality",
    "Alzheimer disease amyloid",
    "tuberculosis drug resistance",
    "malaria artemisinin",
    "COVID-19 vaccine effectiveness",
    "hypertension randomized trial",
    "asthma children",
    "chronic kidney disease",
    "stroke thrombectomy",
    "HIV antiretroviral therapy",
    "gut microbiome obesity",
    "statins cardiovascular prevention",
    "depression ketamine",
    "antibiotic resistance Escherichia coli",
    "CRISPR gene editing",
    "single-cell RNA sequencing",
    "genome-wide association study",
    "protein structure prediction",
    "mass spectrometry proteomics",
    "machine learning diagnosis",
    "deep learning radiology",
    "electronic health records",
    "mendelian randomization",
    "CAR T cell therapy",
    "insulin resistance skeletal muscle",
    "circadian rhythm sleep",
    "neonatal intensive care",
    "hepatitis B vaccination",
    "osteoporosis fracture",
    "influenza epidemiology",
    "air pollution mortality",
    "zebrafish development",
    "mouse model inflammation",
    "stem cell differentiation",
    "microRNA cancer",
    "DNA methylation aging",
    "antimicrobial peptides",
    "vitamin D supplementation",
]
SURNAMES = [
    "Patel",
    "Kumar",
    "Chen",
    "Wang",
    "Garcia",
    "Muller",
    "Rossi",
    "Nakamura",
    "Kim",
    "Silva",
    "Johnson",
    "Okafor",
    "Novak",
    "Haddad",
    "Larsen",
    "Ivanova",
    "Moreau",
    "Singh",
    "Zhang",
    "Brown",
]


@dataclass
class Item:
    id: str
    raw: str
    gold: str  # exact | minor | major | retracted
    corruption: str
    style: str
    pmid: str | None = None
    doi: str | None = None


@dataclass
class Paper:
    pmid: str
    title: str
    authors: list[str]  # "Smith AB"
    journal_abbr: str
    journal_full: str
    year: int
    volume: str
    issue: str
    pages: str
    doi: str | None
    retracted: bool


def _paper(doc: dict[str, Any]) -> Paper | None:
    if not isinstance(doc, dict) or "error" in doc:
        return None
    title = re.sub(r"<[^>]+>", "", doc.get("title") or "").strip().rstrip(".")
    authors = [
        a["name"]
        for a in doc.get("authors") or []
        if a.get("authtype") == "Author" and re.match(r"^\S.* [A-Z]{1,3}$", a.get("name", ""))
    ]
    year = re.search(r"\d{4}", doc.get("pubdate") or "")
    ids = {a.get("idtype"): a.get("value") for a in doc.get("articleids") or []}
    pubtypes = {p.lower() for p in doc.get("pubtype") or []}
    pages = doc.get("pages") or ""
    if not (
        title
        and authors
        and year
        and doc.get("volume")
        and re.match(r"^[A-Za-z]?\d+", pages)
        and len(title.split()) >= 6
        and "journal article" in pubtypes
    ):
        return None
    return Paper(
        pmid=str(doc["uid"]),
        title=title,
        authors=authors,
        journal_abbr=doc.get("source") or "",
        journal_full=doc.get("fulljournalname") or "",
        year=int(year.group()),
        volume=str(doc["volume"]),
        issue=doc.get("issue") or "",
        pages=pages,
        doi=(ids.get("doi") or "").lower() or None,
        retracted="retracted publication" in pubtypes,
    )


async def _papers(http: HttpClient, term: str, n: int) -> list[Paper]:
    body = await http.get_json(
        f"{pubmed.BASE}/esearch.fcgi",
        pubmed._params({"term": term, "retmax": n, "sort": "relevance"}),
    )
    pmids = ((body or {}).get("esearchresult") or {}).get("idlist") or []
    if not pmids:
        return []
    summ = await http.get_json(
        f"{pubmed.BASE}/esummary.fcgi", pubmed._params({"id": ",".join(pmids)})
    )
    result = (summ or {}).get("result") or {}
    return [p for p in (_paper(result.get(i, {})) for i in pmids) if p]


# --------------------------------------------------------------------------- rendering


def _full_pages(p: str) -> str:
    """PubMed abbreviates '583-9'; expand to '583-589'."""
    m = re.match(r"^([A-Za-z]?)(\d+)-([A-Za-z]?)(\d+)$", p)
    if not m or len(m.group(4)) >= len(m.group(2)):
        return p
    a, b = m.group(2), m.group(4)
    return f"{m.group(1)}{a}-{m.group(1)}{a[: len(a) - len(b)] + b}"


def _initials_apa(ini: str) -> str:
    return " ".join(f"{c}." for c in ini)


def _split(name: str) -> tuple[str, str]:
    sur, ini = name.rsplit(" ", 1)
    return sur, ini


def vancouver(p: Paper, doi: bool) -> str:
    names = p.authors[:3] if len(p.authors) <= 6 else p.authors[:3]
    auth = ", ".join(names) + (", et al" if len(p.authors) > 3 else "")
    issue = f"({p.issue})" if p.issue else ""
    s = f"{auth}. {p.title}. {p.journal_abbr}. {p.year};{p.volume}{issue}:{p.pages}."
    return s + (f" doi:{p.doi}" if doi and p.doi else "")


def apa(p: Paper, doi: bool) -> str:
    parts = [f"{s}, {_initials_apa(i)}" for s, i in map(_split, p.authors[:5])]
    auth = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + ", & " + parts[-1]
    issue = f"({p.issue})" if p.issue else ""
    s = (
        f"{auth} ({p.year}). {p.title}. {p.journal_full or p.journal_abbr}, "
        f"{p.volume}{issue}, {_full_pages(p.pages).replace('-', '–')}."
    )
    return s + (f" https://doi.org/{p.doi}" if doi and p.doi else "")


def nature(p: Paper, doi: bool) -> str:
    names = [f"{s}, {'. '.join(i)}." for s, i in map(_split, p.authors[:1])]
    auth = names[0] + (" et al." if len(p.authors) > 1 else "")
    s = (
        f"{auth} {p.title}. {p.journal_abbr} {p.volume}, "
        f"{_full_pages(p.pages).replace('-', '–')} ({p.year})."
    )
    return s + (f" https://doi.org/{p.doi}" if doi and p.doi else "")


def chatbot(p: Paper, doi: bool) -> str:
    """The way chat assistants write references: Markdown emphasis, quoted titles, full
    journal names and PubMed links, in two common shapes chosen by PMID."""
    journal = p.journal_full or p.journal_abbr
    issue = f"({p.issue})" if p.issue else ""
    if int(p.pmid) % 2:
        names = [f"{s} {i}" for s, i in map(_split, p.authors[:2])]
        auth = ", ".join(names) + (", et al." if len(p.authors) > 2 else ".")
        s = f'{auth} "{p.title}." *{journal}*. {p.year};{p.volume}{issue}:{p.pages}.'
        return s + (f" DOI: {p.doi}" if doi and p.doi else "")
    sur = _split(p.authors[0])[0]
    auth = sur + (" et al." if len(p.authors) > 1 else "")
    s = f"{auth} ({p.year}). **{p.title}**. *{journal}*, {p.volume}{issue}, {_full_pages(p.pages)}."
    link = f"https://doi.org/{p.doi}" if doi and p.doi else ""
    return s + (f" {link}" if link else f" https://pubmed.ncbi.nlm.nih.gov/{p.pmid}/")


STYLES = {"vancouver": vancouver, "apa": apa, "nature": nature, "chatbot": chatbot}


# --------------------------------------------------------------------------- corruptions


def _with(p: Paper, **kw: Any) -> Paper:
    return Paper(**{**asdict(p), **kw})


def _fake_authors(rng: random.Random, k: int = 3) -> list[str]:
    return [
        f"{rng.choice(SURNAMES)} {rng.choice('ABCDEFGHJKLMNPRST')}{rng.choice('ABCDEHJKLMR')}"
        for _ in range(k)
    ]


def _splice(rng: random.Random, a: str, b: str) -> str:
    wa, wb = a.split(), b.split()
    return " ".join(wa[: max(3, len(wa) // 2)] + wb[len(wb) // 2 :])


def _edit_one_word(rng: random.Random, title: str, donor: str) -> str | None:
    words = title.split()
    # prefer numbers ("type 2"), then a long content word swapped for one from another title
    nums = [i for i, w in enumerate(words) if re.fullmatch(r"\d+", w)]
    if nums:
        i = rng.choice(nums)
        words[i] = str(int(words[i]) + rng.choice([1, 2]))
        return " ".join(words)
    cand = [i for i, w in enumerate(words) if len(w) > 6 and w.isalpha()]
    donors = [
        w for w in donor.split() if len(w) > 6 and w.isalpha() and w.lower() not in title.lower()
    ]
    if not cand or not donors:
        return None
    words[rng.choice(cand)] = rng.choice(donors).lower()
    return " ".join(words)


def corrupt_minor(rng: random.Random, p: Paper) -> tuple[Paper, str] | None:
    kinds = ["year", "volume", "page", "author_order"] + (["doi_typo"] if p.doi else [])
    kind = rng.choice(kinds)
    if kind == "year":
        return _with(p, year=p.year + rng.choice([-3, -2, 2, 3])), kind
    if kind == "volume" and p.volume.isdigit():
        return _with(p, volume=str(int(p.volume) + rng.choice([-2, -1, 1, 3]) or 1)), kind
    if kind == "page":
        m = re.match(r"^([A-Za-z]?)(\d+)(.*)$", p.pages)
        if m:
            return _with(
                p, pages=f"{m.group(1)}{int(m.group(2)) + rng.choice([11, 27, 103])}"
            ), kind
    if kind == "author_order" and len(p.authors) >= 2:
        a = list(p.authors)
        a[0], a[1] = a[1], a[0]
        return _with(p, authors=a), kind
    if kind == "doi_typo" and p.doi:
        d = p.doi
        idx = [i for i, c in enumerate(d) if c.isdigit() and i > d.index("/")]
        if idx:
            i = rng.choice(idx)
            return _with(p, doi=d[:i] + str((int(d[i]) + 1) % 10) + d[i + 1 :]), kind
    return None


def corrupt_major(
    rng: random.Random, p: Paper, other: Paper, kind: str
) -> tuple[Paper, str] | None:
    if kind == "invented":
        return _with(
            p,
            title=_splice(rng, p.title, other.title),
            authors=_fake_authors(rng),
            doi=None,
            year=rng.randint(2015, 2024),
        ), kind
    if kind == "hijacked_doi" and other.doi:
        return _with(
            p, title=_splice(rng, p.title, other.title), authors=_fake_authors(rng), doi=other.doi
        ), kind
    if kind == "chimera":
        # title, journal, volume and pages of p; authors and year of another real paper
        return _with(p, authors=other.authors, year=other.year, doi=None), kind
    if kind == "title_edit":
        t = _edit_one_word(rng, p.title, other.title)
        return (_with(p, title=t, doi=None), kind) if t else None
    return None


# --------------------------------------------------------------------------- build


async def build(
    n_base: int = 200, n_retracted: int = 80, seed: int = 7, per_topic: int = 12
) -> list[Item]:
    rng = random.Random(seed)
    http = HttpClient()
    try:
        pool: dict[str, Paper] = {}
        for topic in TOPICS:
            y = rng.randint(1995, 2021)
            term = (
                f"({topic}) AND journal article[pt] AND hasabstract AND english[la] "
                f"AND {y}:{y + 4}[dp]"
            )
            for paper in await _papers(http, term, per_topic):
                if not paper.retracted:
                    pool.setdefault(paper.pmid, paper)
        retracted: dict[str, Paper] = {}
        for y in range(1996, 2025, 2):
            term = (
                f'"retracted publication"[pt] AND hasabstract AND english[la] AND {y}:{y + 1}[dp]'
            )
            for paper in await _papers(http, term, 40):
                if paper.retracted:
                    retracted.setdefault(paper.pmid, paper)
    finally:
        await http.aclose()

    base = sorted(pool.values(), key=lambda p: p.pmid)
    rng.shuffle(base)
    base = base[:n_base]
    items: list[Item] = []
    style_names = list(STYLES)

    def add(paper: Paper, gold: str, corruption: str, i: int, cite_doi: bool | None = None) -> None:
        # (i + i // 4) rather than i: corruption kinds also cycle with i % 4, and using i
        # alone would give every style exactly one kind of fabrication
        style = style_names[(i + i // 4) % len(style_names)]
        doi = cite_doi if cite_doi is not None else (i % 2 == 0)
        items.append(
            Item(
                id=f"{gold}-{corruption}-{paper.pmid}-{i}",
                raw=STYLES[style](paper, doi),
                gold=gold,
                corruption=corruption,
                style=style,
                pmid=paper.pmid,
                doi=paper.doi if doi else None,
            )
        )

    for i, p in enumerate(base):
        add(p, "exact", "none", i)
    for i, p in enumerate(base[: n_base // 2]):
        res = corrupt_minor(rng, p)
        if res:
            q, kind = res
            add(q, "minor", kind, i, cite_doi=kind == "doi_typo" or None)
    majors = ["invented", "hijacked_doi", "chimera", "title_edit"]
    for i, p in enumerate(base[: n_base * 3 // 4]):
        other = base[(i * 7 + 13) % len(base)]
        if other.pmid == p.pmid:
            continue
        res = corrupt_major(rng, p, other, majors[i % len(majors)])
        if res:
            q, kind = res
            add(
                q,
                "major",
                kind,
                i,
                cite_doi=kind == "hijacked_doi" or (None if kind == "chimera" else False),
            )
    for i, p in enumerate(sorted(retracted.values(), key=lambda p: p.pmid)[:n_retracted]):
        add(p, "retracted", "none", i)
    return items


def save(items: list[Item], path: str | Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for it in items:
            fh.write(json.dumps(asdict(it), ensure_ascii=False) + "\n")


def load(path: str | Path) -> list[Item]:
    with open(path, encoding="utf-8") as fh:
        return [Item(**json.loads(line)) for line in fh if line.strip()]
