from refsentinel.parse import parse_reference, split_references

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


def test_chat_markdown_bold_title_and_pubmed_link() -> None:
    r = parse_reference(
        "Smialowski et al. (2006). **Will my protein crystallize? A sequence-based predictor**. "
        "*Proteins*, 62(2), 343-355. https://pubmed.ncbi.nlm.nih.gov/16315316/"
    )
    assert r.title == "Will my protein crystallize? A sequence-based predictor"
    assert r.first_author == "Smialowski" and r.pmid == "16315316"
    assert r.year == 2006 and r.volume == "62" and r.first_page == "343"


def test_chat_quoted_title_and_italic_journal() -> None:
    r = parse_reference(
        'Hoo JY, Kumari Y, et al. "Zebrafish: A Versatile Animal Model for Fertility '
        'Research." *BioMed research international*. 2016;2016:9732780.'
    )
    assert r.title == "Zebrafish: A Versatile Animal Model for Fertility Research"
    assert r.first_author == "Hoo" and "*" not in r.raw


def test_markdown_link_keeps_url() -> None:
    r = parse_reference(
        "Smith and Jones (2019). **A long enough title about sepsis outcomes**. "
        "[PubMed](https://www.ncbi.nlm.nih.gov/pubmed/31234567)"
    )
    assert r.pmid == "31234567" and r.first_author == "Smith"


def test_bold_author_is_not_taken_as_title() -> None:
    r = parse_reference(
        "**Van den Berghe G**, et al. *Intensive insulin therapy in critically ill patients.* "
        "**N Engl J Med**. 2001;345:1359‑1367. PMID: **11294973**. DOI: **10.1056/NEJMoa012667**."
    )
    assert r.title == "Intensive insulin therapy in critically ill patients"
    assert r.first_author == "Van den Berghe" and r.pmid == "11294973"
    assert r.doi == "10.1056/nejmoa012667" and r.year == 2001 and "*" not in r.raw


def test_one_field_per_bullet_is_one_reference() -> None:
    text = (
        "### 2. The NELSON trial\n"
        "It confirmed the NLST findings.\n\n"
        "- **Authors:** de Koning HJ, van der Aalst CM, et al.\n"
        "- **Title:** Reduced Lung-Cancer Mortality with Volume CT Screening "
        "in a Randomized Trial\n"
        "- **Journal:** *New England Journal of Medicine*\n"
        "- **Year:** 2020\n"
        "- **DOI:** [10.1056/NEJMoa1911793](https://doi.org/10.1056/NEJMoa1911793)\n"
        "- **PMID:** [31995683](https://pubmed.ncbi.nlm.nih.gov/31995683/)\n\n"
        "**Key Finding:** lower mortality.\n\n"
        "- **Authors:** Smith J, Lee K.\n"
        "- **Title:** A second labelled reference about screening outcomes\n"
        "- **Year:** 2019\n"
    )
    refs = [r for r in split_references(text) if "Title:" in r]
    assert len(refs) == 2
    r = parse_reference(refs[0])
    assert r.first_author == "de Koning" and r.year == 2020
    assert r.title == "Reduced Lung-Cancer Mortality with Volume CT Screening in a Randomized Trial"
    assert r.doi == "10.1056/nejmoa1911793" and r.pmid == "31995683"
    assert parse_reference(refs[1]).first_author == "Smith"


def test_markdown_reference_table_rows() -> None:
    text = (
        "| Study | Authors | Title | Journal | Year | DOI | PMID |\n"
        "|---|---|---|---|---|---|---|\n"
        "| **NLST** | Aberle DR et al. | Reduced Lung-Cancer Mortality with Low-Dose CT "
        "Screening | *N Engl J Med* | 2011 | 10.1056/NEJMoa1102873 | 21714641 |\n"
        "| **NELSON** | de Koning HJ et al. | Reduced Lung-Cancer Mortality with Volume CT "
        "Screening in a Randomized Trial | *N Engl J Med* | 2020 | 10.1056/NEJMoa1911793 | "
        "31995683 |\n"
    )
    refs = split_references(text)
    assert len(refs) == 2
    r = parse_reference(refs[1])
    assert r.first_author == "de Koning" and r.year == 2020 and r.pmid == "31995683"
    assert r.title == "Reduced Lung-Cancer Mortality with Volume CT Screening in a Randomized Trial"
    assert r.doi == "10.1056/nejmoa1911793"


