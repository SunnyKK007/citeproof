from citeproof.parse import parse_reference, split_references

VANCOUVER = (
    "Jumper J, Evans R, Pritzel A, et al. Highly accurate protein structure prediction "
    "with AlphaFold. Nature. 2021;596(7873):583-589. doi:10.1038/s41586-021-03819-2"
)
APA = (
    "Knowler, W. C., Barrett-Connor, E., Fowler, S. E., et al. (2002). Reduction in the "
    "incidence of type 2 diabetes with lifestyle intervention or metformin. New England "
    "Journal of Medicine, 346(6), 393-403."
)


def test_vancouver_fields() -> None:
    r = parse_reference(VANCOUVER)
    assert r.doi == "10.1038/s41586-021-03819-2"
    assert r.first_author == "Jumper"
    assert r.year == 2021
    assert r.volume == "596" and r.first_page == "583"
    assert r.title and r.title.startswith("Highly accurate protein structure prediction")


def test_apa_fields() -> None:
    r = parse_reference(APA)
    assert r.first_author == "Knowler"
    assert r.year == 2002
    assert r.volume == "346" and r.first_page == "393"
    assert r.title and "type 2 diabetes" in r.title
    assert r.doi is None


def test_pmid_and_pmcid() -> None:
    r = parse_reference("Some A. A title about things. J Test. 2019. PMID: 31234567 PMC6543210")
    assert r.pmid == "31234567"
    assert r.pmcid == "PMC6543210"


def test_doi_trailing_punctuation_stripped() -> None:
    assert parse_reference("See https://doi.org/10.1000/xyz123).").doi == "10.1000/xyz123"


def test_split_numbered_list_joins_wrapped_lines() -> None:
    text = f"1. {VANCOUVER[:60]}\n{VANCOUVER[60:]}\n2. {APA}\n"
    refs = split_references(text)
    assert len(refs) == 2
    assert refs[0].endswith("03819-2")


def test_split_one_per_line() -> None:
    assert len(split_references(f"{VANCOUVER}\n{APA}")) == 2
