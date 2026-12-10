"""Europe PMC full text: JATS parsing, licence gate, and the check_claim full_text path."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx
from mcp import Client

from citeproof import mcp_server as ms
from citeproof.http import HttpClient
from citeproof.sources import fulltext
from citeproof.sources.europepmc import BASE as SEARCH

JATS = """<?xml version="1.0"?>
<article xmlns:xlink="http://www.w3.org/1999/xlink">
<front><article-meta>
  <title-group>
    <article-title>Aspirin and <italic>colorectal</italic> cancer</article-title>
  </title-group>
  <permissions>{licence}</permissions>
  <abstract><p>We followed 40,000 adults for ten years.</p></abstract>
  <abstract abstract-type="graphical"><p>Graphical abstract text.</p></abstract>
</article-meta></front>
<body>
  <sec><title>Introduction</title><p>Aspirin is widely used [1, 2].</p></sec>
  <sec><title>Results</title>
    <p>Daily aspirin reduced colorectal cancer incidence by 24% compared with placebo.</p>
    <sec><title>Safety</title><p>Bleeding was more common with aspirin
      <table-wrap><table><tr><td>99 cells of noise</td></tr></table></table-wrap>
      in older adults.</p></sec>
  </sec>
  <sec sec-type="ack"><title>Acknowledgments</title><p>We thank the nurses.</p></sec>
  <sec><title>Funding Statement</title><p>Funded by a grant.</p></sec>
  <sec sec-type="ref-list"><title>References</title><p>Smith J. 2001.</p></sec>
