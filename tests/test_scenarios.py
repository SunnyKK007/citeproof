"""Verdict scenarios, most taken from documented LLM citation-fabrication patterns
(fabricated title on a real DOI, identifier hijacking, chimeras, one-token edits) and from
legitimate drift that must not be flagged (epub vs print year, en-dash pages)."""

from __future__ import annotations

import pytest

from refsentinel.models import PaperRecord, Verdict
from refsentinel.parse import parse_reference
from refsentinel.resolve import journal_eq, judge
from refsentinel.sources import pubmed

AF = PaperRecord(
    source="crossref",
    title="Highly accurate protein structure prediction with AlphaFold",
    authors=["Jumper", "Evans", "Pritzel"],
    year=2021,
    journal="Nature",
    volume="596",
    first_page="583",
    doi="10.1038/s41586-021-03819-2",
)
CORRECT = (
    "Jumper J, Evans R, Pritzel A. Highly accurate protein structure prediction with "
    "AlphaFold. Nature. 2021;596(7873):583-589."
)
KN_T = "Reduction in the incidence of type 2 diabetes with lifestyle intervention or metformin"
KN = PaperRecord(
    source="pubmed",
    title=KN_T,
    authors=["Knowler"],
    year=2002,
    volume="346",
    first_page="393",
    pmid="11832527",
)
KN_REF = f"Knowler WC, Barrett-Connor E. {KN_T}. N Engl J Med. 2002;346(6):393-403."
OTHER = PaperRecord(
    source="crossref",
    title="Gut microbiome composition in obese adolescents",
    authors=["Wang"],
    year=2020,
    doi="10.1/other",
)
PM_OTHER = PaperRecord(
    source="pubmed",
    title="Some unrelated cardiology trial",
    authors=["Smith"],
    year=2010,
    pmid="999",
)
PMC_OTHER = PaperRecord(
    source="europepmc",
    title="Some unrelated cardiology trial",
    authors=["Smith"],
    year=2010,
    pmcid="PMC1234567",
)
ED1 = PaperRecord(
    source="crossref",
    title="Introduction to the special issue",
    authors=["Brown"],
    year=2018,
    doi="10.1/ed1",
    is_retracted=True,
)
ED2 = PaperRecord(
    source="crossref",
    title="Introduction to the special issue",
    authors=["Lee"],
    year=2022,
    doi="10.1/ed2",
)
REPLACEMENT = AF.model_copy(update={"doi": "10.1038/replacement"})
RETRACTED_ORIG = AF.model_copy(
    update={
        "source": "pubmed",
        "doi": "10.1038/original",
        "pmid": "111",
        "is_retracted": True,
    }
)
PM_BEST = AF.model_copy(update={"source": "pubmed", "doi": None, "pmid": "34265844"})
PREPRINT = AF.model_copy(
    update={
        "source": "europepmc",
        "doi": "10.1101/2020.12.01.000001",
        "year": 2020,
        "volume": None,
        "first_page": None,
    }
)
WAKE = (
    "Ileal-lymphoid-nodular hyperplasia, non-specific colitis, and pervasive "
    "developmental disorder in children"
)
WAKE_CR = PaperRecord(
    source="crossref",
    title="RETRACTED: " + WAKE,
    authors=["Wakefield"],
    year=1998,
    volume="351",
    first_page="637",
    doi="10.1016/s0140-6736(97)11096-0",
    is_retracted=True,
)
WAKE_PM = PaperRecord(
    source="pubmed",
    title=WAKE,
    authors=["Wakefield"],
    year=1998,
    volume="351",
    first_page="637",
    pmid="9500320",
    doi="10.1016/s0140-6736(97)11096-0",
    is_retracted=True,
)
WAKE_REF = f"Wakefield AJ, Murch SH. {WAKE}. Lancet. 1998;351(9103):637-641."
DE_LUCA = pubmed.to_record(
    {
        "uid": "1",
        "title": "Clinical features of patients with sepsis in intensive care units",
        "authors": [{"name": "De Luca A", "authtype": "Author"}],
        "pubdate": "2019",
        "volume": "10",
        "pages": "20-5",
    }
)
assert DE_LUCA is not None

