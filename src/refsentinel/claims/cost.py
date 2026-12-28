"""Cost per claim of the cascade: LLM tokens from the cached judge replies, small-model CPU time.

    python -m refsentinel.claims.cost            # writes bench/results/claims-cost.md

Tokens are the provider-reported `usage` of each cached reply (prompt + completion; for
gpt-oss the completion count includes its reasoning tokens). Only replies whose prompt hash
matches bench/results/claims-cascade.json are used, and only for the claims the cascade
routes at the chosen tau, so the numbers describe exactly the reported cascade run.

Prices are not hard-coded: `usd_per_claim` takes them as arguments. The report quotes a list
price only with the URL and date it was read from.
"""

from __future__ import annotations

import json
import platform
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any

from . import cascade

# Read on 2026-12-10 from https://console.groq.com/docs/model/openai/gpt-oss-120b
# ("$0.33" input, "$0.71" output, shown with "3.0M / $1" and "1.4M / $1", i.e. per 1M tokens).
PRICE_SOURCE = "https://console.groq.com/docs/model/openai/gpt-oss-120b"
PRICE_READ_ON = "2026-12-10"
USD_PER_M_INPUT = 0.33
USD_PER_M_OUTPUT = 0.71


def token_cost(
    small: list[dict[str, Any]], judged: list[dict[str, Any]], tau: float, phash: str
) -> dict[str, Any]:
    """Token use per routed claim and per claim overall at `tau`.

    `small`: the small model's cached rows ({"id", "probs"}); `judged`: cached judge rows.
    Per-claim-overall divides the routed claims' tokens by every claim in `small`, because
    claims the small model answers itself cost no LLM tokens.
    """
    latest: dict[str, dict[str, Any]] = {}
    for r in judged:
        if r.get("prompt_hash") != phash:
            continue
        if r.get("status") == "ok" or latest.get(r["id"], {}).get("status") != "ok":
            latest[r["id"]] = r
    route = [r["id"] for r in small if cascade.routed(r["probs"], tau)]
    ok = [latest[i] for i in route if latest.get(i, {}).get("status") == "ok"]
    missing = [i for i in route if i not in latest]
    p = [int(j["prompt_tokens"]) for j in ok]
    c = [int(j["completion_tokens"]) for j in ok]
    t = [a + b for a, b in zip(p, c, strict=True)]
    n = len(small)

    def q(xs: list[int], frac: float) -> float:
        return float(statistics.quantiles(xs, n=100)[round(frac * 100) - 1]) if len(xs) > 1 else 0

    return {
        "tau": tau,
        "claims": n,
        "routed": len(route),
        "routed_share": len(route) / n if n else 0.0,
        "judged_ok": len(ok),
        "unjudged": len(missing),
        "prompt_tokens": sum(p),
        "completion_tokens": sum(c),
        "total_tokens": sum(t),
        "per_routed": {
            "prompt": sum(p) / len(ok) if ok else 0.0,
            "completion": sum(c) / len(ok) if ok else 0.0,
            "total": sum(t) / len(ok) if ok else 0.0,
            "median_total": float(statistics.median(t)) if t else 0.0,
            "p90_total": q(t, 0.9),
            "max_total": max(t, default=0),
        },
        "per_claim": {
            "prompt": sum(p) / n if n else 0.0,
            "completion": sum(c) / n if n else 0.0,
            "total": sum(t) / n if n else 0.0,
        },
    }


def usd_per_claim(
    prompt: float, completion: float, usd_in_per_m: float, usd_out_per_m: float
) -> float:
    """Dollar cost for the given mean prompt/completion tokens at per-million-token prices."""
    return (prompt * usd_in_per_m + completion * usd_out_per_m) / 1e6


def _cpu_name() -> str:
    try:
        out = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=5
        )
        if out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return platform.processor() or platform.machine()


def time_small(n: int = 50, model_dir: Path = cascade.MODEL_DIR) -> dict[str, Any]:
    """Seconds per claim for the small model on CPU over the first `n` CI dev claims.

    Model inference only (tokenise + forward + softmax), after one warm-up call; evidence
    retrieval and model loading are timed separately.
    """
    import torch

    from . import datasets
    from .model import Verifier

    t0 = time.perf_counter()
    exs = datasets.citation_integrity("dev")[:n]
    t_data = time.perf_counter() - t0
    t0 = time.perf_counter()
    v = Verifier(model_dir)
    t_load = time.perf_counter() - t0
    assert next(v.model.parameters()).device.type == "cpu"
    v.predict([exs[0].claim], [exs[0].evidence])  # warm-up
    out: dict[str, Any] = {
        "n": len(exs),
        "threads": torch.get_num_threads(),
        "torch": torch.__version__,
        "cpu": _cpu_name(),
        "load_seconds": t_load,
        "dataset_build_seconds_all_dev": t_data,
    }
    for bs in (1, 8):
        t0 = time.perf_counter()
        for i in range(0, len(exs), bs):
            b = exs[i : i + bs]
            v.predict([e.claim for e in b], [e.evidence for e in b])
        out[f"seconds_per_claim_batch{bs}"] = (time.perf_counter() - t0) / len(exs)
    return out


