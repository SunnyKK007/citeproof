"""Evidence retrieval for claim checking: keyword, semantic, hybrid and reranked.

The verifier reads at most K=8 sentences of the cited abstract, so which 8 it reads decides
what it can find. Four strategies, all returning sentence indexes best first:

- bm25     keyword search (the training-time default, see bm25.py)
- dense    semantic search: cosine similarity of BAAI/bge-small-en-v1.5 embeddings
- hybrid   reciprocal rank fusion (RRF) of bm25 and dense: robust to either one failing
           (BM25 misses paraphrases, embeddings miss exact numbers and gene names)
- rerank   hybrid top-N rescored by a cross-encoder that reads claim and sentence together

Models load lazily on CPU with at most 2 threads, are pinned to exact revisions and are
loaded from safetensors only (no pickled weights).
bench/results/claims-retrieval.md has the measured gold-evidence recall of each strategy.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from . import bm25

RRF_K = 60  # standard constant from Cormack et al. (2009)
RERANK_POOL = 20  # hybrid candidates passed to the cross-encoder
STRATEGIES = ("bm25", "dense", "hybrid", "rerank")


@dataclass(frozen=True)
class HFModel:
    name: str
    revision: str
    licence: str


EMBEDDER = HFModel("BAAI/bge-small-en-v1.5", "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a", "MIT")
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "  # bge v1.5 convention
RERANKERS = {
    "minilm-l6": HFModel(
        "cross-encoder/ms-marco-MiniLM-L6-v2",
        "233902d25c440f23af6f7d6e94d2946bac0bee0a",
        "Apache-2.0",
    ),
    "minilm-l12": HFModel(
        "cross-encoder/ms-marco-MiniLM-L12-v2",
        "7b0235231ca2674cb8ca8f022859a6eba2b1c968",
        "Apache-2.0",
    ),
}
DEFAULT_RERANKER = "minilm-l6"

_cache: dict[str, Any] = {}


def _device() -> Any:
    """CUDA when present (Kaggle training); otherwise CPU, never MPS (keeps laptops light)."""
    torch = _torch()
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


def _torch() -> Any:
    import torch

    if "threads" not in _cache:
        torch.set_num_threads(min(2, os.cpu_count() or 1))  # stay light on laptops
        _cache["threads"] = True
    return torch


def _load(m: HFModel, kind: str) -> tuple[Any, Any]:
    key = f"{kind}:{m.name}"
    if key not in _cache:
        from transformers import AutoModel, AutoModelForSequenceClassification, AutoTokenizer

        _torch()
        cls = AutoModel if kind == "embed" else AutoModelForSequenceClassification
        try:
            tok = AutoTokenizer.from_pretrained(m.name, revision=m.revision)
            model = cls.from_pretrained(m.name, revision=m.revision, use_safetensors=True)
        except OSError:  # revision not on the hub any more: fall back to main, loudly
            print(f"{m.name}@{m.revision[:8]} unavailable; loading main", flush=True)
            tok = AutoTokenizer.from_pretrained(m.name)
            model = cls.from_pretrained(m.name, use_safetensors=True)
        _cache[key] = (tok, model.eval().to(_device()))
    return _cache[key]  # type: ignore[no-any-return]


def embed(texts: list[str], batch: int = 64) -> Any:
    """L2-normalised CLS embeddings, shape (n, 384)."""
    torch = _torch()
    tok, model = _load(EMBEDDER, "embed")
    out = []
    with torch.no_grad():
        for i in range(0, len(texts), batch):
            enc = tok(
                texts[i : i + batch],
                padding=True,
                truncation=True,
                max_length=256,
                return_tensors="pt",
            ).to(_device())
            cls = model(**enc).last_hidden_state[:, 0].float()
            out.append(torch.nn.functional.normalize(cls, dim=-1).cpu())
    return torch.cat(out) if out else torch.zeros((0, 384))


# sentence embeddings kept, float16: 50k is ~40 MB; training on Kaggle raises it so the
# whole corpus (~450k sentences, ~350 MB) is embedded once
_SENT_CACHE_MAX = int(os.getenv("REFSENTINEL_EMBED_CACHE") or 50_000)


def dense_rank(claim: str, sentences: list[str]) -> list[int]:
    """Indexes by cosine similarity to the claim. Sentence vectors are cached, since claims
    citing the same paper share its sentences."""
    if not sentences:
        return []
    torch = _torch()
    cache: dict[str, Any] = _cache.setdefault("sent_vecs", {})
    todo = list(dict.fromkeys(s for s in sentences if s not in cache))
    if todo:
        if len(cache) + len(todo) > _SENT_CACHE_MAX:
            cache.clear()
        for s, v in zip(todo, embed(todo), strict=True):
            cache[s] = v.half()
    q = embed([QUERY_PREFIX + claim])[0]
    mat = torch.stack([cache[s] for s in sentences]).float()
    scores = (mat @ q).tolist()
    return sorted(range(len(sentences)), key=lambda i: -scores[i])


def rrf(*rankings: list[int], k: int = RRF_K) -> list[int]:
    """Reciprocal rank fusion: score(d) = sum over rankings of 1 / (k + rank)."""
    score: dict[int, float] = {}
    for ranking in rankings:
        for r, i in enumerate(ranking):
            score[i] = score.get(i, 0.0) + 1.0 / (k + r + 1)
    return sorted(score, key=lambda i: (-score[i], i))


def rerank_scores(
    claim: str, sentences: list[str], reranker: str = DEFAULT_RERANKER
) -> list[float]:
    torch = _torch()
    tok, model = _load(RERANKERS[reranker], "rerank")
    with torch.no_grad():
        enc = tok(
            [claim] * len(sentences),
            sentences,
            padding=True,
            truncation="longest_first",
            max_length=512,
            return_tensors="pt",
        ).to(_device())
        logits = model(**enc).logits.float().cpu()
    return (logits[:, 0] if logits.shape[-1] == 1 else logits[:, -1]).tolist()  # type: ignore[no-any-return]


def rank(
    claim: str,
    sentences: list[str],
    strategy: str = "bm25",
    reranker: str = DEFAULT_RERANKER,
    keyword: list[int] | None = None,
    semantic: list[int] | None = None,
) -> list[int]:
    """Sentence indexes, best first, by the named strategy.

    keyword / semantic: precomputed bm25 and dense rankings, so a benchmark can embed each
    claim once and reuse it for every strategy.
    """
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown retrieval strategy {strategy!r}; use one of {STRATEGIES}")
    if not sentences:
        return []
    keyword = keyword if keyword is not None else bm25.rank(claim, sentences)
    if strategy == "bm25":
        return keyword
    semantic = semantic if semantic is not None else dense_rank(claim, sentences)
    if strategy == "dense":
        return semantic
    fused = rrf(keyword, semantic)
    if strategy == "hybrid" or len(fused) <= 1:
        return fused
    pool = fused[:RERANK_POOL]
    scores = rerank_scores(claim, [sentences[i] for i in pool], reranker)
    head = [i for _, i in sorted(zip(scores, pool, strict=True), key=lambda t: -t[0])]
    return head + fused[RERANK_POOL:]


def select(
    claim: str,
    sentences: list[str],
    k: int = 8,
    strategy: str = "bm25",
    reranker: str = DEFAULT_RERANKER,
) -> list[int]:
    """Top-k sentence indexes in document order (the order the verifier was trained on)."""
    return sorted(rank(claim, sentences, strategy, reranker)[:k])
