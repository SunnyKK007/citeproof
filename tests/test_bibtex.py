"""BibTeX input: entries become reference lines the parser and resolver already handle."""

from __future__ import annotations

from fastapi.testclient import TestClient

from refsentinel.api import app
from refsentinel.parse import parse_reference, split_references

BIB = r"""
@string{nejm = "N Engl J Med"}
% exported from Zotero
@article{knowler2002,
  author  = {Knowler, William C. and Barrett-Connor, Elizabeth and Fowler, Sarah E.},
  title   = {Reduction in the Incidence of Type 2 Diabetes with Lifestyle
             Intervention or {Metformin}},
  journal = nejm,
  year    = 2002, volume = {346}, number = {6}, pages = {393--403},
  doi     = {10.1056/NEJMoa012512},
}
@Article{jumper2021,
  author = "John Jumper and Richard Evans and Alexander Pritzel and others",
  title = {Highly accurate protein structure prediction with {AlphaFold}},
  journal = {Nature}, year = {2021}, volume = {596}, pages = {583--589},
  doi = {https://doi.org/10.1038/s41586-021-03819-2}
}
@inproceedings{m2023, author={M{\"u}ller, J{\"o}rg}, title={A {\v C}ech test \& more},
  booktitle={Proc. ISMB}, year={2023}, pmid={12345678}}
@misc{nothing, note={no title or identifier}}
@comment{ignore me}
"""


def test_bibtex_entries_become_reference_lines() -> None:
    refs = split_references(BIB)
    assert refs == [
        "Knowler WC, Barrett-Connor E, Fowler SE. Reduction in the Incidence of Type 2 Diabetes"
        " with Lifestyle Intervention or Metformin. N Engl J Med. 2002;346(6):393-403."
        " doi:10.1056/NEJMoa012512.",
        "Jumper J, Evans R, Pritzel A, et al. Highly accurate protein structure prediction with"
        " AlphaFold. Nature. 2021;596:583-589. doi:10.1038/s41586-021-03819-2.",
        "Muller J. A Cech test & more. Proc ISMB. 2023. PMID: 12345678.",
    ]
    p = parse_reference(refs[0])
    assert (p.doi, p.year, p.first_author) == ("10.1056/nejmoa012512", 2002, "Knowler")
    assert parse_reference(refs[2]).pmid == "12345678"


def test_plain_text_with_an_at_sign_is_not_bibtex() -> None:
    text = "1. Smith J. Email me @home. Lancet. 2001;357:1-2.\n2. Doe A. A title. BMJ. 2010;1:3."
    assert len(split_references(text)) == 2


def test_unclosed_entry_is_skipped_not_fatal() -> None:
    assert split_references("@article{x, title = {Never closed") == []


def test_bib_upload_is_extracted() -> None:
    with TestClient(app) as c:
        r = c.post(
            "/v1/extract",
            content=BIB.encode(),
            headers={"content-type": "application/octet-stream"},
        )
    assert r.status_code == 200 and r.json()["references"] == 3
    assert r.json()["text"].startswith("1. Knowler WC")
