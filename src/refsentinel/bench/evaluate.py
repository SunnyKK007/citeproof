"""Run RefSentinel over a gold set and report accuracy with confidence intervals.

Predictions are mapped onto the gold classes:

- verified -> exact
- wrong_metadata -> minor, or major when the authors do not belong to the paper
  (author_mismatch / chimeric: the reference was stitched together)
- not_found -> major
- retracted -> retracted
- needs_review -> abstain ("check by hand"), scored as a miss in the strict view

Two views are reported. Strict 4-class accuracy and macro-F1, where abstaining counts as
wrong. And problem detection, the question a user cares about: did RefSentinel raise any
warning (anything but "verified") on a reference that has a problem, and stay quiet on one
that does not?
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ..http import HttpClient
from ..models import CitationResult, Verdict
from ..resolve import check_reference
from .gold import Item

CLASSES = ["exact", "minor", "major", "retracted"]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a line cut short by an interrupted run; it will be redone
    return rows


def append_jsonl(path: Path, row: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as fh:
        fh.seek(0, 2)
        if fh.tell():  # a run cut off mid-line must not glue the next row onto it
            fh.seek(-1, 2)
            if fh.read(1) != b"\n":
                fh.write(b"\n")
        fh.write((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))


def predicted_class(res: CitationResult) -> str:
    v = res.verdict
    if v == Verdict.VERIFIED:
        return "exact"
    if v == Verdict.WRONG_METADATA:
        return "major" if {"author_mismatch", "chimeric"} & set(res.flags) else "minor"
    if v == Verdict.NOT_FOUND:
        return "major"
    if v == Verdict.RETRACTED:
        return "retracted"
    return "abstain"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def row_for(it: Item, res: CitationResult) -> dict[str, Any]:
    return {
        **asdict(it),
        "pred": predicted_class(res),
        "verdict": res.verdict.value,
        "confidence": res.confidence,
        "flags": res.flags,
        "failed": res.sources_failed,
        "match_pmid": res.match.pmid if res.match else None,
        "explanation": res.explanation,
    }


async def run(
    items: list[Item], out: str | Path, concurrency: int = 8, http: HttpClient | None = None
) -> list[dict[str, Any]]:
    """Check every item; write one JSON line per item (resumable: done ids are skipped)."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    done = {row["id"]: row for row in read_jsonl(out)}
    todo = [it for it in items if it.id not in done]
    own = http is None
    client = http or HttpClient()
    sem = asyncio.Semaphore(concurrency)
    lock = asyncio.Lock()

    async def one(it: Item) -> None:
        async with sem:
            t = time.monotonic()
            before = client.requests
            res = await check_reference(client, it.raw)
            row = {
                **row_for(it, res),
                "seconds": round(time.monotonic() - t, 2),
                "requests_seen": client.requests - before,
            }
            async with lock:
                append_jsonl(out, row)
                done[it.id] = row
                if len(done) % 25 == 0:
                    print(f"  {len(done)}/{len(items)} checked", flush=True)

    try:
        await asyncio.gather(*(one(it) for it in todo))
    finally:
        if own:
            await client.aclose()
    return [done[it.id] for it in items if it.id in done]


def metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    conf: dict[str, Counter[str]] = defaultdict(Counter)
    for r in rows:
        conf[r["gold"]][r["pred"]] += 1
    per_class = {}
    for c in CLASSES:
        tp = conf[c][c]
        fp = sum(conf[g][c] for g in CLASSES if g != c)
        fn = sum(conf[c].values()) - tp
        p, rc, f = prf(tp, fp, fn)
        per_class[c] = {"precision": p, "recall": rc, "f1": f, "support": sum(conf[c].values())}
    present = [c for c in CLASSES if per_class[c]["support"]]
    correct = sum(conf[c][c] for c in CLASSES)
    abstain = sum(conf[g]["abstain"] for g in CLASSES)

    # problem detection: positive = the reference has a problem (minor, major, retracted)
    tp = sum(1 for r in rows if r["gold"] != "exact" and r["verdict"] != "verified")
    fn = sum(1 for r in rows if r["gold"] != "exact" and r["verdict"] == "verified")
    fp = sum(1 for r in rows if r["gold"] == "exact" and r["verdict"] != "verified")
    dp, dr, df = prf(tp, fp, fn)
    exact = [r for r in rows if r["gold"] == "exact"]
    false_nf = sum(1 for r in exact if r["verdict"] == "not_found")
    retr = [r for r in rows if r["gold"] == "retracted"]
    retr_hit = sum(1 for r in retr if r["verdict"] == "retracted")
    by_corruption: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        if r["gold"] in {"minor", "major"}:
            by_corruption[f"{r['gold']}:{r['corruption']}"][1] += 1
            if r["verdict"] != "verified":
                by_corruption[f"{r['gold']}:{r['corruption']}"][0] += 1
    by_style: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in exact:
        by_style[r["style"]][1] += 1
        by_style[r["style"]][0] += r["verdict"] == "verified"
    secs = sorted(r.get("seconds", 0.0) for r in rows)
    return {
        "n": n,
        "accuracy": correct / n if n else 0.0,
        "accuracy_ci": wilson(correct, n),
        "macro_f1": sum(per_class[c]["f1"] for c in present) / len(present) if present else 0.0,
        "abstain_rate": abstain / n if n else 0.0,
        "per_class": per_class,
        "confusion": {g: dict(conf[g]) for g in CLASSES},
        "detection": {
            "precision": dp,
            "recall": dr,
            "f1": df,
            "recall_ci": wilson(tp, tp + fn),
            "false_alarm_rate": fp / len(exact) if exact else 0.0,
            "false_alarm_ci": wilson(fp, len(exact)),
        },
        "false_not_found_rate": false_nf / len(exact) if exact else 0.0,
        "false_not_found_ci": wilson(false_nf, len(exact)),
        "retraction_recall": retr_hit / len(retr) if retr else 0.0,
        "retraction_recall_ci": wilson(retr_hit, len(retr)),
        "detection_by_corruption": {k: v[0] / v[1] for k, v in sorted(by_corruption.items())},
        "corruption_counts": {k: v[1] for k, v in sorted(by_corruption.items())},
        "verified_by_style": {k: v[0] / v[1] for k, v in sorted(by_style.items())},
        "upstream_failures": sum(1 for r in rows if r["failed"]),
        "latency_p50": secs[len(secs) // 2] if secs else 0.0,
        "latency_p95": secs[int(len(secs) * 0.95) - 1] if secs else 0.0,
    }


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def _ci(ci: tuple[float, float]) -> str:
    return f"{100 * ci[0]:.1f}-{100 * ci[1]:.1f}"


def report(m: dict[str, Any], title: str = "G1 resolver benchmark") -> str:
    L = [
        f"# {title}",
        "",
        f"{m['n']} references. 95% Wilson intervals in brackets.",
        "",
        "## Headline",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Problem detection recall (any warning on a flawed reference) | {_pct(m['detection']['recall'])} [{_ci(m['detection']['recall_ci'])}] |",
        f"| Problem detection precision | {_pct(m['detection']['precision'])} |",
        f"| False alarm rate on correct references | {_pct(m['detection']['false_alarm_rate'])} [{_ci(m['detection']['false_alarm_ci'])}] |",
        f'| False "not found" on real papers | {_pct(m["false_not_found_rate"])} [{_ci(m["false_not_found_ci"])}] |',
        (
            f"| Retraction recall | {_pct(m['retraction_recall'])} "
            f"[{_ci(m['retraction_recall_ci'])}] |"
            if m["confusion"]["retracted"] and sum(m["confusion"]["retracted"].values())
            else "| Retraction recall | n/a (no retracted papers in this set) |"
        ),
        f'| Strict 4-class accuracy ("check by hand" counts as wrong) | {_pct(m["accuracy"])} [{_ci(m["accuracy_ci"])}] |',
        f"| Strict macro-F1 | {m['macro_f1']:.3f} |",
        f'| "Check by hand" rate | {_pct(m["abstain_rate"])} |',
        f"| Latency p50 / p95 (s, with cache warm-up effects) | {m['latency_p50']:.1f} / {m['latency_p95']:.1f} |",
        f"| References with an upstream failure | {m['upstream_failures']} |",
        "",
        "## Per class",
        "",
        "| Class | Precision | Recall | F1 | Support |",
        "|---|---|---|---|---|",
    ]
    for c, v in m["per_class"].items():
        L.append(
            f"| {c} | {v['precision']:.3f} | {v['recall']:.3f} | {v['f1']:.3f} | {v['support']} |"
        )
    L += [
        "",
        "## Confusion matrix (rows: gold, columns: predicted)",
        "",
        "| gold \\ pred | " + " | ".join(CLASSES + ["abstain"]) + " |",
        "|---" * (len(CLASSES) + 2) + "|",
    ]
    for g in CLASSES:
        row = m["confusion"].get(g, {})
        L.append(f"| {g} | " + " | ".join(str(row.get(p, 0)) for p in CLASSES + ["abstain"]) + " |")
    L += [
        "",
        "## Detection rate by corruption",
        "",
        "| Corruption | Flagged | n |",
        "|---|---|---|",
    ]
    for k, v in m["detection_by_corruption"].items():
        L.append(f"| {k} | {_pct(v)} | {m['corruption_counts'][k]} |")
    L += [
        "",
        "## Correct references verified, by citation style",
        "",
        "| Style | Verified |",
        "|---|---|",
    ]
    for k, v in m["verified_by_style"].items():
        L.append(f"| {k} | {_pct(v)} |")
    return "\n".join(L) + "\n"
