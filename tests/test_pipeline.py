"""Data pipeline: bronze -> silver -> gold on small hand-made files, no network."""

from __future__ import annotations

import gzip
from pathlib import Path

import pytest

pytest.importorskip("duckdb")
pytest.importorskip("pyarrow")

from refsentinel import retractions  # noqa: E402
from refsentinel.models import PaperRecord  # noqa: E402
from refsentinel.pipeline import quality, silver  # noqa: E402
from refsentinel.pipeline.lake import Lake  # noqa: E402
from refsentinel.pipeline.run import QualityGateError, run  # noqa: E402
from refsentinel.resolve import apply_retraction_index  # noqa: E402


def article(
    pmid: str,
    title: str,
    doi: str | None = None,
    version: int = 1,
    links: str = "",
    pub_type: str = "Journal Article",
    refs: str = "",
) -> str:
    ids = f'<ArticleId IdType="doi">{doi}</ArticleId>' if doi else ""
    return f"""
<PubmedArticle><MedlineCitation>
  <PMID Version="{version}">{pmid}</PMID>
  <Article>
    <Journal><JournalIssue><Volume>12</Volume><PubDate><Year>2019</Year></PubDate></JournalIssue>
      <Title>Journal of Tests</Title><ISOAbbreviation>J Tests</ISOAbbreviation></Journal>
    <ArticleTitle>{title}</ArticleTitle>
    <Pagination><MedlinePgn>101-9</MedlinePgn></Pagination>
    <AuthorList><Author><LastName>Smith</LastName></Author><Author><LastName>Rao</LastName></Author></AuthorList>
    <PublicationTypeList><PublicationType>{pub_type}</PublicationType></PublicationTypeList>
  </Article>
  <CommentsCorrectionsList>{links}</CommentsCorrectionsList>
</MedlineCitation>
<PubmedData>
  <ArticleIdList><ArticleId IdType="pubmed">{pmid}</ArticleId>{ids}</ArticleIdList>
  <ReferenceList>{refs}</ReferenceList>
</PubmedData></PubmedArticle>"""


def link(kind: str, pmid: str) -> str:
    return f'<CommentsCorrections RefType="{kind}"><PMID Version="1">{pmid}</PMID></CommentsCorrections>'


CITED = (
    '<Reference><ArticleIdList><ArticleId IdType="doi">10.9999/cited</ArticleId>'
    '<ArticleId IdType="pubmed">999999</ArticleId></ArticleIdList></Reference>'
)

FILE1 = [
    article("100", "Original study", "10.1000/A", links=link("RetractionIn", "900"), refs=CITED),
    article("200", "Old title", "10.1000/b"),
    article("300", "Soon deleted", "10.1000/c"),
    article(
        "900",
        "Retraction: Original study",
        "10.1000/notice",
        pub_type="Retraction of Publication",
        links=link("RetractionOf", "100"),
    ),
]
FILE2 = [article("200", "New title", "10.1000/b", version=2)]

RW_HEADER = (
    "Record ID,Title,Subject,Institution,Journal,Publisher,Country,Author,URLS,ArticleType,"
    "RetractionDate,RetractionDOI,RetractionPubMedID,OriginalPaperDate,OriginalPaperDOI,"
    "OriginalPaperPubMedID,RetractionNature,Reason,Paywalled,Notes,"
)
RW_ROWS = [
    "1,Paper R1,,,J,P,,A,,Research Article;,1/5/2020 0:00,10.1000/n1,0,1/1/2018 0:00,10.1000/r1,0,Retraction,+Fake Peer Review;,No,,",
    "2,Paper RE,,,J,P,,A,,Research Article;,1/5/2019 0:00,unavailable,0,1/1/2017 0:00,https://doi.org/10.1000/RE,0,Retraction,,No,,",
    "3,Paper RE,,,J,P,,A,,Research Article;,3/1/2021 0:00,,0,1/1/2017 0:00,10.1000/re,0,Reinstatement,,No,,",
    "4,Paper D,,,J,P,,A,,Research Article;,6/1/2022 0:00,,0,1/1/2020 0:00,10.1000/d,0,Expression of concern,,No,,",
    "5,Paper PM,,,J,P,,A,,Research Article;,6/1/2022 0:00,,0,1/1/2020 0:00,Unavailable,555,Retraction,,No,,",
]


def write_update(path: Path, articles: list[str], deleted: list[str] = ()) -> None:  # type: ignore[assignment]
    dels = "".join(f'<PMID Version="1">{p}</PMID>' for p in deleted)
    body = "".join(articles) + (f"<DeleteCitation>{dels}</DeleteCitation>" if deleted else "")
    path.write_bytes(
        gzip.compress(f'<?xml version="1.0"?><PubmedArticleSet>{body}</PubmedArticleSet>'.encode())
    )


@pytest.fixture
def lake(tmp_path: Path) -> Lake:
    lk = Lake.at(tmp_path / "lake")
    write_update(lk.bronze_pubmed / "pubmed26n0001.xml.gz", FILE1)
    write_update(lk.bronze_pubmed / "pubmed26n0002.xml.gz", FILE2, deleted=["300"])
    (lk.bronze_rw / "retraction_watch_2026-12-10.csv").write_text(
        "\n".join([RW_HEADER, *RW_ROWS]) + "\n"
    )
    return lk


TINY = quality.Limits(pubmed_min_rows=1, rw_min_rows=1, min_retracted=1)


