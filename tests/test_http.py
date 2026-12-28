"""HTTP layer and source parsers, offline (httpx.MockTransport)."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

import httpx
import pytest

from refsentinel.http import Cache, HttpClient, RateLimiter, UpstreamError, backoff, bucket_for
from refsentinel.parse import parse_reference
from refsentinel.resolve import check_reference, gather_candidates
from refsentinel.sources import crossref, doiorg, europepmc, pubmed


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
    monkeypatch.setattr("refsentinel.http.backoff", lambda *_: 0.0)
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
    monkeypatch.setattr("refsentinel.http.backoff", lambda *_: 0.0)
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


async def test_pubmed_error_body_is_a_failure_not_zero_hits() -> None:
    http = client(lambda req: httpx.Response(200, json={"esearchresult": {"ERROR": "backend"}}))
    with pytest.raises(UpstreamError):
        await pubmed.search(http, "aspirin[ti]")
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
        logging.getLogger("httpx").info(
            'HTTP Request: GET %s "%s"', "https://x/?api_key=SECRET&x=1", "HTTP/1.1 200 OK"
        )
    assert "SECRET" not in caplog.text and "REDACTED" in caplog.text


async def test_pubmed_summaries_are_batched() -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        ids = req.url.params["id"].split(",")
        seen.append(req.url.params["id"])
        return httpx.Response(
            200,
            json={"result": {"uids": ids, **{i: {"uid": i, "title": f"Paper {i}"} for i in ids}}},
        )

    http = client(handler)
    out = await asyncio.gather(*(pubmed.summaries(http, [str(i)]) for i in range(1, 6)))
    assert [r[0].pmid for r in out] == ["1", "2", "3", "4", "5"]
    assert len(seen) == 1
    await http.aclose()


async def test_failed_sources_are_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("refsentinel.http.backoff", lambda *_: 0.0)
    http = client(lambda req: httpx.Response(400))
    ref = parse_reference("Smith J. A paper about things that matter. Lancet. 2020;1:1-2.")
    found = await gather_candidates(http, ref)
    assert found.candidates == [] and found.failed == ["crossref", "europepmc", "pubmed"]
    res = await check_reference(http, ref.raw)
    assert res.verdict.value == "needs_review"
    await http.aclose()


def test_crossref_record_flags() -> None:
    rec = crossref.to_record(
        {
            "title": ["X"],
            "DOI": "10.1/X",
            "author": None,
            "page": "583–589",
            "issued": {"date-parts": [[None]]},
            "published": {"date-parts": [[2020]]},
            "updated-by": [{"type": "expression_of_concern"}, {"type": "withdrawal"}],
        }
    )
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
    rec = pubmed.to_record(
        {
            "uid": "1",
            "title": "T",
            "pubtype": None,
            "articleids": None,
            "authors": [
                {"name": "Some Study Group", "authtype": "CollectiveName"},
                {"name": "van der Berg J", "authtype": "Author"},
            ],
            "references": [{"reftype": "Retraction in"}, {"reftype": "Expression of concern in"}],
        }
    )
    assert rec is not None
    assert rec.authors == ["van der Berg"]
    assert rec.is_retracted and rec.notices == ["expression_of_concern"]


def test_pubmed_title_query_tags_every_word() -> None:
    assert pubmed.title_query("The effect of metformin on diabetes") == (
        "effect[ti] AND metformin[ti] AND diabetes[ti]"
    )


def _pubmed_and_crossref(hits: list[str]):  # type: ignore[no-untyped-def]
    """Mock upstreams: PubMed knows AlphaFold, Crossref has its DOI record."""

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        hits.append(url)
        if "esearch.fcgi" in url:
            return httpx.Response(200, json={"esearchresult": {"idlist": ["34265844"]}})
        if "esummary.fcgi" in url:
            return httpx.Response(
                200,
                json={
                    "result": {
                        "uids": ["34265844"],
                        "34265844": {
                            "uid": "34265844",
                            "title": "Highly accurate protein structure prediction with AlphaFold.",
                            "authors": [{"name": "Jumper J", "authtype": "Author"}],
                            "pubdate": "2021 Aug",
                            "volume": "596",
                            "pages": "583-589",
                            "articleids": [
                                {"idtype": "doi", "value": "10.1038/s41586-021-03819-2"}
                            ],
                        },
                    }
                },
            )
        if "api.crossref.org/works/" in url:
            return httpx.Response(
                200,
                json={
                    "message": {
                        "title": ["Highly accurate protein structure prediction with AlphaFold"],
                        "DOI": "10.1038/s41586-021-03819-2",
                        "author": [{"family": "Jumper"}],
                        "published": {"date-parts": [[2021]]},
                        "updated-by": [{"type": "correction"}],
                    }
                },
            )
        return httpx.Response(200, json={"message": {"items": []}, "resultList": {"result": []}})

    return handler


async def test_confirmed_by_pubmed_skips_slow_searches() -> None:
    hits: list[str] = []
    http = client(_pubmed_and_crossref(hits))
    res = await check_reference(
        http,
        "Jumper J, Evans R. Highly accurate protein structure "
        "prediction with AlphaFold. Nature. 2021;596:583-589.",
    )
    assert res.verdict.value == "verified" and "correction" in res.flags
    assert not any("query.bibliographic" in u or "ebi.ac.uk" in u for u in hits)
    assert any("api.crossref.org/works/10.1038" in u for u in hits)  # notices still read
    assert res.sources_checked == ["crossref", "pubmed"]
    await http.aclose()


async def test_unconfirmed_reference_runs_every_search() -> None:
    hits: list[str] = []
    http = client(_pubmed_and_crossref(hits))
    # cited first author differs, so PubMed's title hit alone is not enough
    await check_reference(
        http,
        "Patel R. Highly accurate protein structure prediction with "
        "AlphaFold. Nature. 2021;596:583-589.",
    )
    assert any("query.bibliographic" in u for u in hits)
    assert any("ebi.ac.uk" in u for u in hits)
    await http.aclose()


async def test_doi_registry_lookup() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if "exists" in req.url.path:
            return httpx.Response(200, json={"responseCode": 1})
        if "blocked" in req.url.path:
            return httpx.Response(403, text="<html>bot wall</html>")
        return httpx.Response(404, json={"responseCode": 100})

    http = client(handler)
    assert await doiorg.registered(http, "10.1/exists") is True
    assert await doiorg.registered(http, "10.1/missing") is False
    assert await doiorg.registered(http, "10.1/blocked") is None
    await http.aclose()


def test_redaction_keeps_numeric_log_args() -> None:
    import logging

    from refsentinel.http import _redactor

    rec = logging.LogRecord(
        "httpx",
        logging.INFO,
        __file__,
        1,
        'HTTP Request: %s %s "%s %d %s"',
        ("GET", "https://x.org/a?api_key=SECRET&db=pubmed", "HTTP/1.1", 404, "Not Found"),
        None,
    )
    assert _redactor.filter(rec)
    msg = rec.getMessage()
    assert "404" in msg and "SECRET" not in msg and "api_key=REDACTED" in msg


async def test_malformed_pubmed_summary_fails_fast() -> None:
    http = client(lambda req: httpx.Response(200, json={"result": ["not", "a", "dict"]}))
    with pytest.raises(UpstreamError):
        await asyncio.wait_for(pubmed.summaries(http, ["123"]), timeout=5)
    await http.aclose()


def test_corrupt_cache_row_is_a_miss(tmp_path: Path) -> None:
    cache = Cache(str(tmp_path / "c.db"))
    cache.put("k", {"a": 1})
    cache.db.execute("UPDATE responses SET body='{broken' WHERE key='k'")
    assert cache.get("k", 3600) is None
