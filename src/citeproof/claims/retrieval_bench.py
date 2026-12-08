"""Benchmark evidence retrieval on Citation-Integrity's annotated rationale sentences.

    python -m citeproof.claims.retrieval_bench            # dev and test, all strategies

For every claim with annotated gold sentences, each strategy ranks all sentences of the cited
abstracts and we measure, at k=8 (what the verifier reads):
- hit@8      share of claims with at least one gold sentence in the top 8
- recall@8   share of gold sentences in the top 8, averaged over claims
- MRR        mean reciprocal rank of the first gold sentence
Claims whose abstracts have 8 or fewer sentences are trivially perfect for every strategy, so
results are also given for the "hard" subset with more than 8 sentences. Strategies are
chosen on dev; test is reported once. Writes bench/results/claims-retrieval.{md,json}.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

from ..bench.evaluate import wilson
from . import datasets, retrieve

OUT = Path(__file__).resolve().parents[3] / "bench" / "results"
K = 8
CONFIGS = [
    ("bm25", "bm25", None),
    ("dense", "dense", None),
    ("hybrid (RRF)", "hybrid", None),
    ("hybrid + rerank (MiniLM-L6)", "rerank", "minilm-l6"),
    ("hybrid + rerank (MiniLM-L12)", "rerank", "minilm-l12"),
]


def base_rankings(split: str) -> dict[str, dict[str, list[int]]]:
    """bm25 and dense rankings for every claim, computed once and cached on disk."""
    path = OUT / f"claims-citint-{split}-rankings.json"
    if path.exists():
        return json.loads(path.read_text())  # type: ignore[no-any-return]
    out: dict[str, dict[str, list[int]]] = {}
    pools = datasets.citation_integrity_pools(split)
    t = time.time()
    for n, p in enumerate(pools, 1):
        out[p.id] = {
            "bm25": retrieve.rank(p.claim, p.sentences, "bm25"),
            "dense": retrieve.dense_rank(p.claim, p.sentences),
        }
        if n % 10 == 0 or n == len(pools):
            print(f"{split} embedding {n}/{len(pools)} claims, {time.time() - t:.0f}s", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out))
    return out


def ranked(p: Any, base: dict[str, list[int]], strategy: str, reranker: str | None) -> list[int]:
    return retrieve.rank(
        p.claim,
        p.sentences,
        strategy,
        reranker or retrieve.DEFAULT_RERANKER,
        keyword=base["bm25"],
        semantic=base["dense"],
    )


def metrics(ranks: list[tuple[list[int], list[int]]]) -> dict[str, Any]:
    n = len(ranks)
    hits = sum(bool(set(r[:K]) & set(g)) for r, g in ranks)
    recall = sum(len(set(r[:K]) & set(g)) / len(set(g)) for r, g in ranks) / n if n else 0.0
    mrr = 0.0
    for r, g in ranks:
        first = next((i for i, s in enumerate(r) if s in set(g)), None)
        mrr += 1 / (first + 1) if first is not None else 0.0
    lo, hi = wilson(hits, n)
    return {
        "n": n,
        "hit@8": hits / n if n else 0.0,
        "hit_ci": [lo, hi],
        "recall@8": recall,
        "mrr": mrr / n if n else 0.0,
    }


def run(split: str) -> dict[str, Any]:
    base = base_rankings(split)
    pools = [p for p in datasets.citation_integrity_pools(split) if p.gold]
    out: dict[str, Any] = {
        "split": split,
        "claims_with_gold": len(pools),
        "hard": sum(len(p.sentences) > K for p in pools),
        "results": {},
    }
    for name, strategy, reranker in CONFIGS:
        t = time.time()
        ranks = [(ranked(p, base[p.id], strategy, reranker), p.gold) for p in pools]
        hard = [rg for rg, p in zip(ranks, pools, strict=True) if len(p.sentences) > K]
        out["results"][name] = {
            "all": metrics(ranks),
            "hard": metrics(hard),
            "seconds": round(time.time() - t, 1),
        }
        m = out["results"][name]
        print(
            f"{split:4s} {name:30s} hit@8 {m['all']['hit@8']:.3f}  hard {m['hard']['hit@8']:.3f}"
            f"  recall {m['all']['recall@8']:.3f}  mrr {m['all']['mrr']:.3f}  {m['seconds']}s",
            flush=True,
        )
    return out


def report(res: list[dict[str, Any]]) -> str:
    lines = [
        "# Evidence retrieval on Citation-Integrity",
        "",
        "Gold = annotated rationale sentences. k = 8 sentences (what the verifier reads).",
        "Hard = claims whose cited abstracts have more than 8 sentences.",
        "",
    ]
    for r in res:
        lines += [
            f"## {r['split']} ({r['claims_with_gold']} claims with gold, {r['hard']} hard)",
            "",
            "| Strategy | hit@8 (95% CI) | hit@8 hard | recall@8 | MRR |",
            "|---|---|---|---|---|",
        ]
        for name, m in r["results"].items():
            a, h = m["all"], m["hard"]
            lines.append(
                f"| {name} | {a['hit@8']:.3f} ({a['hit_ci'][0]:.3f}-{a['hit_ci'][1]:.3f}) "
                f"| {h['hit@8']:.3f} | {a['recall@8']:.3f} | {a['mrr']:.3f} |"
            )
        lines.append("")
    return "\n".join(lines)


def verifier_f1(split: str, strategy: str, reranker: str | None = None) -> dict[str, Any]:
    """Macro-F1 of the trained verifier when it reads this strategy's top 8 sentences.

    The verifier was trained on BM25 picks, so better retrieval does not automatically mean
    better verdicts; this measures it. Predictions are cached per (split, strategy).
    """
    import torch

    from . import LABELS
    from .cascade import MODEL_DIR, _f1
    from .model import Verifier

    tag = strategy if reranker is None else f"{strategy}-{reranker}"
    cache = OUT / f"claims-citint-{split}-small-{tag}.jsonl"
    pools = datasets.citation_integrity_pools(split)
    if not cache.exists():
        base = base_rankings(split)
        torch.set_num_threads(2)
        v = Verifier(MODEL_DIR)
        rows = []
        for i in range(0, len(pools), 8):
            b = pools[i : i + 8]
            ev = [
                [p.sentences[j] for j in sorted(ranked(p, base[p.id], strategy, reranker)[:K])]
                for p in b
            ]
            for p, pr in zip(b, v.predict([p.claim for p in b], ev), strict=True):
                rows.append({"id": p.id, "gold": p.label, "probs": [pr.probs[x] for x in LABELS]})
            print(f"\r{split} {tag} {len(rows)}/{len(pools)}", end="", flush=True)
        print()
        cache.write_text("".join(json.dumps(r) + "\n" for r in rows))
    loaded: list[dict[str, Any]] = [json.loads(x) for x in cache.read_text().splitlines()]
    gold = [LABELS.index(str(r["gold"])) for r in loaded]
    probs: list[list[float]] = [list(r["probs"]) for r in loaded]
    pred = [max(range(len(LABELS)), key=pr.__getitem__) for pr in probs]
    f = _f1(gold, pred)
    return {
        "split": split,
        "strategy": tag,
        "n": len(loaded),
        "macro_f1": f["macro_f1"],
        "micro_f1": f["micro_f1"],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--splits", nargs="+", default=["dev", "test"])
    ap.add_argument(
        "--verifier",
        nargs="*",
        metavar="STRATEGY[:RERANKER]",
        help="instead of retrieval metrics, score the verifier with these strategies",
    )
    args = ap.parse_args()
    if args.verifier is not None:
        out = []
        for split in args.splits:
            for spec in args.verifier or ["bm25", "hybrid", "rerank:minilm-l6"]:
                strategy, _, reranker = spec.partition(":")
                r = verifier_f1(split, strategy, reranker or None)
                print(json.dumps(r), flush=True)
                out.append(r)
        (OUT / "claims-retrieval-verifier.json").write_text(json.dumps(out, indent=2))
        return
    res = [run(s) for s in args.splits]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "claims-retrieval.json").write_text(json.dumps(res, indent=2))
    (OUT / "claims-retrieval.md").write_text(report(res))


if __name__ == "__main__":
    main()
