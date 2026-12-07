"""Live checks against the real APIs. Run with: pytest -m live"""

import pytest

from citeproof.http import HttpClient
from citeproof.models import Verdict
from citeproof.resolve import check_reference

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
