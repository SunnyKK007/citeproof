"""python -m refsentinel.bench build|run|report"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from . import evaluate, gold


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m refsentinel.bench")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build the G1 gold set from PubMed")
    b.add_argument("--out", default="data/gold/g1.jsonl")
    b.add_argument("--n", type=int, default=200, help="number of base papers")
    b.add_argument("--retracted", type=int, default=80)
    b.add_argument("--seed", type=int, default=7)
    b.add_argument("--per-topic", type=int, default=12, help="PubMed hits sampled per topic")
    b.add_argument("--style", help="keep only this citation style (e.g. chatbot)")
    b.add_argument("--exclude", help="drop papers (by PMID) that appear in this gold file")
    r = sub.add_parser("run", help="run RefSentinel on a gold set and write a report")
    r.add_argument("gold")
    r.add_argument("--predictions", default="bench/results/g1-predictions.jsonl")
    r.add_argument("--report", default="bench/results/g1.md")
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--concurrency", type=int, default=8)
    a = p.parse_args()

    if a.cmd == "build":
        items = asyncio.run(gold.build(a.n, a.retracted, a.seed, a.per_topic))
        if a.style:
            items = [it for it in items if it.style == a.style]
        if a.exclude:
            seen = {it.pmid for it in gold.load(a.exclude)}
            items = [it for it in items if it.pmid not in seen]
        gold.save(items, a.out)
        counts: dict[str, int] = {}
        for it in items:
            counts[it.gold] = counts.get(it.gold, 0) + 1
        print(f"wrote {len(items)} items to {a.out}: {counts}")
    else:
        items = gold.load(a.gold)
        if a.limit:
            items = items[: a.limit]
        rows = asyncio.run(evaluate.run(items, a.predictions, a.concurrency))
        m = evaluate.metrics(rows)
        Path(a.report).parent.mkdir(parents=True, exist_ok=True)
        Path(a.report).write_text(evaluate.report(m))
        Path(a.report).with_suffix(".json").write_text(json.dumps(m, indent=2))
        print(evaluate.report(m))


if __name__ == "__main__":
    main()