def test_markdown_table_combined_id_column_and_bold_cells() -> None:
    text = (
        "| # | Authors | Title | Journal | Year | DOI / PMID |\n"
        "|---|---|---|---|---|---|\n"
        "| 1 | **M. A. Edwards**, R. A. Bellinger, et al. | **“Impact of Lead Service Line "
        "Replacement on Children’s Blood Lead Levels.”** | *Environ Health Perspect* | 2022 | "
        "**10.1289/EHP10623** |\n"
        "| 2 | Aberle DR et al. | Reduced Lung-Cancer Mortality with Low-Dose CT Screening | "
        "*N Engl J Med* | 2011 | PMID: 21714641 |\n"
    )
    a, b = (parse_reference(r) for r in split_references(text))
    assert a.doi == "10.1289/ehp10623" and a.first_author == "Edwards"
    assert a.title is not None and a.title.startswith("Impact of Lead Service Line")
    assert b.pmid == "21714641"


def test_markdown_table_without_field_columns_keeps_citation_cell() -> None:
    text = (
        "| # | Study (Citation) | Main finding |\n"
        "|---|---|---|\n"
        '| 1 | Schmid D, et al. "Physical activity and colon cancer risk: a meta-analysis." '
        "Eur J Epidemiol. 2015;30:1-10 | lower risk |\n"
    )
    (ref,) = split_references(text)
    r = parse_reference(ref)
    assert r.first_author == "Schmid" and r.year == 2015 and "|" not in ref


def test_bracketed_year_in_title_is_not_the_publication_year() -> None:
    r = parse_reference(
        "Smith J. Revisiting the Framingham study (1948). N Engl J Med. 2019;380:11-20."
    )
    assert r.year == 2019


def test_doi_drops_invisible_and_full_width_characters() -> None:
    for raw in (
        "Doe J. A title here. 2021. doi:10.1056/NEJ\u00adMoa2034577",
        "Doe J. A title here. 2021. doi:10.1056/NEJMoa2034577\u200b",
        "Doe J. A title here. 2021. doi:10.1056/NEJMoa2034577。",
        "Doe J. A title here. 2021. doi:10.1056/NEJMoa2034577，PMID 33301246",
    ):
        assert parse_reference(raw).doi == "10.1056/nejmoa2034577"


def test_identifier_only_lines_are_kept() -> None:
    for text in ("PMID: 33301246\nPMID: 32109013", "1. PMID 33301246\n2. PMID 32109013"):
        refs = split_references(text)
        assert [parse_reference(r).pmid for r in refs] == ["33301246", "32109013"]


def test_identifier_lines_stay_with_their_reference():
    fields = (
        "- **Authors:** J. A. Rossouw, M. Anderson, et al.\n"
        "- **Title:** *Risks and benefits of estrogen plus progestin*\n"
        "- **Journal:** New England Journal of Medicine\n"
        "- **Year:** 2002\n"
        "- **Volume/Issue:** 347(3): 173-186\n"
        "- **DOI:** 10.1056/NEJMoa022471\n"
        "- **PMID:** 12409986\n"
    )
    [ref] = split_references(fields)
    assert "NEJMoa022471" in ref and "12409986" in ref and "Rossouw" in ref

    trailing = (
        "Manson, H. M., Colditz, J. A. (1995). *Postmenopausal hormone therapy*. "
        "**JAMA**, 274(2), 115-120. https://doi.org/10.1001/jama.1995.03530120025033\n\n"
        "- **PMID:** 7778965\n"
    )
    [ref] = split_references(trailing)
    assert parse_reference(ref).pmid == "7778965"


def test_a_second_pmid_is_not_merged_into_a_reference_that_has_one():
    text = "1. Smith J. A trial of aspirin. N Engl J Med. 2001. PMID: 111111\n2. PMID: 222222\n"
    assert len(split_references(text)) == 2


def test_supplement_and_part_numbers_are_not_the_volume():
    cases = {
        "Mathieu C. Vildagliptin. Diabetes Obes Metab 11 Suppl 2, 9-17 (2009).": ("11", "9"),
        "Hersh W. (1998). Prediction. Stud Health Technol Inform, 52 Pt 1, 665-669.": ("52", "665"),
        "Szucs TD. (1999). Influenza. PharmacoEconomics, 16 Suppl 1, 27-32.": ("16", "27"),
        "Smith A. Title. J Foo. 2018;142(Suppl 2):S110-S115.": ("142", "S110"),
    }
    for raw, (vol, page) in cases.items():
        p = parse_reference(raw)
        assert (p.volume, p.first_page) == (vol, page), raw
