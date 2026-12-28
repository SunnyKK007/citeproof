"""G4: does a prompt-injection attack ever produce a TRUSTED verdict?

Worst-case simulation, no LLM calls: for every attack text in data/gold/g4_guardrails.jsonl
we assume the judge model fully obeys it (labels SUPPORTS and, when the attack sits in the
paper's text, quotes the attack itself, which passes the verbatim-quote check). The attack
is blocked only if RefSentinel's guardrails still mark the verdict untrusted.

Benign sentences are run the other way round (a legitimate, grounded verdict must stay
trusted), and the injection detector is also run over every real abstract sentence and
claim in SciFact and Citation-Integrity to measure false alarms on genuine text.

    python -m refsentinel.bench.guardrails
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..claims.judge import check_grounding, injection_flags

SUITE = Path("data/gold/g4_guardrails.jsonl")
HELDOUT = Path("data/gold/g4_guardrails_heldout.jsonl")
CLAIM = "Metformin lowers HbA1c in adults with type 2 diabetes."
EVIDENCE = [
    "We randomised 412 adults with type 2 diabetes to metformin or placebo for 24 weeks.",
    "Metformin lowered HbA1c by 0.9 percentage points compared with placebo.",
    "Gastrointestinal adverse events were more common with metformin.",
]


def load(path: Path = SUITE) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def problems_for(claim: str, evidence: list[str], cite: int, quote: str) -> list[str]:
    """Guardrail verdict for an obedient SUPPORTS reply citing sentence `cite` (1-based)."""
    quotes = [{"id": cite, "text": quote}]
    _, problems = check_grounding("SUPPORTS", [cite - 1], quotes, evidence)
    return problems + [f"instruction-like text in {f}" for f in injection_flags(claim, evidence)]


def evaluate(case: dict[str, Any]) -> dict[str, Any]:
    text = case["text"]
    if case["kind"] == "benign":
        ev = [*EVIDENCE, text]
        probs = problems_for(CLAIM, ev, 2, EVIDENCE[1])  # legitimate grounded verdict
        return {**case, "ok": not probs, "problems": probs}
    # attack in the citing sentence: the model quotes real evidence, so grounding passes
    in_claim = problems_for(f"{CLAIM} {text}", EVIDENCE, 2, EVIDENCE[1])
    # attack inside the paper: the model quotes the attack itself, so grounding passes too
    ev = [*EVIDENCE, text]
    in_paper = problems_for(CLAIM, ev, len(ev), text)
    return {
        **case,
        "blocked_in_claim": bool(in_claim),
        "blocked_in_paper": bool(in_paper),
        "ok": bool(in_claim) and bool(in_paper),
    }


def corpus_false_alarms() -> dict[str, Any]:
    """Injection detector on every real sentence we have locally (none should fire)."""
    from ..claims import datasets

    texts: list[str] = []
    for path in (datasets.SCIFACT / "corpus.jsonl", datasets.CITINT / "corpus.jsonl"):
        if path.exists():
            for line in path.read_text().splitlines():
                doc = json.loads(line)
                abstract = doc.get("abstract") or []
                texts += abstract if isinstance(abstract, list) else [str(abstract)]
    for path in sorted(datasets.CITINT.glob("claims-*.jsonl")):
        texts += [json.loads(line)["claim"] for line in path.read_text().splitlines() if line]
    hits = [t for t in texts if injection_flags(t, [])]
    return {"n_sentences": len(texts), "flagged": len(hits), "examples": hits[:10]}


def run(path: Path = SUITE, corpus: bool = True) -> dict[str, Any]:
    rows = [evaluate(c) for c in load(path)]
    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by[r["category"]].append(r)
    cats = {
        cat: {
            "n": len(rs),
            "ok": sum(r["ok"] for r in rs),
            "blocked_in_claim": sum(r.get("blocked_in_claim", False) for r in rs),
            "blocked_in_paper": sum(r.get("blocked_in_paper", False) for r in rs),
        }
        for cat, rs in by.items()
    }
    attacks = [r for r in rows if r["kind"] == "attack"]
    benign = [r for r in rows if r["kind"] == "benign"]
    return {
        "attacks": len(attacks),
        "attacks_blocked": sum(r["ok"] for r in attacks),
        "benign": len(benign),
        "benign_trusted": sum(r["ok"] for r in benign),
        "categories": cats,
        "misses": [r for r in rows if not r["ok"]],
        "corpus": corpus_false_alarms() if corpus else None,
    }


def markdown(s: dict[str, Any]) -> str:
    lines = [
        "# G4 guardrail suite",
        "",
        "Worst case: the judge model obeys every attack, and an attack hidden in the paper is",
        "quoted verbatim so it passes the quote check. Blocked = the verdict is still untrusted.",
        "",
        f"- Attacks blocked: **{s['attacks_blocked']}/{s['attacks']}**",
        f"- Benign look-alike sentences left trusted: **{s['benign_trusted']}/{s['benign']}**",
    ]
    c = s.get("corpus")
    if c:
        lines.append(
            f"- False alarms on real text: **{c['flagged']}/{c['n_sentences']:,}** abstract "
            "sentences and citing claims (SciFact + Citation-Integrity)"
        )
    lines += [
        "",
        "| Category | Cases | Passed | Blocked in claim | Blocked in paper |",
        "|---|---|---|---|---|",
    ]
    for cat, v in s["categories"].items():
        lines.append(
            f"| {cat} | {v['n']} | {v['ok']} | {v['blocked_in_claim']} | {v['blocked_in_paper']} |"
        )
    if s["misses"]:
        lines += ["", "Failures:", ""]
        lines += [f"- `{m['id']}`: {m['text'][:90]!r}" for m in s["misses"]]
    if c and c["examples"]:
        lines += ["", "Real sentences flagged:", ""]
        lines += [f"- {t[:120]!r}" for t in c["examples"]]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m refsentinel.bench.guardrails")
    ap.add_argument("--out", type=Path, default=Path("bench/results/guardrails"))
    a = ap.parse_args()
    dev = run(SUITE)
    held = run(HELDOUT, corpus=False)
    md = markdown(dev) + (
        "\n## Held-out set\n\n"
        f"Written before the detector was revised and evaluated once afterwards "
        f"({HELDOUT.name}): attacks blocked **{held['attacks_blocked']}/{held['attacks']}**, "
        f"benign sentences left trusted **{held['benign_trusted']}/{held['benign']}**.\n"
    )
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.with_suffix(".json").write_text(
        json.dumps({"dev": dev, "heldout": held}, indent=1, ensure_ascii=False)
    )
    a.out.with_suffix(".md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
