"""Offline tests for scoring and verdicts. No network: candidates are built by hand."""

from refsentinel.models import PaperRecord, Verdict
from refsentinel.parse import parse_reference
from refsentinel.resolve import author_eq, judge, title_similarity

ALPHAFOLD = PaperRecord(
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


def test_verified_when_all_fields_match() -> None:
    res = judge(parse_reference(CORRECT), [ALPHAFOLD])
    assert res.verdict == Verdict.VERIFIED
    assert res.diffs == []


def test_wrong_year_and_page_flagged() -> None:
    ref = parse_reference(CORRECT.replace("2021;596(7873):583", "2020;596(7873):600"))
    res = judge(ref, [ALPHAFOLD])
    assert res.verdict == Verdict.WRONG_METADATA
    assert {d.field for d in res.diffs} == {"year", "first_page"}


def test_fabricated_reference_not_found() -> None:
    fake = parse_reference(
        "Sharma P, Gupta R. Quantum lncRNA oscillators regulate zebrafish circadian "
        "insulin release. Cell Metab. 2023;35(4):812-829."
    )
    res = judge(fake, [ALPHAFOLD])
    assert res.verdict == Verdict.NOT_FOUND
    assert "fabricated" in res.explanation


def test_no_candidates_is_not_found() -> None:
    assert judge(parse_reference(CORRECT), []).verdict == Verdict.NOT_FOUND


def test_retraction_flag_merged_from_twin_record() -> None:
    pubmed_twin = ALPHAFOLD.model_copy(
        update={"source": "pubmed", "pmid": "1", "is_retracted": True}
    )
    res = judge(parse_reference(CORRECT), [ALPHAFOLD, pubmed_twin])
    assert res.verdict == Verdict.RETRACTED
    assert res.match and res.match.pmid == "1"


def test_doi_pointing_to_other_paper_is_flagged() -> None:
    ref = parse_reference(CORRECT + " doi:10.1000/wrong.doi")
    res = judge(ref, [ALPHAFOLD])
    assert res.verdict == Verdict.WRONG_METADATA
    assert any(d.field == "doi" for d in res.diffs)


def test_title_similarity_ignores_case_and_punctuation() -> None:
    assert (
        title_similarity(
            "Highly accurate protein structure prediction with AlphaFold.",
            "highly accurate protein-structure prediction with alphafold",
        )
        > 0.9
    )
    assert title_similarity("Deep learning for cats", "Lifestyle intervention in diabetes") < 0.5


def test_title_similarity_ignores_dropped_article_and_greek_spelling() -> None:
    assert title_similarity("A randomized trial of aspirin", "Randomized trial of aspirin") >= 0.95
    assert (
        title_similarity("IL-1β blockade in gout flares", "IL-1 beta blockade in gout flares") == 1
    )
    assert title_similarity("Type 1 diabetes outcomes", "Type 2 diabetes outcomes") < 0.9


def test_author_eq_spacing_of_prefixes() -> None:
    assert author_eq("Mc Donald", "McDonald") and author_eq("De Luca", "Luca")
    assert not author_eq("Smith", "Smyth")
