"""MCP server tests, offline: upstream lookups, the model and the LLM reviewer are stubbed."""

from __future__ import annotations

from typing import Any

import pytest
from mcp import Client

from refsentinel import mcp_server as ms
from refsentinel.claims.model import Prediction
from refsentinel.models import CitationResult, PaperRecord, ParsedReference, Verdict
from refsentinel.sources import europepmc

REF = "Smith J, Doe A. Aspirin and colorectal cancer. Lancet. 2020;395:1-10."
ABSTRACT = (
    "Background: Aspirin use has been linked to cancer outcomes. "
    "Methods: We followed 40,000 adults for ten years. "
    "Results: Daily aspirin reduced colorectal cancer incidence by 24% compared with placebo. "
    "Gastrointestinal bleeding was more common in the aspirin group. "
    "Conclusions: Aspirin lowers colorectal cancer risk but raises bleeding risk."
)


def _result(raw: str, verdict: Verdict, pmid: str | None = "123456") -> CitationResult:
    match = PaperRecord(source="pubmed", title="Aspirin and colorectal cancer", pmid=pmid)
    return CitationResult(
        reference=ParsedReference(raw=raw),
        verdict=verdict,
        confidence=0.9,
        match=match if verdict != Verdict.NOT_FOUND else None,
        explanation="stub",
    )


class StubVerifier:
    def __init__(self, label: str, top: float) -> None:
        self.label, self.top = label, top
        self.calls: list[tuple[list[str], list[list[str]]]] = []

    def predict(self, claims: list[str], evidence: list[list[str]]) -> list[Prediction]:
        self.calls.append((claims, evidence))
        rest = (1 - self.top) / 2
        probs = {lab: rest for lab in ("SUPPORTS", "MISREPRESENTS", "UNRELATED")}
        probs[self.label] = self.top
        return [Prediction(self.label, probs)]