SCENARIOS: list[tuple[str, str, list[PaperRecord], Verdict]] = [
    (
        "no title, unrelated paper with same author and year",
        "Wang L. Editorial. 2020.",
        [OTHER],
        Verdict.NEEDS_REVIEW,
    ),
    (
        "cited DOI belongs to another paper",
        KN_REF + " doi:10.1038/s41586-021-03819-2",
        [KN, AF],
        Verdict.WRONG_METADATA,
    ),
    (
        "cited DOI does not resolve",
        KN_REF + " doi:10.1056/nonexistent99",
        [KN],
        Verdict.WRONG_METADATA,
    ),
    (
        "cited PMID belongs to another paper",
        CORRECT + " PMID: 999",
        [AF, PM_OTHER],
        Verdict.WRONG_METADATA,
    ),
    (
        "cited PMCID belongs to another paper",
        CORRECT + " PMCID: PMC1234567",
        [AF, PMC_OTHER],
        Verdict.WRONG_METADATA,
    ),
    (
        "fabricated title around a real DOI",
        "Jumper J, Evans R. Quantum lncRNA oscillators regulate zebrafish circadian insulin "
        "release. Nature. 2021;596(7873):583-589. doi:10.1038/s41586-021-03819-2",
        [AF],
        Verdict.NEEDS_REVIEW,
    ),
    (
        "year off by one, single source",
        CORRECT,
        [AF.model_copy(update={"year": 2020})],
        Verdict.VERIFIED,
    ),
    (
        "year reported by a twin source",
        CORRECT.replace("2021;", "2020;"),
        [
            AF.model_copy(update={"year": 2020, "volume": None}),
            AF.model_copy(update={"source": "pubmed", "pmid": "3", "year": 2021}),
        ],
        Verdict.VERIFIED,
    ),
    ("year off by two", CORRECT.replace("2021;", "2019;"), [AF], Verdict.WRONG_METADATA),
    (
        "retract-and-replace: citing the replacement",
        CORRECT + " doi:10.1038/replacement",
        [REPLACEMENT, RETRACTED_ORIG],
        Verdict.VERIFIED,
    ),
    (
        "same generic title, the other paper is retracted",
        "Lee K. Introduction to the special issue. J Foo. 2022;3:1.",
        [ED2, ED1],
        Verdict.VERIFIED,
    ),
    (
        "same-titled preprint must not donate its DOI",
        CORRECT + " doi:10.1038/s41586-021-03819-2",
        [PM_BEST, PREPRINT, AF],
        Verdict.VERIFIED,
    ),
    (
        "one digit changed in the title",
        KN_REF.replace("type 2", "type 1"),
        [KN],
        Verdict.NEEDS_REVIEW,
    ),
    (
        "one letter changed in the title",
        "Lee K, Park J. Vitamin D and COVID-19. BMJ. 2021;372:n100.",
        [
            PaperRecord(
                source="crossref",
                title="Vitamin C and COVID-19",
                authors=["Lee"],
                year=2021,
                doi="10.1/c",
            )
        ],
        Verdict.NEEDS_REVIEW,
    ),
    (
        "an erratum is the only hit",
        KN_REF,
        [
            PaperRecord(
                source="crossref",
                title="Correction: " + KN_T,
                authors=["Knowler"],
                year=2003,
                volume="348",
                first_page="1",
                doi="10.1/e",
            )
        ],
        Verdict.NOT_FOUND,
    ),
    (
        "a retraction notice is the only hit",
        WAKE_REF,
        [PaperRecord(source="europepmc", title="Retraction--" + WAKE, year=2010, pmid="20137807")],
        Verdict.RETRACTED,
    ),
    (
        "Crossref RETRACTED: prefix with a PubMed twin",
        WAKE_REF,
        [WAKE_CR, WAKE_PM],
        Verdict.RETRACTED,
    ),
    (
        "en-dash page range from the source",
        CORRECT,
        [AF.model_copy(update={"first_page": "583–589"})],
        Verdict.VERIFIED,
    ),
    (
        "compound surname",
        "De Luca A, Rossi B. Clinical features of patients with sepsis in intensive care "
        "units. Crit Care. 2019;10:20-25.",
        [DE_LUCA],
        Verdict.VERIFIED,
    ),
    ("correct reference", CORRECT, [AF], Verdict.VERIFIED),
    (
        "wrong year and page",
        CORRECT.replace("2021;596(7873):583", "2020;596(7873):600"),
        [AF],
        Verdict.WRONG_METADATA,
    ),
    (
        "real title, invented authors",
        CORRECT.replace("Jumper J, Evans R, Pritzel A", "Patel R, Kumar S"),
        [AF],
        Verdict.WRONG_METADATA,
    ),
    (
        "British spelling and Greek letters",
        "Kim J, Lee S. TNF-alpha signalling in tumour cells. Cell. 2019;10:1-9.",
        [
            PaperRecord(
                source="crossref",
                title="TNF-<i>α</i> signalling in tumor cells",
                authors=["Kim"],
                year=2019,
                volume="10",
                first_page="1",
                doi="10.1/t",
            )
        ],
        Verdict.VERIFIED,
    ),
]


