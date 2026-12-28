"""In-process service metrics, served at /v1/metrics.

Counters since the process started: requests per route and status, latency percentiles
over the most recent requests, reference verdicts, upstream sources that failed, and claim
labels. No request content is stored. One process, no external store: enough for a single
container on a free tier, and easy to scrape.
"""

from __future__ import annotations

import time
from collections import Counter, deque
from typing import Any

from .models import CitationResult

WINDOW = 500  # latency percentiles over the last N requests per route


class Metrics:
    def __init__(self) -> None:
        self.started = time.time()
        self.requests: Counter[str] = Counter()
        self.latency: dict[str, deque[float]] = {}
        self.verdicts: Counter[str] = Counter()
        self.upstream_failed: Counter[str] = Counter()
        self.claims: Counter[str] = Counter()
        self.claims_needing_review = 0

    def request(self, route: str, status: int, seconds: float) -> None:
        self.requests[f"{route} {status}"] += 1
        self.latency.setdefault(route, deque(maxlen=WINDOW)).append(seconds)

    def references(self, results: list[CitationResult]) -> None:
        for r in results:
            self.verdicts[r.verdict.value] += 1
            for source in r.sources_failed:
                self.upstream_failed[source] += 1

    def claim(self, out: dict[str, Any]) -> None:
        self.claims[str(out.get("label") or out.get("status"))] += 1
        self.claims_needing_review += bool(out.get("needs_review"))

    def snapshot(self) -> dict[str, Any]:
        def pct(xs: list[float], q: float) -> float:
            return round(xs[min(len(xs) - 1, int(q * len(xs)))], 3)

        latency = {}
        for route, window in self.latency.items():
            xs = sorted(window)
            latency[route] = {"n": len(xs), "p50": pct(xs, 0.5), "p95": pct(xs, 0.95)}
        checked = sum(self.verdicts.values())
        return {
            "uptime_seconds": round(time.time() - self.started),
            "requests": dict(self.requests),
            "latency_seconds": latency,
            "references_checked": checked,
            "verdicts": dict(self.verdicts),
            "upstream_failures": dict(self.upstream_failed),
            "claims": dict(self.claims),
            "claims_needing_review": self.claims_needing_review,
        }


METRICS = Metrics()