</body>
</article>"""

CC_BY = (
    '<license license-type="open-access" '
    'xlink:href="https://creativecommons.org/licenses/by/4.0/"><p>Open access.</p></license>'
)
CC_TEXT = (
    "<license><p>This is an open access article distributed under the terms of the Creative "
    "Commons Attribution License, which permits unrestricted use.</p></license>"
)
CLOSED = "<license><p>Copyright 2020 the publisher. All rights reserved.</p></license>"


def test_parse_sections_and_back_matter() -> None:
    ft = fulltext.parse(JATS.format(licence=CC_BY), "PMC1")
    assert ft.title == "Aspirin and colorectal cancer"
    sections = [p.section for p in ft.passages]
    assert sections == ["Abstract", "Introduction", "Results", "Results"]
    texts = " ".join(p.text for p in ft.passages)
    assert "Graphical" not in texts  # graphical abstracts are skipped
    assert "nurses" not in texts and "grant" not in texts and "Smith J" not in texts
    assert "noise" not in texts  # tables dropped
    assert "Bleeding was more common with aspirin in older adults." in texts
    assert "Aspirin is widely used." in texts  # numeric citation markers removed


@pytest.mark.parametrize(
    ("licence", "code"),
    [
        (CC_BY, "cc-by"),
        (CC_TEXT, "cc-by"),
        ("<license><p>Licensed under CC BY-NC-ND 4.0.</p></license>", "cc-by-nc-nd"),
        (
            "<license><p>Creative Commons Attribution-NonCommercial-ShareAlike</p></license>",
            "cc-by-nc-sa",
        ),
        (
            '<ali:license_ref xmlns:ali="http://www.niso.org/schemas/ali/1.0/">'
            "https://creativecommons.org/publicdomain/zero/1.0/</ali:license_ref>",
            "cc0",
        ),
        (CLOSED, None),
        ("", None),
    ],
)
def test_licence_classification(licence: str, code: str | None) -> None:
    ft = fulltext.parse(JATS.format(licence=licence), "PMC1")
    assert ft.licence == code
    assert ft.open_licence is (code is not None)


def test_figure_licence_does_not_open_the_article() -> None:
    xml = JATS.format(licence=CLOSED).replace(
        "<body>", "<body><fig><permissions>" + CC_BY + "</permissions></fig>", 1
    )
    assert fulltext.parse(xml, "PMC1").licence is None


def test_malformed_xml_is_a_value_error() -> None:
    with pytest.raises(ValueError, match="malformed"):
        fulltext.parse("<article><body>", "PMC1")


@respx.mock
async def test_for_pmid_fetches_open_access_text() -> None:
    respx.get(SEARCH).mock(
        return_value=httpx.Response(
            200, json={"resultList": {"result": [{"pmcid": "PMC77", "inEPMC": "Y"}]}}
        )
    )
    xml = respx.get(f"{fulltext.REST}/PMC77/fullTextXML").mock(
        return_value=httpx.Response(200, text=JATS.format(licence=CC_BY))
    )
    http = HttpClient(cache_path=":none:")
    try:
        ft = await fulltext.for_pmid(http, "123456")
    finally:
        await http.aclose()
    assert xml.called and ft is not None and ft.pmcid == "PMC77" and ft.licence == "cc-by"


@respx.mock
async def test_for_pmid_without_full_text() -> None:
    respx.get(SEARCH).mock(
        return_value=httpx.Response(200, json={"resultList": {"result": [{"inEPMC": "N"}]}})
    )
    http = HttpClient(cache_path=":none:")
    try:
        assert await fulltext.for_pmid(http, "123456") is None
    finally:
        await http.aclose()


async def test_ids_are_validated() -> None:
    http = HttpClient(cache_path=":none:")
    try:
        with pytest.raises(ValueError):
            await fulltext.fetch(http, "PMC1/../x")
        with pytest.raises(ValueError):
            await fulltext.pmcid_for(http, "12; DROP")
    finally:
        await http.aclose()


# --- check_claim(source="full_text") -------------------------------------------------------


class _Verifier:
    def predict(self, claims: list[str], evidence: list[list[str]]) -> list[Any]:
        from citeproof.claims.model import Prediction

        return [Prediction("SUPPORTS", {"SUPPORTS": 0.9, "MISREPRESENTS": 0.05, "UNRELATED": 0.05})]


@pytest.fixture
def full_text_stubs(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    seen: dict[str, Any] = {"licence": CC_BY, "abstract_calls": 0, "has_full_text": True}

    async def for_pmid(_http: Any, pmid: str) -> fulltext.FullText | None:
        if not seen["has_full_text"]:
            return None
        return fulltext.parse(JATS.format(licence=seen["licence"]), "PMC77")

    async def abstract(pmid: str) -> str | None:
        seen["abstract_calls"] += 1
        return "Daily aspirin reduced colorectal cancer incidence. It was safe."

    async def verifier() -> _Verifier:
        return _Verifier()

    monkeypatch.setattr(fulltext, "for_pmid", for_pmid)
    monkeypatch.setattr(ms, "_abstract", abstract)
    monkeypatch.setattr(ms, "_verifier", verifier)
    return seen


async def _claim(**args: Any) -> Any:
    async with Client(ms.server) as c:
        return await c.call_tool("check_claim", {"claim": "Aspirin reduced bleeding.", **args})


async def test_full_text_open_licence_shows_sections(full_text_stubs: dict[str, Any]) -> None:
    r = await _claim(pmid="123456", source="full_text", review=False)
    out = r.structured_content
    assert out["scope"] == "full text" and out["full_text"]["licence"] == "cc-by"
    assert len(out["evidence"]) == len(out["evidence_sections"])
    assert "Results" in out["evidence_sections"]
    assert any("older adults" in e for e in out["evidence"])
    assert full_text_stubs["abstract_calls"] == 0


async def test_full_text_closed_licence_is_withheld(full_text_stubs: dict[str, Any]) -> None:
    full_text_stubs["licence"] = CLOSED
    r = await _claim(pmid="123456", source="full_text", review=False)
    out = r.structured_content
    assert out["full_text"]["licence"] is None
    assert set(out["evidence"]) == {fulltext.WITHHELD}
    assert out["evidence_sections"]  # location is still given


async def test_withheld_text_does_not_leak_through_reviewer(
    full_text_stubs: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    full_text_stubs["licence"] = CLOSED
    secret = "Bleeding was more common with aspirin"

    async def review(claim: str, evidence: list[str]) -> dict[str, Any]:
        return {
            "status": "ok",
            "label": "SUPPORTS",
            "trusted": False,
            "problems": [f"quote not found in sentence 1: '{secret}'"],
            "evidence": evidence,
            "quotes": [secret],
            "reason": secret,
            "model": "m",
        }

    class Unsure(_Verifier):
        def predict(self, claims: list[str], evidence: list[list[str]]) -> list[Any]:
            from citeproof.claims.model import Prediction

            p = {"SUPPORTS": 0.2, "MISREPRESENTS": 0.6, "UNRELATED": 0.2}
            return [Prediction("MISREPRESENTS", p)]

    async def verifier() -> Unsure:
        return Unsure()

    monkeypatch.setattr(ms, "_review", review)
    monkeypatch.setattr(ms, "_verifier", verifier)
    r = await _claim(pmid="123456", source="full_text")
    out = r.structured_content
    assert out["reviewer"]["label"] == "SUPPORTS"
    assert secret not in str(out) and "Bleeding" not in str(out)


async def test_full_text_falls_back_to_abstract(full_text_stubs: dict[str, Any]) -> None:
    full_text_stubs["has_full_text"] = False
    r = await _claim(pmid="123456", source="full_text", review=False)
    out = r.structured_content
    assert out["status"] == "ok" and out["scope"].startswith("abstract only (no open-access")
    assert full_text_stubs["abstract_calls"] == 1


async def test_full_text_needs_an_identifier(full_text_stubs: dict[str, Any]) -> None:
    r = await _claim(abstract="Some text here.", source="full_text")
    assert r.is_error and "needs pmid or reference" in r.content[0].text
    r = await _claim(pmid="123456", source="pdf")
    assert r.is_error and "source must be one of" in r.content[0].text
