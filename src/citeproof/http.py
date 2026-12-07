"""Polite async HTTP: per-host rate limits, retries with backoff, and a SQLite response cache.

Upstream limits (late 2026, see the build report): NCBI 3 req/s without a key and 10 with
one; Crossref polite pool 3 req/s for queries; Europe PMC about 10 req/s. Every user of a
public deployment shares these, so the limiter lives here, not in callers.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx

DEFAULT_RATES: dict[str, float] = {
    "eutils.ncbi.nlm.nih.gov": 3.0,
    "api.crossref.org": 3.0,
    "www.ebi.ac.uk": 8.0,
    "api.openalex.org": 5.0,
}


class RateLimiter:
    def __init__(self, per_second: float) -> None:
        self.interval = 1.0 / per_second
        self._lock = asyncio.Lock()
        self._next = 0.0

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self.interval
        if delay > 0:
            await asyncio.sleep(delay)


class Cache:
    """Exact-match cache keyed by URL. Small, local, dependency-free."""

    def __init__(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS responses (key TEXT PRIMARY KEY, body TEXT, ts REAL)"
        )

    @staticmethod
    def key(url: str, params: dict[str, Any]) -> str:
        clean = {k: v for k, v in sorted(params.items()) if k not in {"api_key", "mailto", "email"}}
        return hashlib.sha256(f"{url}?{json.dumps(clean)}".encode()).hexdigest()

    def get(self, key: str, ttl: float) -> Any | None:
        row = self.db.execute("SELECT body, ts FROM responses WHERE key=?", (key,)).fetchone()
        if row and time.time() - row[1] < ttl:
            return json.loads(row[0])
        return None

    def put(self, key: str, body: Any) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO responses VALUES (?, ?, ?)",
            (key, json.dumps(body), time.time()),
        )
        self.db.commit()


class HttpClient:
    def __init__(
        self,
        cache_path: str | Path | None = None,
        rates: dict[str, float] | None = None,
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        mailto = os.getenv("CITEPROOF_MAILTO", "")
        ua = "CiteProof/0.1 (https://github.com/SunnyKK007/citeproof"
        ua += f"; mailto:{mailto})" if mailto else ")"
        self.client = httpx.AsyncClient(
            timeout=timeout, headers={"User-Agent": ua}, transport=transport
        )
        self.rates = {**DEFAULT_RATES, **(rates or {})}
        if os.getenv("NCBI_API_KEY"):
            self.rates["eutils.ncbi.nlm.nih.gov"] = 9.0
        self._limiters: dict[str, RateLimiter] = {}
        path: str | Path = (
            cache_path or os.getenv("CITEPROOF_CACHE") or Path.home() / ".cache/citeproof/http.db"
        )
        self.cache = Cache(path) if str(path) != ":none:" else None

    def _limiter(self, host: str) -> RateLimiter:
        if host not in self._limiters:
            self._limiters[host] = RateLimiter(self.rates.get(host, 2.0))
        return self._limiters[host]

    async def get_json(
        self, url: str, params: dict[str, Any] | None = None, ttl: float = 7 * 86400
    ) -> Any | None:
        """GET and decode JSON. Returns None on 404. Raises after repeated failures."""
        params = dict(params or {})
        key = Cache.key(url, params)
        if self.cache and (hit := self.cache.get(key, ttl)) is not None:
            return hit
        host = httpx.URL(url).host
        for attempt in range(4):
            await self._limiter(host).wait()
            try:
                resp = await self.client.get(url, params=params)
            except httpx.TransportError:
                if attempt == 3:
                    raise
                await asyncio.sleep(2**attempt)
                continue
            if resp.status_code == 404:
                return None
            if resp.status_code in (429, 500, 502, 503, 504):
                retry_after = resp.headers.get("Retry-After", "")
                await asyncio.sleep(float(retry_after) if retry_after.isdigit() else 2**attempt)
                continue
            resp.raise_for_status()
            body = resp.json()
            if self.cache:
                self.cache.put(key, body)
            return body
        raise RuntimeError(f"{host} kept failing after retries")

    async def aclose(self) -> None:
        await self.client.aclose()
