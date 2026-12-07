"""HTTP layer and source parsers, offline (httpx.MockTransport)."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

import httpx
import pytest

from citeproof.http import Cache, HttpClient, RateLimiter, UpstreamError, backoff, bucket_for
from citeproof.parse import parse_reference
from citeproof.resolve import check_reference, gather_candidates
from citeproof.sources import crossref, europepmc, pubmed


def client(handler, tmp_path: Path | None = None) -> HttpClient:  # type: ignore[no-untyped-def]
    path = str(tmp_path / "c.db") if tmp_path else ":none:"
    return HttpClient(cache_path=path, transport=httpx.MockTransport(handler))


def test_backoff_honours_and_caps_retry_after() -> None:
    assert backoff(0, "1.5") == 1.5
    assert backoff(0, "3600") == 30.0
    assert 0 < backoff(2, None) <= 4
    assert backoff(0, "Wed, 21 Oct 2015 07:28:00 GMT") == 0.0  # date in the past


def test_buckets_split_crossref_lookups_from_queries() -> None:
    assert bucket_for("https://api.crossref.org/works/10.1/x") == "crossref-single"
    assert bucket_for("https://api.crossref.org/works") == "crossref-list"
    assert bucket_for("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi") == "ncbi"


async def test_limiter_returns_cancelled_slot() -> None:
    lim = RateLimiter(2.0)
    await lim.wait()
    waiter = asyncio.create_task(lim.wait())
    await asyncio.sleep(0.01)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    t = time.monotonic()
    await lim.wait()
    assert time.monotonic() - t < 0.6


async def test_retries_then_raises_clean_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("citeproof.http.backoff", lambda *_: 0.0)
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503)

    http = client(handler)
    with pytest.raises(UpstreamError, match="HTTP 503"):
        await http.get_json("https://www.ebi.ac.uk/x", {"api_key": "SECRET"})
    assert calls == 3
    await http.aclose()


async def test_html_maintenance_page_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("citeproof.http.backoff", lambda *_: 0.0)
    replies = iter([httpx.Response(200, text="<html>down</html>"), httpx.Response(200, json={})])
    http = client(lambda req: next(replies))
    assert await http.get_json("https://www.ebi.ac.uk/x") == {}
    await http.aclose()


async def test_404_is_cached_and_errors_are_not(tmp_path: Path) -> None:
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if "missing" in str(req.url):
            return httpx.Response(404)
        return httpx.Response(200, json={"esearchresult": {"ERROR": "bad"}})

    http = client(handler, tmp_path)
    for _ in range(2):
        assert await http.get_json("https://www.ebi.ac.uk/missing") is None
        await http.get_json("https://www.ebi.ac.uk/err")
    assert calls == 3  # 404 once, error body twice
    await http.aclose()


async def test_identical_concurrent_requests_share_one_call() -> None:
    calls = 0

    async def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return httpx.Response(200, json={"ok": 1})

    http = client(handler)
    out = await asyncio.gather(*(http.get_json("https://www.ebi.ac.uk/x") for _ in range(5)))
    assert out == [{"ok": 1}] * 5 and calls == 1
    await http.aclose()


def test_cache_survives_locked_database(tmp_path: Path) -> None:
    cache = Cache(tmp_path / "c.db")
    cache.db.close()  # any sqlite error must be swallowed, never lose the response
    cache.put("k", {"a": 1})
    assert cache.get("k", 10) is None


def test_api_key_is_redacted_in_httpx_logs(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="httpx"):
        logging.getLogger("httpx").info('HTTP Request: GET %s "%s"',
                                        "https://x/?api_key=SECRET&x=1", "HTTP/1.1 200 OK")
    assert "SECRET" not in caplog.text and "REDACTED" in caplog.text


async def test_pubmed_summaries_are_batched() -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        ids = req.url.params["id"].split(",")
        seen.append(req.url.params["id"])
        return httpx.Response(200, json={"result": {
            "uids": ids, **{i: {"uid": i, "title": f"Paper {i}"} for i in ids}}})

    http = client(handler)
    out = await asyncio.gather(*(pubmed.summaries(http, [str(i)]) for i in range(1, 6)))
    assert [r[0].pmid for r in out] == ["1", "2", "3", "4", "5"]
    assert len(seen) == 1
    await http.aclose()


async def test_failed_sources_are_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("citeproof.http.backoff", lambda *_: 0.0)
    http = client(lambda req: httpx.Response(400))
    ref = parse_reference("Smith J. A paper about things that matter. Lancet. 2020;1:1-2.")
    cands, failed = await gather_candidates(http, ref)
    assert cands == [] and failed == ["crossref", "europepmc", "pubmed"]
    res = await check_reference(http, ref.raw)
    assert res.verdict.value == "needs_review"
    await http.aclose()


def test_crossref_record_flags() -> None:
    rec = crossref.to_record({
        "title": ["X"], "DOI": "10.1/X", "author": None, "page": "583–589",
        "issued": {"date-parts": [[None]]}, "published": {"date-parts": [[2020]]},
        "updated-by": [{"type": "expression_of_concern"}, {"type": "withdrawal"}],
    })
    assert rec is not None
    assert rec.is_retracted and rec.notices == ["expression_of_concern"]
    assert rec.first_page == "583" and rec.year == 2020 and rec.authors == []


async def test_crossref_doi_is_url_encoded() -> None:
    urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        urls.append(str(req.url))
        return httpx.Response(404)

    http = client(handler)
    doi = "10.1002/(sici)1097-0258(19980815/30)17:15/16<1661::aid-sim968>3.0.co;2-2#x?y"
    await crossref.by_doi(http, doi)
    assert "%23x%3Fy" in urls[0] and "%3C" in urls[0]
    await http.aclose()


def test_europepmc_authors_are_robust() -> None:
    assert europepmc.authors_from("van der Berg J, Smith AB, et al.") == ["van der Berg", "Smith"]
    assert europepmc.authors_from(None) == []
    rec = europepmc.to_record({"title": "T", "authorString": ""})
    assert rec is not None and rec.authors == []


def test_pubmed_record_reads_retraction_links_and_group_authors() -> None:
    rec = pubmed.to_record({
        "uid": "1", "title": "T", "pubtype": None, "articleids": None,
        "authors": [{"name": "Some Study Group", "authtype": "CollectiveName"},
                    {"name": "van der Berg J", "authtype": "Author"}],
        "references": [{"reftype": "Retraction in"}, {"reftype": "Expression of concern in"}],
    })
    assert rec is not None
    assert rec.authors == ["van der Berg"]
    assert rec.is_retracted and rec.notices == ["expression_of_concern"]


def test_pubmed_title_query_tags_every_word() -> None:
    assert pubmed.title_query("The effect of metformin on diabetes") == (
        "effect[ti] AND metformin[ti] AND diabetes[ti]"
    )
