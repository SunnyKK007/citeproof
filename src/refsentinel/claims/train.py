"""Fine-tune the claim-support classifier, calibrate it and evaluate it.

Run this on a GPU (the Kaggle notebook in kaggle/ does it on a free T4 in about 15 minutes),
never on a laptop: training needs several GB of memory and hours of CPU.

    python -m refsentinel.claims.train --out models/claim-verifier

Train: SciFact train + Citation-Integrity train. Model selection and temperature scaling:
Citation-Integrity dev. Reported, never used for selection: SciFact dev and the
Citation-Integrity test split (the published best is 0.59 micro-F1, Sarol et al. 2024).

Optional extra training data (off by default, so the default run is unchanged):
    --healthver             add HealthVer train (also turns on HealthVer evaluation)
    --synthetic PATH        add the kept items of a synth.py JSONL (MISREPRESENTS hard
                            negatives built from training examples only)
    --eval-healthver        report HealthVer dev (every epoch) and test (final) without
                            training on HealthVer
HealthVer dev/test are reported only: model selection stays on Citation-Integrity dev.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import time
from pathlib import Path
from typing import Any

from . import LABELS, datasets
from .model import BASE_MODEL, BASE_REVISION, MAX_LEN, device, encode, load_base


def macro_f1(gold: list[int], pred: list[int]) -> dict[str, Any]:
    from sklearn.metrics import accuracy_score, classification_report, f1_score

    return {
        "macro_f1": f1_score(gold, pred, average="macro", labels=range(len(LABELS))),
        "micro_f1": f1_score(gold, pred, average="micro", labels=range(len(LABELS))),
        "accuracy": accuracy_score(gold, pred),
        "per_class": classification_report(
            gold,
            pred,
            labels=range(len(LABELS)),
            target_names=LABELS,
            output_dict=True,
            zero_division=0,
        ),
    }


def ece(probs: Any, gold: list[int], bins: int = 10) -> float:
    conf, pred = probs.max(dim=-1)
    total = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        m = (conf > lo) & (conf <= hi)
        if m.sum() == 0:
            continue
        acc = sum(int(pred[i]) == gold[i] for i in range(len(gold)) if m[i]) / int(m.sum())
        total += float(m.sum()) / len(gold) * abs(acc - float(conf[m].mean()))
    return total


def fit_temperature(logits: Any, gold: list[int]) -> float:
    """Single-parameter temperature scaling (Guo et al. 2017) by grid search on NLL."""
    import torch

    y = torch.tensor(gold)
    best, best_t = math.inf, 1.0
    for t in [x / 20 for x in range(10, 81)]:
        nll = float(torch.nn.functional.cross_entropy(logits / t, y))
        if nll < best:
            best, best_t = nll, t
    return best_t


def run_logits(model: Any, tok: Any, exs: list[datasets.Example], dev: Any, bs: int = 16) -> Any:
    import torch

    model.eval()
    out = []
    with torch.no_grad():
        for i in range(0, len(exs), bs):
            b = exs[i : i + bs]
            enc = {
                k: v.to(dev)
                for k, v in encode(tok, [e.claim for e in b], [e.evidence for e in b]).items()
            }
            out.append(model(**enc).logits.float().cpu())
    return torch.cat(out)


def load_synthetic(path: str | Path) -> list[datasets.Example]:
    """Kept hard negatives from a synth.py JSONL (newest row per id wins).

    Refuses items whose source is not a training example, so dev/test text can never leak
    into training through a synthetic file.
    """
    if datasets.RETRIEVAL != "bm25":
        # synth.py stores BM25 evidence; mixed with hybrid evidence for real examples, the
        # evidence style alone would give away the synthetic label
        raise ValueError("synthetic negatives carry BM25 evidence; train them with bm25")
    latest: dict[str, dict[str, Any]] = {}
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            print(f"synthetic: skipping unreadable line {n}", flush=True)
            continue
        latest[r["id"]] = r
    out = []
    for r in latest.values():
        if r.get("status") != "kept":
            continue
        if r.get("label") != "MISREPRESENTS":
            raise ValueError(f"synthetic item {r['id']} has label {r.get('label')!r}")
        if not str(r.get("source_id", "")).startswith(("sf-train-", "ci-train-", "hv-train-")):
            raise ValueError(f"synthetic item {r['id']} is not built from a training example")
        if not r.get("claim") or not r.get("evidence"):
            raise ValueError(f"synthetic item {r['id']} has no claim or evidence")
        out.append(
            datasets.Example(r["id"], r["claim"], list(r["evidence"]), "MISREPRESENTS", "synthetic")
        )
    return sorted(out, key=lambda e: e.id)


def training_data(a: argparse.Namespace) -> list[datasets.Example]:
    """Training examples for the chosen flags (defaults: SciFact train + Citation-Integrity
    train, exactly as before), in a fixed order; the caller shuffles."""
    train = datasets.scifact("train") + datasets.citation_integrity("train")
    if a.healthver:
        train += datasets.healthver("train")
    if a.synthetic:
        train += load_synthetic(a.synthetic)
    return train


def report_splits(a: argparse.Namespace) -> dict[str, Any]:
    """Split name -> loader for the final report (never used for selection)."""
    out: dict[str, Any] = {
        "scifact_dev": lambda: datasets.scifact("dev"),
        "citint_test": lambda: datasets.citation_integrity("test"),
        "citint_dev_oracle": lambda: datasets.citation_integrity("dev", train=True),
        "citint_test_oracle": lambda: datasets.citation_integrity("test", train=True),
    }
    if healthver_eval(a):
        out["healthver_dev"] = lambda: datasets.healthver("dev")
        out["healthver_test"] = lambda: datasets.healthver("test")
    return out


def healthver_eval(a: argparse.Namespace) -> bool:
    return bool(a.healthver or a.eval_healthver)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="models/claim-verifier")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--lr", type=float, default=2e-5)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--accum", type=int, default=2)  # effective batch 16
    ap.add_argument("--seed", type=int, default=13)
    ap.add_argument("--limit", type=int, default=0, help="debug: cap training examples")
    ap.add_argument(
        "--retrieval",
        choices=["bm25", "hybrid"],
        default=datasets.RETRIEVAL,
        help="strategy that fills the evidence in training and evaluation",
    )
    ap.add_argument(
        "--healthver",
        action="store_true",
        help="add HealthVer train to the training data (implies --eval-healthver)",
    )
    ap.add_argument(
        "--synthetic",
        default="",
        metavar="JSONL",
        help="add the kept hard negatives from a synth.py file to the training data",
    )
    ap.add_argument(
        "--eval-healthver",
        action="store_true",
        help="report HealthVer dev (each epoch) and test (final); never used for selection",
    )
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    import torch
    from transformers import AutoModelForSequenceClassification, get_linear_schedule_with_warmup

    a = parse_args(argv)
    datasets.RETRIEVAL = a.retrieval
    print(f"evidence retrieval: {a.retrieval}", flush=True)

    random.seed(a.seed)
    torch.manual_seed(a.seed)
    dev = device()
    train = training_data(a)
    random.shuffle(train)
    if a.limit:
        train = train[: a.limit]
    sources = {s: sum(e.source == s for e in train) for s in sorted({e.source for e in train})}
    print(f"training examples by source: {sources}", flush=True)
    sel = datasets.citation_integrity("dev")
    # headline numbers: citint_test and scifact_dev. citint_dev also picked the epoch and the
    # temperature, so it is optimistic. *_oracle splits inject the gold sentences into the
    # evidence: the gap to the plain split is the cost of retrieval misses.
    reports = {name: load() for name, load in report_splits(a).items()}
    # HealthVer dev is scored every epoch for the record; it never picks the epoch
    hv_dev = reports.get("healthver_dev")
    lab = {name: i for i, name in enumerate(LABELS)}

    tok, model = load_base(num_labels=len(LABELS), id2label=dict(enumerate(LABELS)), label2id=lab)
    model = model.to(dev)
    counts = [sum(e.label == name for e in train) for name in LABELS]
    w = [len(train) / (len(LABELS) * max(c, 1)) for c in counts]
    weights = torch.tensor(w, dtype=torch.float)
    loss_fn = torch.nn.CrossEntropyLoss(weight=weights.to(dev))
    opt = torch.optim.AdamW(model.parameters(), lr=a.lr, weight_decay=0.01)
    batches = math.ceil(len(train) / a.batch)
    steps = math.ceil(batches / a.accum) * a.epochs
    sched = get_linear_schedule_with_warmup(opt, int(0.1 * steps), steps)

    amp = dev.type == "cuda"  # mixed precision roughly halves T4 training time
    scaler = torch.amp.GradScaler("cuda", enabled=amp)  # type: ignore[attr-defined,unused-ignore]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    best, history = -1.0, []
    t0 = time.time()
    for epoch in range(a.epochs):
        model.train()
        random.shuffle(train)
        for i in range(0, len(train), a.batch):
            b = train[i : i + a.batch]
            enc = {
                k: v.to(dev)
                for k, v in encode(tok, [e.claim for e in b], [e.evidence for e in b]).items()
            }
            y = torch.tensor([lab[e.label] for e in b], device=dev)
            with torch.autocast(device_type=dev.type, dtype=torch.float16, enabled=amp):
                loss = loss_fn(model(**enc).logits.float(), y) / a.accum
            scaler.scale(loss).backward()
            if (i // a.batch + 1) % a.accum == 0 or i // a.batch + 1 == batches:
                scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                scaler.step(opt)
                scaler.update()
                sched.step()
                opt.zero_grad()
            if (i // a.batch) % 50 == 0:
                print(
                    f"epoch {epoch} step {i // a.batch} loss {float(loss) * a.accum:.3f} "
                    f"{time.time() - t0:.0f}s",
                    flush=True,
                )
        logits = run_logits(model, tok, sel, dev)
        m = macro_f1([lab[e.label] for e in sel], logits.argmax(-1).tolist())
        entry: dict[str, Any] = {"epoch": epoch, "citint_dev_macro_f1": m["macro_f1"]}
        if hv_dev:
            hv = run_logits(model, tok, hv_dev, dev).argmax(-1).tolist()
            entry["healthver_dev_macro_f1"] = macro_f1([lab[e.label] for e in hv_dev], hv)[
                "macro_f1"
            ]
        entry["seconds"] = round(time.time() - t0)
        history.append(entry)
        (out / "history.json").write_text(json.dumps(history, indent=2))
        print(f"epoch {epoch} citint dev macro-F1 {m['macro_f1']:.3f}", flush=True)
        if hv_dev:
            hv_f1 = entry["healthver_dev_macro_f1"]
            print(f"epoch {epoch} healthver dev macro-F1 {hv_f1:.3f} (not used)", flush=True)
        if m["macro_f1"] > best:
            best = m["macro_f1"]
            model.save_pretrained(out)
            tok.save_pretrained(out)

    # calibrate and evaluate the best checkpoint
    del model, opt, sched, scaler
    if dev.type == "cuda":
        torch.cuda.empty_cache()
    model = AutoModelForSequenceClassification.from_pretrained(out).to(dev)
    sel_logits = run_logits(model, tok, sel, dev)
    sel_gold = [lab[e.label] for e in sel]
    t = fit_temperature(sel_logits, sel_gold)
    (out / "calibration.json").write_text(json.dumps({"temperature": t}))
    results: dict[str, Any] = {
        "base_model": f"{BASE_MODEL}@{BASE_REVISION}",
        "train_examples": len(train),
        "history": history,
        "temperature": t,
        "train_seconds": round(time.time() - t0),
        "evidence_k": datasets.K,
        "retrieval": a.retrieval,
        "max_len": MAX_LEN,
        "batch": a.batch * a.accum,
        "selection_split": "citint_dev",
        "lr": a.lr,
        "epochs": a.epochs,
        "seed": a.seed,
    }
    if a.healthver or a.synthetic or a.eval_healthver:  # default results.json keys unchanged
        results["train_sources"] = sources
        results["healthver_train"] = a.healthver
        results["synthetic"] = a.synthetic or None
    for name, exs in {"citint_dev": sel, **reports}.items():
        try:
            lg = run_logits(model, tok, exs, dev)
            gold = [lab[e.label] for e in exs]
            r = macro_f1(gold, lg.argmax(-1).tolist())
            r["ece_before"] = ece(torch.softmax(lg, -1), gold)
            r["ece_after"] = ece(torch.softmax(lg / t, -1), gold)
            r["n"] = len(exs)
            g = [e for e in exs if e.has_gold]
            r["gold_recall_at_k"] = sum(e.gold_retrieved for e in g) / max(len(g), 1)
            print(
                f"{name}: macro-F1 {r['macro_f1']:.3f} micro-F1 {r['micro_f1']:.3f} "
                f"ECE {r['ece_before']:.3f} -> {r['ece_after']:.3f}",
                flush=True,
            )
        except Exception as e:  # keep the model and the other splits' numbers
            print(f"{name}: evaluation failed: {e!r}", flush=True)
            r = {"error": repr(e)}
        results[name] = r
        (out / "results.json").write_text(json.dumps(results, indent=2, default=float))


if __name__ == "__main__":
    main()