@pytest.mark.parametrize(
    ("name", "raw", "candidates", "expected"), SCENARIOS, ids=[s[0] for s in SCENARIOS]
)
def test_scenario(name: str, raw: str, candidates: list[PaperRecord], expected: Verdict) -> None:
    res = judge(parse_reference(raw), candidates)
    assert res.verdict == expected, f"{name}: {res.explanation}"


def test_invented_authors_are_flagged() -> None:
    raw = CORRECT.replace("Jumper J, Evans R, Pritzel A", "Patel R, Kumar S")
    res = judge(parse_reference(raw), [AF])
    assert "author_mismatch" in res.flags


def test_chimera_is_flagged() -> None:
    # AlphaFold's title, but authors and year of a different real paper
    partner = PaperRecord(
        source="crossref",
        title="Deep learning for ligand docking",
        authors=["Patel", "Kumar"],
        year=2019,
        doi="10.1/p",
    )
    raw = CORRECT.replace("Jumper J, Evans R, Pritzel A", "Patel R, Kumar S").replace(
        "2021;", "2019;"
    )
    res = judge(parse_reference(raw), [AF, partner])
    assert res.verdict == Verdict.WRONG_METADATA
    assert {"author_mismatch", "chimeric"} <= set(res.flags)


def test_hijacked_doi_is_named() -> None:
    raw = (
        "Smith J. Invented paper about mitochondria in sloths. Nature. 2021;596:583. "
        "doi:10.1038/s41586-021-03819-2"
    )
    res = judge(parse_reference(raw), [AF])
    assert res.verdict in {Verdict.NOT_FOUND, Verdict.NEEDS_REVIEW}
    assert "identifier_mismatch" in res.flags


def test_placeholder_never_verifies() -> None:
    res = judge(parse_reference(CORRECT + " DOI: to be updated"), [AF])
    assert res.verdict == Verdict.NEEDS_REVIEW
    assert "placeholder" in res.flags


def test_expression_of_concern_is_reported() -> None:
    rec = AF.model_copy(update={"notices": ["expression_of_concern"]})
    res = judge(parse_reference(CORRECT), [rec])
    assert res.verdict == Verdict.VERIFIED
    assert "expression_of_concern" in res.flags
    assert "expression of concern" in res.explanation


def test_all_sources_failed_is_not_not_found() -> None:
    res = judge(parse_reference(CORRECT), [], failed=["crossref", "europepmc", "pubmed"])
    assert res.verdict == Verdict.NEEDS_REVIEW
    assert res.confidence == 0.0
    assert res.sources_checked == []


def test_crossref_failure_downgrades_not_found() -> None:
    res = judge(parse_reference(CORRECT), [], failed=["crossref"])
    assert res.verdict == Verdict.NEEDS_REVIEW
    assert res.sources_failed == ["crossref"]
    assert "incomplete" in res.flags


def test_one_minor_source_failing_keeps_not_found_with_lower_confidence() -> None:
    full = judge(parse_reference(CORRECT), [])
    partial = judge(parse_reference(CORRECT), [], failed=["europepmc"])
    assert partial.verdict == Verdict.NOT_FOUND
    assert partial.confidence < full.confidence
    assert "incomplete" in partial.flags


FAKE = (
    "Kumar A, Chen L. Deep learning predicts antibiotic resistance from ribosomal RNA "
    "structure. Nat Biotechnol. 2022;40(3):455-463. doi:10.1038/s41587-021-01107-9"
)


def test_unregistered_doi_strengthens_not_found() -> None:
    plain = judge(parse_reference(FAKE), [])
    res = judge(parse_reference(FAKE), [], doi_registered=False)
    assert res.verdict == Verdict.NOT_FOUND and "doi_not_registered" in res.flags
    assert res.confidence > plain.confidence


def test_doi_registered_elsewhere_is_not_called_fabricated() -> None:
    raw = (
        "Vaswani A, Shazeer N. Attention is all you need. arXiv. 2017. "
        "doi:10.48550/arXiv.1706.03762"
    )
    res = judge(parse_reference(raw), [], doi_registered=True)
    assert res.verdict == Verdict.NEEDS_REVIEW and "doi_outside_index" in res.flags


def test_later_repost_is_not_a_wrong_year() -> None:
    raw = (
        "Vaswani A, Shazeer N, Parmar N. Attention is all you need. Advances in Neural "
        "Information Processing Systems. 2017;30."
    )
    repost = PaperRecord(
        source="crossref",
        title="Attention Is All You Need",
        authors=["Vaswani", "Shazeer"],
        year=2025,
        doi="10.65215/x",
        is_preprint=True,
    )
    res = judge(parse_reference(raw), [repost])
    assert res.verdict == Verdict.NEEDS_REVIEW and "preprint_only" in res.flags


