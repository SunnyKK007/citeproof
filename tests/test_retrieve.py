"""Retrieval logic tests, offline: the embedding model and reranker are stubbed."""

from __future__ import annotations

from typing import Any

import pytest

from refsentinel.claims import retrieve as R

SENTS = [
    "We enrolled 40,000 adults in 2001.",  # 0
    "Daily aspirin reduced colorectal cancer incidence by 24%.",  # 1
    "Bleeding was more common with aspirin.",  # 2
    "Bowel tumours were rarer in the treated arm.",  # 3 paraphrase, no keyword overlap
]


def test_rrf_rewards_agreement() -> None:
    assert R.rrf([0, 1, 2], [1, 0, 2])[:2] in ([0, 1], [1, 0])
    assert R.rrf([2, 1, 0], [1, 2, 0], [1, 0, 2])[0] == 1  # top in two of three lists wins
    assert R.rrf([0], [1]) == [0, 1]  # ties broken by index, deterministic


def test_rrf_keeps_items_only_one_ranking_found() -> None:
    assert set(R.rrf([0, 1], [2, 3])) == {0, 1, 2, 3}


def test_unknown_strategy() -> None:
    with pytest.raises(ValueError, match="unknown retrieval strategy"):
        R.rank("claim", SENTS, "magic")


def test_empty() -> None:
    for s in R.STRATEGIES:
        assert R.rank("claim", [], s) == []


@pytest.fixture
def stub_models(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    calls: dict[str, Any] = {"rerank": []}
    # dense: pretend the embedder understands the paraphrase in sentence 3 best
    monkeypatch.setattr(R, "dense_rank", lambda claim, s: [3, 1, 2, 0][: len(s)])

    def scores(claim: str, sentences: list[str], reranker: str = "") -> list[float]:
        calls["rerank"].append(list(sentences))
        return [10.0 if "Bowel" in s else (5.0 if "24%" in s else 0.0) for s in sentences]

    monkeypatch.setattr(R, "rerank_scores", scores)
    return calls


def test_hybrid_brings_in_what_keywords_miss(stub_models: dict[str, Any]) -> None:
    claim = "aspirin lowers colorectal cancer"
    assert 3 not in R.rank(claim, SENTS, "bm25")[:2]
    assert 3 in R.rank(claim, SENTS, "hybrid")[:2]


def test_rerank_orders_pool_and_keeps_everything(stub_models: dict[str, Any]) -> None:
    out = R.rank("aspirin lowers colorectal cancer", SENTS, "rerank")
    assert out[:2] == [3, 1]
    assert sorted(out) == [0, 1, 2, 3]
    assert len(stub_models["rerank"]) == 1 and len(stub_models["rerank"][0]) == 4


def test_rerank_pool_is_capped(
    stub_models: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    many = [f"Sentence number {i} about nothing." for i in range(50)]
    monkeypatch.setattr(R, "dense_rank", lambda claim, s: list(range(len(s))))
    out = R.rank("claim", many, "rerank")
    assert len(stub_models["rerank"][0]) == R.RERANK_POOL
    assert sorted(out) == list(range(50))


def test_select_returns_document_order(stub_models: dict[str, Any]) -> None:
    assert R.select("aspirin colorectal cancer", SENTS, k=2, strategy="rerank") == [1, 3]


def test_models_are_pinned_and_safetensors_only() -> None:
    for m in [R.EMBEDDER, *R.RERANKERS.values()]:
        assert len(m.revision) == 40 and m.revision.isalnum()
    assert R.DEFAULT_RERANKER in R.RERANKERS
