"""Offline G1 regression gate for CI: replay recorded API responses for a fixed slice.

Every fifth G1 reference (about 150) is checked with the upstream responses it needed,
recorded once into data/gold/g1-replay.json.gz. On replay the network is switched off, so a
pull request is scored in seconds with no rate limits, and the build fails when a headline
metric drops by more than one point from data/gold/g1-replay-baseline.json.

    python -m citeproof.bench.replay record     # needs network; rewrites both files
    python -m citeproof.bench.replay check      # offline; exit code 1 on a regression

If a code change makes the resolver ask for something that was never recorded, the replay
stops with "missing recording" and the slice has to be recorded again (and the baseline
change reviewed in the pull request).

Recorded bodies keep bibliographic metadata only: abstract fields are removed, since their
text belongs to the publishers.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import sys
from pathlib import Path
from typing import Any

import httpx

from ..http import Cache, HttpClient
from . import evaluate
from .gold import Item, load

GOLD = Path("data/gold/g1.jsonl")
RECORDING = Path("data/gold/g1-replay.json.gz")
BASELINE = Path("data/gold/g1-replay-baseline.json")
EVERY = 5
TOLERANCE = 0.01  # one point
# metric -> direction that is better
GATED = {
    "detection_recall": "up",
    "false_alarm_rate": "down",
    "false_not_found_rate": "down",
    "retraction_recall": "up",
    "strict_accuracy": "up",
}
_DROP_KEYS = {"abstractText", "abstract", "fullTextUrlList"}


class MissingRecording(RuntimeError):
    pass


def slice_items(path: Path = GOLD) -> list[Item]:
    items = sorted(load(path), key=lambda it: it.id)
    return items[::EVERY]


def _strip(body: Any) -> Any:
    if isinstance(body, dict):
        return {k: _strip(v) for k, v in body.items() if k not in _DROP_KEYS}
    if isinstance(body, list):
        return [_strip(v) for v in body]
    return body


class _RecordingCache(Cache):
    def __init__(self, inner: Cache) -> None:
        self.inner = inner
        self.seen: dict[str, Any] = {}

    def get(self, key: str, ttl: float) -> Any | None:
        body = self.inner.get(key, ttl)
        if body is not None:
            self.seen[key] = body
        return body

    def put(self, key: str, body: Any) -> None:
        self.seen[key] = body
        self.inner.put(key, body)

    def close(self) -> None:
        self.inner.close()


class _ReplayCache(Cache):
    def __init__(self, bodies: dict[str, Any]) -> None:
        self.bodies = bodies

    def get(self, key: str, ttl: float) -> Any | None:
        return self.bodies.get(key)

    def put(self, key: str, body: Any) -> None:
        pass

    def close(self) -> None:
        pass


async def _score(items: list[Item], http: HttpClient) -> dict[str, Any]:
    """Score the slice with live-source logic only: the offline retraction index differs
    between machines (and CI has none), so it is switched off for record and replay alike."""
    import os

    from .. import retractions
    from ..resolve import check_reference

    saved = os.environ.get("CITEPROOF_RETRACTION_INDEX")
    os.environ["CITEPROOF_RETRACTION_INDEX"] = str(Path("/nonexistent/retractions.sqlite"))
    retractions.default_index.cache_clear()
    try:
        rows = [evaluate.row_for(it, await check_reference(http, it.raw)) for it in items]
    finally:
        if saved is None:
            os.environ.pop("CITEPROOF_RETRACTION_INDEX", None)
        else:
            os.environ["CITEPROOF_RETRACTION_INDEX"] = saved
        retractions.default_index.cache_clear()
    return evaluate.metrics(rows)


def headline(m: dict[str, Any]) -> dict[str, float]:
    return {
        "detection_recall": m["detection"]["recall"],
        "false_alarm_rate": m["detection"]["false_alarm_rate"],
        "false_not_found_rate": m["false_not_found_rate"],
        "retraction_recall": m["retraction_recall"],
        "strict_accuracy": m["accuracy"],
    }


async def record() -> dict[str, float]:
    http = HttpClient()
    assert http.cache is not None, "recording needs the HTTP cache"
    rec = _RecordingCache(http.cache)
    http.cache = rec
    try:
        m = await _score(slice_items(), http)
    finally:
        await http.aclose()
    if m["upstream_failures"]:
        raise RuntimeError(
            f"{m['upstream_failures']} references hit an upstream failure; record again later"
        )
    body = json.dumps({k: _strip(v) for k, v in sorted(rec.seen.items())}, sort_keys=True)
    RECORDING.write_bytes(gzip.compress(body.encode(), mtime=0))
    base = headline(m)
    BASELINE.write_text(json.dumps({"n": len(slice_items()), **base}, indent=2) + "\n")
    return base


async def replay() -> dict[str, float]:
    bodies = json.loads(gzip.decompress(RECORDING.read_bytes()))
    missing: list[str] = []

    def no_network(request: httpx.Request) -> httpx.Response:
        missing.append(f"{request.url.host}{request.url.path}")
        raise httpx.ConnectError("replay: network is off", request=request)

    http = HttpClient(cache_path=":none:", transport=httpx.MockTransport(no_network))
    http.cache = _ReplayCache(bodies)
    try:
        m = await _score(slice_items(), http)
    finally:
        await http.aclose()
    if missing:
        raise MissingRecording(
            f"{len(missing)} requests were never recorded (first: {missing[0]}); "
            "run `python -m citeproof.bench.replay record`"
        )
    return headline(m)


def regressions(now: dict[str, float], base: dict[str, float]) -> list[str]:
    out = []
    for k, better in GATED.items():
        delta = now[k] - base[k]
        if (better == "up" and delta < -TOLERANCE) or (better == "down" and delta > TOLERANCE):
            out.append(f"{k}: {base[k]:.3f} -> {now[k]:.3f}")
    return out


LIVE_TOLERANCE = 0.05  # live data drifts (new records, index updates): a wider band


async def live() -> dict[str, float]:
    """The same slice against the real APIs today, without recording (drift check)."""
    http = HttpClient(cache_path=":none:")
    try:
        m = await _score(slice_items(), http)
    finally:
        await http.aclose()
    if m["upstream_failures"]:
        print(f"note: {m['upstream_failures']} references hit an upstream failure")
    return headline(m)


def main() -> None:
    global TOLERANCE
    p = argparse.ArgumentParser(prog="python -m citeproof.bench.replay")
    p.add_argument("cmd", choices=["record", "check", "live"])
    a = p.parse_args()
    if a.cmd == "record":
        print(json.dumps(asyncio.run(record()), indent=2))
        return
    base = json.loads(BASELINE.read_text())
    if a.cmd == "live":
        TOLERANCE = LIVE_TOLERANCE
        now = asyncio.run(live())
    else:
        now = asyncio.run(replay())
    for k in GATED:
        print(f"{k:22s} baseline {base[k]:.3f}  now {now[k]:.3f}")
    bad = regressions(now, base)
    if bad:
        print("REGRESSION: " + "; ".join(bad))
        sys.exit(1)
    print("no regression")


if __name__ == "__main__":
    main()