def report(timing: dict[str, Any] | None = None) -> str:
    from .judge import DEFAULT_MODEL

    summary = json.loads((cascade.RESULTS / "claims-cascade.json").read_text())
    tau, phash = float(summary["chosen_tau"]), summary["prompt_hash"]
    small = cascade._load(cascade.small_path("dev"))
    judged = cascade._load(cascade.judge_path("dev"))
    m = token_cost(small, judged, tau, phash)
    dev_at_tau = next(d for d in summary["dev"] if d["tau"] == tau)
    assert m["routed"] == dev_at_tau["llm_calls"], "routing differs from claims-cascade.json"
    assert m["total_tokens"] == dev_at_tau["llm_tokens"], "tokens differ from claims-cascade.json"
    pr, pc = m["per_routed"], m["per_claim"]
    usd_r = usd_per_claim(pr["prompt"], pr["completion"], USD_PER_M_INPUT, USD_PER_M_OUTPUT)
    usd_c = usd_per_claim(pc["prompt"], pc["completion"], USD_PER_M_INPUT, USD_PER_M_OUTPUT)
    lines = [
        "# Claim-support cascade: cost per claim",
        "",
        "Generated by `python -m refsentinel.claims.cost` from cached files; no new LLM calls.",
        "",
        "## LLM tokens (Citation-Integrity dev)",
        "",
        f"Judge {summary.get('model', DEFAULT_MODEL)}, prompt {phash}, chosen tau {tau:.2f}. "
        "Sources: `bench/results/claims-citint-dev-judge.jsonl` (provider-reported usage per "
        "reply), `bench/results/claims-citint-dev-small.jsonl` (which claims are routed) and "
        "`bench/results/claims-cascade.json` (tau, routed count and token total, which these "
        "numbers reproduce exactly). Completion tokens include gpt-oss reasoning tokens.",
        "",
        "| Quantity | Value |",
        "|---|---|",
        f"| Claims | {m['claims']} |",
        f"| Routed to the LLM | {m['routed']} ({m['routed_share']:.1%}) |",
        f"| Routed claims with a cached ok reply | {m['judged_ok']} |",
        f"| Tokens, all routed claims (prompt / completion / total) | {m['prompt_tokens']:,} / "
        f"{m['completion_tokens']:,} / {m['total_tokens']:,} |",
        f"| Per routed claim, mean (prompt / completion / total) | {pr['prompt']:.0f} / "
        f"{pr['completion']:.0f} / {pr['total']:.0f} |",
        f"| Per routed claim, total: median / p90 / max | {pr['median_total']:.0f} / "
        f"{pr['p90_total']:.0f} / {pr['max_total']} |",
        f"| Per claim overall, mean (prompt / completion / total) | {pc['prompt']:.0f} / "
        f"{pc['completion']:.0f} / {pc['total']:.0f} |",
        "",
        "## Price",
        "",
        "Formula, for per-million-token prices P_in and P_out:",
        "",
        f"- per routed claim: ({pr['prompt']:.1f} x P_in + {pr['completion']:.1f} x P_out) / 1e6",
        f"- per claim overall: ({pc['prompt']:.1f} x P_in + {pc['completion']:.1f} x P_out) / 1e6",
        "",
        f"At the list price shown on {PRICE_SOURCE} when read on {PRICE_READ_ON} "
        f"(${USD_PER_M_INPUT} per 1M input tokens, ${USD_PER_M_OUTPUT} per 1M output tokens): "
        f"${usd_r:.6f} per routed claim, ${usd_c:.6f} per claim overall "
        f"(${usd_c * 1000:.3f} per 1,000 claims). Prices change: re-check the source.",
        "",
    ]
    if timing:
        lines += [
            "## Small model on CPU",
            "",
            f"Shipped checkpoint `models/claim-verifier`, first {timing['n']} Citation-Integrity "
            f"dev claims (top-8 BM25 evidence), {timing['cpu']}, torch {timing['torch']}, "
            f"{timing['threads']} threads. Inference only (tokenise + forward + calibrated "
            "softmax), after one warm-up call.",
            "",
            "| Measurement | Seconds |",
            "|---|---|",
            f"| Per claim, batch size 1 | {timing['seconds_per_claim_batch1']:.3f} |",
            f"| Per claim, batch size 8 | {timing['seconds_per_claim_batch8']:.3f} |",
            f"| Model load (once) | {timing['load_seconds']:.1f} |",
            f"| Building evidence for all {len(small)} dev claims (load + BM25, once) | "
            f"{timing['dataset_build_seconds_all_dev']:.1f} |",
            "",
        ]
    return "\n".join(lines)


def main() -> None:
    text = report(time_small(50))
    out = cascade.RESULTS / "claims-cost.md"
    out.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
