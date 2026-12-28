"""Live checks against the real APIs. Run with: pytest -m live"""

import pytest

from refsentinel.http import HttpClient
from refsentinel.models import Verdict
from refsentinel.resolve import check_reference

pytestmark = pytest.mark.live


@pytest.fixture
async def http():  # type: ignore[no-untyped-def]
    client = HttpClient(cache_path=":none:")
    yield client
    await client.aclose()


async def test_real_paper_verified(http: HttpClient) -> None:
    res = await check_reference(
        http,
        "Knowler WC, Barrett-Connor E, Fowler SE, et al. Reduction in the incidence of type 2 "
        "diabetes with lifestyle intervention or metformin. N Engl J Med. 2002;346(6):393-403.",
    )
    assert res.verdict == Verdict.VERIFIED, res.explanation
    assert res.match and res.match.pmid == "11832527"


async def test_fabricated_paper_not_found(http: HttpClient) -> None:
    res = await check_reference(
        http,
        "Sharma P, Gupta R. Quantum lncRNA oscillators regulate zebrafish circadian insulin "
        "release. Cell Metab. 2023;35(4):812-829.",
    )
    assert res.verdict == Verdict.NOT_FOUND


async def test_retracted_paper_flagged(http: HttpClient) -> None:
    # Wakefield et al. 1998, retracted by The Lancet in 2010
    res = await check_reference(
        http,
        "Wakefield AJ, Murch SH, Anthony A, et al. Ileal-lymphoid-nodular hyperplasia, "
        "non-specific colitis, and pervasive developmental disorder in children. Lancet. "
        "1998;351(9103):637-641.",
    )
    assert res.verdict == Verdict.RETRACTED, res.explanation


async def test_one_token_title_edit_is_not_verified(http: HttpClient) -> None:
    # Real paper says "type 2"; a fabricated variant changes one token
    res = await check_reference(
        http,
        "Knowler WC, Barrett-Connor E. Reduction in the incidence of type 1 diabetes with "
        "lifestyle intervention or metformin. N Engl J Med. 2002;346(6):393-403.",
    )
    assert res.verdict != Verdict.VERIFIED


async def test_real_doi_on_invented_title_is_flagged(http: HttpClient) -> None:
    res = await check_reference(
        http,
        "Jumper J, Evans R. Quantum lncRNA oscillators regulate zebrafish circadian insulin "
        "release. Nature. 2021;596(7873):583-589. doi:10.1038/s41586-021-03819-2",
    )
    assert res.verdict in {Verdict.NOT_FOUND, Verdict.NEEDS_REVIEW}
    assert "identifier_mismatch" in res.flags