def test_parse_reads_only_the_records_own_ids(lake: Lake) -> None:
    rows = [
        r
        for k, r in silver.iter_pubmed(lake.bronze_pubmed / "pubmed26n0001.xml.gz")
        if k == "article"
    ]
    first = rows[0]
    assert isinstance(first, dict)
    assert first["doi"] == "10.1000/a"  # normalised, and not the cited paper's DOI
    assert first["retraction_in"] == ["900"]
    assert first["first_author"] == "Smith" and first["n_authors"] == 2
    assert first["first_page"] == "101" and first["year"] == 2019


def test_full_run_builds_a_correct_index(lake: Lake) -> None:
    rec = run(lake, pubmed_files=2, download=False, limits=TINY)
    assert rec["status"] == "ok"
    assert rec["counts"]["records"] == 3  # 100, 200 (v2), 900; 300 deleted
    idx = retractions.RetractionIndex(lake.index_db)
    a = idx.lookup(doi="10.1000/A")
    assert a and a.retracted and "pubmed" in a.sources  # from PubMed's own links
    assert idx.lookup(doi="10.9999/cited") is None  # a cited paper is not the record
    r1 = idx.lookup(doi="10.1000/r1")
    assert r1 and r1.retracted and r1.retracted_on == "2020-01-05"
    re_ = idx.lookup(doi="10.1000/re")
    assert re_ and not re_.retracted and re_.reinstated  # reinstated after retraction
    d = idx.lookup(doi="10.1000/d")
    assert d and d.expression_of_concern and not d.retracted
    pm = idx.lookup(pmid="555")
    assert pm and pm.retracted
    assert idx.meta()["retraction_watch_snapshot"] == "2026-12-10"


def test_later_file_supersedes_and_deletes(lake: Lake) -> None:
    import duckdb

    run(lake, pubmed_files=2, download=False, limits=TINY)
    con = duckdb.connect(str(lake.gold / "lake.duckdb"), read_only=True)
    titles = dict(con.execute("SELECT pmid, title FROM records").fetchall())
    assert titles["200"] == "New title"
    assert "300" not in titles


def test_truncated_download_fails_the_gate(lake: Lake) -> None:
    with pytest.raises(QualityGateError, match="row count"):
        run(
            lake,
            pubmed_files=2,
            download=False,
            limits=quality.Limits(pubmed_min_rows=1, rw_min_rows=50_000, min_retracted=1),
        )
    report = (lake.gold / "quality.json").read_text()
    assert '"status": "failed"' in report


def test_checker_uses_the_index(lake: Lake, monkeypatch: pytest.MonkeyPatch) -> None:
    run(lake, pubmed_files=2, download=False, limits=TINY)
    monkeypatch.setenv("REFSENTINEL_RETRACTION_INDEX", str(lake.index_db))
    rec = PaperRecord(source="crossref", title="Paper R1", doi="10.1000/r1")
    clean = PaperRecord(source="crossref", title="Fine", doi="10.1000/fine")
    out = apply_retraction_index([rec, clean])
    assert out[0].is_retracted and "retraction_index" in out[0].notices
    assert out[1] == clean
    live = PaperRecord(source="crossref", title="Paper RE", doi="10.1000/re", is_retracted=True)
    (re_,) = apply_retraction_index([live])
    assert not re_.is_retracted and "reinstated" in re_.notices  # reinstated after retraction


def test_no_index_means_no_change() -> None:
    rec = PaperRecord(source="crossref", title="x", doi="10.1000/r1")
    assert apply_retraction_index([rec]) == [rec]


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("https://doi.org/10.1000/ABC.", "10.1000/abc"),
        ("doi: 10.1/x", "10.1/x"),
        ("unavailable", None),
        ("", None),
    ],
)
def test_norm_doi(raw: str, want: str | None) -> None:
    assert silver.norm_doi(raw) == want


def test_failed_gold_gate_keeps_the_previous_index(lake: Lake) -> None:
    run(lake, pubmed_files=2, download=False, limits=TINY)
    before = lake.index_db.read_bytes()
    strict = quality.Limits(pubmed_min_rows=1, rw_min_rows=1, min_retracted=10**9)
    with pytest.raises(QualityGateError):
        run(lake, pubmed_files=2, download=False, limits=strict)
    assert lake.index_db.read_bytes() == before


def test_failed_silver_file_is_removed(lake: Lake) -> None:
    strict = quality.Limits(pubmed_min_rows=10**9, rw_min_rows=1, min_retracted=1)
    with pytest.raises(QualityGateError):
        run(lake, pubmed_files=2, download=False, limits=strict)
    assert list(lake.silver_pubmed.glob("*.parquet")) == []
    assert not lake.index_db.exists()


def test_update_file_names_are_validated(lake: Lake) -> None:
    from refsentinel.pipeline import bronze

    with pytest.raises(ValueError, match="not a PubMed update file"):
        bronze.fetch_pubmed(lake, names=["../../etc/x.xml.gz"], client=object())  # type: ignore[arg-type]


def test_corrupt_index_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from refsentinel import retractions

    bad = tmp_path / "retractions.sqlite"
    bad.write_bytes(b"<html>not a database</html>" * 100)
    monkeypatch.setattr(retractions, "candidates", lambda: [bad])
    assert retractions.default_index() is None


def test_pubmed_files_must_be_positive() -> None:
    from refsentinel.pipeline.__main__ import main

    with pytest.raises(SystemExit):
        main(["run", "--pubmed-files", "0"])


def test_missing_notice_type_fails_the_gate(tmp_path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    from refsentinel.pipeline.silver import RW_SCHEMA

    rows = [{"record_id": 1, "nature": "Retraction"}, {"record_id": 2, "nature": None}]
    f = tmp_path / "rw.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=RW_SCHEMA), f)
    check = next(c for c in quality.silver_rw(f, min_rows=1) if "notice types" in c.name)
    assert not check.passed and "(missing)" in check.detail
