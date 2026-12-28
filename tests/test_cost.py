"""Cascade cost arithmetic, offline (no model, no network)."""

from __future__ import annotations

import pytest

from refsentinel.claims import cost

SMALL = [
    {"id": "a", "probs": [0.9, 0.05, 0.05]},  # confident SUPPORTS: not routed
    {"id": "b", "probs": [0.1, 0.8, 0.1]},  # MISREPRESENTS: always routed
    {"id": "c", "probs": [0.4, 0.3, 0.3]},  # uncertain: routed at tau 0.5
    {"id": "d", "probs": [0.05, 0.05, 0.9]},  # confident UNRELATED: not routed
]


def row(id: str, p: int, c: int, status: str = "ok", h: str = "h") -> dict[str, object]:
    return {
        "id": id,
        "status": status,
        "prompt_hash": h,
        "prompt_tokens": p,
        "completion_tokens": c,
    }


def test_tokens_per_routed_claim_and_per_claim() -> None:
    judged = [
        row("b", 1000, 200),
        row("c", 1200, 400),
        row("c", 9999, 9999, h="old-prompt"),  # other prompt hash: ignored
        row("a", 5000, 5000),  # not routed: ignored
    ]
    m = cost.token_cost(SMALL, judged, 0.5, "h")
    assert (m["routed"], m["judged_ok"], m["routed_share"]) == (2, 2, 0.5)
    assert (m["prompt_tokens"], m["completion_tokens"], m["total_tokens"]) == (2200, 600, 2800)
    assert m["per_routed"]["total"] == 1400 and m["per_routed"]["prompt"] == 1100
    assert m["per_claim"]["total"] == 700  # 2800 tokens over 4 claims
    assert cost.token_cost(SMALL, judged, 0.0, "h")["routed"] == 1  # only the MIS prediction


def test_ok_reply_beats_error_and_unjudged_are_counted() -> None:
    judged = [row("b", 1000, 200), row("b", 0, 0, status="error")]
    m = cost.token_cost(SMALL, judged, 0.5, "h")
    assert m["judged_ok"] == 1 and m["unjudged"] == 1 and m["total_tokens"] == 1200


def test_usd_formula() -> None:
    assert cost.usd_per_claim(1_000_000, 500_000, 0.33, 0.71) == pytest.approx(0.33 + 0.355)