def test_correction_is_explained() -> None:
    res = judge(parse_reference(CORRECT), [AF.model_copy(update={"notices": ["correction"]})])
    assert res.verdict == Verdict.VERIFIED and "correction" in res.explanation


def test_only_asked_sources_are_reported() -> None:
    res = judge(parse_reference(CORRECT), [AF], checked=["crossref", "pubmed"])
    assert res.sources_checked == ["crossref", "pubmed"]


def test_prose_wrapped_reference_is_judged_by_its_doi() -> None:
    # A chatbot wrote a paragraph before the citation, so the parsed title is prose; the DOI's
    # own paper is named in the text, and only the PMID is wrong.
    raw = (
        "**AlphaFold2** predicted structures with atomic accuracy in CASP14 (p < 0.001). "
        "No benefit for disordered regions. AlphaFold Team. *Highly accurate protein "
        "structure prediction with AlphaFold.* **Nature**. 2021;596:583-589. "
        "DOI: 10.1038/s41586-021-03819-2. PMID: 12345678"
    )
    res = judge(parse_reference(raw), [AF.model_copy(update={"pmid": "34265844"})])
    assert res.verdict == Verdict.WRONG_METADATA
    assert "identifier_mismatch" in res.flags


def test_journal_names_and_abbreviations_match() -> None:
    same = [
        ("N Engl J Med", "The New England journal of medicine"),
        ("NEJM", "New England Journal of Medicine"),
        ("JAMA", "JAMA: The Journal of the American Medical Association"),
        (
            "Proc Natl Acad Sci U S A",
            "Proceedings of the National Academy of Sciences of the United States of America",
        ),
        ("Br Med J", "BMJ"),
        ("Science", "Science (New York, N.Y.)"),
        ("J Alzheimers Dis", "Journal of Alzheimer's Disease"),
        ("Jpn J Clin Oncol", "Japanese Journal of Clinical Oncology"),
        ("Mol Cell", "Molecular Cell"),
    ]
    different = [
        ("Nature", "Nature Medicine"),
        ("JAMA", "Annals of Internal Medicine"),
        ("Mol Cell", "Metabolism Cell"),  # near-miss abbreviations
        ("Nat Med", "Neonatal Medicine"),
    ]
    assert all(journal_eq(a, b) for a, b in same)
    assert not any(journal_eq(a, b) for a, b in different)


WHI = PaperRecord(
    source="pubmed",
    title="Risks and benefits of estrogen plus progestin in healthy postmenopausal women",
    authors=["Rossouw", "Anderson"],
    year=2002,
    journal="JAMA",
    doi="10.1001/jama.288.3.321",
)


def test_wrong_journal_is_not_verified() -> None:
    cited = (
        "Rossouw JE, Anderson GL. Risks and benefits of estrogen plus progestin in healthy "
        "postmenopausal women. N Engl J Med. 2002;288:321."
    )
    res = judge(parse_reference(cited), [WHI])
    assert res.verdict == Verdict.WRONG_METADATA
    assert [d.field for d in res.diffs] == ["journal"]
    right = cited.replace("N Engl J Med", "JAMA")
    assert judge(parse_reference(right), [WHI]).verdict == Verdict.VERIFIED


def test_retraction_notice_for_a_same_titled_letter_does_not_retract_the_paper() -> None:
    title = "Measles, Mumps, Rubella Vaccination and Autism"
    paper = PaperRecord(
        source="crossref",
        title=title,
        authors=["Hviid"],
        year=2019,
        journal="Annals of Internal Medicine",
        doi="10.7326/m18-2101",
    )
    letter = PaperRecord(
        source="crossref",
        title=title,
        authors=["Smith"],
        year=2019,
        journal="Annals of Internal Medicine",
        doi="10.7326/l19-0381",
        is_retracted=True,
    )
    notice = PaperRecord(
        source="europepmc",
        title=f"Notice of Retraction: {title}",
        year=2024,
        doi="10.7326/annals-24-00530",
    )
    cited = f"Hviid A, Stene LC. {title}. Ann Intern Med. 2019;170:513."
    assert judge(parse_reference(cited), [paper, letter, notice]).verdict == Verdict.VERIFIED
    # without the separately retracted letter, the notice does name this paper
    assert judge(parse_reference(cited), [paper, notice]).verdict == Verdict.RETRACTED
