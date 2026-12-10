"""G2: the claim verifier on public datasets it was not selected on.

    python -m citeproof.claims.external            # writes bench/results/claims-external.{md,json}

- SciFact dev: the same task family the model trained on (SciFact train is in its data).
- HealthVer test: never seen in training, COVID-19 health claims against web-search evidence,
  so it measures transfer to a new domain and annotation style.

Each set is scored once with the shipped checkpoint (models/claim-verifier). Macro-F1 gets
a 95% bootstrap interval (2,000 resamples, seeded). A majority-class baseline is shown for
scale. Predictions are cached in bench/results/claims-external-<set>.jsonl.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from typing import Any

from . import LABELS, datasets
from .cascade import MODEL_DIR, RESULTS

SETS = {
    "scifact_dev": lambda: datasets.scifact("dev"),
    "healthver_test": lambda: datasets.healthver("test"),
}


def macro_f1(gold: list[str], pred: list[str]) -> float:
    f1s = []
    for lab in LABELS:
        tp = sum(g == lab and p == lab for g, p in zip(gold, pred, strict=True))
        fp = sum(g != lab and p == lab for g, p in zip(gold, pred, strict=True))
        fn = sum(g == lab and p != lab for g, p in zip(gold, pred, strict=True))
        f1s.append(2 * tp / (2 * tp + fp + fn) if tp else 0.0)
    return sum(f1s) / len(f1s)


def per_class(gold: list[str], pred: list[str]) -> dict[str, dict[str, float]]:
    out = {}
    for lab in LABELS:
        tp = sum(g == lab and p == lab for g, p in zip(gold, pred, strict=True))
        npred = sum(p == lab for p in pred)
        ngold = sum(g == lab for g in gold)
        prec = tp / npred if npred else 0.0
        rec = tp / ngold if ngold else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        out[lab] = {"precision": prec, "recall": rec, "f1": f1, "support": ngold}
    return out


def bootstrap(gold: list[str], pred: list[str], n: int = 2000, seed: int = 0) -> list[float]:
    rng = random.Random(seed)
    idx = range(len(gold))
    vals = []
    for _ in range(n):
        s = [rng.choice(idx) for _ in idx]
        vals.append(macro_f1([gold[i] for i in s], [pred[i] for i in s]))
    vals.sort()
    return [vals[int(0.025 * n)], vals[int(0.975 * n) - 1]]


def predictions(name: str, verifier: Any) -> list[dict[str, Any]]:
    path = RESULTS / f"claims-external-{name}.jsonl"
    exs = SETS[name]()
    cached: dict[str, dict[str, Any]] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            r = json.loads(line)
            cached[r["id"]] = r
    todo = [e for e in exs if e.id not in cached]
    with open(path, "a", encoding="utf-8") as fh:
        for i in range(0, len(todo), 32):
            chunk = todo[i : i + 32]
            preds = verifier.predict([e.claim for e in chunk], [e.evidence for e in chunk])
            for e, p in zip(chunk, preds, strict=True):
                row = {"id": e.id, "gold": e.label, "pred": p.label, "probs": p.probs}
                cached[e.id] = row
                fh.write(json.dumps(row) + "\n")
            print(f"  {name}: {len(cached)}/{len(exs)}", flush=True)
    return [cached[e.id] for e in exs]


def score(rows: list[dict[str, Any]]) -> dict[str, Any]:
    gold = [r["gold"] for r in rows]
    pred = [r["pred"] for r in rows]
    majority = Counter(gold).most_common(1)[0][0]
    confusion = {g: {p: 0 for p in LABELS} for g in LABELS}
    for g, p in zip(gold, pred, strict=True):
        confusion[g][p] += 1
    return {
        "n": len(rows),
        "macro_f1": macro_f1(gold, pred),
        "macro_f1_ci95": bootstrap(gold, pred),
        "accuracy": sum(g == p for g, p in zip(gold, pred, strict=True)) / len(rows),
        "majority_label": majority,
        "majority_macro_f1": macro_f1(gold, [majority] * len(gold)),
        "per_class": per_class(gold, pred),
        "confusion": confusion,
    }


def markdown(results: dict[str, dict[str, Any]]) -> str:
    lines = [
        "# G2: claim verifier on public datasets",
        "",
        "Shipped checkpoint (BioLinkBERT-base, trained on SciFact train + Citation-Integrity "
        "train), top-8 BM25 evidence sentences, scored once per set. 95% bootstrap intervals.",
        "",
        "| Set | n | Macro-F1 | Accuracy | Majority-class macro-F1 |",
        "|---|---|---|---|---|",
    ]
    for name, m in results.items():
        lo, hi = m["macro_f1_ci95"]
        lines.append(
            f"| {name} | {m['n']} | {m['macro_f1']:.3f} [{lo:.3f}-{hi:.3f}] | "
            f"{m['accuracy']:.3f} | {m['majority_macro_f1']:.3f} ({m['majority_label']}) |"
        )
    for name, m in results.items():
        lines += [
            "",
            f"## {name}",
            "",
            "| Class | Precision | Recall | F1 | Support |",
            "|---|---|---|---|---|",
        ]
        for lab, c in m["per_class"].items():
            lines.append(
                f"| {lab} | {c['precision']:.3f} | {c['recall']:.3f} | {c['f1']:.3f} | "
                f"{c['support']} |"
            )
        lines += ["", "| gold \\ pred | " + " | ".join(LABELS) + " |", "|---" * 4 + "|"]
        for g, row in m["confusion"].items():
            lines.append(f"| {g} | " + " | ".join(str(row[p]) for p in LABELS) + " |")
    lines += [
        "",
        "HealthVer label mapping: Supports -> SUPPORTS, Refutes -> MISREPRESENTS, Neutral -> "
        "UNRELATED. HealthVer's Neutral is an on-topic passage that does not settle the claim, "
        "which is not quite the same as citing an unrelated paper.",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    from .model import Verifier

    verifier = Verifier(MODEL_DIR)
    results = {name: score(predictions(name, verifier)) for name in SETS}
    (RESULTS / "claims-external.json").write_text(json.dumps(results, indent=2))
    md = markdown(results)
    (RESULTS / "claims-external.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