@pytest.fixture
def stubs(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    seen: dict[str, Any] = {"refs": [], "pmids": [], "reviews": 0}

    async def check_reference(_http: Any, raw: str) -> CitationResult:
        seen["refs"].append(raw)
        return _result(raw, Verdict.NOT_FOUND if "Fake" in raw else Verdict.VERIFIED)

    async def check_references(refs: list[str], _http: Any) -> list[CitationResult]:
        return [await check_reference(None, r) for r in refs]

    async def abstract(_http: Any, pmid: str) -> str | None:
        seen["pmids"].append(pmid)
        return ABSTRACT if pmid == "123456" else None

    async def review(claim: str, evidence: list[str]) -> dict[str, Any]:
        seen["reviews"] += 1
        reply: dict[str, Any] = seen.get("review_reply", {"status": "not_configured"})
        return reply

    verifier = StubVerifier("SUPPORTS", 0.9)

    async def get_verifier() -> StubVerifier:
        v: StubVerifier = seen["verifier"]
        return v

    seen["verifier"] = verifier
    monkeypatch.setattr(ms, "_check_reference", check_reference)
    monkeypatch.setattr(ms, "_check_references", check_references)
    monkeypatch.setattr(europepmc, "abstract", abstract)
    monkeypatch.setattr(ms, "_review", review)
    monkeypatch.setattr(ms, "_verifier", get_verifier)
    return seen


async def call(name: str, args: dict[str, Any]) -> Any:
    async with Client(ms.server) as c:
        return await c.call_tool(name, args)


async def test_lists_three_read_only_tools() -> None:
    async with Client(ms.server) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert set(tools) == {"check_reference", "check_references", "check_claim"}
    for t in tools.values():
        assert t.annotations is not None
        assert t.annotations.read_only_hint and not t.annotations.destructive_hint
        assert t.description


async def test_check_reference(stubs: dict[str, Any]) -> None:
    r = await call("check_reference", {"reference": REF})
    assert not r.is_error
    assert r.structured_content["verdict"] == "verified"
    assert r.structured_content["match"]["pmid"] == "123456"


async def test_check_references_summary(stubs: dict[str, Any]) -> None:
    text = f"1. {REF}\n2. Fake B. Made up paper title here. Nature. 2021;1:2-3."
    r = await call("check_references", {"text": text})
    assert not r.is_error
    s = r.structured_content["summary"]
    assert s["total"] == 2 and s["verified"] == 1 and s["not_found"] == 1
    assert [x["verdict"] for x in r.structured_content["results"]] == ["verified", "not_found"]


@pytest.mark.parametrize(
    ("name", "args", "message"),
    [
        ("check_reference", {"reference": "   "}, "reference is empty"),
        ("check_reference", {"reference": "x" * 3000}, "limit is"),
        ("check_claim", {"claim": "Aspirin works."}, "give one of"),
        ("check_claim", {"claim": "Aspirin works.", "pmid": "12; DROP"}, "not a PubMed ID"),
        ("check_claim", {"claim": "", "pmid": "123456"}, "claim is empty"),
    ],
)
async def test_bad_input_is_a_clear_tool_error(
    stubs: dict[str, Any], name: str, args: dict[str, Any], message: str
) -> None:
    r = await call(name, args)
    assert r.is_error
    assert message in r.content[0].text


async def test_too_many_references(stubs: dict[str, Any]) -> None:
    text = "\n".join(f"{i}. Author A. Title number {i} here. J. 2020;1:{i}." for i in range(1, 60))
    r = await call("check_references", {"text": text})
    assert r.is_error and "limit is 50" in r.content[0].text


async def test_claim_by_pmid_confident_support(stubs: dict[str, Any]) -> None:
    claim = "Daily aspirin reduced colorectal cancer incidence."
    r = await call("check_claim", {"claim": claim, "pmid": "PMID: 123456"})
    out = r.structured_content
    assert not r.is_error
    assert out["status"] == "ok" and out["label"] == "SUPPORTS" and out["pmid"] == "123456"
    assert out["needs_review"] is False and out["reviewer"] is None
    assert stubs["reviews"] == 0  # confident non-MIS verdicts never spend LLM quota
    assert any("24%" in s for s in out["evidence"])
    assert len(out["evidence"]) <= ms.EVIDENCE_K


async def test_claim_by_reference_resolves_first(stubs: dict[str, Any]) -> None:
    r = await call("check_claim", {"claim": "Aspirin lowers cancer risk.", "reference": REF})
    out = r.structured_content
    assert stubs["refs"] == [REF] and stubs["pmids"] == ["123456"]
    assert out["citation"]["verdict"] == "verified"


async def test_claim_with_fabricated_reference(stubs: dict[str, Any]) -> None:
    r = await call("check_claim", {"claim": "X cures Y.", "reference": "Fake B. Nope. 2021."})
    out = r.structured_content
    assert out["status"] == "no_source_text" and out["needs_review"] is True
    assert out["citation"]["verdict"] == "not_found"
    assert stubs["pmids"] == []


async def test_claim_record_without_abstract(stubs: dict[str, Any]) -> None:
    r = await call("check_claim", {"claim": "X cures Y.", "pmid": "999"})
    out = r.structured_content
    assert out["status"] == "no_source_text" and "no abstract" in out["explanation"]


async def test_evidence_kept_in_document_order() -> None:
    ev = ms.select_evidence("aspirin bleeding cancer", ABSTRACT, k=3)
    sentences = ms.select_evidence("aspirin bleeding cancer", ABSTRACT, k=99)
    assert ev == [s for s in sentences if s in ev]


@pytest.mark.parametrize(
    ("label", "top", "reply", "needs_review", "reviewed"),
    [
        # unsure, reviewer agrees and is grounded -> accepted
        ("UNRELATED", 0.45, {"status": "ok", "label": "UNRELATED", "trusted": True}, False, True),
        # unsure, reviewer disagrees -> human review, small model's label kept
        ("UNRELATED", 0.45, {"status": "ok", "label": "SUPPORTS", "trusted": True}, True, True),
        # MISREPRESENTS always reviewed; ungrounded agreement is not trusted
        (
            "MISREPRESENTS",
            0.8,
            {"status": "ok", "label": "MISREPRESENTS", "trusted": False},
            True,
            True,
        ),
        # reviewer unavailable -> unsure claims go to a human
        ("UNRELATED", 0.45, {"status": "not_configured"}, True, True),
        ("UNRELATED", 0.45, {"status": "error", "kind": "rate_limited"}, True, True),
    ],
)
async def test_reviewer_never_overrides(
    stubs: dict[str, Any],
    label: str,
    top: float,
    reply: dict[str, Any],
    needs_review: bool,
    reviewed: bool,
) -> None:
    stubs["verifier"] = StubVerifier(label, top)
    stubs["review_reply"] = reply
    r = await call("check_claim", {"claim": "Aspirin works.", "abstract": ABSTRACT})
    out = r.structured_content
    assert out["label"] == label  # the LLM never replaces the verifier's label
    assert out["needs_review"] is needs_review
    assert stubs["reviews"] == int(reviewed)


async def test_review_can_be_switched_off(stubs: dict[str, Any]) -> None:
    stubs["verifier"] = StubVerifier("MISREPRESENTS", 0.9)
    r = await call("check_claim", {"claim": "A.", "abstract": ABSTRACT, "review": False})
    assert r.structured_content["needs_review"] is True and stubs["reviews"] == 0


async def test_missing_model_is_a_clear_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setenv("REFSENTINEL_VERIFIER", str(tmp_path))
    monkeypatch.setattr(ms, "state", {})
    r = await call("check_claim", {"claim": "Aspirin works.", "abstract": ABSTRACT})
    assert r.is_error and "claim verifier not found" in r.content[0].text


async def test_review_without_key_reports_not_configured(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from refsentinel.claims import judge

    monkeypatch.delenv("REFSENTINEL_LLM_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    real = judge.Config.from_env.__func__  # type: ignore[attr-defined]
    monkeypatch.setattr(
        judge.Config, "from_env", classmethod(lambda cls: real(cls, tmp_path / "none.env"))
    )
    assert await ms._review("A claim.", ["Some evidence sentence here."]) == {
        "status": "not_configured"
    }


def test_strategy_list_matches_retrieve_module() -> None:
    from refsentinel.claims import retrieve

    assert ms.STRATEGIES == retrieve.STRATEGIES
    assert ms.DEFAULT_RETRIEVAL in ms.STRATEGIES


async def test_unknown_retrieval_is_a_clear_error(stubs: dict[str, Any]) -> None:
    r = await call(
        "check_claim", {"claim": "Aspirin works.", "abstract": ABSTRACT, "retrieval": "magic"}
    )
    assert r.is_error and "retrieval must be one of" in r.content[0].text


async def test_retrieval_strategy_is_used_and_reported(
    stubs: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from refsentinel.claims import retrieve

    seen: list[str] = []

    def fake_select(
        claim: str, s: list[str], k: int = 8, strategy: str = "bm25", *a: Any
    ) -> list[int]:
        seen.append(strategy)
        return [0, 1]

    monkeypatch.setattr(retrieve, "select", fake_select)
    r = await call(
        "check_claim", {"claim": "Aspirin.", "abstract": ABSTRACT, "retrieval": "rerank"}
    )
    assert seen == ["rerank"] and r.structured_content["retrieval"] == "rerank"
    assert len(r.structured_content["evidence"]) == 2


async def test_default_retrieval_follows_the_model(
    stubs: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from refsentinel.claims import retrieve

    seen: list[str] = []

    def fake_select(claim: str, s: list[str], k: int = 8, strategy: str = "bm25") -> list[int]:
        seen.append(strategy)
        return [0, 1]

    monkeypatch.setattr(retrieve, "select", fake_select)
    stubs["verifier"].retrieval = "hybrid"  # a model trained on hybrid evidence
    r = await call("check_claim", {"claim": "Aspirin.", "abstract": ABSTRACT})
    assert seen == ["hybrid"]
    assert r.structured_content["retrieval"] == "hybrid"
    assert r.structured_content["model_trained_on"] == "hybrid"
    # an explicit choice still wins
    r = await call("check_claim", {"claim": "Aspirin.", "abstract": ABSTRACT, "retrieval": "bm25"})
    assert seen[-1] == "bm25" and r.structured_content["model_trained_on"] == "hybrid"


def test_verifier_reads_its_training_retrieval(tmp_path: Any) -> None:
    import json

    from refsentinel.claims.model import trained_retrieval

    (tmp_path / "hybrid").mkdir()
    (tmp_path / "hybrid" / "results.json").write_text(json.dumps({"retrieval": "hybrid"}))
    (tmp_path / "old").mkdir()
    (tmp_path / "old" / "results.json").write_text(json.dumps({"temperature": 1.3}))
    (tmp_path / "bare").mkdir()
    assert trained_retrieval(tmp_path / "hybrid") == "hybrid"
    assert trained_retrieval(tmp_path / "old") == "bm25"
    assert trained_retrieval(tmp_path / "bare") == "bm25"
